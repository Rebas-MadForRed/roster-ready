"""守位紀錄資格矩陣與人工覆寫（#9）。"""

from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from roster_ready import eligibility as el
from roster_ready import fake_data

ROOT = Path(__file__).resolve().parents[1]


def rule(**kwargs) -> el.EligibilityRule:
    base = el.EligibilityRule(metric="games", min_value=dict.fromkeys(el.FIELD_POSITIONS, 5))
    return replace(base, **kwargs)


def fielding(*rows) -> pd.DataFrame:
    """rows: (player_id, season, position, games, starts, pa_fielded[, team_id])"""
    records = []
    for row in rows:
        pid, season, position, games, starts, pa, *team = row
        records.append(
            {
                "cutoff_date": "2026-07-01",
                "player_id": pid,
                "team_id": team[0] if team else "T1",
                "season": season,
                "position": position,
                "games": games,
                "pa_fielded": pa,
                "starts": starts,
            }
        )
    return pd.DataFrame(records, columns=list(el.FIELDING_COLUMNS))


def overrides(*rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=list(el.OVERRIDE_COLUMNS))


def cell(result: el.EligibilityResult, player_id: str, position: str) -> pd.Series:
    t = result.table
    return t[(t.player_id == player_id) & (t.position == position)].iloc[0]


# --- 門檻 ---


def test_threshold_is_inclusive():
    f = fielding(("P1", 2026, "SS", 5, 5, 20), ("P2", 2026, "SS", 4, 4, 16))
    r = el.build_eligibility(f, ["P1", "P2"], rule())
    assert cell(r, "P1", "SS").eligible
    assert cell(r, "P1", "SS").basis == el.RECORD
    assert not cell(r, "P2", "SS").eligible
    assert cell(r, "P2", "SS").basis == el.BELOW_THRESHOLD


def test_metric_selects_fielding_column():
    f = fielding(("P1", 2026, "2B", 10, 2, 8))
    players = ["P1"]
    assert cell(el.build_eligibility(f, players, rule(metric="games")), "P1", "2B").eligible
    assert not cell(el.build_eligibility(f, players, rule(metric="starts")), "P1", "2B").eligible
    assert cell(el.build_eligibility(f, players, rule(metric="pa_fielded")), "P1", "2B").eligible


def test_experience_sums_across_seasons_and_teams():
    f = fielding(
        ("P1", 2025, "CF", 2, 2, 8, "T1"),
        ("P1", 2026, "CF", 2, 2, 8, "T1"),
        ("P1", 2026, "CF", 1, 1, 4, "T2"),
    )
    row = cell(el.build_eligibility(f, ["P1"], rule()), "P1", "CF")
    assert row.record_value == 5
    assert row.eligible


def test_seasons_window_excludes_other_seasons():
    f = fielding(("P1", 2025, "3B", 30, 30, 120), ("P1", 2026, "3B", 2, 2, 8))
    row = cell(el.build_eligibility(f, ["P1"], rule(seasons=(2026,))), "P1", "3B")
    assert row.record_value == 2
    assert not row.eligible


def test_catcher_threshold_is_independent():
    thresholds = dict.fromkeys(el.FIELD_POSITIONS, 5) | {"C": 20}
    f = fielding(("P1", 2026, "C", 10, 10, 40), ("P1", 2026, "1B", 10, 10, 40))
    r = el.build_eligibility(f, ["P1"], rule(min_value=thresholds))
    assert not cell(r, "P1", "C").eligible
    assert cell(r, "P1", "1B").eligible


def test_no_inference_from_position_difficulty():
    # 能守游擊不代表能守二壘、三壘或一壘；能守中外野不代表能守左右外野。
    f = fielding(("P1", 2026, "SS", 100, 100, 400), ("P2", 2026, "CF", 100, 100, 400))
    m = el.build_eligibility(f, ["P1", "P2"], rule()).matrix()
    assert m.loc["P1"].to_dict() == {p: p in ("SS", "DH") for p in el.POSITIONS}
    assert m.loc["P2"].to_dict() == {p: p in ("CF", "DH") for p in el.POSITIONS}


