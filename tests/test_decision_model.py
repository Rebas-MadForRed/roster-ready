import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from roster_ready.customize.explain_positions import explain_positions
from roster_ready.customize.mlb_data import events, frv_rows, innings
from roster_ready.decision_model import (
    InfeasiblePlan,
    SolverFailure,
    compare,
    optimize,
    project,
    simulate,
)


def fixture():
    league = [0.68, 0.09, 0.145, 0.05, 0.005, 0.03]
    players = []
    for pid, eligible, hr in (
        ("a", ["LF", "CF"], 12),
        ("b", ["LF", "CF"], 6),
        ("c", ["LF", "CF"], 0),
    ):
        players.append(
            dict(
                id=pid,
                name=pid,
                eligible=eligible,
                history=[[100 - hr, 0, 0, 0, 0, hr]] * 3,
                current=[0] * 6,
                through="2025-06-30",
                fielding={},
            )
        )
    return dict(
        as_of="2025-07-01",
        players=players,
        league=league,
        positions=["LF", "CF"],
        games=[
            dict(id=str(i), date=d)
            for i, d in enumerate(["2025-07-01", "2025-07-01", "2025-07-03"])
        ],
        training=dict(
            through="2024-12-31",
            ids=["train"],
            x=[[[68, 9, 14, 5, 1, 3]] * 3],
            targets=[[68, 9, 14, 5, 1, 3]],
        ),
    )


class PositionExplanationTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = fixture()
        self.snapshot["positions"] = ["CF", "DH"]
        a, b, c = self.snapshot["players"]
        a["eligible"] = b["eligible"] = ["CF"]
        a["history"], b["history"] = b["history"], a["history"]
        for player, total, stats in (
            (a, 43, {"Range": 40, "Throwing": 3}),
            (b, 2, {"Range": -2, "Throwing": 4}),
        ):
            player["fielding"]["CF"] = [
                dict(through="2024-12-31", innings=600, runs=total, metric="FRV", components=stats)
            ]
        c["eligible"] = ["DH"]
        self.snapshot["players"].append(dict(c, id="d", history=[[95, 0, 0, 0, 0, 5]] * 3))

    def test_ranked_stat_names_and_all_feasible_candidates(self):
        self.assertEqual(
            explain_positions(self.snapshot, {}),
            {"CF": "Range", "DH": "Home Run Rate"},
        )
        result = explain_positions(self.snapshot, {"unavailable": ["c"]}, all_candidates=True)
        self.assertEqual(result, {"CF": {"a": "Range", "b": "Home Run Rate"}, "DH": {"d": None}})

    def test_missing_and_nonreconciling_fielding_components(self):
        a, b, *_ = self.snapshot["players"]
        measurement = b["fielding"]["CF"][0]
        measurement.pop("components")
        self.assertIsNone(explain_positions(self.snapshot, {})["CF"])
        measurement["components"] = {"Range": 9}
        with self.assertRaisesRegex(ValueError, "must sum to FRV"):
            explain_positions(self.snapshot, {})
        measurement["components"] = {"Range": 2}
        projected = project(self.snapshot, draws=20, explain=True)["evidence"][a["id"]]
        self.assertAlmostEqual(
            projected["defense"]["CF"]["component_runs_per_inning"]["Range"], 0.04
        )

    def test_mlb_csv_uses_components_once_and_keeps_incompatible_totals(self):
        body = (
            "\ufeffid,total_runs,outs_total,outs_8,inf_of_runs,range_runs,arm_runs\n"
            "a,3,100,100,3,-1,4\n"
            "b,5,10,10,5,-1,4\n"
        )
        indexed, warnings = frv_rows(body, "CF", include_components=True)
        self.assertEqual(indexed["a"]["components"], {"Range": -1, "Throwing": 4})
        self.assertEqual(indexed["b"]["runs"], 5)
        self.assertNotIn("components", indexed["b"])
        self.assertIn("components do not sum to FRV", warnings[0])


