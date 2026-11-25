import unittest

import numpy as np

from build_dashboard import read, scenario
from marcel import fit, synthetic


class ProjectionTests(unittest.TestCase):
    def test_seeded_posterior_and_missing_history(self):
        inputs = synthetic(5, [[0, 0, 0], [600, 500, 400]])
        results = fit(*inputs, seed=10, warmup=15, draws=25)
        repeated = fit(*inputs, seed=10, warmup=15, draws=25)
        for arr, other in zip(results, repeated):
            np.testing.assert_allclose(arr.sum(axis=-1), 1)
            np.testing.assert_array_equal(arr, other)
        self.assertTrue((results[0] >= 0).all())

    def test_paired_intervals_and_off_day(self):
        snapshot = read("example.json")
        names = [p["id"] for p in snapshot["players"][1:]]
        result = scenario("demo", snapshot, "", np.zeros((20, 3)), names)
        self.assertEqual([w["games"] for w in result["windows"]], [1, 2, 2, 3])
        for w in result["windows"]:
            for plan in w["ranked"]:
                delta = plan["change_from_baseline"]["fielding_runs"]
                np.testing.assert_allclose(plan["interval"], [delta, delta])
