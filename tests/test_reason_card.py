"""推薦理由卡（#23）。"""

import dataclasses
import math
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


def build(
    inputs,
    scale,
    settings,
    name="example_balanced",
    absent=("FK005",),
    min_starts=None,
    fixed=None,
):
    s = settings[name]
    sc = scenario.Scenario(
        dict(s.level),
        scale,
        min_starts=dict(s.min_starts) if min_starts is None else min_starts,
        absent=absent,
        fixed=fixed or {},
    )
    return reason_card.explain(scenario.run(inputs, sc))


def best_without(feas, scores, position, player_id):
    """窮舉：這個守位不排 `player_id` 時，所有可行九席配置的最高總分。"""
    matrix, total = feas.matrix, scores.total
    best = -math.inf

    def walk(i, used, score):
        nonlocal best
        if i == len(POSITIONS):
            best = max(best, score)
            return
        pos = POSITIONS[i]
        for pid in matrix.columns[matrix.loc[pos].to_numpy()]:
            if pid in used or (pos == position and pid == player_id):
                continue
            walk(i + 1, used | {pid}, score + total.at[pos, pid])

    walk(0, frozenset(), 0.0)
    return best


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
    text = reason_card.reason_text(ss, inputs.names)
    assert "改派別人九席就排不滿" in text and "只有" not in text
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


def test_warning_assumed_position_zero_starts(inputs, scale, settings):
    # 假新人沒有 SS 紀錄；假設他能守 SS，再讓其他能守 SS 的人都缺陣，SS 只能派他。
    # 他的 SS 守備分數在交接檔是以 0 代理（列在 `defense_missing`），所以提醒缺資料；
    # 有分數但先發 0 場的情形見下一個測試。
    custom = dataclasses.replace(inputs, assumed_positions={"FK014": ("SS",)})
    expl = build(custom, scale, settings, absent=("FK004", "FK005", "FK007"))
    assert expl.feasible
    ss = expl.card("SS")
    assert ss.pick.player_id == "FK014" and ss.starts == 0
    assert ss.pick.trust_missing
    joined = "；".join(ss.warnings)
    assert "人工假設" in joined and "以 0" in joined


def test_zero_starts_with_trust_is_not_missing(inputs, scale, settings):
    # Codex #2：先發 0 場但有守備信任分數，照實顯示分數，不說「以 0 代理」。
    defense = inputs.defense.copy()
    defense.at["FK014", "SS"] = 1.0
    custom = dataclasses.replace(
        inputs,
        defense=defense,
        defense_missing=inputs.defense_missing - {("FK014", "SS")},
        assumed_positions={"FK014": ("SS",)},
    )
    expl = build(custom, scale, settings, absent=("FK004", "FK005", "FK007"))
    ss = expl.card("SS")
    assert ss.pick.player_id == "FK014" and ss.starts == 0
    assert not ss.pick.trust_missing and ss.pick.trust == 1.0
    assert ss.pick.preference == pytest.approx(ss.pick.weight * 1.0)
    assert not any("以 0" in w for w in ss.warnings)
    assert any("低樣本" in w for w in ss.warnings)


def test_proxy_zero_flagged_by_defense_missing(inputs, scale, settings):
    # 交接檔以 0 代理、並列在 `defense_missing` 的配對，要和球員資訊視窗一樣標成缺資料，
    # 不能把 0 當成模型算出的分數。假資料裡這些配對出現在次佳人選（例如 1B 的 FK015）。
    expl = build(inputs, scale, settings, absent=("FK005",))
    sides = [c.pick for c in expl.cards] + [c.alternative.side for c in expl.cards if c.alternative]
    sides = [s for s in sides if not s.is_dh]
    flagged = [s for s in sides if (s.player_id, s.position) in inputs.defense_missing]
    assert flagged  # 確保這個情境真的測到以 0 代理的配對
    for side in sides:
        assert side.trust_missing == (side in flagged)
    for side in flagged:
        assert side.trust == 0.0 and side.preference == 0.0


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


def test_headline_wording_follows_sign(inputs, scale, settings):
    # Codex #5：缺陣後進攻反而變多時寫「多打」，不寫負的「少打」。
    expl = build(inputs, scale, settings, "example_defense", absent=("FK015",))
    loss = expl.report.cost()["batting_loss"]
    assert loss < 0
    text = reason_card.headline(expl, inputs.names)
    assert f"多打 **{-loss:.3f}**" in text and "少打" not in text


def test_alternative_matches_exhaustive_search(inputs, scale, settings):
    # Codex #6：次佳配置的總分等於窮舉「這個守位不排推薦人選」的最高分。
    for name, absent in [("example_balanced", ("FK005",)), ("example_defense", ("FK006", "FK013"))]:
        expl = build(inputs, scale, settings, name, absent=absent)
        sc = expl.report.scenario
        scores = sv.build_scores(
            inputs.roster, inputs.value_per_pa, inputs.a, weights=sc.weights, defense=inputs.defense
        )
        feas = expl.report.outage.feasibility
        for card in expl.cards:
            expected = best_without(feas, scores, card.position, card.pick.player_id)
            assert card.alternative.lineup.score == pytest.approx(expected, abs=1e-9)


