"""讀取資料交接約定（docs/data-contract.md）的檔案，組成求解用的 `scenario.Inputs`（#11）。

一次讀一支球隊、一份名單日期、一個資料截止日的交接檔：

| 表 | 路徑 |
| --- | --- |
| players | `data/processed/players.parquet` |
| fielding | `data/processed/fielding/{cutoff_date}.parquet` |
| projections | `artifacts/projections/{model_version}.parquet`（＋ `.meta.json`） |
| defense_scores | `artifacts/defense/{defense_version}.parquet`（＋ `.meta.json`） |
| roster | `data/manual/roster_{team_id}_{as_of_date}.csv` |
| 資格人工覆寫 | `data/manual/eligibility_overrides.csv`（沒有這個檔就不覆寫） |
| 補強候選人 | `data/manual/candidates_{team_id}_{as_of_date}.csv`（沒有這個檔就不比較補強） |

依約定「交接檢查」擋下不一致的檔案，不自行修補：

- ID 都要在 players 裡；守位合法；名單狀態只有 available／unavailable。
- 進攻只收固定 Marcel（`n_draws = 1`、`draw = 0`）；名單球員都要有一列，未知球員不補造預測。
- 進攻、fielding、守備的截止日相同，且不晚於名單日期；進攻的 `target_season` 是名單日期的球季。
- 守備 meta 的進攻版本相同；`fielding_source` 的路徑與 sha256 對得上這次讀的 fielding 檔。
- 守備分數只取第一層 `trust`；沒有紀錄的球員 × 守位以 0 代理，另回傳 `defense_missing` 標示缺資料。
- 補強候選人：欄位同約定 3.6（`reinforcement.validate_candidates`）；不能已在名單上；
  `record` 的人要在 players 裡；進攻有 projections 就用、沒有才用表上的 `value_per_pa`，
  兩者都沒有就擋下，不補造預測。候選人缺資料的守備分數留空，補強比較以 0 代理並標示。

`a`（每個棒次每場的平均打席數）由訓練期資料計算，交接表沒有這一欄，由呼叫端提供。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from roster_ready import eligibility, fake_data, reinforcement, scenario
from roster_ready.cpbl import defense_v2
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS

ROSTER_COLUMNS: tuple[str, ...] = (
    "team_id",
    "as_of_date",
    "player_id",
    "status",
    "fixed_position",
    "note",
)
ROSTER_STATUSES: tuple[str, ...] = ("available", "unavailable")
PROJECTION_COLUMNS: tuple[str, ...] = (
    "model_version",
    "player_id",
    "target_season",
    "draw",
    "value_per_pa",
)
DEFENSE_COLUMNS: tuple[str, ...] = (
    "defense_version",
    "player_id",
    "position",
    "tier",
    "score",
    "sample_pa",
    "shrunk",
)
TRUST = "trust"  # 第一層守位信任度
FIXED_MARCEL = "marcel"


class HandoffError(ValueError):
    """交接檔不符合約定。訊息列出所有找到的問題。"""


@dataclass(frozen=True)
class Source:
    """一組交接檔的位置。`root` 是 repo 根目錄（或測試用的暫存目錄）。"""

    root: Path
    team_id: str
    as_of_date: str
    cutoff_date: str
    model_version: str
    defense_version: str

    @property
    def players(self) -> Path:
        return self.root / "data/processed/players.parquet"

    @property
    def fielding(self) -> Path:
        return self.root / "data/processed/fielding" / f"{self.cutoff_date}.parquet"

    @property
    def projections(self) -> Path:
        return self.root / "artifacts/projections" / f"{self.model_version}.parquet"

    @property
    def projections_meta(self) -> Path:
        return self.root / "artifacts/projections" / f"{self.model_version}.meta.json"

    @property
    def defense(self) -> Path:
        return self.root / "artifacts/defense" / f"{self.defense_version}.parquet"

    @property
    def defense_meta(self) -> Path:
        return self.root / "artifacts/defense" / f"{self.defense_version}.meta.json"

    @property
    def roster(self) -> Path:
        return self.root / "data/manual" / f"roster_{self.team_id}_{self.as_of_date}.csv"

    @property
    def overrides(self) -> Path:
        return self.root / "data/manual/eligibility_overrides.csv"

    @property
    def candidates(self) -> Path:
        return self.root / "data/manual" / f"candidates_{self.team_id}_{self.as_of_date}.csv"


@dataclass(frozen=True)
class Handoff:
    """讀進來的名單與求解輸入。

    - `unavailable`、`fixed`：名單檔的當天狀態，交給 `scenario.Scenario`。
    - `defense_missing`：守備分數以 0 代理的（球員, 守位），只給介面標示，不影響求解。
    """

    inputs: scenario.Inputs
    unavailable: tuple[str, ...]
    fixed: dict[str, str]
    defense_missing: frozenset[tuple[str, str]]
    source: Source


def load(source: Source, a: float, rule: eligibility.EligibilityRule) -> Handoff:
    """讀取並檢查一組交接檔。有任何不一致就丟 `HandoffError`，列出全部問題。"""
    if not (_finite(a) and a > 0):
        raise HandoffError(f"a（每個棒次每場的平均打席數）必須是正數，收到 {a!r}")
    _check_dates(source)
    missing_files = [
        str(p)
        for p in (
            source.players,
            source.fielding,
            source.projections,
            source.projections_meta,
            source.defense,
            source.defense_meta,
            source.roster,
        )
        if not p.exists()
    ]
    if missing_files:
        raise HandoffError("找不到交接檔：\n- " + "\n- ".join(missing_files))

    problems: list[str] = []
    try:
        players = _read_parquet(source.players)
        known = _players(players, problems)
        roster = _roster(source, known, problems)
        ids = list(roster["player_id"])
        candidates = _candidates(source, known, ids, problems)
        extra = [] if candidates is None else list(candidates["candidate_id"])
        fielding = _fielding(source, known, problems)
        value_per_pa = _projections(source, known, ids, problems, extra)
        if candidates is not None:
            _candidate_values(candidates, value_per_pa, problems)
        defense_meta = _meta(source.defense_meta)
        defense, defense_missing, method, quality_status = _defense(
            source, known, ids + extra, problems, defense_meta
        )
        # 候選人缺資料的守位留空：補強比較以 0 代理並標示缺資料（同假資料的做法）。
        for pid, pos in defense_missing:
            if pid in extra:
                defense.at[pid, pos] = float("nan")
    except (TypeError, AttributeError, KeyError) as e:
        # 上面各項檢查沒預料到的型別（例如欄位裡放了 list）：仍回報成交接錯誤，不丟 traceback。
        found = "\n- ".join(["", *problems]) if problems else ""
        raise HandoffError(f"交接檔的資料型別不對（{type(e).__name__}: {e}）{found}") from e
    if problems:
        raise HandoffError("交接檔不符合約定：\n- " + "\n- ".join(problems))

    table = players.assign(player_id=players["player_id"].astype(str)).set_index("player_id")
    roster_players = pd.DataFrame(
        {"player_id": ids, "player_name": [str(table.at[p, "player_name"]) for p in ids]}
    )
    overrides = None
    if source.overrides.exists():
        try:
            overrides = eligibility.load_overrides(source.overrides)
        except Exception as e:  # 目錄、權限、編碼、欄位或內容不合規定
            raise HandoffError(f"讀不了 {source.overrides.name}：{e}") from e
    inputs = scenario.Inputs(
        players=roster_players,
        fielding=fielding,
        value_per_pa=value_per_pa,
        defense=defense,
        a=float(a),
        rule=rule,
        overrides=overrides,
        defense_missing=frozenset(defense_missing),
        defense_v2_method=method,
        defense_quality_status=quality_status,
        candidates=candidates,
        label=(
            f"{source.team_id} 名單 {source.as_of_date}"
            f"（資料截止 {source.cutoff_date}，不含當日；進攻 {source.model_version}、"
            f"守備 {source.defense_version}）"
        ),
    )
    unavailable = tuple(roster.loc[roster["status"] == "unavailable", "player_id"])
    fixed_rows = roster[roster["fixed_position"] != ""]
    fixed = dict(zip(fixed_rows["fixed_position"], fixed_rows["player_id"], strict=True))
    return Handoff(inputs, unavailable, fixed, frozenset(defense_missing), source)


# --- 命令列參數（缺陣 CLI 與 Streamlit 共用） ---

SOURCE_OPTIONS: tuple[str, ...] = (
    "team",
    "as_of",
    "cutoff",
    "model_version",
    "defense_version",
    "a",
)


def add_source_arguments(parser: argparse.ArgumentParser, root: Path) -> None:
    """加上指定一組交接檔的參數：`--root`、`--team`、`--as-of`、`--cutoff`、版本與 `--a`。"""
    parser.add_argument("--root", type=Path, default=root, help="交接檔所在的 repo 根目錄")
    parser.add_argument("--team", help="Rebas team_id")
    parser.add_argument("--as-of", help="名單日期 YYYY-MM-DD")
    parser.add_argument("--cutoff", help="資料截止日 YYYY-MM-DD（不含當日）")
    parser.add_argument("--model-version", help="projections 的 model_version")
    parser.add_argument("--defense-version", help="defense_scores 的 defense_version")
    parser.add_argument("--a", type=float, help="每個棒次每場平均打席數（由訓練期資料計算）")


def option_flag(name: str) -> str:
    return f"--{name.replace('_', '-')}"


def source_from_args(args: argparse.Namespace) -> Source | None:
    """全部沒給回傳 None（用假資料）；給了部分就報錯，列出缺哪些。`a` 另外從 `args.a` 取。"""
    given = [n for n in SOURCE_OPTIONS if getattr(args, n) is not None]
    if not given:
        return None
    lacking = [option_flag(n) for n in SOURCE_OPTIONS if getattr(args, n) is None]
    if lacking:
        raise HandoffError(f"真實資料還需要 {' '.join(lacking)}")
    return Source(
        args.root, args.team, args.as_of, args.cutoff, args.model_version, args.defense_version
    )


# --- 各表檢查 ---


def _date(text: str, what: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError as e:
        raise HandoffError(f"{what} 必須是 YYYY-MM-DD，收到 {text!r}") from e


def _check_dates(source: Source) -> None:
    as_of = _date(source.as_of_date, "名單日期")
    cutoff = _date(source.cutoff_date, "資料截止日")
    if cutoff > as_of:
        raise HandoffError(
            f"資料截止日 {source.cutoff_date} 晚於名單日期 {source.as_of_date}，"
            "會用到名單日之後的比賽"
        )


def _require(frame: pd.DataFrame, columns: tuple[str, ...], what: str) -> None:
    lacking = [c for c in columns if c not in frame.columns]
    if lacking:
        raise HandoffError(f"{what} 缺少欄位 {lacking}")


def _unknown(ids, known: set[str], what: str, problems: list[str]) -> None:
    bad = _sorted({repr(v) for v in ids if not (isinstance(v, str) and v in known)})
    if bad:
        problems.append(f"{what} 有不在 players 裡的 player_id {bad}")


def _sorted(values) -> list:
    """錯誤訊息用的排序：缺值與混合型別也能排（依 repr），不會丟 TypeError。"""
    return sorted(values, key=repr)


def _strings(frame: pd.DataFrame, columns, where: str, problems: list[str]) -> None:
    """這些欄位每一列都要是非空字串（ID、版本、日期等）。"""
    for col in columns:
        rows = _blank(frame[col].tolist())
        if rows:
            problems.append(f"{where} 的 {col} 必須是非空字串，第 {rows[:10]} 列不是")


def _read_parquet(path: Path) -> pd.DataFrame:
    try:
        return pd.read_parquet(path)
    except Exception as e:  # pyarrow 的錯誤型別不固定（OSError、ArrowInvalid…）
        raise HandoffError(f"讀不了 {path.name}：{e}") from e


def _outside(values, allowed) -> list[str]:
    """不在 `allowed` 裡的值（含缺值與非字串），以 repr 排序，避免混合型別無法排序。"""
    return sorted({repr(v) for v in values if not (isinstance(v, str) and v in allowed)})


def _blank(values) -> list[int]:
    """不是非空字串的列號（從 1 起算）。"""
    return [i + 1 for i, v in enumerate(values) if not (isinstance(v, str) and v.strip())]


def _players(players: pd.DataFrame, problems: list[str]) -> set[str]:
    _require(players, ("player_id", "player_name"), "players")
    _strings(players, ("player_id", "player_name"), "players", problems)
    ids = players["player_id"]
    dup = _sorted(set(ids[ids.duplicated()]))
    if dup:
        problems.append(f"players 的 player_id 重複 {dup}")
    return set(ids)


def _roster(source: Source, known: set[str], problems: list[str]) -> pd.DataFrame:
    try:
        roster = pd.read_csv(source.roster, dtype=str, keep_default_na=False)
    except Exception as e:  # 目錄、權限、編碼、空檔、格式錯誤
        raise HandoffError(f"讀不了 {source.roster.name}：{e}") from e
    _require(roster, ROSTER_COLUMNS, f"名單 {source.roster.name}")
    roster = roster.apply(lambda c: c.str.strip())
    where = f"名單 {source.roster.name}"
    if roster.empty:
        problems.append(f"{where} 沒有球員")
    for col, want in (("team_id", source.team_id), ("as_of_date", source.as_of_date)):
        bad = _sorted(set(roster[col]) - {want})
        if bad:
            problems.append(f"{where} 的 {col} 應為 {want}，收到 {bad}")
    dup = _sorted(set(roster.loc[roster["player_id"].duplicated(), "player_id"]))
    if dup:
        problems.append(f"{where} 有重複球員 {dup}")
    _unknown(roster["player_id"], known, where, problems)
    bad_status = _sorted(set(roster["status"]) - set(ROSTER_STATUSES))
    if bad_status:
        problems.append(f"{where} 的 status 只能是 {ROSTER_STATUSES}，收到 {bad_status}")
    fixed = roster[roster["fixed_position"] != ""]
    bad_pos = _sorted(set(fixed["fixed_position"]) - set(POSITIONS))
    if bad_pos:
        problems.append(f"{where} 的 fixed_position 不是合法守位 {bad_pos}")
    taken = fixed.loc[fixed["fixed_position"].duplicated(keep=False)]
    for pos, group in taken.groupby("fixed_position"):
        problems.append(f"{where}：{pos} 同時固定給 {_sorted(group['player_id'])}")
    off_fixed = _sorted(fixed.loc[fixed["status"] == "unavailable", "player_id"])
    if off_fixed:
        problems.append(f"{where}：不可用的球員不能固定先發 {off_fixed}")
    return roster


def _candidates(
    source: Source, known: set[str], roster: list[str], problems: list[str]
) -> pd.DataFrame | None:
    """補強候選人表（原樣，補強比較會再標準化）；沒有這個檔回傳 None。"""
    path = source.candidates
    if not path.exists():
        return None
    where = f"補強候選人 {path.name}"
    try:
        raw = pd.read_csv(path, dtype={"candidate_id": str})
        table = reinforcement.validate_candidates(raw)
    except Exception as e:  # 目錄、權限、編碼、空檔、欄位或內容不合規定
        problems.append(f"{where}：{e}")
        return None
    on_roster = _sorted(set(table["candidate_id"]) & set(roster))
    if on_roster:
        problems.append(f"{where} 有已在名單上的球員 {on_roster}")
    record = table.loc[table["positions_source"] == "record", "candidate_id"]
    _unknown(record, known, f"{where}（positions_source = record）", problems)
    return raw


def _candidate_values(table: pd.DataFrame, projected: pd.Series, problems: list[str]) -> None:
    """候選人沒有 projections 時要在表上填 `value_per_pa`（人工假設），否則不補造預測。"""
    lacking = table["candidate_id"].map(lambda c: c not in projected.index)
    blank = table.loc[lacking & table["value_per_pa"].isna(), "candidate_id"]
    if not blank.empty:
        problems.append(
            f"補強候選人 {_sorted(blank)} 沒有 projections，也沒有填 value_per_pa；不補造預測"
        )


def _fielding(source: Source, known: set[str], problems: list[str]) -> pd.DataFrame:
    fielding = _read_parquet(source.fielding)
    _require(fielding, eligibility.FIELDING_COLUMNS, f"fielding {source.fielding.name}")
    _strings(fielding, ("player_id", "team_id"), "fielding", problems)
    fielding = fielding.assign(cutoff_date=fielding["cutoff_date"].astype(str))
    bad = _sorted(set(fielding["cutoff_date"]) - {source.cutoff_date})
    if bad:
        problems.append(f"fielding 的 cutoff_date 應為 {source.cutoff_date}，收到 {bad}")
    _unknown(fielding["player_id"], known, "fielding", problems)
    # 時間洩漏：截止日之後的球季不該出現在 fielding（截止日不含當日）。
    cutoff_year = int(source.cutoff_date[:4])
    late = _sorted({v for v in fielding["season"].tolist() if _integer(v) and v > cutoff_year})
    if late:
        problems.append(
            f"fielding 有截止日 {source.cutoff_date} 之後的球季 {late}，會用到截止日之後的比賽"
        )
    for col in ("season", *eligibility.COUNT_COLUMNS):
        bad_vals = sorted({repr(v) for v in fielding[col].tolist() if not _integer(v)})
        if bad_vals:
            problems.append(f"fielding 的 {col} 必須是整數（不可缺、不可為布林），收到 {bad_vals}")
    bad_pos = _outside(fielding["position"].tolist(), FIELD_POSITIONS)
    if bad_pos:
        problems.append(f"fielding 有不合法的守位 {bad_pos}（DH 不列在 fielding）")
    return fielding


def _meta(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise HandoffError(f"讀不了 {path.name}：{e}") from e
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise HandoffError(f"{path.name} 不是合法的 JSON：{e}") from e
    if not isinstance(data, dict):
        raise HandoffError(f"{path.name} 必須是 JSON 物件，收到 {type(data).__name__}")
    return data


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fielding_source(source: Source) -> dict[str, str]:
    """守備 meta 的 `fielding_source`：相對 repo 根目錄的路徑與 sha256（約定 3.7）。"""
    return {
        "path": source.fielding.relative_to(source.root).as_posix(),
        "sha256": sha256(source.fielding),
    }


def _check_fielding_source(source: Source, value, where: str, problems: list[str]) -> None:
    """約定 3.7：`fielding_source` 記錄 fielding 檔的路徑與 sha256，兩者都要對得上這次讀的檔。

    約定沒有規定欄位形狀；這裡採 `{"path": ..., "sha256": ...}`（路徑相對 repo 根目錄）。
    """
    if not (isinstance(value, dict) and {"path", "sha256"} <= set(value)):
        problems.append(f"{where} 的 fielding_source 應為 {{path, sha256}}，收到 {value!r}")
        return
    if (source.root / str(value["path"])).resolve() != source.fielding.resolve():
        problems.append(
            f"{where} 的 fielding_source.path 應指向 "
            f"{source.fielding.relative_to(source.root).as_posix()}，收到 {value['path']!r}"
        )
    elif str(value["sha256"]).lower() != sha256(source.fielding):
        problems.append(f"{where} 的 fielding_source.sha256 和 {source.fielding.name} 的內容不符")


def _projections(
    source: Source,
    known: set[str],
    roster: list[str],
    problems: list[str],
    extra: list[str] = (),
) -> pd.Series:
    """名單球員都要有預測；`extra`（補強候選人）有預測才放進回傳值，沒有不算錯。"""
    meta = _meta(source.projections_meta)
    where = source.projections_meta.name
    season = int(source.as_of_date[:4])
    expect = {
        "model_version": source.model_version,
        "method": FIXED_MARCEL,
        "n_draws": 1,
        "train_cutoff_date": source.cutoff_date,
        "target_season": season,
    }
    for key, want in expect.items():
        got = meta.get(key)
        # 型別也要相同：JSON 的 2026.0、true 不能當成 2026、1。
        if got != want or type(got) is not type(want):
            problems.append(f"{where} 的 {key} 應為 {want!r}，收到 {got!r}")
    # 時間洩漏：訓練球季必須是整數，且不晚於訓練截止日所在的球季。
    train = meta.get("train_seasons")
    cutoff_year = int(source.cutoff_date[:4])
    if not (isinstance(train, list) and train and all(_integer(v) for v in train)):
        problems.append(f"{where} 的 train_seasons 應為非空的整數球季清單，收到 {train!r}")
    elif max(train) > cutoff_year:
        late = _sorted(v for v in train if v > cutoff_year)
        problems.append(
            f"{where} 的 train_seasons 有訓練截止日 {source.cutoff_date} 之後的球季 {late}"
        )

    proj = _read_parquet(source.projections)
    _require(proj, PROJECTION_COLUMNS, source.projections.name)
    where = source.projections.name
    _strings(proj, ("player_id",), where, problems)
    bad = _sorted(set(proj["model_version"].astype(str)) - {source.model_version})
    if bad:
        problems.append(f"{where} 的 model_version 應為 {source.model_version}，收到 {bad}")
    if not all(_integer(v) and v == 0 for v in proj["draw"].tolist()):
        problems.append(f"{where}：固定 Marcel 每列都要是 draw = 0（整數、不可缺）")
    seasons = proj["target_season"].tolist()
    if not all(_integer(v) and v == season for v in seasons):
        got = sorted({repr(v) for v in seasons})
        problems.append(
            f"{where} 的 target_season 應全為名單日期的球季 {season}（整數），收到 {got}"
        )
    # 整份表都要是有限數值（交接檢查 4），不只名單球員。
    finite = proj["value_per_pa"].map(_finite)
    if not finite.all():
        bad_ids = _sorted(proj.loc[~finite, "player_id"])
        problems.append(f"{where} 的 value_per_pa 有空值或無限值 {bad_ids}")
    _unknown(proj["player_id"], known, where, problems)
    dup = _sorted(set(proj.loc[proj["player_id"].duplicated(), "player_id"]))
    if dup:
        problems.append(f"{where} 有重複球員 {dup}")
    lacking = _sorted(set(roster) - set(proj["player_id"]))
    if lacking:
        problems.append(f"{where} 缺少名單球員 {lacking}；未知球員不補造預測")
    proj = proj.drop_duplicates("player_id").set_index("player_id")
    values = {
        pid: float(proj.at[pid, "value_per_pa"])
        for pid in [*roster, *extra]
        if pid in proj.index and _finite(proj.at[pid, "value_per_pa"])
    }
    return pd.Series(values, name="value_per_pa", dtype=float)


def _integer(v) -> bool:
    """整數（不含布林、浮點數、字串與缺值）。"""
    return isinstance(v, int | np.integer) and not isinstance(v, bool | np.bool_)


def _finite(v) -> bool:
    """有限的數值（float 或整數）。布林、字串（包括 "0.1"）、缺值、NaN、無限值都不算。"""
    if isinstance(v, bool | np.bool_) or not isinstance(v, int | float | np.integer | np.floating):
        return False
    return math.isfinite(float(v))


def _defense(
    source: Source, known: set[str], roster: list[str], problems: list[str], meta: dict
) -> tuple[pd.DataFrame, set[tuple[str, str]], dict | None, dict[tuple[str, str], str]]:
    where = source.defense_meta.name
    expect = {
        "defense_version": source.defense_version,
        "tier": TRUST,
        "cutoff_date": source.cutoff_date,
        "model_version": source.model_version,
    }
    for key, want in expect.items():
        if meta.get(key) != want:
            problems.append(f"{where} 的 {key} 應為 {want!r}，收到 {meta.get(key)!r}")
    _check_fielding_source(source, meta.get("fielding_source"), where, problems)

    scores = _read_parquet(source.defense)
    try:
        method = defense_v2.rating_method(meta, scores.columns, source.defense_version)
    except ValueError as error:
        raise HandoffError(f"{where}：{error}") from error
    if method is not None:
        allowed = [defense_v2.MEASURED, *defense_v2.QUALITY_NOTES]
        if not scores["quality_status"].isin(allowed).all():
            problems.append(f"{source.defense.name} 的 quality_status 有不合法的值")
    _require(scores, DEFENSE_COLUMNS, source.defense.name)
    where = source.defense.name
    _strings(scores, ("player_id",), where, problems)
    if not all(_integer(v) and v >= 0 for v in scores["sample_pa"].tolist()):
        problems.append(f"{where} 的 sample_pa 必須是非負整數")
    if not all(isinstance(v, bool | np.bool_) for v in scores["shrunk"].tolist()):
        problems.append(f"{where} 的 shrunk 必須是布林值")
    bad = _sorted(set(scores["defense_version"].astype(str)) - {source.defense_version})
    if bad:
        problems.append(f"{where} 的 defense_version 應為 {source.defense_version}，收到 {bad}")
    bad_tier = _sorted(set(scores["tier"].astype(str)) - {TRUST})
    if bad_tier:
        problems.append(f"{where} 只能是第一層 {TRUST!r}，收到 {bad_tier}")
    _unknown(scores["player_id"], known, where, problems)
    bad_pos = _outside(scores["position"].tolist(), FIELD_POSITIONS)
    if bad_pos:
        problems.append(f"{where} 有不合法的守位 {bad_pos}（DH 沒有守備分數）")
    dup = scores[scores.duplicated(["player_id", "position"], keep=False)]
    if not dup.empty:
        pairs = sorted(set(zip(dup["player_id"], dup["position"], strict=True)), key=repr)
        problems.append(f"{where} 有重複的球員 × 守位 {pairs}")
    finite = scores["score"].map(_finite)
    if not finite.all():
        bad_rows = scores.loc[~finite]
        pairs = sorted(zip(bad_rows["player_id"], bad_rows["position"], strict=True), key=repr)
        problems.append(f"{where} 的 score 不是有限數值 {pairs}")

    table = pd.DataFrame(0.0, index=roster, columns=list(FIELD_POSITIONS))
    present: set[tuple[str, str]] = set()
    ok = scores[finite & scores["position"].isin(FIELD_POSITIONS)]
    for pid, pos, value in zip(ok["player_id"], ok["position"], ok["score"], strict=True):
        if pid in table.index:
            table.at[pid, pos] = float(value)
            present.add((pid, pos))
    missing = {(p, pos) for p in roster for pos in FIELD_POSITIONS} - present
    quality_status = {}
    if method is not None:
        quality_status = {
            (row.player_id, row.position): row.quality_status
            for row in ok.itertuples()
            if row.player_id in table.index
        }
    return table, missing, method, quality_status


# --- 假資料 ---

FAKE_MODEL_VERSION = "marcel-2026-fake"
FAKE_DEFENSE_VERSION = "trust-2026-fake"


def fake_source(root: Path) -> Source:
    return Source(
        root=root,
        team_id=fake_data.FAKE_TEAM_ID,
        as_of_date=fake_data.FAKE_AS_OF_DATE,
        cutoff_date=fake_data.FAKE_CUTOFF_DATE,
        model_version=FAKE_MODEL_VERSION,
        defense_version=FAKE_DEFENSE_VERSION,
    )


def write_fake(root: Path) -> Source:
    """把 `fake_data` 的名單寫成交接約定的完整目錄結構（測試與示範用），回傳 `Source`。

    守備分數只寫 `fake_data` 有列出的配對；其他配對讀回時以 0 代理並列入 `defense_missing`。
    """
    src = fake_source(root)
    for path in (src.players, src.fielding, src.projections, src.defense, src.roster):
        path.parent.mkdir(parents=True, exist_ok=True)
    fake_data.fake_players().to_parquet(src.players, index=False)
    fake_data.fake_fielding().to_parquet(src.fielding, index=False)
    vpa = fake_data.fake_value_per_pa()
    pd.DataFrame(
        {
            "model_version": FAKE_MODEL_VERSION,
            "player_id": list(vpa.index),
            "target_season": 2026,
            "draw": 0,
            "value_per_pa": list(vpa),
        }
    ).to_parquet(src.projections, index=False)
    _write_json(
        src.projections_meta,
        {
            "model_version": FAKE_MODEL_VERSION,
            "method": FIXED_MARCEL,
            "train_seasons": [2023, 2024, 2025],
            "train_cutoff_date": src.cutoff_date,
            "target_season": 2026,
            "n_draws": 1,
            "seed": None,
            "git_commit": None,
            "data_manifest": None,
            "diagnostics": None,
            "created_at": None,
        },
    )
    pairs = fake_data._DEFENSE  # noqa: SLF001 — 只寫有列出的配對，保留「缺資料」的區別
    pd.DataFrame(
        {
            "defense_version": FAKE_DEFENSE_VERSION,
            "player_id": [p for p, _ in pairs],
            "position": [pos for _, pos in pairs],
            "tier": TRUST,
            "score": list(pairs.values()),
            "sample_pa": 0,
            "shrunk": False,
        }
    ).to_parquet(src.defense, index=False)
    _write_json(
        src.defense_meta,
        {
            "defense_version": FAKE_DEFENSE_VERSION,
            "tier": TRUST,
            "cutoff_date": src.cutoff_date,
            "model_version": FAKE_MODEL_VERSION,
            "fielding_source": fielding_source(src),
            "method": "fake",
            "standardization": None,
            "git_commit": None,
            "created_at": None,
        },
    )
    fake_data.fake_roster().to_csv(src.roster, index=False)
    return src


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
