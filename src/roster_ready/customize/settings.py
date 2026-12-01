"""User-editable settings for the MLB reference adapter, not CPBL policy."""

import math
import tomllib
from pathlib import Path

POSITIONS = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")


def resolve_settings(settings=None):
    """Validate overrides and materialize the historical example assumptions."""
    settings = {} if settings is None else settings
    defaults = {
        "model_settings": {
            "season_weights": [1.0, 0.8, 0.6],
            "league_prior_pa": 240.0,
            "update_prior_pa": 240.0,
            "event_values": [0.0, 0.55, 0.72, 1.01, 1.28, 1.65],
            "defense_prior_innings": 400.0,
            "defense_sd_runs_per_1000": 10.0,
        },
        "eligibility": {
            "min_innings": dict.fromkeys(POSITIONS, 9.0),
            "allow_primary_position": True,
            "dh_all_fielders": True,
        },
    }
    if not isinstance(settings, dict) or set(settings) - defaults.keys():
        raise ValueError("Expected model_settings and/or eligibility tables")
    for section, overrides in settings.items():
        if not isinstance(overrides, dict) or set(overrides) - defaults[section].keys():
            raise ValueError(f"Unknown {section} settings")
        for key, value in overrides.items():
            if key == "min_innings":
                if not isinstance(value, dict) or set(value) - set(POSITIONS):
                    raise ValueError("min_innings must map fielding positions to thresholds")
                defaults[section][key].update(value)
            else:
                defaults[section][key] = value

    def number(value, minimum=0):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < minimum
        ):
            raise ValueError("Settings require finite numbers within their allowed range")

    model = defaults["model_settings"]
    for key in ("league_prior_pa", "update_prior_pa", "defense_prior_innings"):
        number(model[key], 1e-10)
    number(model["defense_sd_runs_per_1000"])
    for key, length in (("season_weights", 3), ("event_values", 6)):
        values = model[key]
        if not isinstance(values, (list, tuple)) or len(values) != length:
            raise ValueError(f"{key} requires {length} numbers")
        for value in values:
            number(value, 0 if key == "season_weights" else -math.inf)
    if not any(model["season_weights"]):
        raise ValueError("At least one season weight must be positive")
    eligibility = defaults["eligibility"]
    for value in eligibility["min_innings"].values():
        number(value, 1e-10)
    for key in ("allow_primary_position", "dh_all_fielders"):
        if type(eligibility[key]) is not bool:
            raise ValueError(f"{key} must be a boolean")
    return defaults


def load_settings(path=None):
    if path is None:
        return resolve_settings()
    with Path(path).open("rb") as file:
        return resolve_settings(tomllib.load(file))


def eligible_positions(experience, primary, settings):
    """Screen MLB innings; CPBL record qualification and coach gates stay separate."""
    eligible = {
        pos
        for pos, threshold in settings["min_innings"].items()
        if experience.get(pos, 0) >= threshold
    }
    if settings["allow_primary_position"] and primary in (*POSITIONS, "DH"):
        eligible.add(primary)
    if settings["dh_all_fielders"]:
        eligible.add("DH")
    return sorted(eligible)
