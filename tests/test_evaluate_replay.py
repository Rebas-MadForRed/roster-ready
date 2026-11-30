import copy
import unittest

from test_decision_model import fixture

from roster_ready.customize.evaluate_replay import collect_outcomes, evaluate
from roster_ready.decision_model import snapshot_fingerprint
from roster_ready.marcel import VALUES


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = fixture()
        self.reports = {
            method: dict(
                as_of=self.snapshot["as_of"],
                method=method,
                player_evidence={
                    p["id"]: dict(batting_runs_per_600=0.0) for p in self.snapshot["players"]
                },
                diagnostics=dict(snapshot_sha256=snapshot_fingerprint(self.snapshot)),
            )
            for method in ("fixed",)
        }
        self.outcomes = dict(
            a=[
                dict(date="2025-07-01", game_pk=1, counts=[0, 0, 0, 0, 0, 4]),
                dict(date="2025-07-08", game_pk=2, counts=[4, 0, 0, 0, 0, 0]),
                dict(date="2025-07-15", game_pk=3, counts=[4, 0, 0, 0, 0, 0]),
            ],
            b=[],
            c=[],
        )

    def test_boundaries_zero_pa_and_hand_computed_error(self):
        result = evaluate(self.snapshot, self.reports, self.outcomes)
        self.assertEqual(result["cohort_size"], 3)
        self.assertEqual([w["metrics"]["fixed"]["total_pa"] for w in result["windows"]], [4, 8, 12])
        actual = (
            VALUES[-1] - sum(p * v for p, v in zip(self.snapshot["league"], VALUES, strict=True))
        ) * 600
        self.assertAlmostEqual(
            result["windows"][0]["metrics"]["fixed"]["pa_weighted_mae_runs_per_600"], actual
        )
        self.assertIsNone(result["windows"][0]["players"][1]["actual_runs_per_600"])

    def test_saved_forecasts_unchanged_by_outcomes(self):
        before = copy.deepcopy(self.reports)
        evaluate(self.snapshot, self.reports, self.outcomes)
        self.outcomes["a"][0]["counts"] = [4, 0, 0, 0, 0, 0]
        evaluate(self.snapshot, self.reports, self.outcomes)
        self.assertEqual(before, self.reports)

    def test_mismatched_reports_and_duplicate_outcomes_rejected(self):
        self.reports["fixed"]["as_of"] = "2025-07-02"
        with self.assertRaises(ValueError):
            evaluate(self.snapshot, self.reports, self.outcomes)
        self.reports["fixed"]["as_of"] = self.snapshot["as_of"]
        self.outcomes["a"].append(self.outcomes["a"][0])
        with self.assertRaises(ValueError):
            evaluate(self.snapshot, self.reports, self.outcomes)

    def test_collect_only_hitting_after_cutoff_and_before_end(self):
        class FakeClient:
            def mlb(self, *args, **kwargs):
                return dict(
                    stats=[
                        dict(
                            group=dict(displayName="hitting"),
                            splits=[
                                dict(date=d, game=dict(gamePk=i), stat=dict(plateAppearances=4))
                                for i, d in enumerate(("2025-06-30", "2025-07-01", "2025-09-29"))
                            ],
                        ),
                        dict(group=dict(displayName="fielding"), splits=[]),
                    ]
                )

        logs = collect_outcomes(FakeClient(), self.snapshot, calendar_days=90)
        self.assertEqual(logs["a"], [dict(date="2025-07-01", game_pk=1, counts=[4, 0, 0, 0, 0, 0])])


if __name__ == "__main__":
    unittest.main()
