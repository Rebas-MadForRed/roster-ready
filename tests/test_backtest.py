"""真實缺陣案例回測的比較（#24 B 線部分）。"""

import dataclasses
from pathlib import Path

import pandas as pd
import pytest

from roster_ready import backtest, coach, scenario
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


def run(inputs, scale, settings, case, name="example_balanced", min_starts=None):
    s = settings[name]
    gates = dict(s.min_starts) if min_starts is None else min_starts
    sc = scenario.Scenario(dict(s.level), scale, gates, absent=case.absent)
    return backtest.compare(scenario.run(inputs, sc), case)


def with_actual(case, **changes):
    return dataclasses.replace(case, actual={**case.actual, **changes})


def test_fake_case_agreement_and_offense_gap(inputs, scale, settings):
    case = backtest.fake_case()
    cmp = run(inputs, scale, settings, case)
    pure, weighted = cmp.side("pure"), cmp.side("weighted")
    # 實際：SS 假二壘、2B 假內野替補；模型：SS 假工具人、2B 假二壘。
    assert set(POSITIONS) - set(weighted.same) == {"2B", "SS"}
    assert not weighted.matches and not pure.matches
    assert cmp.all_known and not cmp.violations
    # 模型內差值 = 建議 − 實際，只計進攻：a ×（假工具人 − 假內野替補）。
    vpa, a = inputs.value_per_pa, inputs.a
    assert cmp.actual_batting == pytest.approx(sum(a * vpa[p] for p in case.actual.values()))
    assert weighted.batting_gap == pytest.approx(a * (vpa["FK007"] - vpa["FK015"]))
    assert pure.preference_gap is None
    w = cmp.report.scenario.weights
    actual_pref = sum(w[p] * inputs.defense.at[case.actual[p], p] for p in FIELD_POSITIONS)
    assert cmp.actual_preference == pytest.approx(actual_pref)
    assert weighted.preference_gap == pytest.approx(
        weighted.lineup.defense_preference - actual_pref
    )


def test_matching_actual_is_reported_as_full_agreement(inputs, scale, settings):
    case = backtest.fake_case()
    best = run(inputs, scale, settings, case).side("weighted").lineup
    same = dataclasses.replace(case, actual=dict(best.assignment))
    cmp = run(inputs, scale, settings, same)
    assert cmp.side("weighted").matches
    assert cmp.side("weighted").batting_gap == pytest.approx(0)
    assert "一致性（加權）：完全一致" in backtest.comparison_text(cmp, inputs.names)


def test_unknown_actual_player_is_not_estimated(inputs, scale, settings):
    # 實際上場者不在名單：不補造預估，模型內差值留空。
    case = with_actual(backtest.fake_case(), SS="CALLUP1")
    cmp = run(inputs, scale, settings, case)
    ss = next(p for p in cmp.pairs if p.position == "SS")
    assert not ss.known and not ss.allowed
    assert cmp.actual_batting is None and cmp.actual_preference is None
    assert all(s.batting_gap is None and s.preference_gap is None for s in cmp.sides)
    text = backtest.comparison_text(cmp, inputs.names)
    assert "CALLUP1（不在名單）" in text and "不補造預估" in text
    assert "模型內的預估進攻差值" not in text


def test_actual_pairs_the_model_would_not_allow(inputs, scale, settings):
    # 假救火游擊沒有 SS 紀錄資格；SS 門檻 10 場時假二壘（SS 8 場）也被擋。
    case = with_actual(backtest.fake_case(), SS="FK012", **{"3B": "FK006"})
    cmp = run(inputs, scale, settings, case)
    (bad,) = cmp.violations
    assert (bad.position, bad.player_id, bad.reasons) == ("SS", "FK012", (sv.ELIGIBILITY,))
    assert cmp.actual_batting is not None  # 仍照實估計，只是標出
    text = backtest.comparison_text(cmp, inputs.names)
    assert "模型判定不能排：SS 假救火游擊（沒有這個守位的紀錄資格）" in text

    gated = run(inputs, scale, settings, backtest.fake_case(), min_starts={"SS": 10})
    (bad,) = gated.violations
    assert (bad.player_id, bad.reasons) == ("FK004", (sv.MIN_STARTS,))
    assert "未達教練先發場次門檻" in backtest.comparison_text(gated, inputs.names)


def test_infeasible_outage_has_no_recommendation(inputs, scale, settings):
    # 兩位捕手都缺陣：模型排不滿九席，只列實際調度與配對檢查。
    case = backtest.Case(
        case_id="no-c",
        team_id="FAKE1",
        absence_date="2026-07-01",
        absent=("FK001", "FK002"),
        actual={**backtest.fake_case().actual, "C": "FK003", "1B": "FK014", "SS": "FK007"},
    )
    cmp = run(inputs, scale, settings, case)
    assert not cmp.feasible and cmp.sides == ()
    assert any(p.position == "C" and sv.ELIGIBILITY in p.reasons for p in cmp.violations)
    text = backtest.comparison_text(cmp, inputs.names)
    assert "九席排不滿，沒有建議可比" in text and "模型內的預估進攻差值" not in text


