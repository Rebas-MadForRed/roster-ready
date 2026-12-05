"""推薦理由卡（#23）。"""

import dataclasses
from pathlib import Path

import pytest

from roster_ready import coach, reason_card, scenario
from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def inputs():
    return scenario.fake_inputs(ROOT)


@pytest.fixture(scope="module")
def scale():
    return coach.load_level_scale(ROOT / "config/coach_levels.toml")


@pytest.fixture(scope="module")
def settings():
    return coach.load_all_settings(ROOT / "config/coach_settings")


def build(inputs, scale, settings, name="example_balanced", absent=("FK005",), min_starts=None):
    s = settings[name]
    sc = scenario.Scenario(
        dict(s.level),
        scale,
        min_starts=dict(s.min_starts) if min_starts is None else min_starts,
        absent=absent,
    )
    return reason_card.explain(scenario.run(inputs, sc))


def test_cards_follow_weighted_outage_recommendation(inputs, scale, settings):
    expl = build(inputs, scale, settings)
    best = expl.report.outage.weighted.best
    assert [c.position for c in expl.cards] == list(POSITIONS)
    assert {c.position: c.pick.player_id for c in expl.cards} == best.assignment
    assert [c.position for c in expl.changed] == ["SS"]
    ss = expl.card("SS")
    assert ss.pick.player_id == "FK007" and ss.healthy_player == "FK005"
    assert any(m.absent and m.player_id == "FK005" for m in ss.moves)


def test_score_breakdown_matches_solver(inputs, scale, settings):
    expl = build(inputs, scale, settings)
    best = expl.report.outage.weighted.best
    assert sum(c.pick.batting for c in expl.cards) == pytest.approx(best.batting)
    assert sum(c.pick.preference for c in expl.cards) == pytest.approx(best.defense_preference)
    ss = expl.card("SS").pick
    assert ss.batting == pytest.approx(inputs.a * inputs.value_per_pa["FK007"])
    assert ss.trust == pytest.approx(inputs.defense.at["FK007", "SS"])
    assert ss.preference == pytest.approx(scale.weights["defense"] * ss.trust)
    dh = expl.card("DH").pick
    assert dh.trust is None and dh.weight is None and dh.preference == 0


def test_alternative_is_optimal_without_the_pick(inputs, scale, settings):
    expl = build(inputs, scale, settings, "example_defense")
    for card in expl.cards:
        alt = card.alternative
        assert alt is not None
        assert alt.lineup.assignment[card.position] != card.pick.player_id
        assert alt.side.player_id == alt.lineup.assignment[card.position]
        # 推薦是最佳解：整套陣容的加權分數不會輸給次佳配置。
        assert alt.batting_gap + alt.preference_gap >= -sv.TOLERANCE
    ss = expl.card("SS").alternative
    assert ss.side.player_id == "FK004"
    assert ss.batting_gap < 0 < ss.preference_gap  # 重守備：少打一點換守備信任


def test_alternative_none_when_no_one_else_can_play(inputs, scale, settings):
    # SS 門檻 10 場：假二壘（SS 8 場）被擋，假游擊缺陣後只剩假工具人能守 SS。
    expl = build(inputs, scale, settings, min_starts={"SS": 10})
    ss = expl.card("SS")
    assert ss.alternative is None
    assert ss.gate_excluded == ("FK004",)
    assert "只有假工具人能排" in reason_card.reason_text(ss, inputs.names)
    rows = dict(reason_card.settings_rows(expl, None, {}))
    assert rows["教練設定"] == "自行調整"
    assert rows["先發場次門檻"] == "SS ≥ 10 場"
    assert rows["只因門檻被排除"] == "SS 假二壘"


