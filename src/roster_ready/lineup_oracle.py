"""Independent exact reference for the single-game position-player assignment."""

from functools import cache
from math import fsum, inf, isclose


def exact_lineup(positions, players, evidence, proposed, *, pa=4, innings=9):
    """Enumerate the feasible search space by position and used-player bitmask.

    Each state returns the two highest scoring distinct completions and the
    number of feasible completions. No solver calls or solver scores are used.
    Only the daily replay's roster and eligibility constraints apply here.
    """
    if len({p["id"] for p in players}) != len(players) or len(set(positions)) != len(positions):
        raise ValueError("Unique player IDs and positions required")
    options = {}
    for pos in positions:
        options[pos] = []
        for i, player in enumerate(players):
            if pos not in player["eligible"]:
                continue
            pid = player["id"]
            row = evidence[pid]
            value = fsum(
                (
                    pa * row["batting_runs_per_600"] / 600,
                    innings * row["defense"][pos]["mean_per_1000"] / 1000,
                )
            )
            options[pos].append((1 << i, pid, value))
    # Process the most constrained positions first. This does not exclude assignments.
    slots = sorted(positions, key=lambda pos: (len(options[pos]), pos))

    @cache
    def visit(slot, used):
        if slot == len(slots):
            return 0.0, -inf, 1
        best, second, count = -inf, -inf, 0
        for bit, _, value in options[slots[slot]]:
            if used & bit:
                continue
            suffix, runner_up, completions = visit(slot + 1, used | bit)
            count += completions
            for score in (value + suffix, value + runner_up):
                if score > best:
                    best, second = score, best
                elif score > second:
                    second = score
        return best, second, count

    best, second, count = visit(0, 0)
    if not count:
        raise ValueError("No assignment fills all positions")
    if set(proposed) != set(positions) or len(set(proposed.values())) != len(positions):
        raise ValueError("Proposed assignment has a missing position or repeated player")
    lookup = {pos: {pid: value for _, pid, value in choices} for pos, choices in options.items()}
    if any(pid not in lookup[pos] for pos, pid in proposed.items()):
        raise ValueError("Proposed assignment uses an ineligible or unavailable player")
    value = fsum(lookup[pos][pid] for pos, pid in proposed.items())
    return dict(
        feasible_assignments=count,
        oracle_score=best,
        proposed_score=value,
        optimality_gap=max(0.0, best - value),
        canonical_gap_to_next=best - second if count > 1 else None,
        tied_optimum=count > 1 and isclose(best, second, abs_tol=1e-9, rel_tol=0),
        certified=isclose(best, value, abs_tol=1e-9, rel_tol=0),
    )
