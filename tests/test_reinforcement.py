"""補強比較（缺陣後逐一加入候選人）。"""

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from roster_ready import coach, scenario
from roster_ready import reinforcement as rf
from roster_ready import solver as sv

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def inputs():
    return scenario.fake_inputs(ROOT)


@pytest.fixture(scope="module")
def scale():
    return coach.load_level_scale(ROOT / "config/coach_levels.toml")


def setting(name, scale, absent=("FK005",), **kwargs):
    s = coach.load_settings(ROOT / f"config/coach_settings/{name}.toml")
    kwargs.setdefault("min_starts", dict(s.min_starts))
    return scenario.Scenario(dict(s.level), scale, absent=absent, **kwargs)


def by_id(result: rf.Comparison) -> dict[str, rf.Option]:
    return {o.candidate.candidate_id: o for o in result.options}


def candidates(*rows):
    return pd.DataFrame(list(rows), columns=list(rf.CANDIDATE_COLUMNS))


# --- 候選人表 ---


def test_fake_candidates_follow_the_contract():
    table = rf.validate_candidates(scenario.fake_inputs(ROOT).candidates)
    assert list(table["candidate_id"]) == ["FK101", "X-002", "X-003"]
    assert table.loc[0, "positions"] == ("SS", "2B")
    assert set(table["positions_source"]) == {"record", "assumed"}


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (("A", "甲", "SS", "guess", None, ""), "positions_source"),
        (("A", "甲", "SS;DH", "assumed", 0.0, ""), "不合法的守位"),
        (("A", "甲", "", "assumed", 0.0, ""), "必須列出 positions"),
        (("", "甲", "SS", "assumed", 0.0, ""), "candidate_id 不可為空"),
    ],
)
def test_candidate_table_is_validated(row, message):
    with pytest.raises(ValueError, match=message):
        rf.validate_candidates(candidates(row))


def test_duplicate_ids_and_missing_columns_are_rejected():
    row = ("A", "甲", "SS", "assumed", 0.0, "")
    with pytest.raises(ValueError, match="重複"):
        rf.validate_candidates(candidates(row, row))
    with pytest.raises(ValueError, match="缺少欄位"):
        rf.validate_candidates(candidates(row).drop(columns=["note"]))


# --- 比較 ---


def test_balanced_example_ranks_candidates_by_weighted_score(inputs, scale):
    result = rf.compare(inputs, setting("example_balanced", scale), inputs.candidates)
    assert [o.candidate.candidate_id for o in result.options] == ["FK101", "X-003", "X-002"]
    opts = by_id(result)
    assert opts["FK101"].position_of_candidate() == "SS"  # 守備型，重視游擊守備時取代工具人
    assert opts["X-003"].position_of_candidate() == "SS"
    assert opts["X-002"].position_of_candidate() == "RF"
    scores = [o.lineup().score for o in result.options]
    assert scores == sorted(scores, reverse=True)
    summary = result.summary().set_index("candidate_id", drop=False)
    assert pd.isna(summary.iloc[0]["candidate_id"])  # 第一列是不補強
    assert summary.loc["FK101", "recovered"] == pytest.approx(0.0)  # 打擊相同，只換守備
    assert summary.loc["X-003", "recovered"] == pytest.approx(4.2 * (0.008 + 0.005))


def test_offense_example_keeps_defensive_shortstop_on_the_bench(inputs, scale):
    sc = setting("example_offense", scale)
    result = rf.compare(inputs, sc, inputs.candidates)
    fk101 = by_id(result)["FK101"]
    assert fk101.position_of_candidate() is None
    assert "不如現有人選" in rf.not_starting_reason(fk101, sc)
    assert fk101.lineup().assignment == result.base.lineup().assignment


def test_adding_a_candidate_never_lowers_the_best_score(inputs, scale):
    for name in ("example_offense", "example_balanced", "example_defense"):
        result = rf.compare(inputs, setting(name, scale), inputs.candidates)
        base = result.base.lineup()
        for opt in result.options:
            assert opt.lineup().score >= base.score - sv.TOLERANCE
            assert (
                opt.lineup(weighted=False).score >= result.base.lineup(False).score - sv.TOLERANCE
            )