def test_dev_demo_label_and_disclaimers(inputs, scale, settings):
    case = dataclasses.replace(backtest.fake_case(), purpose="both")
    text = backtest.comparison_text(run(inputs, scale, settings, case), inputs.names)
    assert backtest.DEV_DEMO in text and "不是獨立驗證" in text
    assert "不宣稱建議實際更好，也不宣稱因果" in text
    assert "D12" in text and "沒有可信區間" in text
    plain = backtest.comparison_text(
        run(inputs, scale, settings, backtest.fake_case()), inputs.names
    )
    assert backtest.DEV_DEMO not in plain


def test_compare_refuses_hypothetical_and_mismatched_cases(inputs, scale, settings):
    case = backtest.fake_case()
    with pytest.raises(ValueError, match="假設案例"):
        run(inputs, scale, settings, dataclasses.replace(case, kind="hypothetical"))
    s = settings["example_balanced"]
    other = scenario.run(inputs, scenario.Scenario(dict(s.level), scale, absent=("FK006",)))
    with pytest.raises(ValueError, match="缺陣名單"):
        backtest.compare(other, case)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"actual": {**backtest.fake_case().actual, "DH": ""}}, "填滿 C 到 DH"),
        ({"actual": {**backtest.fake_case().actual, "DH": "FK001"}}, "排了兩個守位"),
        ({"actual": {**backtest.fake_case().actual, "DH": "FK005"}}, "缺陣球員出現"),
        ({"absent": ()}, "沒有缺陣球員"),
        ({"purpose": "demo"}, "purpose"),
        ({"kind": "guess"}, "kind"),
        ({"absence_date": "2026-02-30"}, "absence_date"),
        ({"absence_date": ""}, "absence_date"),
    ],
)
def test_case_validation(changes, message):
    with pytest.raises(ValueError, match=message):
        dataclasses.replace(backtest.fake_case(), **changes)


def test_load_cases(tmp_path):
    case = backtest.fake_case()
    rows = [
        {
            "case_id": "c1",
            "team_id": "T1",
            "absence_date": "2026-05-01",
            "absent": "FK005 ; FK006",
            "kind": "real",
            "purpose": "calibration",
            "source": "新聞連結",
            "note": "",
            **{**case.actual, "3B": "FK007", "SS": "FK004", "2B": "FK015"},
        }
    ]
    path = tmp_path / "cases.csv"
    pd.DataFrame(rows).to_csv(path, index=False)
    (loaded,) = backtest.load_cases(path)
    assert loaded.absent == ("FK005", "FK006") and loaded.dev_demo
    assert loaded.actual["3B"] == "FK007"

    pd.DataFrame(rows * 2).to_csv(path, index=False)
    with pytest.raises(ValueError, match="case_id 重複"):
        backtest.load_cases(path)
    pd.DataFrame(rows).drop(columns=["DH"]).to_csv(path, index=False)
    with pytest.raises(ValueError, match="缺少欄位"):
        backtest.load_cases(path)


def test_cli_fake(capsys):
    assert backtest.main(["--fake"]) == 0
    out = capsys.readouterr().out
    assert "案例 fake-ss" in out and "一致性（加權）：7／9 個守位一致" in out
    assert backtest.main(["--fake", "--setting", "nope"]) == 2


def test_zero_weight_position_without_defense_column(inputs, scale, settings):
    # Codex 審查：C 設為重打擊（權重 0）時，求解器不需要 C 的守備分數；比較也不能因此當掉。
    custom = dataclasses.replace(inputs, defense=inputs.defense.drop(columns=["C"]))
    s = settings["example_balanced"]
    levels = {**s.level, "C": "offense"}
    case = backtest.fake_case()
    sc = scenario.Scenario(levels, scale, dict(s.min_starts), absent=case.absent)
    cmp = backtest.compare(scenario.run(custom, sc), case)
    weighted = cmp.side("weighted")
    assert weighted.preference_gap == pytest.approx(
        weighted.lineup.defense_preference - cmp.actual_preference
    )


def test_difference_mark_uses_player_id(inputs, scale, settings):
    # 不同人同名時，表格仍要標出差異。
    cmp = run(inputs, scale, settings, backtest.fake_case())
    names = {**inputs.names, "FK015": inputs.names["FK004"]}  # 假內野替補改成和假二壘同名
    line = next(
        ln for ln in backtest.comparison_text(cmp, names).splitlines() if ln.startswith("  2B")
    )
    assert line.endswith(" *")
