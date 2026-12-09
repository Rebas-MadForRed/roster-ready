import json
import sys
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from roster_ready import (
    backtest,
    coach,
    eligibility,
    handoff,
    outage,
    outage_export,
    player,
    reason_card,
    scenario,
)
from roster_ready.cpbl import defense_v2 as v2

CUTOFF = "2026-07-01"
HEADER = "cutoff_date,player_id,position,uzr,defensive_outs\n"
CATCHERS = "2026-06-30,FK001,C,-12,2700\n2026-06-30,FK002,C,4,1350\n"
SHORTSTOPS = "2026-06-30,FK004,SS,-3,750\n2026-06-30,FK007,SS,8,1800\n"


def test_snapshot_excludes_future_and_uses_exact_player_position():
    ratings, selected = v2.read_snapshot(
        (
            HEADER + "2026-05-31,FK001,C,100,2700\n" + CATCHERS + "2026-07-02,FK002,C,-900,1350\n"
        ).encode(),
        CUTOFF,
    )
    assert selected == "2026-06-30"
    assert ratings["uzr"].tolist() == [-12, 4]
    assert ratings["uzr_per_120"].tolist() == pytest.approx([-14.4, 9.6])
    with pytest.raises(ValueError, match="duplicate"):
        v2.read_snapshot((HEADER + CATCHERS * 2).encode(), CUTOFF)
    with pytest.raises(ValueError, match="positive integer"):
        v2.read_snapshot((HEADER + "2026-06-30,FK001,C,2,\n").encode(), CUTOFF)


def test_quality_can_reverse_experience_and_missing_quality_is_neutral(tmp_path):
    source = handoff.write_fake(tmp_path)
    fielding = pd.read_parquet(source.fielding)
    ratings, _ = v2.read_snapshot((HEADER + CATCHERS + SHORTSTOPS).encode(), CUTOFF)
    scored, references = v2.score_defense(fielding, ratings, CUTOFF, shrink_innings=500)
    by_pair = scored.set_index(["player_id", "position"])
    veteran, challenger = by_pair.loc[("FK001", "C")], by_pair.loc[("FK002", "C")]
    assert veteran.experience_z > challenger.experience_z
    assert veteran.score < challenger.score
    assert veteran.quality_contribution == pytest.approx(
        0.80 * veteran.quality_z * veteran.quality_reliability
    )
    assert veteran.experience_contribution == pytest.approx(0.20 * veteran.experience_z)
    assert veteran.quality_reliability == pytest.approx(900 / 1400)
    assert references["C"]["mean_uzr_per_120"] == pytest.approx(-6.4)
    missing = by_pair.loc[("FK005", "SS")]
    assert missing.quality_status == v2.MISSING_PLAYER
    assert missing.score == pytest.approx(0.20 * missing.experience_z)
    unsupported = by_pair.loc[("FK003", "1B")]
    assert unsupported.quality_status == v2.MISSING_POSITION and unsupported.score == 0


