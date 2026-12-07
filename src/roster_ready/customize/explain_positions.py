"""Print the strongest supported stat for first-game position assignments."""

import argparse
import json
from pathlib import Path

from roster_ready.decision_model import (
    InfeasiblePlan,
    first_game_alternatives,
    optimize,
    project,
)

BAT_STATS = (None, "Walk/HBP Rate", "Single Rate", "Double Rate", "Triple Rate", "Home Run Rate")


def strongest_stat(player, comparator, pos, pa, innings):
    differences = [
        ((candidate - other) * pa, name)
        for name, candidate, other in zip(
            BAT_STATS,
            player["batting_event_runs_per_pa"],
            comparator["batting_event_runs_per_pa"],
            strict=True,
        )
        if name is not None
    ]
    own = player["defense"][pos].get("component_runs_per_inning", {})
    other = comparator["defense"][pos].get("component_runs_per_inning", {})
    differences.extend(
        ((own[name] - other[name]) * innings, name) for name in own.keys() & other.keys()
    )
    margin, name = min(differences, key=lambda stat: (-stat[0], stat[1]))
    return name if margin > 1e-9 else None


def explain_positions(snapshot, scenario, *, all_candidates=False):
    projection = project(snapshot, draws=20, explain=True)
    best = optimize(snapshot, scenario, projection)
    selected = best["schedule"][0]["lineup"]
    evidence = projection["evidence"]
    pa = float(scenario.get("pa_per_start", 4))
    innings = float(scenario.get("innings_per_start", 9))
    options = {pos: {} for pos in selected}
    for pos, pid, plan in first_game_alternatives(snapshot, scenario, projection, best):
        options[pos][pid] = plan["expected_runs"]

    result = {}
    for pos, pid in selected.items():
        alternatives = options[pos]
        label = None
        if alternatives:
            rival = min(alternatives, key=lambda other: (-alternatives[other], other))
            label = strongest_stat(evidence[pid], evidence[rival], pos, pa, innings)
        if all_candidates:
            result[pos] = {pid: label}
            for rival in alternatives:
                result[pos][rival] = strongest_stat(
                    evidence[rival], evidence[pid], pos, pa, innings
                )
        else:
            result[pos] = label
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--all-candidates", action="store_true")
    args = parser.parse_args()
    try:
        result = explain_positions(
            json.loads(args.snapshot.read_text(encoding="utf-8-sig")),
            json.loads(args.scenario.read_text(encoding="utf-8-sig")),
            all_candidates=args.all_candidates,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2 if isinstance(exc, InfeasiblePlan) else 1, f"{exc}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
