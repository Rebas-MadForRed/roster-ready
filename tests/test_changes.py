"""缺陣測試的「最近一次調整」（`changes.py`）。"""

from pathlib import Path

import pytest

from roster_ready import changes, coach, scenario

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def inputs():
    return scenario.fake_inputs(ROOT)


@pytest.fixture(scope="module")
def scale():
    return coach.load_level_scale(ROOT / "config/coach_levels.toml")


def run(inputs, scale, ss="defense", **kw):
    levels = dict(coach.load_settings(ROOT / "config/coach_settings/example_balanced.toml").level)
    kw.setdefault("absent", ("FK005",))
    return scenario.run(inputs, scenario.Scenario({**levels, "SS": ss}, scale, **kw))


def test_same_settings_say_nothing(inputs, scale):
    a = changes.snapshot(run(inputs, scale))
    assert changes.describe(a, changes.snapshot(run(inputs, scale)), inputs.names) is None


def test_demo_path_ss_offense_to_balanced(inputs, scale):
    """演示腳本步驟 2：SS 重打擊 → 平衡，SS 換假工具人、2B 換回假二壘，代價 0.155 → 0.126。"""
    before, after = run(inputs, scale, "offense"), run(inputs, scale, "balanced")
    note = dict(changes.describe(changes.snapshot(before), changes.snapshot(after), inputs.names))
    assert note["改了什麼"] == "SS 重打擊 → 平衡"
    assert note["推薦變化"] == "2B 假內野替補 → 假二壘、SS 假二壘 → 假工具人"
    a, b = (r.cost(weighted=True)["batting_loss"] for r in (before, after))
    assert (round(a, 3), round(b, 3)) == (0.155, 0.126)
    assert note["缺陣代價"] == f"每場少打 {a:.3f} 分 → 每場少打 {b:.3f} 分（只計進攻）。"


def test_setting_changes_cover_every_input(inputs, scale):
    prev = changes.snapshot(run(inputs, scale, absent=(), fixed={"C": "FK001"}))
    now = changes.snapshot(
        run(
            inputs,
            scale,
            absent=("FK005",),
            unavailable=("FK006",),
            fixed={"C": "FK002"},
            min_starts={"SS": 10},
        )
    )
    assert changes.setting_changes(prev, now, inputs.names) == [
        "SS 門檻 不設 → 至少 10 場",
        "加入缺陣：假游擊",
        "假三壘 改為不可上場",
        "取消固定 假捕手甲 守 C",
        "固定 假捕手乙 守 C",
    ]


def test_level_change_that_keeps_the_lineup(inputs, scale):
    # 預設平衡範例的 SS 已經是重守備；改成平衡仍在翻轉點之上，推薦不變。
    a, b = run(inputs, scale, "defense"), run(inputs, scale, "balanced")
    note = dict(changes.describe(changes.snapshot(a), changes.snapshot(b), inputs.names))
    assert note["推薦變化"] == "推薦陣容不變。"


def test_infeasible_side_is_reported_not_compared(inputs, scale):
    ok = changes.snapshot(run(inputs, scale, absent=("FK002",)))
    bad = changes.snapshot(run(inputs, scale, absent=("FK001", "FK002")))
    assert bad.lineup is None and bad.batting_loss is None
    note = dict(changes.describe(ok, bad, inputs.names))
    assert note["推薦變化"] == "九席排不滿，沒有推薦先發。"
    assert note["缺陣代價"] == "排不滿時沒有缺陣代價。"
    back = dict(changes.describe(bad, ok, inputs.names))
    assert back["推薦變化"] == "原本九席排不滿，現在排得出推薦先發。"