def test_fixed_starter_is_not_called_the_only_option(inputs, scale, settings):
    # Codex #4：SS 固定給假工具人時，不說「只有他能排」，設定清單列出固定先發。
    expl = build(inputs, scale, settings, fixed={"SS": "FK007"})
    ss = expl.card("SS")
    assert ss.fixed and ss.alternative is None
    text = reason_card.reason_text(ss, inputs.names)
    assert "固定由假工具人先發" in text and "只有" not in text
    rows = dict(reason_card.settings_rows(expl, None, {}))
    assert rows["固定先發"] == "SS 假工具人"
    # 缺陣的人原本固定的守位不套用，清單照實標示。
    rows = dict(
        reason_card.settings_rows(build(inputs, scale, settings, fixed={"SS": "FK005"}), None, {})
    )
    assert rows["固定先發"] == "SS 假游擊（缺陣，未套用）"


def test_dh_reason_lists_chain_preference_gap(inputs, scale, settings):
    # Codex #1：DH 的次佳配置牽動 2B，偏好分差距也要寫出來。
    expl = build(inputs, scale, settings, absent=("FK006", "FK013"))
    dh = expl.card("DH")
    alt = dh.alternative
    assert alt.preference_gap < -sv.TOLERANCE < sv.TOLERANCE < alt.batting_gap
    text = reason_card.reason_text(dh, inputs.names)
    assert f"守備偏好分少 {-alt.preference_gap:.3f} 點" in text
    assert f"進攻多 {alt.batting_gap:.3f} 分" in text


def test_reason_text_total_tie(inputs, scale, settings):
    # Codex #3：兩項差距互相抵消時寫同分，不說「所以推他」。
    ss = build(inputs, scale, settings).card("SS")
    tie = dataclasses.replace(ss.alternative, batting_gap=-0.02, preference_gap=0.02)
    text = reason_card.reason_text(dataclasses.replace(ss, alternative=tie), inputs.names)
    assert "兩套同分" in text and "所以推他" not in text
    assert "τ" not in text and "同分容差" in text
    zero = dataclasses.replace(ss.alternative, batting_gap=0.0, preference_gap=0.0)
    text = reason_card.reason_text(dataclasses.replace(ss, alternative=zero), inputs.names)
    assert "都相同" in text and "所以推他" not in text


def test_flip_text_reports_ties(inputs, scale, settings):
    # Codex #3：整段同分、單點同分、目前權重剛好在翻轉點，都要照實寫。
    ss = build(inputs, scale, settings).card("SS")
    f = ss.flips
    alt_lineup = ss.alternative.lineup  # SS 是假二壘
    segs = list(f.segments)
    current = next(i for i, s in enumerate(segs) if s.lineup.assignment["SS"] == "FK007")
    segs[current] = dataclasses.replace(segs[current], ties=(alt_lineup,))
    tied = dataclasses.replace(
        f, segments=tuple(segs), point_ties=(coach.PointTie(0.09, alt_lineup),)
    )
    text = reason_card.flip_text(dataclasses.replace(ss, flips=tied), inputs.names)
    assert "目前這段假二壘和他整段同分" in text
    assert "權重剛好 0.0900 時假二壘也同分" in text
    on_flip = dataclasses.replace(ss, pick=dataclasses.replace(ss.pick, weight=f.flips[0]))
    assert "剛好在翻轉點" in reason_card.flip_text(on_flip, inputs.names)
    # 不變的守位有整段同分時也要列（同分配置的 C 是另一位捕手）。
    c = build(inputs, scale, settings).card("C")
    other_c = dataclasses.replace(
        c.flips.segments[0].lineup,
        assignment={**c.flips.segments[0].lineup.assignment, "C": "FK002"},
    )
    seg = dataclasses.replace(c.flips.segments[0], ties=(other_c,))
    one = dataclasses.replace(c.flips, segments=(seg,))
    text = reason_card.flip_text(dataclasses.replace(c, flips=one), inputs.names)
    assert "都推假捕手甲（假捕手乙整段同分）" in text


def test_flip_text_point_tie_at_current_weight(inputs, scale, settings):
    # Codex 二審：兩位捕手進攻相同、守備信任不同；重打擊（C 權重 0）時兩人同分，依球員編號排甲，
    # 但整個掃描範圍的區段是乙，甲只在權重 0 這一點同分。不能寫成「之間都推假捕手甲」。
    vpa = inputs.value_per_pa.copy()
    vpa["FK002"] = vpa["FK001"]
    defense = inputs.defense.copy()
    defense.at["FK001", "C"], defense.at["FK002", "C"] = 0.0, 1.0
    custom = dataclasses.replace(inputs, value_per_pa=vpa, defense=defense)
    c = build(custom, scale, settings, "example_offense").card("C")
    assert c.pick.player_id == "FK001" and c.pick.weight == 0
    assert [s.lineup.assignment["C"] for s in c.flips.segments] == ["FK002"]
    assert [(p.w, p.lineup.assignment["C"]) for p in c.flips.point_ties] == [(0.0, "FK001")]
    text = reason_card.flip_text(c, inputs.names)
    assert "都推假捕手甲" not in text
    assert "同分點，假捕手甲和假捕手乙同分" in text
    assert "推假捕手乙" in text
    assert "兩套同分" in reason_card.reason_text(c, inputs.names)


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


def test_reason_does_not_credit_a_zero_weight_position(inputs, scale, settings):
    # SS 設重打擊（權重 0）時，假二壘的偏好分領先來自連帶移防的 2B，不是 SS 的設定。
    s = settings["example_balanced"]
    sc = scenario.Scenario(
        {**dict(s.level), "SS": "offense"}, scale, min_starts=dict(s.min_starts), absent=("FK005",)
    )
    ss = reason_card.explain(scenario.run(inputs, sc)).card("SS")
    assert ss.pick.weight == 0 and ss.alternative.batting_gap < 0
    text = reason_card.reason_text(ss, inputs.names)
    assert "連帶移防守位的守備偏好分差距比較大" in text
    assert "設成「重打擊」" not in text
