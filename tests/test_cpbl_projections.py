import numpy as np
import pytest

from roster_ready.cpbl.projections import Play, evaluate, expectancy, fit, re24


def test_re24_after_minus_before_and_third_out_against_hand_calculation():
    table = {(0, 0): 0.50, (0, 1): 0.95, (2, 4): 0.36}
    single = Play("a", 2, (0, 0), (0, 1), 0, 0, True)
    walk_off_single = Play("a", 2, (2, 4), (2, 1), 1, 1, False)
    inning_end = Play("a", 0, (2, 4), (3, 4), 0, 0, True)

    assert re24(single, table) == pytest.approx(0.45)
    assert re24(walk_off_single, table | {(2, 1): 0.20}) == pytest.approx(0.84)
    assert re24(inning_end, table) == pytest.approx(-0.36)


def test_hand_calculated_training_and_holdout():
    # Every state has one run remaining. Partial halves cannot change that estimate.
    plays = [
        Play("a", None, (outs, bases), (3, 0), 0, 1, True)
        for outs in range(3)
        for bases in range(8)
    ]
    plays += [Play("a", None, (0, 0), (0, 0), 0, 99, False)]
    assert expectancy(plays)[0][0, 0] == 1
    # With one run expected before the final out, each value is runs scored minus one.
    plays += [
        Play("a", event, (0, 0), (3, 0), runs, runs, False)
        for event, runs in enumerate([0, 1, 2, 3, 4, 4])
    ]
    seasons = {}
    for year, event in ((2023, 2), (2024, 3), (2025, 5)):
        counts = np.zeros(6, dtype=int)
        counts[event] = 100
        seasons[year] = (plays, {"a": counts, "b": np.array([100, 0, 0, 0, 0, 0])})
    estimates, table, _, values, _, _, league_baseline = fit(seasons)
    assert values.tolist() == [-1, 0, 1, 2, 3, 3]
    assert league_baseline == pytest.approx(7 / 12)
    # A has 240 weighted PA at 520 weighted runs, plus 200 league-average PA.
    assert estimates["a"] == pytest.approx((19 / 22, 300))
    assert estimates["b"] == pytest.approx((-19 / 22, 300))

    observed = [Play("a", 5, (0, 0), (0, 0), 3, 3, True)]
    box = {"a": np.array([0, 0, 0, 0, 0, 1])}
    results, _ = evaluate(
        (observed, box, {"a": "A"}, {}), estimates, table, values, league_baseline
    )
    assert results[0]["actual_re24_runs_per_600"] == pytest.approx(1450)
    assert results[0]["projected_minus_actual_runs_per_600"] == pytest.approx(-600 * 205 / 132)