def test_sources_are_reported(inputs, scale):
    opts = by_id(rf.compare(inputs, setting("example_balanced", scale), inputs.candidates))
    assert not opts["FK101"].candidate.positions_assumed
    assert not opts["FK101"].candidate.value_assumed  # 有 projections
    assert opts["FK101"].candidate.defense_missing == ("2B",)  # 只有游擊有守備分數
    assert opts["X-002"].candidate.positions_assumed and opts["X-002"].candidate.value_assumed
    assert opts["X-002"].candidate.defense_missing == ("LF", "RF")


def test_record_candidate_only_gets_positions_backed_by_record(inputs, scale):
    table = candidates(("FK101", "假二軍游擊", "SS;2B;3B", "record", None, ""))
    opt = rf.compare(inputs, setting("example_balanced", scale), table).options[0]
    assert opt.candidate.listed_not_eligible == ("3B",)
    assert not opt.plan.feasibility.matrix.at["3B", "FK101"]
    assert opt.plan.feasibility.matrix.at["SS", "FK101"]


def test_assumed_candidate_can_fill_a_gap(inputs, scale):
    # 兩名捕手都缺陣：不補強時捕手無人可排；假設能捕的候選人補上缺口。
    table = candidates(("X-C", "假外部捕手", "C", "assumed", -0.01, "假設"))
    sc = setting("example_offense", scale, absent=("FK001", "FK002"))
    result = rf.compare(inputs, sc, table)
    assert not result.base.feasible
    opt = result.options[0]
    assert opt.feasible and opt.position_of_candidate() == "C"
    row = result.summary().iloc[1]
    assert row["fills_gap"] and pd.isna(row["recovered"])


def test_threshold_applies_to_candidates(inputs, scale):
    # 游擊門檻 30 場：缺陣後無解；FK101 先發 18 場、X-003 沒有紀錄（0 場），都補不上。
    sc = setting("example_balanced", scale, min_starts={"SS": 30})
    result = rf.compare(inputs, sc, inputs.candidates)
    assert not result.base.feasible
    assert all(not o.feasible for o in result.options)
    assert all(not v for v in result.summary()["fills_gap"])


def test_missing_projection_is_an_error_not_a_guess(inputs, scale):
    table = candidates(("X-9", "沒資料", "SS", "assumed", None, ""))
    with pytest.raises(ValueError, match="不補造預測"):
        rf.compare(inputs, setting("example_balanced", scale), table)


def test_candidate_already_on_roster_or_unknown_choice_is_rejected(inputs, scale):
    sc = setting("example_balanced", scale)
    with pytest.raises(ValueError, match="已在名單中"):
        rf.compare(inputs, sc, candidates(("FK004", "假二壘", "2B", "record", None, "")))
    with pytest.raises(ValueError, match="沒有"):
        rf.compare(inputs, sc, inputs.candidates, chosen=["NOPE"])


# --- 畫面 ---


def app() -> AppTest:
    return AppTest.from_file(str(ROOT / "src/roster_ready/app.py"), default_timeout=60)


def comparison_table(at: AppTest) -> pd.DataFrame:
    return next(df.value for df in at.dataframe if "相較不補強" in df.value.columns)


def test_app_reinforcement_tab_ranks_and_tags(inputs, scale):
    at = app().run()
    assert not at.exception
    table = comparison_table(at)
    assert table["選項"].iloc[0] == "不補強"
    assert table["選項"].iloc[1] == "★ 假二軍游擊（FK101）"
    assert "〔守位假設、能力假設〕" in table["選項"].iloc[2]
    assert any("假二軍游擊 先發守 SS" in s.value for s in at.success)


def test_app_detail_explains_a_bench_candidate():
    at = app().run()
    at.selectbox(key="example").select("example_offense").run()
    at.selectbox(key="reinforce_detail").select("FK101").run()
    assert not at.exception
    assert any("不會先發" in i.value for i in at.info)


def test_app_pure_batting_mode_has_no_star():
    at = app().run()
    at.segmented_control(key="reinforce_mode").set_value("純打擊").run()
    assert not at.exception
    assert not any(label.startswith("★") for label in comparison_table(at)["選項"])
