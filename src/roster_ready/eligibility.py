"""守位紀錄資格矩陣與人工覆寫（#9）。

輸入資料交接約定 3.2 的 `fielding`，依 `config/eligibility.toml` 的門檻判斷每位球員可守哪些位置，
再套用 `data/manual/eligibility_overrides.csv` 的人工覆寫，輸出「球員 × 九席」的資格表。

這裡只處理**紀錄資格**。可用性、固定先發與教練門檻 `min_starts` 是求解器（#10）的其他排除原因，
分開記錄，不混進本表（architecture.md「求解規格」第 1 點）。
"""

from __future__ import annotations

import argparse
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

FIELD_POSITIONS: tuple[str, ...] = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")
POSITIONS: tuple[str, ...] = (*FIELD_POSITIONS, "DH")
METRICS: tuple[str, ...] = ("games", "starts", "pa_fielded")
OVERRIDE_ACTIONS: tuple[str, ...] = ("add", "remove")
OVERRIDE_COLUMNS: tuple[str, ...] = (
    "player_id",
    "position",
    "action",
    "reason",
    "decided_by",
    "decided_on",
)
FIELDING_COLUMNS: tuple[str, ...] = (
    "cutoff_date",
    "player_id",
    "team_id",
    "season",
    "position",
    "games",
    "pa_fielded",
    "starts",
)
FIELDING_KEY: tuple[str, ...] = ("player_id", "position", "season", "team_id")
COUNT_COLUMNS: tuple[str, ...] = ("games", "pa_fielded", "starts")

# 資格表 basis 欄位的值
RECORD = "record"  # 紀錄達門檻
DH_DEFAULT = "dh_default"  # 所有野手預設可擔任 DH
OVERRIDE_ADD = "override_add"  # 人工新增
BELOW_THRESHOLD = "below_threshold"  # 有紀錄但未達門檻
NO_RECORD = "no_record"  # 沒有紀錄
OVERRIDE_REMOVE = "override_remove"  # 人工移除


@dataclass(frozen=True)
class EligibilityRule:
    """紀錄資格門檻。數值由人決定，見 config/eligibility.toml。"""

    metric: str
    min_value: Mapping[str, int]
    seasons: tuple[int, ...] | None = None
    dh_all_fielders: bool = True

    def __post_init__(self) -> None:
        if self.metric not in METRICS:
            raise ValueError(f"metric 必須是 {METRICS} 之一，收到 {self.metric!r}")
        keys = set(self.min_value)
        if keys != set(FIELD_POSITIONS):
            missing = sorted(set(FIELD_POSITIONS) - keys)
            extra = sorted(keys - set(FIELD_POSITIONS))
            raise ValueError(f"八個守位的門檻都要明確設定；缺少 {missing}，多出 {extra}")
        for position, value in self.min_value.items():
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{position} 的門檻必須是 ≥ 1 的整數，收到 {value!r}")
        if self.seasons is not None and not self.seasons:
            raise ValueError("seasons 不可為空清單；要用全部球季請省略此設定")


@dataclass(frozen=True)
class EligibilityResult:
    """資格表、沒有套用到的覆寫（覆寫的球員不在這次的名單中），以及產生時用的截止日與規則。

    `table` 與 `matrix()` 都是「球員 × 守位」方向；求解器請依標籤對齊，不要依位置。
    """

    table: pd.DataFrame
    unused_overrides: pd.DataFrame
    cutoff_date: str | None
    rule: EligibilityRule

    def matrix(self) -> pd.DataFrame:
        """球員 × 九席的布林矩陣，列順序與輸入名單相同。"""
        return to_matrix(self.table)


def load_rule(path: Path) -> EligibilityRule:
    with path.open("rb") as f:
        record = tomllib.load(f)["record"]
    seasons = record.get("seasons")
    return EligibilityRule(
        metric=record["metric"],
        min_value=dict(record["min"]),
        seasons=tuple(seasons) if seasons is not None else None,
        dh_all_fielders=record.get("dh_all_fielders", True),
    )


def load_overrides(path: Path) -> pd.DataFrame:
    """讀取並檢查人工覆寫檔。"""
    overrides = pd.read_csv(path, dtype=str, keep_default_na=False)
    return validate_overrides(overrides)


