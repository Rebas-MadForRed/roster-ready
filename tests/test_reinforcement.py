"""補強比較（缺陣後逐一加入候選人）。"""

import json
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
    why = rf.not_starting_reason(fk101)
    assert "可以排" in why and "SS" in why and "分數不如現有人選" in why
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


def test_explicit_remove_beats_assumed_position(inputs, scale):
    # Codex #31：人工移除必須優先於候選人的假設守位（含 DH）。
    import dataclasses

    overrides = pd.DataFrame(
        [("X-C", pos, "remove", "測試：教練不讓他上", "Yoyo", "2026-12-03") for pos in ("C", "DH")],
        columns=["player_id", "position", "action", "reason", "decided_by", "decided_on"],
    )
    with_overrides = dataclasses.replace(inputs, overrides=overrides)
    table = candidates(("X-C", "假外部捕手", "C", "assumed", 0.05, "假設"))
    opt = rf.compare(with_overrides, setting("example_offense", scale), table).options[0]
    matrix = opt.plan.feasibility.matrix
    assert not matrix.at["C", "X-C"] and not matrix.at["DH", "X-C"]
    assert opt.candidate.listed_not_eligible == ("C",)
    assert opt.position_of_candidate() is None


def test_reason_names_hard_constraints_instead_of_blaming_the_score(inputs, scale):
    # Codex #31：打擊很好的假設捕手，C 與 DH 都被固定先發佔用時，原因是固定先發，不是分數。
    table = candidates(("X-C", "假外部捕手", "C", "assumed", 0.05, "假設"))
    sc = setting("example_offense", scale, fixed={"C": "FK001", "DH": "FK009"})
    opt = rf.compare(inputs, sc, table).options[0]
    assert opt.position_of_candidate() is None
    why = rf.not_starting_reason(opt)
    assert why.startswith("沒有可排的位置")
    assert "C、DH 已由固定先發佔用" in why
    assert "分數" not in why


def test_reason_follows_the_displayed_mode(inputs, scale):
    # Codex #31：平衡範例下 FK101 加權先發 SS、純打擊不先發；純打擊模式要有原因。
    opt = by_id(rf.compare(inputs, setting("example_balanced", scale), inputs.candidates))["FK101"]
    assert opt.position_of_candidate(weighted=True) == "SS"
    assert opt.position_of_candidate(weighted=False) is None
    assert rf.not_starting_reason(opt, weighted=True) == ""
    assert "純打擊" in rf.not_starting_reason(opt, weighted=False)


def test_missing_defense_flag_uses_final_eligibility(inputs, scale):
    # Codex #31：候選人表只列 SS，但紀錄讓 FK101 也能守 2B（2B 沒有守備分數），也要標缺資料。
    table = candidates(("FK101", "假二軍游擊", "SS", "record", None, ""))
    opt = rf.compare(inputs, setting("example_balanced", scale), table).options[0]
    assert opt.candidate.eligible_positions == ("2B", "SS")
    assert opt.candidate.defense_missing == ("2B",)


# --- 畫面 ---


def app() -> AppTest:
    return AppTest.from_file(str(ROOT / "src/roster_ready/app.py"), default_timeout=60)


def comparison_table(at: AppTest) -> pd.DataFrame:
    return next(df.value for df in at.dataframe if "相較不補強" in df.value.columns)


def comparison_element(at: AppTest):
    return next(df for df in at.dataframe if "相較不補強" in df.value.columns)


NUMBER_COLUMNS = ("進攻（每場）", "相較不補強", "距健康基準", "守備偏好分（點）")


def test_app_best_row_tint_and_number_format():
    """加權模式：排第一的列（★）整列淺灰底；純打擊模式不標。數字欄維持 +0.000 格式。"""
    at = app().run()
    el = comparison_element(at)
    styles = el.proto.arrow_data.styler.styles
    assert "#f2f2f7" in styles
    assert "_row1_col0" in styles and "_row2_" not in styles and "_row0_" not in styles
    columns = json.loads(el.proto.columns)
    assert all(columns[c]["type_config"]["format"] == "%+.3f" for c in NUMBER_COLUMNS)
    assert all(pd.api.types.is_float_dtype(el.value[c]) for c in NUMBER_COLUMNS)

    at.segmented_control(key="reinforce_mode").set_value("純打擊").run()
    assert "#f2f2f7" not in comparison_element(at).proto.arrow_data.styler.styles