def test_player_without_record_is_only_dh():
    r = el.build_eligibility(fielding(), ["P1"], rule())
    m = r.matrix()
    assert m.loc["P1"].to_dict() == {p: p == "DH" for p in el.POSITIONS}
    assert cell(r, "P1", "SS").basis == el.NO_RECORD
    assert cell(r, "P1", "SS").record_value == 0
    assert cell(r, "P1", "DH").basis == el.DH_DEFAULT


def test_dh_default_can_be_turned_off():
    r = el.build_eligibility(fielding(), ["P1"], rule(dh_all_fielders=False))
    assert not cell(r, "P1", "DH").eligible


def test_raising_threshold_only_shrinks_eligibility():
    f = fake_data.fake_fielding()
    players = fake_data.fake_roster()["player_id"]
    low = el.build_eligibility(f, players, rule()).matrix()
    high_min = dict.fromkeys(el.FIELD_POSITIONS, 30)
    high = el.build_eligibility(f, players, rule(min_value=high_min)).matrix()
    assert not (high & ~low).any().any()
    assert (low & ~high).any().any()


# --- 規則檢查 ---


@pytest.mark.parametrize(
    "kwargs",
    [
        {"metric": "innings"},
        {"min_value": {p: 5 for p in el.FIELD_POSITIONS if p != "C"}},
        {"min_value": dict.fromkeys(el.FIELD_POSITIONS, 5) | {"DH": 1}},
        {"min_value": dict.fromkeys(el.FIELD_POSITIONS, 5) | {"SS": 0}},
        {"min_value": dict.fromkeys(el.FIELD_POSITIONS, 5) | {"SS": 2.5}},
        {"seasons": ()},
    ],
)
def test_invalid_rule_is_rejected(kwargs):
    with pytest.raises(ValueError):
        rule(**kwargs)


def test_fielding_with_multiple_cutoffs_is_rejected():
    f = fielding(("P1", 2026, "SS", 5, 5, 20), ("P1", 2026, "2B", 5, 5, 20))
    f.loc[1, "cutoff_date"] = "2026-08-01"
    with pytest.raises(ValueError, match="截止日"):
        el.build_eligibility(f, ["P1"], rule())


def test_fielding_with_dh_is_rejected():
    with pytest.raises(ValueError, match="DH"):
        el.build_eligibility(fielding(("P1", 2026, "DH", 5, 5, 20)), ["P1"], rule())


def test_duplicate_fielding_rows_are_rejected():
    f = fielding(("P1", 2026, "SS", 3, 3, 12), ("P1", 2026, "SS", 3, 3, 12))
    with pytest.raises(ValueError, match="重複"):
        el.build_eligibility(f, ["P1"], rule())


@pytest.mark.parametrize("column", ["games", "starts", "pa_fielded"])
@pytest.mark.parametrize("value", [2.5, float("nan"), float("inf"), -1, None])
def test_invalid_counts_are_rejected_in_every_column(column, value):
    # 非所選指標（metric=games 時的 starts、pa_fielded）也要檢查。
    f = fielding(("P1", 2026, "SS", 3, 3, 12, "T1"), ("P1", 2026, "SS", 3, 3, 12, "T2"))
    f[column] = f[column].astype("object")
    f.loc[0, column] = value
    with pytest.raises(ValueError, match=column):
        el.build_eligibility(f, ["P1"], rule())


def test_nullable_na_count_is_rejected_not_treated_as_no_record():
    f = fielding(("P1", 2026, "SS", 3, 3, 12))
    f["games"] = pd.array([pd.NA], dtype="Int64")
    with pytest.raises(ValueError, match="games"):
        el.build_eligibility(f, ["P1"], rule())


def test_nullable_int_counts_are_accepted():
    f = fielding(("P1", 2026, "SS", 5, 5, 20))
    for column in ("games", "starts", "pa_fielded", "season"):
        f[column] = f[column].astype("Int64")
    assert cell(el.build_eligibility(f, ["P1"], rule()), "P1", "SS").eligible


