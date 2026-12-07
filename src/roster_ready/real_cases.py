"""真實缺陣案例（#12）轉成回測案例檔（#24，`backtest.load_cases` 的格式）。

輸入是 `data/manual/outage_cases.csv`：成員 C 整理的案例（來源 `docs/testdata.xlsx`），
只有球隊、缺陣球員姓名與傷停期間。這裡到 Rebas 逐場 JSON 找出：

- 缺陣球員的 `player_id`：缺陣開始日前，該隊打擊成績表上同名的球員（必須剛好一位）。
- 實際調度：缺陣開始日當天或之後，該隊第一場比賽的先發九席。C 到 RF 取自對手第一個打席的
  `fielderNames`（索引 1–8，見 docs/references/data-contract-2026-11-30.md），DH 是先發打序中
  不在守備陣容（含投手）裡的那一位。

界線：

- 還原不了就跳過並寫明原因，不猜：2023–2024 沒有 `fielderNames`，沒有逐打席守備陣容。
- 缺陣球員出現在那場先發時，視為日期有誤，回報錯誤，不改用下一場。
- `absence_date`（同時是資料截止日，不含當日）取傷停開始日，不取第一場比賽的日期，
  所以傷停開始到第一場之間的比賽也不進訓練資料。
- 只取第一場的先發；傷停期間其他場的調度（成員 C 表上的替補場次）不在這裡處理。
"""

from __future__ import annotations

import datetime as dt
import json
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
    """一個案例的結果：成功時有 `case` 與先發姓名；跳過時有 `skipped`。"""

    listed: ListedCase
    case: backtest.Case | None = None
    game: Game | None = None
    names: Mapping[str, str] | None = None  # player_id → 姓名（該場先發與缺陣球員）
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


def build(listed: ListedCase, games: list[Game]) -> Built:
    """一個案例：找缺陣球員 ID 和缺陣後第一場的先發。還原不了時回傳 `skipped`。"""
    first = next(
        (
            g
            for g in games
            if g.played_at.date() >= listed.absence_start
            and g.played_at.year == listed.season  # 不跨到下一季
            and g.side(listed.team) is not None
            and _played(g)
        ),
        None,
    )
    if first is None:
        return Built(
            listed,
            skipped=f"{listed.absence_start} 之後 {listed.season} 季找不到 {listed.team} 的比賽",
        )
    if listed.absence_end is not None and first.played_at.date() > listed.absence_end:
        return Built(listed, skipped=f"傷停期間 {listed.team} 沒有比賽（第一場 {first.game_id}）")
    side = first.side(listed.team)
    try:
        lineup = starting_lineup(first, side)
    except LookupError as e:
        return Built(listed, skipped=f"{first.game_id} {e}，無法還原實際調度")

    pid = absent_player_id(games, listed)
    if pid in {p for p, _ in lineup.values()}:
        raise CaseError(
            f"{listed.case_id}：{listed.absent_name} 在缺陣後第一場 {first.game_id} 先發，"
            "請確認傷停開始日"
        )
    names = {p: n for p, n in lineup.values()} | {pid: listed.absent_name}
    note = f"缺陣守位 {'、'.join(listed.positions)}；{listed.note}" if listed.note else ""
    case = backtest.Case(
        case_id=listed.case_id,
        team_id=_team_id(first, side),
        absence_date=listed.absence_start.isoformat(),
        absent=(pid,),
        actual={pos: lineup[pos][0] for pos in POSITIONS},
        kind="real",
        purpose=listed.purpose,
        source=f"{SOURCE} {first.game_id}（{first.played_at:%Y-%m-%d}）先發",
        note=note,
    )
    return Built(listed, case=case, game=first, names=names)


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
        game = r.game
        lines.append(f"{head}：缺陣日 {r.case.absence_date}，實際調度取 {game.game_id}")
        for pos in POSITIONS:
            pid = r.case.actual[pos]
            mark = " ←" if pos in lc.positions else ""
            lines.append(f"  {pos:<3} {r.names[pid]}{mark}")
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