class FixedProjectionTests(unittest.TestCase):
    def test_zero_history_shrinks_to_league_and_defense_prior(self):
        snap = fixture()
        snap["players"][0]["history"] = [[0] * 6] * 3
        result = project(snap, draws=21)
        e = result["evidence"]["a"]
        self.assertAlmostEqual(e["batting_runs_per_600"], 0)
        self.assertEqual(e["defense"]["LF"]["status"], "prior_only")
        self.assertEqual(e["defense"]["LF"]["sd_per_1000"], 10)
        self.assertGreater(np.std(result["batting"]["a"]), 0)

    def test_fixed_exact_requested_draw_count_and_repeatability(self):
        snap = fixture()
        first = project(snap, draws=21)
        second = project(snap, draws=21)
        for pid in first["batting"]:
            self.assertEqual(len(first["batting"][pid]), 21)
            self.assertEqual(len(first["fielding"][pid, "LF"]), 21)
            np.testing.assert_array_equal(first["batting"][pid], second["batting"][pid])
        self.assertEqual(first["diagnostics"]["posterior_draws"], 21)

    def test_current_counts_update_once_with_analytic_fixed_mean(self):
        snap = fixture()
        snap["players"][0]["current"] = [20, 2, 3, 0, 0, 5]
        one, two = project(snap, draws=21), project(snap, draws=57, seed=5)
        self.assertEqual(
            one["evidence"]["a"]["batting_runs_per_600"],
            two["evidence"]["a"]["batting_runs_per_600"],
        )
        self.assertAlmostEqual(one["evidence"]["a"]["current_data_weight"], 30 / 270)
        self.assertEqual(one["evidence"]["a"]["current_pa"], 30)

    def test_cutoff_and_metric_guards(self):
        for edit in (
            lambda s: s["players"][0].update(through=s["as_of"]),
            lambda s: s["players"][0]["fielding"].update(
                LF=[dict(through="2025-06-01", innings=9, runs=1, metric="OAA")]
            ),
            lambda s: s["players"][0].update(
                current_game_logs=[dict(date=s["as_of"], game_pk=1, counts=[0] * 6)]
            ),
        ):
            snap = fixture()
            edit(snap)
            with self.assertRaises(ValueError):
                project(snap, draws=20)


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        self.snap = fixture()
        self.scenario = dict(baseline={"LF": "b", "CF": "c"})
        self.projection = project(self.snap, draws=30)

    def solve(self, **kwargs):
        return optimize(self.snap, self.scenario, self.projection, **kwargs)

    def test_one_player_per_slot_and_forced_alternative(self):
        plan = self.solve(force_first={"CF": "c"})
        self.assertEqual(plan["schedule"][0]["lineup"]["CF"], "c")
        for game in plan["schedule"]:
            self.assertEqual(set(game["lineup"]), {"LF", "CF"})
            self.assertEqual(len(set(game["lineup"].values())), 2)

    def test_fixed_elsewhere_and_feasible_baseline_replacement(self):
        self.scenario.update(fixed_elsewhere=["b"])
        plan = self.solve(baseline=True)
        for game in plan["schedule"]:
            self.assertEqual(set(game["lineup"].values()), {"a", "c"})
            self.assertEqual(game["lineup"]["CF"], "c")

    def test_rest_window_counts_doubleheaders_and_resets_after_offday(self):
        self.scenario.update(max_starts={"a": {"days": 2, "starts": 1}})
        plan = self.solve()
        starts = ["a" in g["lineup"].values() for g in plan["schedule"]]
        self.assertEqual(sum(starts[:2]), 1)
        self.assertTrue(starts[2])

    def test_prior_starts_consume_rest_budget_and_new_budget_overage(self):
        self.scenario.update(
            max_starts={"a": {"days": 2, "starts": 1}},
            prior_starts={"a": ["2025-06-30", "2025-06-30"]},
        )
        plan = self.solve()
        self.assertFalse(any("a" in g["lineup"].values() for g in plan["schedule"][:2]))
        self.assertIn("a", plan["schedule"][2]["lineup"].values())

    def test_return_date_and_game_specific_unavailability(self):
        self.scenario.update(available_from={"a": "2025-07-03"}, unavailable_by_game={"2": ["b"]})
        plan = self.solve()
        self.assertNotIn("a", plan["schedule"][0]["lineup"].values())
        self.assertEqual(set(plan["schedule"][2]["lineup"].values()), {"a", "c"})

    def test_invalid_rule_references_are_rejected(self):
        cases = [
            dict(locked={"LF": "missing"}),
            dict(locked={"SS": "a"}),
            dict(locked={"LF": "a", "CF": "a"}),
            dict(prior_starts={"missing": []}),
            dict(prior_starts={"a": ["2025-07-01"]}),
            dict(available_from={"a": "nonsense"}),
            dict(unavailable_by_game={"missing": ["a"]}),
            dict(game_limit=0),
            dict(game_limit=-1),
            dict(game_limit=True),
            dict(game_limit=4),
            dict(max_starts={"a": dict(days=1.5, starts=1)}),
            dict(max_starts={"a": dict(days=2, starts=-1)}),
        ]
        for extra in cases:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                optimize(self.snap, dict(self.scenario, **extra), self.projection)

    def test_infeasible_is_distinct_from_solver_failure(self):
        self.scenario["unavailable"] = ["a", "b"]
        with self.assertRaises(InfeasiblePlan):
            self.solve()
        self.scenario.pop("unavailable")
        with patch(
            "roster_ready.decision_model.milp",
            return_value=SimpleNamespace(success=False, status=1, message="Time limit reached"),
        ):
            with self.assertRaises(SolverFailure):
                self.solve()

    def test_identical_plan_has_exactly_tied_paired_difference(self):
        plan = self.solve()
        change = compare(plan, plan)
        self.assertEqual(change["interval90"], [0, 0])
        self.assertEqual(change["probability_tied"], 1)
        self.assertEqual(change["probability_better"], 0)

    def test_missing_defense_on_baseline_side_is_visible(self):
        for p in self.snap["players"][:2]:
            p["fielding"] = {
                pos: [dict(through="2024-12-31", innings=900, runs=0, metric="FRV")]
                for pos in ("LF", "CF")
            }
        report = simulate(self.snap, self.scenario, draws=30)
        missing = {
            (m["player"], m["position"])
            for m in report["missing_defense"]
            if m["affects_comparison"]
        }
        self.assertIn(("c", "CF"), missing)
        self.assertIn("missing defensive", report["verdict"])


class ImportTests(unittest.TestCase):
    def test_baseball_innings_and_events(self):
        self.assertAlmostEqual(innings("12.2"), 12 + 2 / 3)
        with self.assertRaises(ValueError):
            innings("12.3")
        self.assertEqual(
            events(dict(plateAppearances=10, hits=4, doubles=1, homeRuns=1, baseOnBalls=2)),
            [4, 2, 2, 1, 0, 1],
        )

    def test_frv_schema_position_exposure_and_missing_rows(self):
        csv = "id,total_runs,outs_total,outs_7\na,2,302,302\nb,,30,30\nc,1,40,20\nd,3,0,0\n"
        rows, skipped = frv_rows(csv, "LF")
        self.assertEqual(set(rows), {"a"})
        self.assertAlmostEqual(rows["a"]["innings"], 302 / 3)
        self.assertEqual(len(skipped), 3)
        with self.assertRaises(ValueError):
            frv_rows("id,total_runs,outs_total,outs_7\na,1,3,3\na,1,3,3\n", "LF")


if __name__ == "__main__":
    unittest.main()