def test_fielding_only_player_is_left_out():
    f = fielding(("P1", 2026, "SS", 50, 50, 200), ("P2", 2026, "SS", 50, 50, 200))
    r = el.build_eligibility(f, ["P1"], rule())
    assert set(r.table.player_id) == {"P1"}


def test_empty_roster_gives_empty_matrix():
    m = el.build_eligibility(fake_data.fake_fielding(), [], rule()).matrix()
    assert m.shape == (0, len(el.POSITIONS))
    assert list(m.columns) == list(el.POSITIONS)


def test_result_records_cutoff_and_rule():
    r_ = rule()
    result = el.build_eligibility(fake_data.fake_fielding(), ["FK001"], r_)
    assert result.cutoff_date == fake_data.FAKE_CUTOFF_DATE
    assert result.rule == r_
    assert el.build_eligibility(fielding(), ["P1"], r_).cutoff_date is None


def test_duplicate_players_are_rejected():
    with pytest.raises(ValueError, match="重複"):
        el.build_eligibility(fielding(), ["P1", "P1"], rule())


# --- 人工覆寫 ---


def test_override_add_grants_and_keeps_reason():
    f = fielding(("P1", 2026, "SS", 1, 1, 4))
    o = overrides(("P1", "SS", "add", "春訓主練游擊", "yush", "2026-11-30"))
    row = cell(el.build_eligibility(f, ["P1"], rule(), o), "P1", "SS")
    assert row.eligible
    assert not row.record_eligible
    assert row.basis == el.OVERRIDE_ADD
    assert row.override_reason == "春訓主練游擊"
    assert row.override_by == "yush"


def test_override_remove_revokes_record_eligibility():
    f = fielding(("P1", 2026, "C", 50, 50, 200))
    o = overrides(("P1", "C", "remove", "已轉任一壘", "yush", "2026-11-30"))
    row = cell(el.build_eligibility(f, ["P1"], rule(), o), "P1", "C")
    assert row.record_eligible
    assert not row.eligible
    assert row.basis == el.OVERRIDE_REMOVE


def test_override_can_remove_dh():
    o = overrides(("P1", "DH", "remove", "教練不考慮", "Yoyo", "2026-11-30"))
    assert not cell(el.build_eligibility(fielding(), ["P1"], rule(), o), "P1", "DH").eligible


def test_override_only_touches_its_cell():
    f = fake_data.fake_fielding()
    players = fake_data.fake_roster()["player_id"]
    before = el.build_eligibility(f, players, rule()).matrix()
    o = overrides(("FK012", "SS", "add", "救火表現可接受", "yush", "2026-11-30"))
    after = el.build_eligibility(f, players, rule(), o).matrix()
    changed = before != after
    assert changed.sum().sum() == 1
    assert changed.loc["FK012", "SS"]


def test_override_for_player_outside_roster_is_reported_not_applied():
    o = overrides(("ZZ999", "SS", "add", "他隊球員", "yush", "2026-11-30"))
    r = el.build_eligibility(fielding(), ["P1"], rule(), o)
    assert set(r.table.player_id) == {"P1"}
    assert r.unused_overrides.player_id.tolist() == ["ZZ999"]


@pytest.mark.parametrize(
    "row, message",
    [
        (("P1", "SS", "add", "", "yush", "2026-11-30"), "理由"),
        (("P1", "SS", "add", "   ", "yush", "2026-11-30"), "理由"),
        (("P1", "SS", "add", "理由", "", "2026-11-30"), "決定者"),
        (("P1", "SP", "add", "理由", "yush", "2026-11-30"), "守位"),
        (("P1", "SS", "grant", "理由", "yush", "2026-11-30"), "action"),
        (("", "SS", "add", "理由", "yush", "2026-11-30"), "player_id"),
    ],
)
def test_invalid_override_is_rejected(row, message):
    with pytest.raises(ValueError, match=message):
        el.validate_overrides(overrides(row))


def test_conflicting_overrides_are_rejected():
    o = overrides(
        ("P1", "SS", "add", "理由甲", "yush", "2026-11-30"),
        ("P1", "SS", "remove", "理由乙", "Yoyo", "2026-11-30"),
    )
    with pytest.raises(ValueError, match="多筆"):
        el.validate_overrides(o)


