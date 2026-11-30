import json
import unittest
from pathlib import Path

from roster_ready.lineup import rank_lineups
from roster_ready.transfer import evaluate


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((Path(__file__).parent / "fixtures" / "example.json").read_text())

    def test_reassignment_and_off_day(self):
        result = rank_lineups(self.data)
        self.assertEqual(result["games"], 3)
        best = result["ranked"][0]
        self.assertEqual(best["lineup"], {"SS": "Starting 3B", "3B": "Bench 3B"})
        self.assertGreater(best["change_from_baseline"]["batting_runs"], 0)
        self.assertLess(best["change_from_baseline"]["fielding_runs"], 0)
        self.assertEqual(len(result["ranked"]), 3)

    def test_no_lookahead(self):
        self.data["players"][1]["batting"][0]["through"] = self.data["as_of"]
        with self.assertRaises(ValueError):
            rank_lineups(self.data)

    def test_absence(self):
        self.data["unavailable"].append("Bench 3B")
        self.assertEqual(len(rank_lineups(self.data)["ranked"]), 1)

    def test_held_out_outcomes_do_not_affect_fit(self):
        rows = [
            dict(
                player_id="a",
                target_year=y,
                history_through_year=y - 1,
                source_runs_per_1000=2,
                baseline_runs_per_1000=0,
                target_runs=2,
                target_innings=1000,
            )
            for y in (2022, 2023)
        ]
        result = evaluate(rows, 2023)
        self.assertLess(result["transfer_rmse"], result["baseline_rmse"])
        rows[-1]["target_runs"] = -50
        self.assertEqual(evaluate(rows, 2023)["coefficient"], result["coefficient"])
