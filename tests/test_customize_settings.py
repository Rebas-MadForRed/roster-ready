from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from roster_ready.customize.mlb_data import build_snapshot
from roster_ready.customize.season_backtest import daily_projection
from roster_ready.customize.settings import eligible_positions, load_settings, resolve_settings
from roster_ready.decision_model import project


def test_checked_in_example_loads():
    settings = load_settings(Path(__file__).parents[1] / "config/customize.example.toml")
    assert settings == resolve_settings()


@pytest.mark.parametrize(
    "overrides",
    [
        {"model_settings": {"defense_prior_innings": 0}},
        {"model_settings": {"defense_sd_runs_per_1000": float("nan")}},
        {"model_settings": {"event_values": [0] * 5}},
        {"model_settings": {"season_weights": [0, 0, 0]}},
        {"model_settings": {"league_prior_pa": True}},
        {"model_settings": {"typo": 10}},
        {"eligibility": {"min_innings": {"C": -1}}},
        {"eligibility": {"min_innings": {"P": 9}}},
        {"eligibility": {"allow_primary_position": "false"}},
    ],
)
def test_invalid_settings_fail_before_fetch(overrides):
    with pytest.raises(ValueError):
        build_snapshot(None, 147, "2025-07-01", "2025-07-01", ["C"], overrides)


def test_position_specific_thresholds_and_primary_override():
    policy = resolve_settings(
        {"eligibility": {"min_innings": {"C": 30}, "allow_primary_position": False}}
    )["eligibility"]
    assert eligible_positions({"C": 29, "1B": 9}, "C", policy) == ["1B", "DH"]
    assert "C" in eligible_positions({"C": 30}, "C", policy)
    policy.update(dh_all_fielders=False, allow_primary_position=True)
    assert eligible_positions({}, "C", policy) == ["C"]
    # One caller's edits must not change another caller's defaults.
    assert resolve_settings()["eligibility"]["min_innings"]["C"] == 9


class OfflineFixture:
    sources = {}

    def mlb(self, path, **params):
        if path == "stats":
            return {
                "stats": [
                    {
                        "totalSplits": 1,
                        "splits": [
                            {
                                "player": {"id": 42},
                                "stat": {
                                    "plateAppearances": 100,
                                    "hits": 30,
                                    "baseOnBalls": 10,
                                    "doubles": 5,
                                    "triples": 1,
                                    "homeRuns": 4,
                                },
                            }
                        ],
                    }
                ]
            }
        if path.endswith("roster"):
            return {
                "roster": [
                    {
                        "person": {"id": 42, "fullName": "Example"},
                        "position": {"type": "Catcher", "abbreviation": "C"},
                    }
                ]
            }
        if path == "people/42/stats":
            return {"stats": []}
        if path == "schedule":
            return {
                "dates": [
                    {
                        "date": "2025-07-01",
                        "games": [
                            {
                                "gamePk": 1,
                                "teams": {
                                    "home": {"team": {"id": 147, "name": "Example"}},
                                    "away": {"team": {"id": 1, "name": "Opponent"}},
                                },
                            }
                        ],
                    }
                ]
            }
        raise AssertionError(path)


def test_imported_settings_reach_existing_projection():
    overrides = {"model_settings": {"defense_sd_runs_per_1000": 0, "event_values": [0] * 6}}
    snapshot = build_snapshot(OfflineFixture(), 147, "2025-07-01", "2025-07-01", ["DH"], overrides)
    assert snapshot["player_id_namespace"] == "MLBAM"
    assert snapshot["eligibility_settings"]["min_innings"]["C"] == 9
    forecast = project(snapshot, draws=20)
    assert forecast["diagnostics"]["event_values"] == [0] * 6
    np.testing.assert_array_equal(forecast["batting"]["42"], 0)


def test_replay_uses_user_values_and_excludes_cutoff_day():
    inputs = {
        "42": dict(
            batting=[("2025-06-30", np.array([0, 0, 0, 0, 0, 1]))],
            experience=Counter(C=10),
            fielding=[("2025-07-01", "C", 100)],
            frv={"C": [(2024, {"runs": 4, "innings": 100})]},
        )
    }
    league = np.full(6, 1 / 6)
    settings = {
        "model_settings": {
            "update_prior_pa": 60,
            "event_values": [0] * 6,
            "defense_prior_innings": 100,
            "defense_sd_runs_per_1000": 0,
        },
        "eligibility": {"min_innings": {"C": 20}, "allow_primary_position": False},
    }
    players, forecast, counts = daily_projection(
        {"42": ("Example", "C")}, inputs, {"42": league}, "2025-07-01", league, 20, settings
    )
    assert players[0]["eligible"] == ["DH"]
    assert counts == {"42": 1}
    np.testing.assert_allclose(
        forecast["evidence"]["42"]["event_probabilities"], (10 + np.array([0, 0, 0, 0, 0, 1])) / 61
    )
    np.testing.assert_array_equal(forecast["batting"]["42"], 0)
    np.testing.assert_allclose(forecast["fielding"]["42", "C"], 4 / 200)
