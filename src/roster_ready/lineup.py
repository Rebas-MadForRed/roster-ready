"""Rank starting position-player assignments from a pregame JSON snapshot."""

import argparse
import json
import math
from datetime import date
from functools import lru_cache
from itertools import islice


def number(value, minimum=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Expected a number")
    if not math.isfinite(value) or (minimum is not None and value < minimum):
        raise ValueError(f"Invalid numeric input: {value}")
    return value


def rate(history, exposure, prior, as_of):
    """Estimate runs above average per PA or inning using a zero-centered prior."""
    numerator, denominator = 0.0, prior
    for row in history:
        through = date.fromisoformat(row["through"])
        if through >= as_of:
            raise ValueError("History must end before the decision date")
        age = as_of.year - through.year
        weight = max(0, 5 - age) if age <= 3 else 0
        opportunities = number(row[exposure], 0)
        runs = number(row["runs"])
        if opportunities == 0 and runs != 0:
            raise ValueError("Runs require positive exposure")
        numerator += weight / 5 * runs
        denominator += weight / 5 * opportunities
    return numerator / denominator


def rank_lineups(snapshot, top=3, *, batting_rates=None):
    start = date.fromisoformat(snapshot["as_of"])
    end = date.fromisoformat(snapshot["end"])
    if top < 1 or end < start:
        raise ValueError("Invalid ranking size or date range")
    games = sum(start <= date.fromisoformat(day) <= end for day in snapshot["game_dates"])
    if not games:
        raise ValueError("No scheduled games in the selected window")
    slots = tuple(snapshot["baseline"])
    if not slots or not set(slots) <= set("C 1B 2B 3B SS LF CF RF DH".split()):
        raise ValueError("Invalid baseline positions")
    priors = snapshot["prior_exposure"]
    pa_prior = number(priors["pa"], 0)
    inn_prior = number(priors["innings"], 0)
    if not pa_prior or not inn_prior:
        raise ValueError("Positive prior exposures are required")
    players = snapshot["players"]
    ids = [p["id"] for p in players]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate player ID")
    scores = {}
    for i, p in enumerate(players):
        if p["id"] in snapshot["unavailable"]:
            continue
        bat = (
            rate(p["batting"], "pa", pa_prior, start)
            if batting_rates is None
            else number(batting_rates[p["id"]])
        )
        for pos in set(p["eligible"]) & set(slots):
            glove = 0.0
            if pos != "DH":
                history = p["fielding"].get(pos)
                if not history or not any(
                    row["innings"] > 0
                    and 0 <= start.year - date.fromisoformat(row["through"]).year <= 3
                    for row in history
                ):
                    continue
                glove = rate(history, "innings", inn_prior, start)
            scores[pos, i] = (
                bat * number(snapshot["pa_per_start"], 0) * games,
                glove * number(snapshot["innings_per_start"], 0) * games,
            )

    def describe(indices):
        offense = sum(scores[pos, i][0] for pos, i in zip(slots, indices, strict=True))
        defense = sum(scores[pos, i][1] for pos, i in zip(slots, indices, strict=True))
        return dict(
            lineup=dict(zip(slots, (ids[i] for i in indices), strict=True)),
            batting_runs=offense,
            fielding_runs=defense,
            total_runs=offense + defense,
        )

    baseline = tuple(ids.index(snapshot["baseline"][p]) for p in slots)
    if len(set(baseline)) != len(slots) or any(
        k not in scores for k in zip(slots, baseline, strict=True)
    ):
        raise ValueError("Direct-replacement baseline is unavailable or ineligible")
    reference = describe(baseline)

    @lru_cache(None)
    def best(slot, used):
        if slot == len(slots):
            return [(0.0, ())]
        candidates = []
        for i in range(len(players)):
            key = slots[slot], i
            if key not in scores or used & (1 << i):
                continue
            for tail_score, tail in best(slot + 1, used | (1 << i)):
                candidates.append((sum(scores[key]) + tail_score, (i,) + tail))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        return list(islice(candidates, top))

    ranked = []
    for _, indices in best(0, 0):
        item = describe(indices)
        item["change_from_baseline"] = {
            k: item[k] - reference[k] for k in ("batting_runs", "fielding_runs", "total_runs")
        }
        ranked.append(item)
    return dict(games=games, baseline=reference, ranked=ranked)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=argparse.FileType("r", encoding="utf-8"))
    parser.add_argument("--top", type=int, default=3)
    args = parser.parse_args()
    print(json.dumps(rank_lineups(json.load(args.snapshot), args.top), indent=2))