def test_override_file_roundtrip(tmp_path):
    path = tmp_path / "overrides.csv"
    overrides(("P1", "SS", "add", "理由，含逗號", "yush", "2026-11-30")).to_csv(path, index=False)
    loaded = el.load_overrides(path)
    assert loaded.loc[0, "reason"] == "理由，含逗號"


# --- 設定檔與假資料 ---


def test_repo_config_and_override_template_load():
    r = el.load_rule(ROOT / "config" / "eligibility.toml")
    assert set(r.min_value) == set(el.FIELD_POSITIONS)
    assert el.load_overrides(ROOT / "data" / "manual" / "eligibility_overrides.csv").empty


def test_fake_data_matrix_matches_design():
    f = fake_data.fake_fielding()
    players = fake_data.fake_roster()["player_id"]
    m = el.build_eligibility(f, players, rule()).matrix()
    assert list(m.index) == list(players)
    assert list(m.columns) == list(el.POSITIONS)
    assert m["DH"].all()
    assert not m.loc["FK012", "SS"]  # 只救火一場游擊
    assert not m.loc["FK014"].drop("DH").any()  # 沒有守備紀錄
    assert m["SS"].sum() >= 2  # 游擊缺陣時還有人可以補


def test_write_fake_data(tmp_path):
    paths = fake_data.write_fake_data(tmp_path)
    assert pd.read_parquet(paths["fielding"]).columns.tolist() == list(el.FIELDING_COLUMNS)
    assert len(pd.read_csv(paths["roster"])) == 15


CONFIG = str(ROOT / "config" / "eligibility.toml")
OVERRIDES = str(ROOT / "data" / "manual" / "eligibility_overrides.csv")


def test_cli_runs_on_fake_data(capsys, tmp_path):
    out = tmp_path / "table.csv"
    el.main(["--config", CONFIG, "--overrides", OVERRIDES, "--out", str(out)])
    printed = capsys.readouterr().out
    assert "假游擊" in printed
    assert fake_data.FAKE_CUTOFF_DATE in printed
    assert len(pd.read_csv(out)) == 15 * len(el.POSITIONS)


def test_cli_applies_overrides(tmp_path):
    path, out = tmp_path / "overrides.csv", tmp_path / "table.csv"
    overrides(("FK001", "C", "remove", "測試", "yush", "2026-11-30")).to_csv(path, index=False)
    el.main(["--config", CONFIG, "--overrides", str(path), "--out", str(out)])
    table = pd.read_csv(out)
    row = table[(table.player_id == "FK001") & (table.position == "C")].iloc[0]
    assert not row.eligible
    assert row.basis == el.OVERRIDE_REMOVE


def test_cli_rejects_missing_overrides_file(tmp_path):
    with pytest.raises(SystemExit):
        el.main(["--config", CONFIG, "--overrides", str(tmp_path / "typo.csv")])


def test_cli_no_overrides_flag(capsys):
    el.main(["--config", CONFIG, "--no-overrides"])
    assert "假游擊" in capsys.readouterr().out


@pytest.mark.parametrize("flag", ["--fielding", "--roster"])
def test_cli_requires_fielding_and_roster_together(flag, tmp_path, capsys):
    with pytest.raises(SystemExit):
        el.main(["--config", CONFIG, "--overrides", OVERRIDES, flag, str(tmp_path / "x")])
    assert "使用假資料" not in capsys.readouterr().out


def test_cli_reads_given_files(tmp_path, capsys):
    paths = fake_data.write_fake_data(tmp_path)
    out = tmp_path / "table.csv"
    el.main(
        [
            "--config",
            CONFIG,
            "--overrides",
            OVERRIDES,
            "--fielding",
            str(paths["fielding"]),
            "--roster",
            str(paths["roster"]),
            "--out",
            str(out),
        ]
    )
    assert "使用假資料" not in capsys.readouterr().out
    assert len(pd.read_csv(out)) == 15 * len(el.POSITIONS)