def test_v2_export_loads_for_demos_and_rejects_a_synthetic_real_backtest(
    tmp_path, capsys, monkeypatch
):
    source = handoff.write_fake(tmp_path)
    quality = tmp_path / "quality.csv"
    quality.write_text(HEADER + CATCHERS + SHORTSTOPS, encoding="utf-8")
    path, meta_path = v2.export(
        tmp_path,
        CUTOFF,
        source.model_version,
        quality,
        rating_source="Synthetic unit-test ratings",
        synthetic=True,
        purpose="demo",
    )
    metadata = json.loads(meta_path.read_bytes())
    assert metadata["method"]["ratings_cutoff"] == "2026-06-30"
    assert metadata["method"]["experience_weight"] == 0.20
    assert metadata["coverage"]["exported_status_counts"][v2.MEASURED] == 4
    args = [
        "--root",
        str(tmp_path),
        "--team",
        source.team_id,
        "--as-of",
        source.as_of_date,
        "--cutoff",
        CUTOFF,
        "--model-version",
        source.model_version,
        "--defense-version",
        path.stem,
        "--a",
        "4",
    ]
    assert outage.main([*args, "--setting", "example_balanced", "--absent", "FK005"]) == 0
    output = capsys.readouterr().out
    assert "評價 80%、經驗 20%" in output and "合成守備評價" in output
    assert "缺聯盟基準" in output
    assert "移防鏈（加權）" in output
    root = Path(__file__).resolve().parents[1]
    app = root / "src/roster_ready/app.py"
    monkeypatch.setattr(sys, "argv", [str(app), *args])
    view = AppTest.from_file(str(app), default_timeout=60).run()
    assert not view.exception
    assert any(
        "合成守備評價" in warning.value and "經驗 20%" in warning.value for warning in view.warning
    )
    assert any("每 1 點守備指數" in caption.value for caption in view.sidebar.caption)

    assert any("守備指數由 80% 守備品質" in caption.value for caption in view.caption)
    rule = eligibility.load_rule(root / "config/eligibility.toml")
    current = replace(source, defense_version=path.stem)
    inputs = handoff.load(current, 4, rule).inputs
    assert inputs.defense_quality_status["FK005", "SS"] == v2.MISSING_PLAYER
    assert inputs.defense_quality_status["FK003", "1B"] == v2.MISSING_POSITION
    assert inputs.defense.at["FK005", "SS"] != 0
    assert ("FK005", "SS") not in inputs.defense_missing
    assert ("FK003", "1B") not in inputs.defense_missing
    scale = coach.load_level_scale(root / "config/coach_levels.toml")
    sc = scenario.Scenario(dict.fromkeys(eligibility.POSITIONS, "balanced"), scale)
    report = scenario.run(inputs, sc)
    assert "缺球員評價" in reason_card._side(report, "FK005", "SS").quality_note
    with monkeypatch.context() as context:
        context.setattr(reason_card, "_starts", lambda *_: 5)
        warnings = reason_card._warnings(report, "FK005", "SS")
    assert any("缺球員評價" in note for note in warnings)
    assert any("低樣本" in note for note in warnings)
    info = player.profile(report, "FK005", report.outage.weighted.best)
    assert "缺球員評價" in next(row.quality_note for row in info.eligible if row.position == "SS")
    payload = json.loads(outage_export.export_json(report))
    assert payload["data"]["synthetic"]
    assert payload["data"]["license"]["name"] == "ODC-By 1.0"
    assert payload["data"]["defense_rating"] == {
        "rating_source": "Synthetic unit-test ratings",
        "ratings_cutoff": "2026-06-30",
        "synthetic": True,
        "license": None,
        "note": "合成示範評價。 頂層授權只涵蓋 Rebas Open Data。",
    }
    assert payload["assumptions"]["defense_v2_method"]["quality_weight"] == 0.80
    with pytest.raises(ValueError, match="合成守備評價"):
        backtest.load_real(backtest.fake_case(), tmp_path, source.model_version, path.stem, 4, rule)
    original = metadata["method"].copy()
    for algorithm in (None, "unknown"):
        metadata["method"] = {key: value for key, value in original.items() if key != "algorithm"}
        if algorithm is not None:
            metadata["method"]["algorithm"] = algorithm
        meta_path.write_text(json.dumps(metadata), encoding="utf-8")
        with pytest.raises(handoff.HandoffError, match="requires method.algorithm"):
            backtest.load_real(
                backtest.fake_case(), tmp_path, source.model_version, path.stem, 4, rule
            )
    metadata["method"] = {**original, "experience_weight": 0.40, "quality_weight": 0.60}
    meta_path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(handoff.HandoffError, match="fixed 80%"):
        handoff.load(current, 4, rule)
    metadata["method"] = {**original, "synthetic": False, "ratings_source": "Partner UZR"}
    meta_path.write_text(json.dumps(metadata), encoding="utf-8")
    real = handoff.load(current, 4, rule).inputs
    data = json.loads(outage_export.export_json(scenario.run(real, sc)))["data"]
    assert not data["synthetic"]
    assert data["defense_rating"]["rating_source"] == "Partner UZR"
    assert data["defense_rating"]["license"] is None
    assert "頂層授權只涵蓋 Rebas Open Data" in data["defense_rating"]["note"]
    metadata["method"]["ratings_cutoff"] = "2026-07-02"
    meta_path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(ValueError, match="on or before"):
        backtest.load_real(backtest.fake_case(), tmp_path, source.model_version, path.stem, 4, rule)