def validate_overrides(overrides: pd.DataFrame) -> pd.DataFrame:
    missing = [c for c in OVERRIDE_COLUMNS if c not in overrides.columns]
    if missing:
        raise ValueError(f"覆寫檔缺少欄位 {missing}")
    overrides = overrides.loc[:, list(OVERRIDE_COLUMNS)].copy()
    for column in OVERRIDE_COLUMNS:
        overrides[column] = overrides[column].fillna("").astype(str).str.strip()

    problems = []
    for i, row in overrides.iterrows():
        where = f"覆寫第 {i + 1} 列（{row.player_id} {row.position}）"
        if not row.player_id:
            problems.append(f"{where}：缺少 player_id")
        if row.position not in POSITIONS:
            problems.append(f"{where}：守位必須是 {POSITIONS} 之一")
        if row.action not in OVERRIDE_ACTIONS:
            problems.append(f"{where}：action 必須是 add 或 remove")
        if not row.reason:
            problems.append(f"{where}：必須附理由")
        if not row.decided_by:
            problems.append(f"{where}：必須寫明決定者")
    duplicated = overrides.duplicated(["player_id", "position"], keep=False)
    for (player_id, position), _ in overrides[duplicated].groupby(["player_id", "position"]):
        problems.append(f"{player_id} {position} 有多筆覆寫，請合併成一筆")
    if problems:
        raise ValueError("人工覆寫檔有問題：\n" + "\n".join(problems))
    return overrides.reset_index(drop=True)


def validate_fielding(fielding: pd.DataFrame) -> pd.DataFrame:
    """檢查 `fielding` 符合資料交接約定 3.2，回傳次數欄位轉成 int64 的副本。"""
    missing = [c for c in FIELDING_COLUMNS if c not in fielding.columns]
    if missing:
        raise ValueError(f"fielding 缺少欄位 {missing}")
    cutoffs = fielding["cutoff_date"].unique()
    if len(cutoffs) > 1:
        raise ValueError(f"fielding 混有多個截止日 {sorted(cutoffs)}，一次只能用一個")
    bad = sorted(set(fielding["position"]) - set(FIELD_POSITIONS))
    if bad:
        raise ValueError(f"fielding 有不合法的守位 {bad}（DH 不應出現在 fielding）")

    fielding = fielding.copy()
    for column in (*COUNT_COLUMNS, "season"):
        values = pd.to_numeric(fielding[column], errors="coerce").to_numpy(
            dtype="float64", na_value=np.nan
        )
        invalid = ~np.isfinite(values) | (values % 1 != 0)
        if column in COUNT_COLUMNS:
            invalid |= values < 0
        if invalid.any():
            rows = (np.flatnonzero(invalid) + 1).tolist()[:10]
            raise ValueError(
                f"fielding 的 {column} 必須是非空、非負的整數；有問題的列（前 10 筆）：{rows}"
            )
        fielding[column] = values.astype("int64")

    duplicated = fielding.duplicated(list(FIELDING_KEY), keep=False)
    if duplicated.any():
        examples = fielding.loc[duplicated, list(FIELDING_KEY)].drop_duplicates().head(5)
        raise ValueError(
            "fielding 有重複的「球員 × 守位 × 球季 × 球隊」列，可能重複匯入：\n"
            + examples.to_string(index=False)
        )
    return fielding


def experience(fielding: pd.DataFrame, rule: EligibilityRule) -> pd.DataFrame:
    """各球員 × 守位在指定球季內的累計經驗（跨隊、跨季加總）。"""
    used = validate_fielding(fielding)
    if rule.seasons is not None:
        used = used[used["season"].isin(rule.seasons)]
    return (
        used.groupby(["player_id", "position"], as_index=False)[rule.metric]
        .sum()
        .rename(columns={rule.metric: "record_value"})
    )


def build_eligibility(
    fielding: pd.DataFrame,
    players: Iterable[str],
    rule: EligibilityRule,
    overrides: pd.DataFrame | None = None,
) -> EligibilityResult:
    """產生 `players` × 九席的資格表。

    回傳的 `table` 每列是一位球員 × 一個守位：

    - `record_value`：門檻所用指標的累計值（DH 為空值）
    - `threshold`：該守位的門檻（DH 為空值）
    - `record_eligible`：只看紀錄（含 DH 預設）是否有資格
    - `eligible`：套用人工覆寫後的最終資格
    - `basis`：最終資格的依據，見本模組的常數
    - `override_reason`、`override_by`、`override_on`：套用的覆寫內容
    """
    players = list(players)
    if len(set(players)) != len(players):
        raise ValueError("名單中有重複的 player_id")
    overrides = validate_overrides(
        overrides if overrides is not None else pd.DataFrame(columns=list(OVERRIDE_COLUMNS))
    )

    grid = pd.MultiIndex.from_product([players, POSITIONS], names=["player_id", "position"])
    table = (
        pd.DataFrame(index=grid)
        .reset_index()
        .merge(experience(fielding, rule), on=["player_id", "position"], how="left")
    )
    is_dh = table["position"] == "DH"
    table["record_value"] = table["record_value"].astype("Int64")
    table.loc[~is_dh, "record_value"] = table.loc[~is_dh, "record_value"].fillna(0)
    table["threshold"] = table["position"].map(rule.min_value).astype("Int64")

    meets = (table["record_value"] >= table["threshold"]).fillna(False).astype(bool)
    table["record_eligible"] = meets | (is_dh & rule.dh_all_fielders)
    table["basis"] = NO_RECORD
    table.loc[table["record_value"] > 0, "basis"] = BELOW_THRESHOLD
    table.loc[meets, "basis"] = RECORD
    table.loc[is_dh & rule.dh_all_fielders, "basis"] = DH_DEFAULT

    in_roster = overrides["player_id"].isin(players)
    applied = overrides[in_roster].rename(
        columns={
            "action": "override",
            "reason": "override_reason",
            "decided_by": "override_by",
            "decided_on": "override_on",
        }
    )
    table = table.merge(applied, on=["player_id", "position"], how="left")
    for column in ("override", "override_reason", "override_by", "override_on"):
        table[column] = table[column].fillna("")

    table["eligible"] = table["record_eligible"]
    added = table["override"] == "add"
    removed = table["override"] == "remove"
    table.loc[added, ["eligible", "basis"]] = [True, OVERRIDE_ADD]
    table.loc[removed, ["eligible", "basis"]] = [False, OVERRIDE_REMOVE]

    columns = [
        "player_id",
        "position",
        "record_value",
        "threshold",
        "record_eligible",
        "eligible",
        "basis",
        "override",
        "override_reason",
        "override_by",
        "override_on",
    ]
    unused = overrides[~in_roster].reset_index(drop=True)
    cutoffs = fielding["cutoff_date"].unique()
    return EligibilityResult(
        table=table[columns].reset_index(drop=True),
        unused_overrides=unused,
        cutoff_date=str(cutoffs[0]) if len(cutoffs) else None,
        rule=rule,
    )


