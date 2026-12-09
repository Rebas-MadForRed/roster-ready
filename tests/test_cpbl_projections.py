import numpy as np
import pytest

from roster_ready.cpbl.projections import (
    Play,
    batting_re24,
    evaluate,
    expectancy,
    extract,
    fit,
    re24,
    shared_terminal,
)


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
        (observed, box, {"a": "A"}, {}, []), estimates, table, values, league_baseline
    )
    assert results[0]["actual_re24_runs_per_600"] == pytest.approx(1450)
    assert results[0]["projected_minus_actual_runs_per_600"] == pytest.approx(-600 * 205 / 132)


def test_caught_stealing_informs_expectancy_without_counting_as_a_batting_pa():
    homer = dict(
        inning=1,
        result="HR",
        batterName="A",
        outs=2,
        bases=1,
        endOuts=2,
        endBases=0,
        awayScores=0,
        endAwayScores=2,
    )
    final_out = dict(homer, result="FO", bases=0, endOuts=3, awayScores=2)
    caught_stealing = dict(
        homer,
        inning=2,
        result="",
        batterName="No completed PA",
        endOuts=3,
        awayScores=2,
        events=[{"runners": [{"type": "CS", "runnerName": "R", "isOut": True, "scored": False}]}],
    )
    game = dict(
        seq=1,
        date="2023-04-01",
        awayPAList=[homer, final_out, caught_stealing],
        homePAList=[],
        awayBatterBox=[
            {
                "playerId": "a",
                "playerName": "A",
                "PA": 2,
                "H": 1,
                "2B": 0,
                "3B": 0,
                "HR": 1,
                "BB": 0,
                "HBP": 0,
                "IBB": 0,
            },
            {
                "playerId": "r",
                "playerName": "R",
                "PA": 0,
                "H": 0,
                "2B": 0,
                "3B": 0,
                "HR": 0,
                "BB": 0,
                "HBP": 0,
                "IBB": 0,
            },
        ],
        homeBatterBox=[],
    )
    holdout = extract([game])
    plays, _, _, audit, running = holdout
    assert plays[-1] == Play(None, None, (2, 1), (3, 0), 0, 0, True)
    assert audit["expectancy_only_observations"] == 1
    assert audit["scored_plays"] == audit["box_pa"] == 2
    assert (running[0].status, running[0].player_id) == ("CS", "r")
    remaining_states = [
        Play(None, None, (outs, bases), (3, 0), 0, 0, True)
        for outs in range(3)
        for bases in range(8)
        if (outs, bases) not in {(2, 0), (2, 1)}
    ]
    table, samples = expectancy(plays + remaining_states)
    assert samples[2, 1] == 2
    assert table[2, 1] == 1
    assert re24(running[0], table) == -1
    results, _ = evaluate(holdout, {}, table, np.zeros(6), 0.0)
    assert [row["actual_pa"] for row in results] == [2]
    assert results[0]["actual_re24_runs_per_600"] == 300


