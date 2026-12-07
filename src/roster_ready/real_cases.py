"""真實缺陣案例（#12）轉成回測案例檔（#24，`backtest.load_cases` 的格式）。

輸入是 `data/manual/outage_cases.csv`：成員 C 整理的案例（來源 `docs/testdata.xlsx`），
只有球隊、缺陣球員姓名與傷停期間。這裡到 Rebas 逐場 JSON 找出：

- 缺陣球員的 `player_id`：缺陣開始日前，該隊打擊成績表上同名的球員（必須剛好一位）。
- 實際調度：傷停期間（開始日到結束日；沒有結束日就到該季最後一場）該隊每場的先發九席，
  每個守位各取最常先發的人（人決定的口徑，PR #48）。每場的先發：C 到 RF 取自對手第一個打席的
  `fielderNames`（索引 1–8，見 docs/references/data-contract-2026-11-30.md），DH 是先發打序中
  不在守備陣容（含投手）裡的那一位。

界線：

- 各守位分開取，所以九人不一定在同一場一起先發過；案例來源照實寫明，不說成某一場的陣容。
- 缺陣球員有出賽（打擊成績表上有他）的場次不算缺陣，排除並列出場數。
- 同一守位次數並列時，取傷停期間最早先發的那位（固定順序，不另加偏好），並在報告標出。
- 依上面規則選完後，同一人被選進兩個守位時回報錯誤，不自行改選。兩人在兩個守位互相並列時，
  依並列規則各歸其位，兩個守位都標並列。
- 還原不了就跳過並寫明原因，不猜：用來計算的場次（缺陣球員沒出賽的）缺 `fielderNames` 時跳過；
  2023–2024 沒有逐打席守備陣容。
- `absence_date`（同時是資料截止日，不含當日）取傷停開始日：模型只用這天以前的資料，
  傷停期間的比賽只用來描述實際調度。
"""

from __future__ import annotations

import datetime as dt
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from roster_ready import backtest
from roster_ready.eligibility import POSITIONS

LIST_COLUMNS: tuple[str, ...] = (
    "case_id",
    "season",
    "team",
    "absent_name",
    "positions",
    "absence_start",
    "absence_end",
    "purpose",
    "note",
)
FIELDER_POSITIONS: tuple[str, ...] = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")  # 索引 1–8
SOURCE = "Rebas Open Data（ODC-By 1.0）"


@dataclass(frozen=True)
class ListedCase:
    """案例清單的一列：姓名與日期，還沒有 player_id。"""

    case_id: str
    season: int
    team: str
    absent_name: str
    positions: tuple[str, ...]
    absence_start: dt.date
    absence_end: dt.date | None
    purpose: str
    note: str


@dataclass(frozen=True)
class Game:
    game_id: str
    played_at: dt.datetime
    seq: int
    data: Mapping

    def side(self, team: str) -> str | None:
        if self.data["homeTeam"] == team:
            return "home"
        if self.data["awayTeam"] == team:
            return "away"
        return None


@dataclass(frozen=True)
class Built:
    """一個案例的結果：成功時有 `case`；跳過時有 `skipped`。"""

    listed: ListedCase
    case: backtest.Case | None = None
    games: tuple[Game, ...] = ()  # 傷停期間、缺陣球員沒出賽的場次
    excluded: tuple[Game, ...] = ()  # 傷停期間缺陣球員有出賽的場次
    counts: Mapping[str, int] | None = None  # 守位 → 選中球員在該守位先發的場數
    ties: tuple[str, ...] = ()  # 次數並列、依最早先發決定的守位
    names: Mapping[str, str] | None = None  # player_id → 姓名
    skipped: str = ""


class CaseError(ValueError):
    """案例資料和比賽紀錄對不上：需要人回頭確認，不自動修正。"""