def to_matrix(table: pd.DataFrame) -> pd.DataFrame:
    order = list(dict.fromkeys(table["player_id"]))
    return (
        table.pivot(index="player_id", columns="position", values="eligible")
        .reindex(index=order, columns=list(POSITIONS))
        .astype(bool)
    )


def format_matrix(table: pd.DataFrame, names: Mapping[str, str] | None = None) -> str:
    """終端機用的資格表：✓ 紀錄、○ DH 預設、+ 人工新增、✗ 人工移除、· 無資格。"""
    marks = {
        RECORD: "✓",
        DH_DEFAULT: "○",
        OVERRIDE_ADD: "+",
        OVERRIDE_REMOVE: "✗",
        BELOW_THRESHOLD: "·",
        NO_RECORD: "·",
    }
    grid = table.assign(mark=table["basis"].map(marks)).pivot(
        index="player_id", columns="position", values="mark"
    )
    grid = grid.reindex(index=list(dict.fromkeys(table["player_id"])), columns=list(POSITIONS))
    if names:
        grid.index = [f"{pid} {names.get(pid, '')}".rstrip() for pid in grid.index]
    legend = "✓ 紀錄達門檻　○ DH 預設　+ 人工新增　✗ 人工移除　· 無資格"
    return grid.to_string() + "\n" + legend


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="產生守位紀錄資格矩陣（#9）")
    parser.add_argument("--config", type=Path, default=Path("config/eligibility.toml"))
    overrides_group = parser.add_mutually_exclusive_group()
    overrides_group.add_argument(
        "--overrides",
        type=Path,
        default=Path("data/manual/eligibility_overrides.csv"),
        help="人工覆寫 CSV；檔案不存在時報錯",
    )
    overrides_group.add_argument("--no-overrides", action="store_true", help="不套用人工覆寫")
    parser.add_argument("--fielding", type=Path, help="fielding parquet；與 --roster 成對提供")
    parser.add_argument("--roster", type=Path, help="roster CSV；與 --fielding 成對提供")
    parser.add_argument("--out", type=Path, help="把完整資格表寫成 CSV")
    args = parser.parse_args(argv)
    if (args.fielding is None) != (args.roster is None):
        parser.error("--fielding 與 --roster 必須一起提供；兩者都省略時才使用假資料")
    if not args.no_overrides and not args.overrides.exists():
        parser.error(f"找不到覆寫檔 {args.overrides}；不套用覆寫請改用 --no-overrides")

    rule = load_rule(args.config)
    overrides = None if args.no_overrides else load_overrides(args.overrides)
    names: dict[str, str] = {}
    if args.fielding is None:
        from roster_ready import fake_data

        fielding, roster = fake_data.fake_fielding(), fake_data.fake_roster()
        names = dict(fake_data.fake_players().itertuples(index=False))
        print("（使用假資料）")
    else:
        fielding = pd.read_parquet(args.fielding)
        roster = pd.read_csv(args.roster, dtype=str)

    result = build_eligibility(fielding, roster["player_id"], rule, overrides)
    print(f"截止日：{result.cutoff_date}　門檻：{rule.metric}，球季 {rule.seasons or '全部'}")
    print(format_matrix(result.table, names))
    if not result.unused_overrides.empty:
        print(f"\n有 {len(result.unused_overrides)} 筆覆寫的球員不在名單中，未套用。")
    if args.out:
        result.table.to_csv(args.out, index=False)
        print(f"\n已寫出 {args.out}")


if __name__ == "__main__":
    main()