def test_steal_credit_uses_previous_pa_endpoint_and_skips_empty_extra_inning_row():
    def runner(kind, name, *, out=False):
        return {"type": kind, "runnerName": name, "scored": False, "isOut": out}

    single = dict(
        inning=10,
        result="1B",
        batterName="R",
        outs=0,
        bases=2,
        endOuts=0,
        endBases=5,
        awayScores=0,
        endAwayScores=0,
        events=[],
    )
    placeholder = dict(single, result="", bases=0, endBases=0)
    strikeout = dict(
        single,
        result="SO",
        batterName="B",
        bases=6,
        endOuts=1,
        endBases=6,
        events=[{"runners": [runner("SB", "R")]}, {"runners": [runner("PA", "B", out=True)]}],
    )
    shared = dict(
        strikeout,
        outs=1,
        endOuts=3,
        endBases=4,
        events=[{"runners": [runner("CS", "R", out=True), runner("PA", "B", out=True)]}],
    )
    batting_box = {"PA": 2, "H": 0, "2B": 0, "3B": 0, "HR": 0, "BB": 0, "HBP": 0, "IBB": 0}
    game = dict(
        seq=1,
        date="2023-04-01",
        awayPAList=[placeholder, single, strikeout, shared],
        homePAList=[],
        homeBatterBox=[],
        awayBatterBox=[
            dict(batting_box, playerId="r", playerName="R", PA=1, H=1),
            dict(batting_box, playerId="b", playerName="B"),
        ],
    )
    holdout = extract([game])
    plays, _, _, audit, running = holdout
    assert audit["no_change_placeholders"] == 1
    assert [p.before for p in plays] == [(0, 2), (0, 6), (1, 6)]
    steal, caught = running
    assert (steal.player_id, steal.status, steal.before, steal.after) == ("r", "SB", (0, 5), (0, 6))
    assert (caught.player_id, caught.status, caught.before) == ("r", "CS", (2, 6))
    assert caught.runner_name == "R"
    table = {(0, 2): 1, (0, 5): 1.5, (0, 6): 2, (1, 6): 1, (2, 6): 0.3}
    assert re24(steal, table) == 0.5
    assert re24(caught, table) == -0.3
    results, _ = evaluate(holdout, {}, table, np.zeros(6), 0.0)
    batter = next(row for row in results if row["player_id"] == "b")
    assert (batter["actual_pa"], batter["actual_attributed_pa"]) == (2, 2)
    assert batter["actual_re24_runs_per_600"] == pytest.approx(-510)


@pytest.mark.parametrize(
    ("result", "kind", "before", "after", "expected_batter", "expected_runner"),
    [
        ("uBB", "SB", (0, 1), (0, 3), 0.45, 0),
        ("SO", "CS", (0, 1), (2, 0), -0.35, -0.3),
        ("SO", "PO", (0, 1), (2, 0), -0.35, -0.3),
        ("SO", "SB", (0, 1), (1, 2), -0.35, 0.15),
        ("SO", "SB", (2, 1), (3, 0), -0.20, 0),
    ],
)
def test_shared_pitch_allocation_conserves_team_re24(
    result, kind, before, after, expected_batter, expected_runner
):
    table = {(0, 1): 0.9, (0, 3): 1.35, (1, 1): 0.55, (2, 0): 0.25, (1, 2): 0.7, (2, 1): 0.2}
    split = shared_terminal(
        ("2026-G1", 1, "away", 2),
        result,
        "b",
        before,
        after,
        0,
        [{"type": kind, "runnerName": "R"}],
        {"R": "r"},
    )
    runner_split = split if split.player_id is not None else None
    play = Play("b", 0, before, after, 0, 0, True, runner_split=runner_split)
    runner_value = re24(runner_split, table) if runner_split is not None else 0
    assert runner_value == pytest.approx(expected_runner)
    assert batting_re24(play, table) == pytest.approx(expected_batter)
    assert batting_re24(play, table) + runner_value == pytest.approx(re24(play, table))


def test_strikeout_with_a_steal_and_another_advance_stays_unallocated():
    before, after = (0, 3), (1, 6)
    split = shared_terminal(
        ("2026-G1", 1, "away", 2),
        "SO",
        "b",
        before,
        after,
        0,
        [{"type": "SB", "runnerName": "R"}, {"type": "ADVANCE", "runnerName": "S"}],
        {"R": "r", "S": "s"},
    )
    assert (split.before, split.after) == (before, after)
    assert (split.status, split.player_id) == ("unallocated", None)


def test_target_season_training_window():
    from roster_ready.cpbl import projections

    assert projections.train_seasons(2026) == (2023, 2024, 2025)
    assert projections.train_seasons(2025) == (2023, 2024)  # Rebas 從 2023 開始，不補零
    assert projections.model_version(2026) == projections.MODEL_VERSION
    with pytest.raises(ValueError):
        projections.train_seasons(2023)
