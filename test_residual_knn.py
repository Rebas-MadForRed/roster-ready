import copy
import unittest
from datetime import date, timedelta

from residual_knn import EXPOSURES, FEATURES, predict, training_rows, validate, walk_forward


def row(pid, as_of="2025-01-01", value=.2, target=10, era="pre_abs"):
    start = date.fromisoformat(as_of)
    result = dict(player_id=pid, as_of=as_of, feature_through=(start - timedelta(days=1)).isoformat(),
                  era=era, feature_pa=200, baseline_runs600=0)
    result.update({key: value for key in FEATURES})
    result.update({key: 100 for key in EXPOSURES})
    for days in (7, 14, 90):
        result[f"label_end_{days}_exclusive"] = (start + timedelta(days=days)).isoformat()
        result[f"target_runs600_{days}"] = target
        result[f"target_pa_{days}"] = 30 if days < 90 else 300
    return result


class ResidualKNNTests(unittest.TestCase):
    def test_future_labels_and_future_features_cannot_change_past_prediction(self):
        raw = [row("a"), row("b", value=.4), row("test", "2025-07-01", value=.3),
               row("future", "2025-08-01", value=.99)]
        rows = validate(raw)
        first = predict(rows, rows[2], k=2)
        raw[2]["target_runs600_90"] = -9999
        raw[3]["target_runs600_90"] = 9999
        raw[3].update({key: .01 for key in FEATURES})
        changed = validate(raw)
        second = predict(changed, changed[2], k=2)
        self.assertEqual(first, second)
        for center in first["training_feature_center"]:
            self.assertAlmostEqual(center, .3)

    def test_incomplete_90_day_labels_purged_and_era_matched(self):
        rows = validate([row("complete"), row("incomplete", "2025-06-01"),
                         row("wrong-era", era="abs_2026"), row("test", "2025-07-01")])
        selected = training_rows(rows, rows[-1])
        self.assertEqual([r["player_id"] for r in selected], ["complete"])

    def test_one_independent_exemplar_per_player(self):
        rows = validate([row("a"), row("a", "2025-02-01"), row("b"), row("test", "2025-07-01")])
        selected = training_rows(rows, rows[-1])
        self.assertEqual(len(selected), 2)
        self.assertEqual(next(r for r in selected if r["player_id"] == "a")["as_of"], "2025-02-01")
        result = predict(rows, rows[-1], k=2)
        self.assertEqual(result["independent_player_support"], 2)

    def test_missing_features_and_zero_opportunities_fall_back(self):
        for key, value in (("chase_rate", None), ("feature_opportunities_damage", 0)):
            rows = [row("a"), row("b"), row("test", "2025-07-01")]
            rows[-1][key] = value
            validated = validate(rows)
            result = predict(validated, validated[-1], k=2)
            self.assertTrue(result["fallback"])
            self.assertEqual(result["prediction_runs600"], 0)

    def test_leakage_dates_duplicate_rows_and_percentage_units_rejected(self):
        for change in (dict(feature_through="2025-01-01"), dict(label_end_90_exclusive="2025-01-31"),
                       dict(chase_rate=25), dict(contact_delta=-2)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate([dict(row("a"), **change)])
        with self.assertRaises(ValueError):
            validate([row("a"), row("a")])

    def test_overlapping_test_windows_not_double_counted_and_never_enabled(self):
        rows = [row("a"), row("a", "2025-02-01"), row("a", "2025-07-01")]
        result = walk_forward(rows, k=1)
        self.assertEqual(result["scored_nonoverlapping_rows"], 2)
        self.assertEqual(result["metrics"]["90"]["evaluated_rows"], 2)
        self.assertFalse(result["deployment_enabled"])
        self.assertFalse(result["candidate_for_further_validation"])
        empty = walk_forward([])
        self.assertEqual(empty["status"], "no_data")
        self.assertIsNone(empty["metrics"]["90"]["knn_mae_runs600"])


if __name__ == "__main__":
    unittest.main()