def test_app_reinforcement_tab_ranks_and_tags(inputs, scale):
    at = app().run()
    assert not at.exception
    table = comparison_table(at)
    assert table["選項"].iloc[0] == "不補強"
    assert table["選項"].iloc[1] == "★ 假二軍游擊（FK101）"
    assert "〔守位假設、能力假設〕" in table["選項"].iloc[2]
    assert any("假二軍游擊 先發守 SS" in s.value for s in at.success)


def test_app_candidate_picker_shows_assumption_tags(inputs):
    """候選人多選本身就標出「假設」，不必等到比較表才看到。和比較表用同一套標籤。"""
    at = app().run()
    options = at.multiselect(key="candidates").options
    table = rf.validate_candidates(inputs.candidates)
    for _, row in table.iterrows():
        positions_assumed, value_assumed = rf.assumption_flags(inputs, row)
        label = next(o for o in options if f"（{row['candidate_id']}）" in o)
        assert ("守位假設" in label) == positions_assumed
        assert ("能力假設" in label) == value_assumed
    assert any("〔守位假設、能力假設〕" in o for o in options)
    assert any(o == "假二軍游擊（FK101）" for o in options)


def _in_order(node) -> list:
    """依畫面順序展開 AppTest 元素樹。"""
    out = []
    for child in getattr(node, "children", {}).values():
        out.append(child)
        out.extend(_in_order(child))
    return out


def test_app_star_is_explained_above_the_table():
    """★ 依加權配置分數，不一定是進攻回升最多：說明放在比較表上方，畫面不出現程式變數名。"""
    at = app().run()
    elements = _in_order(at.tabs[2])
    star = next(
        i
        for i, e in enumerate(elements)
        if type(e).__name__ == "Caption" and "★ 是配置分數最高的選項" in e.value
    )
    table = next(
        i
        for i, e in enumerate(elements)
        if type(e).__name__ == "Dataframe" and "相較不補強" in e.value.columns
    )
    assert star < table
    assert "不一定是進攻回升最多" in elements[star].value
    assert not any("value_per_pa" in c.value for c in at.caption)


def test_app_comparison_comes_before_candidate_data():
    """補強頁先看比較表；候選人資料收在表格下面的展開區。"""
    at = app().run()
    elements = _in_order(at.tabs[2])
    table = next(
        i
        for i, e in enumerate(elements)
        if type(e).__name__ == "Dataframe" and "相較不補強" in e.value.columns
    )
    data = next(
        i
        for i, e in enumerate(elements)
        if type(e).__name__ == "Expander" and e.label.startswith("候選人資料")
    )
    assert table < data
    assert not any(h.value == "候選人" for h in at.tabs[2].subheader)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        # 有紀錄守位、有模型預估：都不是假設
        (("FK101", "甲", "SS", "record", None, ""), (False, False)),
        # 有模型預估時，候選人表填的值不用，能力不算假設
        (("FK101", "甲", "SS", "assumed", 0.5, ""), (True, False)),
        # 沒有模型預估，只有候選人表填的值：能力假設
        (("X-9", "乙", "SS", "record", 0.01, ""), (False, True)),
        # 兩者都沒有：旗標仍是能力假設；求解時報錯，見 test_missing_projection_...
        (("X-9", "丙", "SS", "assumed", None, ""), (True, True)),
    ],
)
def test_assumption_flags(inputs, row, expected):
    cand = rf.validate_candidates(candidates(row)).iloc[0]
    assert rf.assumption_flags(inputs, cand) == expected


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
    # 純打擊模式下 FK101 不先發，細節要寫出原因（Codex #31：原本是空白）
    at.selectbox(key="reinforce_detail").select("FK101").run()
    info = [i.value for i in at.info if "不會先發" in i.value]
    assert info and "純打擊" in info[0] and "不會先發：。" not in info[0]
