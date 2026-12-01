"""Actual Turner absence: frozen forecast first, completed-game comparison second."""

import argparse
import json
from pathlib import Path

from roster_ready.customize.mlb_data import PublicData
from roster_ready.decision_model import simulate


def run(offline=False):
    directory = Path("data/customize/generated")
    snapshot = json.loads((directory / "phillies_20230905_public.json").read_text(encoding="utf-8"))
    if snapshot["as_of"] != "2023-09-05" or snapshot["positions"] != ["SS", "3B"]:
        raise ValueError("Requires the September 5 Phillies snapshot for SS and 3B")
    scenario = dict(
        name="Documented Turner absence: SS/3B alternatives, September 5-6 2023",
        baseline={"SS": "624641", "3B": "664761"},
        fixed_elsewhere=["681082"],
        unavailable=[],
        pa_per_start=4,
        innings_per_start=9,
        assumptions=[
            "Stott is held at second base; all other omitted slots are fixed.",
            "Sosa at SS and Bohm at 3B is the named direct-replacement reference.",
            (
                "Two-game forecasts are frozen on September 5; no September 5 "
                "outcomes update game two."
            ),
            (
                "Primary-position eligibility for Wilson is inferred from the dated "
                "roster, not confirmed readiness."
            ),
        ],
    )
    (directory / "phillies_scenario.json").write_text(
        json.dumps(scenario, indent=2), encoding="utf-8"
    )
    report = simulate(snapshot, scenario, draws=4800)
    (directory / "phillies_fixed_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    # Evaluation fetches happen after the model has written its recommendation.
    client = PublicData(Path("data/customize/cache"), offline=offline)
    actual = []
    for game in snapshot["games"]:
        box = client.mlb(f"game/{game['id']}/boxscore")
        team = next(t for t in box["teams"].values() if t["team"]["id"] == snapshot["team"])
        starters, outcomes = {}, []
        for p in team["players"].values():
            pid = str(p["person"]["id"])
            if p.get("battingOrder") and int(p["battingOrder"]) % 100 == 0:
                positions = p.get("allPositions", [p["position"]])
                first_position = positions[0]["abbreviation"]
                if first_position in snapshot["positions"]:
                    starters[first_position] = pid
            if pid in {"624641", "664761", "666801", "642215"}:
                stat = p.get("stats", {}).get("batting", {})
                outcomes.append(
                    dict(
                        player=pid,
                        name=p["person"]["fullName"],
                        pa=stat.get("plateAppearances", 0),
                        summary=stat.get("summary", "Did not bat"),
                    )
                )
        if set(starters) != set(snapshot["positions"]):
            raise ValueError("Could not identify actual starting positions")
        predicted = next(
            g["lineup"] for g in report["optimized"]["schedule"] if g["game_id"] == game["id"]
        )
        actual.append(
            dict(
                date=game["date"],
                game_id=game["id"],
                actual_starters=starters,
                model_starters=predicted,
                matches=predicted == starters,
                observed_batting=outcomes,
            )
        )
    result = dict(
        source="https://www.mlb.com/press-release/press-release-phillies-place-turner-on-paternity-list-recall-wilson",
        scope="Actual documented absence; restricted SS/3B decision with other positions fixed.",
        comparison=actual,
        sources=list(client.sources.values()),
        interpretation=(
            "Observed choices and outcomes are descriptive. Alternative plate "
            "appearances are counterfactual and unobserved."
        ),
    )
    (directory / "phillies_actual_comparison.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            dict(
                verdict=report["verdict"],
                difference=report["difference_from_baseline"],
                comparison=actual,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    run(parser.parse_args().offline)
