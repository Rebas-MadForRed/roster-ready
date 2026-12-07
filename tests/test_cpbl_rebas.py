from datetime import date

import pytest

from roster_ready.cpbl.rebas import batting_counts, collect, fielders


def box(pid, name, **overrides):
    row = {
        "playerId": pid,
        "playerName": name,
        "PA": 1,
        "H": 0,
        "2B": 0,
        "3B": 0,
        "HR": 0,
        "BB": 0,
        "IBB": 0,
        "HBP": 0,
    }
    return row | overrides


def test_batting_box_counts_are_exhaustive_and_ibb_is_already_in_bb():
    row = box("a", "Catcher", PA=10, H=4, HR=1, BB=2, IBB=1, HBP=1)
    assert batting_counts(row).tolist() == [3, 3, 3, 0, 0, 1]
    with pytest.raises(ValueError):
        batting_counts(row | {"PA": 6})


def test_fielding_and_batting_are_cutoff_safe_and_blank_pa_are_audited():
    home_pa = {
        "result": "SO",
        "batterName": "Batter",
        "fielderNames": ["Pitcher", "Catcher", None, None, None, None, None, None, None],
    }
    game = dict(
        seq=1,
        date="2026-07-01 18:30",
        awayTeamId="away",
        awayTeam="Away",
        homeTeamId="home",
        homeTeam="Home",
        homeBatterBox=[box("h", "Batter")],
        awayBatterBox=[box("a", "Catcher")],
        homePAList=[home_pa, home_pa | {"result": ""}],
        awayPAList=[{"result": "GO", "batterName": "Catcher"}],
    )
    same_day = dict(
        game, seq=2, date="2026-07-02 18:30", awayBatterBox=[box("a", "Catcher", PA=50)]
    )
    counts, _, positions, _, _, _, audit = collect([game, same_day], date(2026, 7, 2))
    assert counts["a", 2026].sum() == 1
    assert positions["a", "away", 2026, "C"] == {"games": 1, "starts": 1, "pa_fielded": 1}
    assert audit[2026]["box_pa"] == audit[2026]["completed_pa_rows"] == 2
    assert audit[2026]["no_result_rows"] == 1
    assert audit[2026]["blank_position_slots"] == 7
    assert fielders(home_pa, {}) == {}
