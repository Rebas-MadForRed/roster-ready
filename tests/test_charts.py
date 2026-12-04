"""翻轉時間軸（`charts.flip_timeline`）：資料和翻轉表格一致，單一區段與非刻度權重也畫得出來。"""

import dataclasses
from pathlib import Path

import pytest

from roster_ready import charts, coach, scenario
from roster_ready.eligibility import FIELD_POSITIONS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def report():
    inputs = scenario.fake_inputs(ROOT)
    scale = coach.load_level_scale(ROOT / "config/coach_levels.toml")
    levels = coach.load_settings(ROOT / "config/coach_settings/example_balanced.toml").level
    sc = scenario.Scenario(dict(levels), scale, absent=("FK005",))
    return scenario.run(inputs, sc)


def marks(report):
    scale = report.scenario.scale
    return {scale.weights[lv]: coach.LEVEL_LABELS[lv] for lv in coach.LEVELS}


def test_timeline_matches_flip_segments(report):
    result = report.flips("2B")
    assert len(result.segments) == 2  # 假資料在平衡設定下，2B 有一次翻轉
    segs, ticks, now = charts.flip_timeline_data(
        result, "2B", report.names, marks(report), report.scenario.weights["2B"]
    )
    assert list(segs["start"]) == [s.start for s in result.segments]
    assert list(segs["end"]) == [s.end for s in result.segments]
    assert list(segs["who"]) == [report.names[s.lineup.assignment["2B"]] for s in result.segments]
    assert list(segs["band"]) == [0, 1]
    assert sorted(ticks["w"]) == sorted(report.scenario.scale.weights.values())
    assert list(now["w"]) == [report.scenario.weights["2B"]]

    spec = charts.flip_timeline(
        result, "2B", report.names, marks(report), report.scenario.weights["2B"]
    ).to_dict()
    domain = spec["layer"][0]["encoding"]["x"]["scale"]["domain"]
    assert domain == [result.segments[0].start, result.segments[-1].end]


def test_timeline_single_segment_and_off_tick_current(report):
    unchanged = [p for p in FIELD_POSITIONS if report.flips(p).unchanged]
    assert unchanged, "假資料至少要有一個守位推薦不變"
    pos = unchanged[0]
    result = report.flips(pos)
    segs, _, now = charts.flip_timeline_data(result, pos, report.names, marks(report), 0.045)
    assert len(segs) == 1 and list(now["w"]) == [0.045]
    spec = charts.flip_timeline(result, pos, report.names, marks(report), 0.045).to_dict()
    assert spec["layer"]


def test_timeline_refuses_infeasible_result(report):
    result = report.flips("SS")
    empty = dataclasses.replace(result, segments=())
    with pytest.raises(ValueError, match="無解"):
        charts.flip_timeline(empty, "SS", report.names, marks(report), 0.06)
