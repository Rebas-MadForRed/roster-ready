"""從 Rebas 逐場檔產生真實案例的交接檔：players、缺陣日的 fielding 與名單（#6、#24）。

給 `roster_ready.backtest --cases` 與 Streamlit（`app.py -- --team ...`）讀的三個檔：

| 表 | 路徑 |
| --- | --- |
| players | `data/processed/players.parquet` |
| fielding | `data/processed/fielding/{cutoff_date}.parquet` |
| 名單 | `data/manual/roster_{team_id}_{as_of_date}.csv` |
| 補強候選人 | `data/manual/candidates_{team_id}_{as_of_date}.csv` |

截止日＝名單日期＝缺陣日（不含當日），和 `backtest.load_real` 一致。進攻預測與守備信任度
由 `cpbl.projections`、`cpbl.defense_trust` 產生，不在這裡。

規則：

- fielding：截止日前、有 `fielderNames` 的比賽（2025 起），每個打席的守備陣容索引 1–8
  （C、1B、2B、3B、SS、LF、CF、RF）依當場守備方打擊成績表的姓名對應 `player_id`。
  `pa_fielded` 是守該位置的對方打席數，`games` 是守過該位置的場次，`starts` 是對方第一個
  打席就在該位置的場次。DH 不列入。2025 個別守位空值的打席不計入；姓名對不上或同名的列出、不猜。
- 名單：該隊當季、缺陣日之前出現在打擊成績表的人。只出現在投手成績表、且沒有守過 1–8
  守位的人視為投手，不列入。沒有進攻預測的人依約定「未知球員不補造預測」排除並列出。
  名單是自動推的草稿：狀態一律 available、不固定先發；正式使用前要人確認。
- 補強候選人：該隊當季在一軍出賽過、但第一次出賽在缺陣日（含）之後的人，也就是缺陣當時
  不在一軍、之後才上來的人。守位取當季在該隊守過的 1–8 守位（含缺陣日之後），標為假設
  （`positions_source = assumed`）；進攻用季前預測，沒有預測的人不列入並列出。當季沒守過
  1–8 守位的人（投手、只代打）不列入。這份名單用到缺陣日之後的出賽，只用來挑「當時二軍
  有誰」，不進入任何模型；正式使用前要人確認。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from roster_ready import backtest, handoff
from roster_ready.cpbl import defense_trust, projections
from roster_ready.eligibility import FIELDING_COLUMNS
from roster_ready.real_cases import FIELDER_POSITIONS, SOURCE, Game, load_games

SIDES = ("home", "away")
PLAYER_COLUMNS: tuple[str, ...] = (
    "player_id",
    "player_name",
    "name_aliases",
    "bats",
    "first_season",
    "last_season",
)
ROSTER_NOTE = "自動產生：當季缺陣日前出賽，待人工確認"
CANDIDATE_COLUMNS: tuple[str, ...] = (
    "candidate_id",
    "name",
    "positions",
    "positions_source",
    "value_per_pa",
    "note",
)


def _other(side: str) -> str:
    return "away" if side == "home" else "home"


def _played(game: Game) -> bool:
    return bool(game.data.get("homePAList")) and bool(game.data.get("awayPAList"))


def _names(game: Game, side: str) -> dict[str, set[str]]:
    """一隊在一場比賽的打擊成績表：姓名 → player_id 集合（同名時有多個）。"""
    out: dict[str, set[str]] = defaultdict(set)
    for row in game.data[f"{side}BatterBox"]:
        out[row["playerName"]].add(row["playerId"])
    return out


def players_table(games: list[Game]) -> pd.DataFrame:
    """所有出現在打擊成績表的球員；投打習慣取打席紀錄的 batterHand（兩邊都有記為 S）。"""
    names: dict[str, list[str]] = defaultdict(list)
    seasons: dict[str, set[int]] = defaultdict(set)
    hands: dict[str, set[str]] = defaultdict(set)
    for game in games:
        year = game.played_at.year
        for side in SIDES:
            box = _names(game, side)
            for row in game.data[f"{side}BatterBox"]:
                pid = row["playerId"]
                if row["playerName"] not in names[pid]:
                    names[pid].append(row["playerName"])
                seasons[pid].add(year)
            for pa in game.data.get(f"{side}PAList") or []:
                ids = box.get(pa.get("batterName"), set())
                if len(ids) == 1 and pa.get("batterHand") in ("L", "R"):
                    hands[next(iter(ids))].add(pa["batterHand"])
    rows = []
    for pid in sorted(names):
        hand = hands[pid]
        rows.append(
            {
                "player_id": pid,
                "player_name": names[pid][-1],  # 最近一次的寫法
                "name_aliases": list(names[pid]),
                "bats": "S" if len(hand) > 1 else (next(iter(hand)) if hand else None),
                "first_season": min(seasons[pid]),
                "last_season": max(seasons[pid]),
            }
        )
    return pd.DataFrame(rows, columns=list(PLAYER_COLUMNS))


@dataclass
class FieldingReport:
    games: int = 0
    no_fielders: list[str] = field(default_factory=list)  # 沒有 fielderNames 的比賽
    empty_slots: int = 0  # 個別守位空值（不計入）
    unresolved: Counter = field(default_factory=Counter)  # (game_id, 隊, 姓名, 原因) → 打席數


def fielding_table(games: list[Game], cutoff: dt.date) -> tuple[pd.DataFrame, FieldingReport]:
    """截止日（不含當日）前全聯盟的守位經驗，一人 × 守位 × 季 × 隊一列。"""
    pa_fielded: Counter = Counter()
    played: dict[tuple, set[str]] = defaultdict(set)
    starts: Counter = Counter()
    report = FieldingReport()
    for game in games:
        if game.played_at.date() >= cutoff or not _played(game):
            continue
        year = game.played_at.year
        pas = {side: game.data[f"{_other(side)}PAList"] for side in SIDES}
        if not all(pa.get("fielderNames") for side in SIDES for pa in pas[side]):
            report.no_fielders.append(game.game_id)  # 2023–2024 沒有逐打席守備陣容
            continue
        report.games += 1
        for side in SIDES:
            team = game.data[f"{side}TeamId"]
            box = _names(game, side)
            for i, pa in enumerate(pas[side]):
                fielders = pa["fielderNames"]
                if len(fielders) != 9:
                    report.unresolved[(game.game_id, team, "", f"{len(fielders)} 人")] += 1
                    continue
                for pos, name in zip(FIELDER_POSITIONS, fielders[1:], strict=True):
                    if not name:
                        report.empty_slots += 1
                        continue
                    ids = box.get(name, set())
                    if len(ids) != 1:
                        why = "不在打擊成績表" if not ids else "同名"
                        report.unresolved[(game.game_id, team, name, why)] += 1
                        continue
                    key = (next(iter(ids)), pos, year, team)
                    pa_fielded[key] += 1
                    played[key].add(game.game_id)
                    if i == 0:
                        starts[key] += 1
    rows = [
        {
            "cutoff_date": cutoff.isoformat(),
            "player_id": pid,
            "team_id": team,
            "season": year,
            "position": pos,
            "games": len(played[(pid, pos, year, team)]),
            "pa_fielded": n,
            "starts": starts[(pid, pos, year, team)],
        }
        for (pid, pos, year, team), n in sorted(pa_fielded.items())
    ]
    table = pd.DataFrame(rows, columns=list(FIELDING_COLUMNS))
    return table.astype({"season": "int64", "games": "int64", "pa_fielded": "int64"}), report


@dataclass(frozen=True)
class RosterDraft:
    table: pd.DataFrame
    no_projection: tuple[tuple[str, str, int], ...]  # (player_id, 姓名, 當季打席) 排除的人
    pitchers: tuple[tuple[str, str], ...]  # 視為投手而不列入的人


def roster_table(
    games: list[Game],
    team_id: str,
    as_of: dt.date,
    projected: set[str],
    fielding: pd.DataFrame,
) -> RosterDraft:
    """該隊當季、缺陣日前出現在打擊成績表的人（自動草稿，狀態一律 available）。"""
    pa: Counter = Counter()
    names: dict[str, str] = {}
    pitched: set[str] = set()
    for game in games:
        if game.played_at.year != as_of.year or game.played_at.date() >= as_of:
            continue
        for side in SIDES:
            if game.data[f"{side}TeamId"] != team_id:
                continue
            for row in game.data[f"{side}BatterBox"]:
                pa[row["playerId"]] += int(row.get("PA") or 0)
                names[row["playerId"]] = row["playerName"]
            pitched |= {row["playerId"] for row in game.data.get(f"{side}PitcherBox") or []}
    fielded = set(fielding["player_id"])
    pitchers = tuple(sorted((p, names[p]) for p in names if p in pitched and p not in fielded))
    batters = [p for p in sorted(names) if (p, names[p]) not in pitchers]
    keep = [p for p in batters if p in projected]
    lacking = tuple(
        sorted(((p, names[p], pa[p]) for p in batters if p not in projected), key=lambda r: -r[2])
    )
    table = pd.DataFrame(
        {
            "team_id": team_id,
            "as_of_date": as_of.isoformat(),
            "player_id": keep,
            "status": "available",
            "fixed_position": "",
            "note": ROSTER_NOTE,
        },
        columns=list(handoff.ROSTER_COLUMNS),
    )
    return RosterDraft(table, lacking, pitchers)


@dataclass(frozen=True)
class CandidateDraft:
    table: pd.DataFrame
    no_projection: tuple[tuple[str, str, int], ...]  # (player_id, 姓名, 當季打席) 排除的人
    no_position: tuple[tuple[str, str], ...]  # 當季沒守過 1–8 守位而不列入的人


def season_fielding(games: list[Game], season: int) -> pd.DataFrame:
    """一整季（含缺陣日之後）的守位紀錄，只給補強候選人挑守位用，不進模型。"""
    table, _ = fielding_table(games, dt.date(season + 1, 1, 1))
    return table[table["season"] == season]


def candidates_table(
    games: list[Game],
    team_id: str,
    as_of: dt.date,
    projected: set[str],
    fielding: pd.DataFrame,
) -> CandidateDraft:
    """該隊當季第一次一軍出賽在缺陣日（含）之後的人（自動草稿）。`fielding` 是整季守位紀錄。"""
    first: dict[str, dt.date] = {}
    played: dict[str, set[str]] = defaultdict(set)
    pa: Counter = Counter()
    names: dict[str, str] = {}
    for game in games:
        day = game.played_at.date()
        if day.year != as_of.year:
            continue
        for side in SIDES:
            if game.data[f"{side}TeamId"] != team_id:
                continue
            for row in game.data[f"{side}BatterBox"]:
                pid = row["playerId"]
                first[pid] = min(first.get(pid, day), day)
                played[pid].add(game.game_id)
                pa[pid] += int(row.get("PA") or 0)
                names[pid] = row["playerName"]
    later = sorted((p for p in first if first[p] >= as_of), key=lambda p: (-pa[p], p))
    mine = fielding[(fielding["team_id"] == team_id) & fielding["player_id"].isin(later)]
    by_pa = mine.groupby(["player_id", "position"])["pa_fielded"].sum().reset_index()
    positions = {
        pid: [str(pos) for pos in rows.sort_values("pa_fielded", ascending=False)["position"]]
        for pid, rows in by_pa.groupby("player_id")
    }
    no_position = tuple((p, names[p]) for p in later if p not in positions)
    fielders = [p for p in later if p in positions]
    keep = [p for p in fielders if p in projected]
    lacking = tuple((p, names[p], pa[p]) for p in fielders if p not in projected)
    table = pd.DataFrame(
        {
            "candidate_id": keep,
            "name": [names[p] for p in keep],
            "positions": [";".join(positions[p]) for p in keep],
            "positions_source": "assumed",
            "value_per_pa": [None] * len(keep),
            "note": [
                f"自動產生：{first[p]:%m/%d} 起一軍出賽 {len(played[p])} 場；"
                "守位依當季一軍紀錄（假設），待人工確認"
                for p in keep
            ],
        },
        columns=list(CANDIDATE_COLUMNS),
    )
    return CandidateDraft(table, lacking, no_position)


def _keep_manual(path: Path, what: str, flag: str, overwrite: bool) -> bool:
    """人工檔已存在且沒有要求覆寫：保留原檔並說明怎麼重產。"""
    if overwrite or not path.exists():
        return False
    print(f"  {what}：保留既有的 {path.name}（可能已人工確認；要重產請加 {flag}）")
    return True


def write_roster(root: Path, case: backtest.Case, draft: RosterDraft, overwrite: bool) -> Path:
    path = root / "data/manual" / f"roster_{case.team_id}_{case.absence_date}.csv"
    if _keep_manual(path, "名單", "--overwrite-rosters", overwrite):
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    draft.table.to_csv(path, index=False, encoding="utf-8")
    print(f"  名單：{path.name}（{len(draft.table)} 人，自動草稿，待人工確認）")
    if draft.no_projection:
        listed = "、".join(f"{n}（{p}，當季 {pa} 打席）" for p, n, pa in draft.no_projection)
        print(f"  ⚠ 沒有進攻預測、未列入名單：{listed}")
    if draft.pitchers:
        print(f"  視為投手未列入：{'、'.join(n for _, n in draft.pitchers)}")
    return path


def write_candidates(
    root: Path, case: backtest.Case, draft: CandidateDraft, overwrite: bool
) -> Path:
    path = root / "data/manual" / f"candidates_{case.team_id}_{case.absence_date}.csv"
    if _keep_manual(path, "補強候選人", "--overwrite-candidates", overwrite):
        return path
    # 名單檔可能是保留下來的人工版本（人工加了缺陣日後才上場的人）；已在名單上的不當候選人，
    # 否則 handoff.load 會因「候選人已在名單上」拒絕整案。
    roster = root / "data/manual" / f"roster_{case.team_id}_{case.absence_date}.csv"
    listed: set[str] = set()
    if roster.exists():  # 欄位不對由 handoff.load 報錯；這裡只用來排除重複
        # 讀法與 handoff._roster 一致（字串、不轉 NA、去頭尾空白），兩邊才認得是同一人。
        ids = pd.read_csv(roster, dtype=str, keep_default_na=False).get("player_id")
        listed = set() if ids is None else set(ids.str.strip())
    table = draft.table
    taken = table["candidate_id"].isin(listed)
    path.parent.mkdir(parents=True, exist_ok=True)
    table[~taken].to_csv(path, index=False, encoding="utf-8")
    print(f"  補強候選人：{path.name}（{int((~taken).sum())} 人，自動草稿，待人工確認）")
    if taken.any():
        print(f"  已在名單上、未列入候選人：{'、'.join(table.loc[taken, 'name'])}")
    if draft.no_projection:
        listed = "、".join(f"{n}（{p}，當季 {pa} 打席）" for p, n, pa in draft.no_projection)
        print(f"  ⚠ 沒有進攻預測、未列入候選人：{listed}")
    if draft.no_position:
        print(f"  當季沒守過 1–8 守位、未列入候選人：{'、'.join(n for _, n in draft.no_position)}")
    return path


def lineup_slot_pa(games: list[Game], seasons: set[int]) -> float:
    """每個棒次每場的平均打席數 `a`：指定球季每隊每場的打席數 ÷ 9。"""
    total = n = 0
    for game in games:
        if game.played_at.year not in seasons or not _played(game):
            continue
        for side in SIDES:
            total += sum(int(r.get("PA") or 0) for r in game.data[f"{side}BatterBox"])
            n += 1
    if not n:
        raise ValueError(f"沒有 {sorted(seasons)} 的比賽")
    return total / n / 9


def _preseason_problems(meta: dict) -> list[str]:
    """來源投影不像季前版本的理由；空清單代表可以另存。

    季前版本：沒有標記用了當季資料、訓練球季都早於目標球季、訓練截止日不晚於目標球季 1 月 1 日。
    """
    target = meta["target_season"]
    problems = []
    if meta.get("in_season_data_used"):
        problems.append("meta 標記 in_season_data_used=true")
    train = meta.get("train_seasons") or []
    if not train:
        problems.append("沒有 train_seasons")
    late = sorted(s for s in train if s >= target)
    if late:
        problems.append(f"train_seasons 含目標球季 {target} 或之後的 {late}")
    base_cutoff = dt.date.fromisoformat(meta["train_cutoff_date"])
    if base_cutoff > dt.date(target, 1, 1):
        problems.append(f"訓練截止日 {base_cutoff} 晚於 {target}-01-01")
    return problems


def check_projection_source(root: Path, model_version: str, cutoff: dt.date) -> dict:
    """確認來源投影可以另存成截止日 `cutoff` 的季前版本；可以就回傳它的 meta，否則拋 ValueError。

    CLI 在寫任何檔案之前先對每一案跑這一步，免得來源被拒時名單、fielding 已經被覆寫一半。
    """
    # 版本名稱規則和 defense_trust.read_source 一致；另存的 -cut 名稱只多英數與連字號。
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model_version):
        raise ValueError(f"版本名稱 {model_version!r} 只能用英數、點、底線、連字號（英數開頭）")
    src = root / "artifacts/projections" / f"{model_version}.parquet"
    meta_path = src.with_suffix(".meta.json")
    if not src.exists() or not meta_path.exists():
        raise ValueError(f"找不到 {src.name} 或它的 meta，先跑 cpbl.projections")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    base_cutoff = dt.date.fromisoformat(meta["train_cutoff_date"])
    if cutoff < base_cutoff:
        raise ValueError(f"缺陣日 {cutoff} 早於 {model_version} 的訓練截止日 {base_cutoff}")
    if cutoff.year != meta["target_season"]:
        raise ValueError(f"缺陣日 {cutoff} 不在 {model_version} 的目標球季 {meta['target_season']}")
    # 和 defense_trust.read_source 的要求一致，否則要到寫完名單、fielding 之後才被拒。
    fixed_marcel = (
        meta.get("model_version") == model_version
        and meta.get("method") == "marcel"
        and type(meta.get("n_draws")) is int
        and meta["n_draws"] == 1
    )
    if not fixed_marcel:
        raise ValueError(
            f"{model_version} 不是固定 Marcel（meta 要有相同的 model_version、"
            f"method=marcel、n_draws=1），收到 method={meta.get('method')!r}、"
            f"n_draws={meta.get('n_draws')!r}、model_version={meta.get('model_version')!r}"
        )
    problems = _preseason_problems(meta)
    if problems:
        raise ValueError(
            f"{model_version} 不是季前版本，不能另存成 in_season_data_used=false："
            + "；".join(problems)
        )
    return meta


def stamp_projection(root: Path, model_version: str, cutoff: dt.date) -> str:
    """把季前固定 Marcel 另存成截止日＝缺陣日的版本（數值不變）；回傳新版本名。

    交接檢查要求進攻、fielding、守備的截止日相同，回測的截止日又固定是缺陣日。季前預測只用
    前幾季的資料，截止日之前的當季打席沒有用到，所以截止日標成缺陣日不會用到未來資料；
    meta 另記原版本與原截止日，並註明沒用當季打席（2026-12-10 使用者決定）。
    """
    src = root / "artifacts/projections" / f"{model_version}.parquet"
    meta = check_projection_source(root, model_version, cutoff)
    base_cutoff = dt.date.fromisoformat(meta["train_cutoff_date"])
    version = f"{model_version}-cut{cutoff.isoformat()}"
    table = pd.read_parquet(src).assign(model_version=version)
    out = src.with_name(f"{version}.parquet")
    table.to_parquet(out, index=False)
    with src.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    meta.update(
        model_version=version,
        train_cutoff_date=cutoff.isoformat(),
        source_model_version=model_version,
        source_train_cutoff_date=base_cutoff.isoformat(),
        source_sha256=digest,
        in_season_data_used=False,
        stamp_note=(
            f"數值與 {model_version} 相同（季前固定 Marcel，只用 {meta['train_seasons']} 球季）；"
            f"截止日標為缺陣日 {cutoff} 以對齊同日的 fielding 與守備信任度，沒有使用當季打席。"
        ),
        created_at=dt.datetime.now(dt.UTC).isoformat(),
    )
    out.with_suffix(".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return version


CASE_INDEX = "data/processed/case_handoffs.json"


def existing_defense(root: Path, cutoff: str, model_version: str) -> str | None:
    """已經有同一份進攻版本、同一份 fielding（sha256 相同）的回測守備檔就沿用，回傳版本名。

    重跑時 fielding 與進攻檔內容不變，`defense_trust.export` 會算出同一個版本而拒絕覆寫。
    """
    fielding = root / "data/processed/fielding" / f"{cutoff}.parquet"
    with fielding.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    for path in sorted((root / "artifacts/defense").glob(f"trust-*-backtest-{cutoff}-*.meta.json")):
        meta = json.loads(path.read_text(encoding="utf-8"))
        same = (
            meta.get("model_version") == model_version
            and meta.get("fielding_source", {}).get("sha256") == digest
            and path.with_name(f"{meta['defense_version']}.parquet").exists()
        )
        if same:
            return meta["defense_version"]
    return None


def team_names(games: list[Game]) -> dict[str, str]:
    """team_id → 隊名（最近一場的寫法）。"""
    names: dict[str, str] = {}
    for game in games:
        for side in SIDES:
            names[game.data[f"{side}TeamId"]] = game.data[f"{side}Team"]
    return names


def write_index(root: Path, entries: list[dict]) -> Path:
    """把這次產生的案例寫進案例索引（同 case_id 覆蓋），供 Streamlit 的案例選單讀。"""
    path = root / CASE_INDEX
    current = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    merged = {e["case_id"]: e for e in current}
    merged.update({e["case_id"]: e for e in entries})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            sorted(merged.values(), key=lambda e: e["case_id"]), ensure_ascii=False, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _check_case(args: argparse.Namespace, case: backtest.Case) -> dict:
    """寫檔前的第一步：日期格式與進攻來源。回傳之後 `_plan_case` 要補完的計畫。"""
    day = dt.date.fromisoformat(case.absence_date)
    if day.isoformat() != case.absence_date:
        raise ValueError(f"缺陣日要寫成 YYYY-MM-DD，收到 {case.absence_date!r}")
    base = args.model_version or projections.model_version(day.year)
    try:
        meta = check_projection_source(args.root, base, day)
    except ValueError as e:
        raise ValueError(
            f"{e}（季前版本用 cpbl.projections --target-season {day.year} 產生）"
        ) from e
    path = args.root / "artifacts/projections" / f"{base}.parquet"
    projected = set(pd.read_parquet(path)["player_id"].astype(str))
    return {"case": case, "day": day, "base": base, "meta": meta, "projected": projected}


def _plan_candidates(plan: dict, games: list[Game], seasons: dict[int, pd.DataFrame]) -> None:
    case, day = plan["case"], plan["day"]
    if day.year not in seasons:
        seasons[day.year] = season_fielding(games, day.year)
    plan["candidates"] = candidates_table(
        games, case.team_id, day, plan["projected"], seasons[day.year]
    )


def _plan_case(plan: dict, games: list[Game]) -> None:
    """寫檔前的第二步：算 a、fielding、名單草稿，並先跑守備信任度的計分（只檢查，不寫檔）。"""
    case, day = plan["case"], plan["day"]
    plan["a"] = lineup_slot_pa(games, set(plan["meta"]["train_seasons"]))
    fielding, report = fielding_table(games, day)
    try:
        defense_trust.score_trust(fielding, case.absence_date)
    except ValueError as e:
        raise ValueError(f"{case.absence_date} 的 fielding 算不出守備信任度：{e}") from e
    plan["fielding"], plan["report"] = fielding, report
    plan["draft"] = roster_table(games, case.team_id, day, plan["projected"], fielding)


def main(argv: list[str] | None = None) -> int:
    root = Path(__file__).resolve().parents[3]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=Path, default=root / "data/processed/outage_cases.csv")
    parser.add_argument("--case", action="append", required=True, help="案例 id，可重複")
    parser.add_argument("--rebas", type=Path, default=root / "data/raw/rebas/extracted")
    parser.add_argument("--root", type=Path, default=root, help="交接檔寫到這個根目錄")
    parser.add_argument(
        "--model-version",
        help="季前固定 Marcel 的版本；預設依案例球季用 cpbl.projections 的版本名",
    )
    parser.add_argument(
        "--candidates-only",
        action="store_true",
        help="只寫補強候選人檔，不重寫 players、fielding、名單、進攻、守備與案例索引",
    )
    parser.add_argument(
        "--overwrite-rosters",
        action="store_true",
        help="名單檔已存在時重產覆寫（預設保留，可能已人工確認）",
    )
    parser.add_argument(
        "--overwrite-candidates",
        action="store_true",
        help="補強候選人檔已存在時重產覆寫（預設保留，可能已人工預選）",
    )
    args = parser.parse_args(argv)

    cases = {c.case_id: c for c in backtest.load_cases(args.cases)}
    unknown = [c for c in args.case if c not in cases]
    if unknown:
        parser.error(f"{args.cases.name} 沒有案例 {unknown}")
    # 先算完每一案、做完所有會拒絕的檢查，才開始寫檔；有一案不行就整批不寫，
    # 免得 players、fielding、名單已經覆寫，案例索引卻還指向舊版本。
    plans = []
    where = ""
    try:
        for cid in args.case:
            where = f"{cid}："
            plans.append(_check_case(args, cases[cid]))
        where = ""
        games = load_games(args.rebas)
        seasons: dict[int, pd.DataFrame] = {}
        for plan in plans:
            where = f"{plan['case'].case_id}："
            _plan_candidates(plan, games, seasons)
        if args.candidates_only:
            for plan in plans:
                print(f"\n{plan['case'].case_id} 缺陣日 {plan['day']}")
                write_candidates(
                    args.root, plan["case"], plan["candidates"], args.overwrite_candidates
                )
            return 0
        players = players_table(games)
        for plan in plans:
            where = f"{plan['case'].case_id}："
            _plan_case(plan, games)
    except ValueError as e:
        print(f"{where}{e}")
        print("沒有寫出任何檔案。")
        return 2
    teams = team_names(games)

    out = args.root / "data/processed/players.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    players.to_parquet(out, index=False)
    print(f"players：{out}（{len(players)} 人）")
    names = dict(zip(players["player_id"], players["player_name"], strict=True))

    entries = []
    for plan in plans:
        case, day, base, meta, a = (plan[k] for k in ("case", "day", "base", "meta", "a"))
        cid = case.case_id
        fielding, report, draft, projected = (
            plan[k] for k in ("fielding", "report", "draft", "projected")
        )

        print(f"\n{cid} {teams.get(case.team_id, case.team_id)}（{case.team_id}）缺陣日 {day}")
        path = args.root / "data/processed/fielding" / f"{case.absence_date}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        fielding.to_parquet(path, index=False)
        print(
            f"  fielding：{path.name}（{report.games} 場、{len(fielding)} 列；"
            f"略過沒有守備陣容的 {len(report.no_fielders)} 場、空值守位 {report.empty_slots} 個）"
        )
        if report.unresolved:
            print(f"  ⚠ 對不上的守備姓名 {sum(report.unresolved.values())} 個打席：")
            for (gid, team, name, why), n in report.unresolved.most_common(10):
                print(f"    {gid} {team} {name}：{why}（{n} 打席）")

        write_roster(args.root, case, draft, args.overwrite_rosters)
        write_candidates(args.root, case, plan["candidates"], args.overwrite_candidates)
        missing = [p for p in (*case.absent, *case.actual.values()) if p not in projected]
        if missing:
            print(f"  ⚠ 缺陣球員或實際先發沒有進攻預測：{[names.get(p, p) for p in missing]}")

        version = stamp_projection(args.root, base, day)
        print(f"  進攻：{version}（數值同 {base}）")
        defense_version = existing_defense(args.root, case.absence_date, version)
        if defense_version is None:
            _, defense_meta = defense_trust.export(
                args.root, case.absence_date, version, purpose="backtest"
            )
            defense_version = json.loads(Path(defense_meta).read_text(encoding="utf-8"))[
                "defense_version"
            ]
        print(f"  守備：{defense_version}")
        print(f"  a（{meta['train_seasons']} 每隊每場打席 ÷ 9）：{a:.4f}")
        print(
            "  回測：uv run python -m roster_ready.backtest"
            f" --cases {args.cases} --case {cid} --root {args.root}"
            f" --model-version {version} --defense-version {defense_version} --a {a:.4f}"
        )
        entries.append(
            {
                "case_id": cid,
                "team_id": case.team_id,
                "team_name": teams.get(case.team_id, case.team_id),
                "as_of_date": case.absence_date,
                "cutoff_date": case.absence_date,
                "model_version": version,
                "defense_version": defense_version,
                "a": round(a, 4),
                "absent": list(case.absent),
                "absent_names": [names.get(p, p) for p in case.absent],
                "note": case.note,
                "no_projection": [n for _, n, _ in draft.no_projection],
            }
        )
    path = write_index(args.root, entries)
    print(f"\n案例索引：{path}（Streamlit：app.py -- --case-index {CASE_INDEX}）")
    print(f"資料來源：{SOURCE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