def _date(text: str, what: str, case_id: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError as e:
        raise CaseError(f"{case_id}：{what} 必須是 YYYY-MM-DD，收到 {text!r}") from e


def load_list(path: Path) -> list[ListedCase]:
    table = pd.read_csv(path, dtype=str, keep_default_na=False)
    lacking = [c for c in LIST_COLUMNS if c not in table.columns]
    if lacking:
        raise CaseError(f"{path.name} 缺少欄位 {lacking}")
    table = table.apply(lambda c: c.str.strip())
    dup = sorted(set(table.loc[table["case_id"].duplicated(), "case_id"]))
    if dup:
        raise CaseError(f"{path.name} 的 case_id 重複 {dup}")
    out = []
    for row in table.to_dict("records"):
        cid = row["case_id"]
        positions = tuple(p.strip() for p in row["positions"].split(";") if p.strip())
        bad = [p for p in positions if p not in POSITIONS]
        if bad:
            raise CaseError(f"{cid}：守位只能是 {POSITIONS}，收到 {bad}")
        start = _date(row["absence_start"], "absence_start", cid)
        end = _date(row["absence_end"], "absence_end", cid) if row["absence_end"] else None
        if end is not None and end < start:
            raise CaseError(f"{cid}：absence_end {end} 早於 absence_start {start}")
        if str(start.year) != row["season"]:
            raise CaseError(f"{cid}：absence_start {start} 不在 {row['season']} 球季")
        out.append(
            ListedCase(
                case_id=cid,
                season=int(row["season"]),
                team=row["team"],
                absent_name=row["absent_name"],
                positions=positions,
                absence_start=start,
                absence_end=end,
                purpose=row["purpose"],
                note=row["note"],
            )
        )
    return out


def load_games(extracted: Path) -> list[Game]:
    """讀 `extracted/<archive>/*.json` 的逐場檔；季合計檔（不是單場）略過。依時間排序。"""
    games = []
    for path in sorted(extracted.glob("*/*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "seq" not in data:
            continue
        played_at = dt.datetime.strptime(data["date"], "%Y-%m-%d %H:%M")
        games.append(Game(path.stem, played_at, int(data["seq"]), data))
    games.sort(key=lambda g: (g.played_at, g.seq))
    return games


def _played(game: Game) -> bool:
    return bool(game.data.get("homePAList")) and bool(game.data.get("awayPAList"))


def _team_id(game: Game, side: str) -> str:
    return game.data[f"{side}TeamId"]


def absent_player_id(games: Iterable[Game], listed: ListedCase) -> str:
    """缺陣開始日前，該隊打擊成績表上和缺陣球員同名的 player_id；必須剛好一位。"""
    ids = set()
    for game in games:
        if game.played_at.date() >= listed.absence_start:
            continue
        side = game.side(listed.team)
        if side is None:
            continue
        for row in game.data[f"{side}BatterBox"]:
            if row["playerName"] == listed.absent_name:
                ids.add(row["playerId"])
    if not ids:
        who = f"{listed.team} 的 {listed.absent_name}"
        raise CaseError(f"{listed.case_id}：{listed.absence_start} 前找不到 {who}")
    if len(ids) > 1:
        raise CaseError(
            f"{listed.case_id}：{listed.team} 有多位 {listed.absent_name} {sorted(ids)}"
        )
    return ids.pop()


def starting_lineup(game: Game, side: str) -> dict[str, tuple[str, str]]:
    """一隊在一場比賽的先發九席：守位 → (player_id, 姓名)。

    `fielderNames` 缺漏時丟 `LookupError`（2023–2024 沒有守備陣容）；其他對不上的情況丟
    `CaseError`。
    """
    other = "away" if side == "home" else "home"
    first_pa = game.data[f"{other}PAList"][0]
    fielders = first_pa.get("fielderNames")
    if not fielders:
        raise LookupError("沒有 fielderNames（逐打席守備陣容）")
    if len(fielders) != 9:
        raise CaseError(f"{game.game_id}：fielderNames 應有 9 人，收到 {len(fielders)}")

    starters: dict[int, Mapping] = {}
    for row in game.data[f"{side}BatterBox"]:
        starters.setdefault(int(row["order"]), row)  # 同一棒次第一位是先發
    if sorted(starters) != list(range(1, 10)):
        raise CaseError(f"{game.game_id}：{side} 先發打序不是 1–9：{sorted(starters)}")
    by_name: dict[str, str] = {}
    for row in starters.values():
        if row["playerName"] in by_name:
            raise CaseError(f"{game.game_id}：{side} 先發有同名球員 {row['playerName']}")
        by_name[row["playerName"]] = row["playerId"]

    lineup: dict[str, tuple[str, str]] = {}
    for pos, name in zip(FIELDER_POSITIONS, fielders[1:], strict=True):
        if name not in by_name:
            raise CaseError(f"{game.game_id}：{pos} {name} 不在 {side} 先發打序")
        lineup[pos] = (by_name[name], name)
    dh = [n for n in by_name if n not in fielders]  # 投手打擊（沒有 DH）時沒有候選
    if len(dh) != 1:
        raise CaseError(f"{game.game_id}：{side} 找不到唯一的指定打擊，候選 {dh}")
    lineup["DH"] = (by_name[dh[0]], dh[0])
    return lineup


def _window(listed: ListedCase, games: Iterable[Game]) -> list[Game]:
    """傷停期間該隊有打席紀錄的比賽；不跨到下一季。"""
    return [
        g
        for g in games
        if g.played_at.year == listed.season
        and g.played_at.date() >= listed.absence_start
        and (listed.absence_end is None or g.played_at.date() <= listed.absence_end)
        and g.side(listed.team) is not None
        and _played(g)
    ]


def _appeared(game: Game, side: str, pid: str) -> bool:
    return any(row["playerId"] == pid for row in game.data[f"{side}BatterBox"])


def build(listed: ListedCase, games: list[Game]) -> Built:
    """一個案例：缺陣球員 ID，與傷停期間各守位最常先發的人。還原不了時回傳 `skipped`。"""
    window = _window(listed, games)
    if not window:
        span = f"{listed.absence_start}–{listed.absence_end or '季末'}"
        return Built(listed, skipped=f"傷停期間（{span}）{listed.team} 沒有比賽")
    pid = absent_player_id(games, listed)
    used = [g for g in window if not _appeared(g, g.side(listed.team), pid)]
    excluded = tuple(g for g in window if g not in used)
    if not used:
        return Built(
            listed,
            excluded=excluded,
            skipped=f"傷停期間 {len(excluded)} 場 {listed.absent_name} 都有出賽，請確認日期",
        )

    counts = {pos: Counter() for pos in POSITIONS}
    first_seen: dict[str, dict[str, int]] = {pos: {} for pos in POSITIONS}
    names = {pid: listed.absent_name}
    for i, g in enumerate(used):
        try:
            lineup = starting_lineup(g, g.side(listed.team))
        except LookupError as e:
            return Built(listed, skipped=f"{g.game_id} {e}，無法還原實際調度")
        for pos, (p, name) in lineup.items():
            counts[pos][p] += 1
            first_seen[pos].setdefault(p, i)
            names[p] = name

    actual: dict[str, str] = {}
    chosen_counts: dict[str, int] = {}
    ties = []
    for pos in POSITIONS:
        top = max(counts[pos].values())
        leaders = [p for p, n in counts[pos].items() if n == top]
        leaders.sort(key=lambda p: first_seen[pos][p])  # 並列：傷停期間最早先發的
        if len(leaders) > 1:
            ties.append(pos)
        actual[pos] = leaders[0]
        chosen_counts[pos] = top
    by_player: dict[str, list[str]] = {}
    for pos, p in actual.items():
        by_player.setdefault(p, []).append(pos)
    dup = {names[p]: ps for p, ps in by_player.items() if len(ps) > 1}
    if dup:
        raise CaseError(f"{listed.case_id}：同一人被選進多個守位 {dup}，請人決定")

    side = used[0].side(listed.team)
    first, last = used[0], used[-1]
    span = f"{first.game_id}（{first.played_at:%m-%d}）到 {last.game_id}（{last.played_at:%m-%d}）"
    source = f"{SOURCE}：傷停期間 {len(used)} 場（{span}）各守位最常見的先發，不是單一場的陣容"
    if excluded:
        source += f"；{listed.absent_name} 有出賽的 {len(excluded)} 場已排除"
    note = f"缺陣守位 {'、'.join(listed.positions)}；{listed.note}" if listed.note else ""
    case = backtest.Case(
        case_id=listed.case_id,
        team_id=_team_id(used[0], side),
        absence_date=listed.absence_start.isoformat(),
        absent=(pid,),
        actual=actual,
        kind="real",
        purpose=listed.purpose,
        source=source,
        note=note,
    )
    return Built(
        listed,
        case=case,
        games=tuple(used),
        excluded=excluded,
        counts=chosen_counts,
        ties=tuple(ties),
        names=names,
    )


def to_frame(cases: Iterable[backtest.Case]) -> pd.DataFrame:
    rows = []
    for c in cases:
        row = {
            "case_id": c.case_id,
            "team_id": c.team_id,
            "absence_date": c.absence_date,
            "absent": ";".join(c.absent),
            "kind": c.kind,
            "purpose": c.purpose,
            "source": c.source,
            "note": c.note,
        }
        row |= {pos: c.actual[pos] for pos in POSITIONS}
        rows.append(row)
    return pd.DataFrame(rows, columns=list(backtest.CASE_COLUMNS))


def report_text(results: Iterable[Built]) -> str:
    lines = []
    for r in results:
        lc = r.listed
        head = f"{lc.case_id} {lc.season} {lc.team} {lc.absent_name}（{'、'.join(lc.positions)}）"
        if r.case is None:
            lines.append(f"{head}：跳過，{r.skipped}")
            continue
        n = len(r.games)
        text = f"{head}：缺陣日 {r.case.absence_date}，傷停期間 {n} 場各守位最常見的先發"
        if r.excluded:
            text += f"（{lc.absent_name} 有出賽的 {len(r.excluded)} 場已排除）"
        lines.append(text)
        for pos in POSITIONS:
            pid = r.case.actual[pos]
            mark = " ←" if pos in lc.positions else ""
            tie = "，並列取最早先發" if pos in r.ties else ""
            lines.append(f"  {pos:<3} {r.names[pid]} {r.counts[pos]}/{n}{tie}{mark}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """`python -m roster_ready.real_cases`：案例清單 → 回測案例檔。"""
    import argparse
    import sys

    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description="真實缺陣案例轉成回測案例檔（#12 → #24）")
    parser.add_argument("--cases", type=Path, default=root / "data/manual/outage_cases.csv")
    parser.add_argument("--rebas", type=Path, default=root / "data/raw/rebas/extracted")
    parser.add_argument("--out", type=Path, default=root / "data/processed/outage_cases.csv")
    args = parser.parse_args(argv)

    if not args.rebas.is_dir():
        print(f"錯誤：找不到 Rebas 逐場資料 {args.rebas}", file=sys.stderr)
        return 2
    try:
        listed = load_list(args.cases)
        games = load_games(args.rebas)
        results = [build(lc, games) for lc in listed]
    except CaseError as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return 1
    print(report_text(results))
    built = [r.case for r in results if r.case is not None]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    to_frame(built).to_csv(args.out, index=False)
    print(f"\n寫出 {len(built)} 個案例到 {args.out}；跳過 {len(results) - len(built)} 個。")
    print(f"資料來源：{SOURCE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