def test_by_level_and_flip_agree(inputs, scale, settings):
    expl = build(inputs, scale, settings)
    for card in expl.cards:
        if card.position == "DH":
            assert card.by_level == () and card.flips is None
            continue
        current = [lp for lp in card.by_level if lp.current]
        assert len(current) == 1 and current[0].player_id == card.pick.player_id
        for lp in card.by_level:
            inside = [s for s in card.flips.segments if s.start < lp.weight < s.end]
            if inside:  # 等級權重剛好落在翻轉點上時兩邊同分，不比
                assert inside[0].lineup.assignment[card.position] == lp.player_id
    ss = expl.card("SS")
    assert ss.level_sensitive
    assert {lp.level: lp.player_id for lp in ss.by_level}["offense"] == "FK004"
    assert "改成「重打擊」會換成假二壘" in reason_card.level_text(ss, inputs.names)
    assert "改推假二壘" in reason_card.flip_text(ss, inputs.names)
    assert not expl.card("C").level_sensitive


def test_warnings_low_sample(inputs, scale, settings):
    # 重守備範例：2B 推假內野替補，他 2B 只先發 13 場。
    expl = build(inputs, scale, settings, "example_defense")
    card = expl.card("2B")
    assert card.pick.player_id == "FK015" and card.starts == 13
    assert any("低樣本" in w for w in card.warnings)
    assert not expl.card("SS").warnings  # 假工具人 SS 24 場
    assert expl.card("DH").warnings == ()


def test_warning_assumed_position_and_missing_defense(inputs, scale, settings):
    # 假新人沒有守備紀錄；假設他能守 SS，再讓其他能守 SS 的人都缺陣，SS 只能派他。
    custom = dataclasses.replace(inputs, assumed_positions={"FK014": ("SS",)})
    expl = build(custom, scale, settings, absent=("FK004", "FK005", "FK007"))
    assert expl.feasible
    ss = expl.card("SS")
    assert ss.pick.player_id == "FK014"
    assert ss.pick.trust_missing and ss.pick.trust == 0
    joined = "；".join(ss.warnings)
    assert "人工假設" in joined and "以 0" in joined


def test_infeasible_has_no_cards(inputs, scale, settings):
    expl = build(inputs, scale, settings, absent=("FK005", "FK007"), min_starts={"SS": 10})
    assert not expl.feasible and expl.cards == ()
    assert "排不滿" in reason_card.headline(expl, inputs.names)


def test_headline_reports_batting_cost_only(inputs, scale, settings):
    expl = build(inputs, scale, settings)
    cost = expl.report.cost()
    text = reason_card.headline(expl, inputs.names)
    assert f"{cost['batting_loss']:.3f}" in text and "只計進攻" in text
    assert "**SS**" in text and "假工具人" in text
    assert reason_card.headline(build(inputs, scale, settings, absent=()), inputs.names).startswith(
        "沒有選缺陣球員"
    )


def test_matching_setting(inputs, scale, settings):
    for sid, s in settings.items():
        sc = scenario.Scenario(dict(s.level), scale, min_starts=dict(s.min_starts))
        assert reason_card.matching_setting(sc, settings) == sid
    s = settings["example_balanced"]
    tweaked = scenario.Scenario({**s.level, "1B": "defense"}, scale)
    assert reason_card.matching_setting(tweaked, settings) is None
    assert set(FIELD_POSITIONS) == set(s.level)


# --- Streamlit 畫面 ---


def app():
    from streamlit.testing.v1 import AppTest

    return AppTest.from_file(str(ROOT / "src/roster_ready/app.py"), default_timeout=60)


def test_app_explain_tab_shows_reason_cards():
    at = app().run()
    assert not at.exception
    text = "\n".join(m.value for m in at.markdown)
    assert "假游擊缺陣後" in text and "只計進攻" in text
    assert "SS 游擊・假工具人" in text  # 唯一換人的守位有理由卡
    assert "和次佳的假二壘" in text
    assert "平衡（範例）" in text  # 標示用了哪組設定


def test_app_explain_tab_infeasible():
    at = app().run()
    at.selectbox(key="gate_SS").select("至少 30 場").run()
    assert not at.exception
    assert any("沒有理由卡" in c.value for c in at.caption)
