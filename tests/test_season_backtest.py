import unittest
from collections import Counter
from itertools import permutations

import numpy as np

from roster_ready.customize.season_backtest import SLOTS, coach_lineup, daily_projection
from roster_ready.lineup_oracle import exact_lineup


class SeasonBacktestTests(unittest.TestCase):
    def test_oracle_against_literal_enumeration(self):
        positions = ("SS", "2B")
        players = [
            dict(id="a", eligible=positions),
            dict(id="b", eligible=("SS",)),
            dict(id="c", eligible=("2B",)),
        ]
        values = {("a", "SS"): 10, ("a", "2B"): 9, ("b", "SS"): 8, ("c", "2B"): 2}
        evidence = {
            p["id"]: dict(
                batting_runs_per_600=0,
                defense={pos: {"mean_per_1000": values[p["id"], pos]} for pos in p["eligible"]},
            )
            for p in players
        }
        scores = sorted(
            (
                sum(values[pid, pos] for pid, pos in zip(order, positions, strict=True))
                for order in permutations("abc", 2)
                if all((pid, pos) in values for pid, pos in zip(order, positions, strict=True))
            ),
            reverse=True,
        )
        result = exact_lineup(positions, players, evidence, {"SS": "a", "2B": "c"}, innings=1000)
        self.assertEqual(result["feasible_assignments"], len(scores))
        self.assertEqual(result["oracle_score"], scores[0])
        self.assertEqual(result["canonical_gap_to_next"], scores[0] - scores[1])
        self.assertEqual(result["optimality_gap"], 5)
        self.assertFalse(result["certified"])
        with self.assertRaises(ValueError):
            exact_lineup(positions, players, evidence, {"SS": "a", "2B": "a"}, innings=1000)
        evidence["c"]["defense"]["2B"]["mean_per_1000"] = 7
        tied = exact_lineup(positions, players, evidence, {"SS": "a", "2B": "c"}, innings=1000)
        self.assertTrue(tied["certified"])
        self.assertTrue(tied["tied_optimum"])

    def test_day_cutoff_and_cumulative_update(self):
        first = np.array([0, 0, 0, 0, 0, 1])
        later = np.array([100, 0, 0, 0, 0, 0])
        roster = {"42": ("Sample Player", "LF")}
        inputs = {
            "42": dict(
                batting=[("2026-03-25", first), ("2026-03-26", later)],
                experience=Counter(),
                fielding=[],
                frv={},
            )
        }
        priors = {"42": np.full(6, 1 / 6)}
        league = np.full(6, 1 / 6)

        def predict(day):
            _, forecast, pa = daily_projection(roster, inputs, priors, day, league)
            return forecast["evidence"]["42"]["event_probabilities"], pa["42"]

        opening, n = predict("2026-03-25")
        np.testing.assert_allclose(opening, league)
        self.assertEqual(n, 0)
        next_day, n = predict("2026-03-26")
        np.testing.assert_allclose(next_day, (40 + first) / 241)
        self.assertEqual(n, 1)
        later[0] = 10000
        np.testing.assert_array_equal(predict("2026-03-26")[0], next_day)

    def test_initial_position_and_starter_are_preserved(self):
        players = {
            str(i): dict(
                person={"id": i},
                battingOrder=str(100 * i),
                allPositions=[{"abbreviation": pos}],
                stats={},
            )
            for i, pos in enumerate(SLOTS, 1)
        }
        players["1"]["allPositions"].append({"abbreviation": "3B"})
        players["20"] = dict(person={"id": 20}, battingOrder="101")
        lineup, _ = coach_lineup(dict(players=players))
        self.assertEqual(list(lineup.values()), list(map(str, range(1, 10))))
