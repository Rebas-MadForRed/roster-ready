import unittest
from datetime import date

import numpy as np

from roster_ready.customize.bat_speed_experiment import (
    adjusted_run_total,
    counts_between,
    tune_weight,
    usable_records,
)
from roster_ready.marcel import VALUES


class BabipExperimentTests(unittest.TestCase):
    def test_tied_tuning_forecasts_retain_zero_weight(self):
        row = dict(player_id="1", baseline_runs600=4, target_runs600_14=1, target_pa_14=20)
        weight, grid = tune_weight([(row, (None, None))], 1)
        self.assertEqual(weight, 0)
        self.assertTrue(all(point["rmse"] == 3 for point in grid))

    def test_overlapping_player_targets_count_once(self):
        early = dict(
            player_id="1", as_of="2025-05-15", label_end_14_exclusive="2025-05-29", target_pa_14=9
        )
        overlap = dict(early, as_of="2025-05-20", label_end_14_exclusive="2025-06-03")
        next_player = dict(overlap, player_id="2")
        rows = [(r, (0.0, 0.0)) for r in (overlap, next_player, early)]
        selected = list(usable_records(rows, 14))
        self.assertEqual([r for r, _ in selected], [early, next_player])

    def test_neutralizes_non_hr_hit_surplus_at_single_value(self):
        counts = np.array([4, 1, 2, 1, 0, 1])
        raw = counts @ VALUES
        self.assertAlmostEqual(adjusted_run_total(counts, 5, 0.4), raw - VALUES[2])
        self.assertAlmostEqual(adjusted_run_total(counts, 5, 0.6), raw)

    def test_ball_in_play_count_respects_exclusive_cutoff(self):
        earlier = date(2024, 8, 14)
        cutoff = date(2024, 8, 15)
        counts = np.arange(6)
        entry = {"700250": (counts, np.zeros(6), [], np.array([8]))}
        self.assertEqual(
            counts_between({earlier: entry, cutoff: entry}, earlier, cutoff, True)[
                "700250"
            ].tolist(),
            [0, 1, 2, 3, 4, 5, 8],
        )
