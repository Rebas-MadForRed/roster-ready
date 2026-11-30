"""Create explicitly hypothetical coaching scenarios on the frozen real MLB roster."""

import json
from pathlib import Path


def build(directory=Path("data/customize/generated"), cache=Path("data/customize/cache")):
    snapshot = json.loads((directory / "yankees_20250701.json").read_text(encoding="utf-8"))
    if snapshot["as_of"] != "2025-07-01" or snapshot["positions"] != ["LF", "CF", "RF", "DH"]:
        raise ValueError("These examples require the dated four-position Yankees snapshot")
    baseline = {"LF": "691176", "CF": "663757", "RF": "592450", "DH": "519317"}
    # Wells C, Goldschmidt 1B, Chisholm 2B, LeMahieu 3B, Volpe SS are fixed.
    # These are scenario assignments, not a claim about the actual July 1 lineup.
    common = dict(
        baseline=baseline,
        unavailable=["641355"],
        fixed_elsewhere=["669224", "502671", "665862", "518934", "683011"],
        pa_per_start=4,
        innings_per_start=9,
        assumptions=[
            "Hypothetical Bellinger absence; not an observed July 2025 injury.",
            "Five unmodeled starting positions are fixed and occupants excluded.",
            (
                "Coach permits Stanton to play LF/RF in this scenario; historical "
                "experience alone cannot establish readiness."
            ),
            "Four PA and nine defensive innings per start are planning assumptions.",
            "Roster is frozen July 1; future real transactions are not anticipated.",
        ],
    )
    short = dict(common, name="Three-game absence: Yankees July 1 decision", game_limit=3)
    long = dict(
        common,
        name="Month-long absence with coach rest limits",
        game_limit=25,
        max_starts={
            "592450": {"days": 7, "starts": 6},
            "691176": {"days": 7, "starts": 6},
            "663757": {"days": 7, "starts": 6},
            "519317": {"days": 7, "starts": 4},
        },
        prior_starts={},
    )
    # Pre-cutoff starts are reconstructed from fielding logs, including DH.
    # Count one start per game even if a player later changes position.
    for file in cache.glob("*.json"):
        record = json.loads(file.read_text(encoding="utf-8"))
        for pid in long["max_starts"]:
            if f"people/{pid}/stats?" not in record["url"] or "gameLog" not in record["url"]:
                continue
            starts = {}
            for group in json.loads(record["body"]).get("stats", []):
                if group["group"]["displayName"] != "fielding":
                    continue
                for row in group.get("splits", []):
                    if "2025-06-25" <= row["date"] < snapshot["as_of"] and row["stat"].get(
                        "gamesStarted", 0
                    ):
                        starts[row["game"]["gamePk"]] = row["date"]
            long["prior_starts"][pid] = sorted(starts.values())
    if set(long["prior_starts"]) != set(long["max_starts"]):
        raise ValueError("Missing cached pre-cutoff starts")
    long["assumptions"] = common["assumptions"] + [
        (
            "6 starts/7 calendar days for Judge, Dominguez, Grisham; 4 for "
            "Stanton: illustrative coach limits, not fitted fatigue effects."
        )
    ]
    returning = dict(
        long,
        name="Return-date sensitivity: Bellinger available July 15",
        unavailable=[],
        available_from={"641355": "2025-07-15"},
        assumptions=long["assumptions"]
        + ["July 15 return is a what-if assumption, not a medical forecast."],
    )
    for name, scenario in (("short", short), ("long", long), ("return", returning)):
        (directory / f"{name}_scenario.json").write_text(
            json.dumps(scenario, indent=2), encoding="utf-8"
        )
    print("Created short, long and return-date sensitivity scenarios")


if __name__ == "__main__":
    build()
