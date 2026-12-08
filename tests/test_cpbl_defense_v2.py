import json
import sys
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from roster_ready import backtest, eligibility, handoff, outage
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
    scored, references = v2.score_defense(
        fielding, ratings, CUTOFF, experience_weight=0.40, shrink_innings=500
    )
    by_pair = scored.set_index(["player_id", "position"])
    veteran, challenger = by_pair.loc[("FK001", "C")], by_pair.loc[("FK002", "C")]
    assert veteran.experience_z > challenger.experience_z
    # A lower share demonstrates a real reversal without changing the input players.
    scores, _ = v2.score_defense(
        fielding, ratings, CUTOFF, experience_weight=0.20, shrink_innings=500
    )
    catchers = scores.loc[scores["position"].eq("C")].set_index("player_id")
    assert catchers.loc["FK001", "score"] < catchers.loc["FK002", "score"]
    assert veteran.quality_reliability == pytest.approx(900 / 1400)
    assert references["C"]["mean_uzr_per_120"] == pytest.approx(-6.4)
    missing = by_pair.loc[("FK005", "SS")]
    assert missing.quality_status == v2.MISSING_PLAYER
    assert missing.score == pytest.approx(0.40 * missing.experience_z)
    unsupported = by_pair.loc[("FK003", "1B")]
    assert unsupported.quality_status == v2.MISSING_POSITION and unsupported.score == 0
    with pytest.raises(ValueError, match="0.40"):
        v2.score_defense(fielding, ratings, CUTOFF, experience_weight=0.41, shrink_innings=500)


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
        experience_weight=0.20,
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

    rule = eligibility.load_rule(root / "config/eligibility.toml")
    with pytest.raises(ValueError, match="合成守備評價"):
        backtest.load_real(backtest.fake_case(), tmp_path, source.model_version, path.stem, 4, rule)
    metadata["method"]["ratings_cutoff"] = "2026-07-02"
    meta_path.write_text(json.dumps(metadata), encoding="utf-8")
    with pytest.raises(ValueError, match="on or before"):
        backtest.load_real(backtest.fake_case(), tmp_path, source.model_version, path.stem, 4, rule)
