"""單場九席指派求解器（#10）。"""

import math
import random

import numpy as np
import pandas as pd
import pytest

from roster_ready import eligibility, fake_data
from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS


def eligible(table: dict[str, str]) -> pd.DataFrame:
    """{player_id: "C 1B DH"} → 球員 × 九席布林表。"""
    rows = {pid: [pos in spec.split() for pos in POSITIONS] for pid, spec in table.items()}
    return pd.DataFrame.from_dict(rows, orient="index", columns=list(POSITIONS))


def full_roster(**extra: str) -> dict[str, str]:
    """九位各守一位的球員（P1=C … P9=DH），可再加人。"""
    base = {f"P{i + 1}": pos for i, pos in enumerate(POSITIONS)}
    return {**base, **extra}


def problem(table, vpa=None, *, a=4.0, weights=None, defense=None, **feas_kwargs):
    players = list(table)
    vpa = {**dict.fromkeys(players, 0.0), **(vpa or {})}
    feas = sv.build_feasibility(players, eligible(table), **feas_kwargs)
    scores = sv.build_scores(players, vpa, a, weights=weights, defense=defense)
    return feas, scores


def brute_force(feas: sv.Feasibility, scores: sv.Scores) -> list[float]:
    """窮舉所有可行配置的分數，由高到低。"""
    mask = feas.matrix.to_numpy()
    total = scores.total.to_numpy()
    out: list[float] = []

    def visit(i: int, used: frozenset[int], picked: list[float]) -> None:
        if i == len(POSITIONS):
            out.append(math.fsum(picked))
            return
        for j in np.flatnonzero(mask[i]):
            if j not in used:
                visit(i + 1, used | {int(j)}, [*picked, total[i, j]])

    visit(0, frozenset(), [])
    return sorted(out, reverse=True)


def random_problem(seed: int, n_players: int = 11, density: float = 0.3):
    rng = random.Random(seed)
    players = [f"R{j:02d}" for j in range(n_players)]
    table = {}
    for pid in players:
        table[pid] = " ".join(pos for pos in POSITIONS if rng.random() < density)
    vpa = {pid: rng.choice([-0.02, -0.01, 0.0, 0.01, 0.02, 0.03]) for pid in players}
    weights = {pos: rng.choice([0.0, 0.03, 0.06]) for pos in FIELD_POSITIONS}
    defense = pd.DataFrame(
        {
            pos: [rng.choice([-2.0, -1.0, 0.0, 0.5, 1.0, 2.0]) for _ in players]
            for pos in FIELD_POSITIONS
        },
        index=players,
    )
    return problem(table, vpa, a=4.2, weights=weights, defense=defense)


# --- 基本限制 ---


def test_each_slot_one_player_and_only_eligible():
    feas, scores = problem(full_roster(X1="SS 2B", X2="LF CF RF"), {"X1": 0.05, "X2": 0.04})
    best = sv.solve(feas, scores).best
    assert list(best.assignment) == list(POSITIONS)
    assert len(set(best.assignment.values())) == 9
    for pos, pid in best.assignment.items():
        assert feas.matrix.at[pos, pid]
    assert best.assignment["SS"] == "X1"


def test_matches_brute_force_on_random_problems():
    checked = 0
    for seed in range(80):
        feas, scores = random_problem(seed)
        expected = brute_force(feas, scores)
        result = sv.solve(feas, scores, k=5)
        if not expected:
            assert not result.feasible
            continue
        checked += 1
        got = [lineup.score for lineup in result.lineups]
        assert got == pytest.approx(expected[:5], abs=1e-12)
        assert len({tuple(lu.assignment.items()) for lu in result.lineups}) == len(result.lineups)
    assert checked >= 20


def test_k_best_lists_every_feasible_lineup_when_k_is_large():
    feas, scores = problem(full_roster(X1="C 1B", X2="SS 2B"), {"X1": 0.01, "X2": 0.02})
    expected = brute_force(feas, scores)
    result = sv.solve(feas, scores, k=len(expected) + 5)
    assert [lu.score for lu in result.lineups] == pytest.approx(expected)


def test_adding_a_player_never_lowers_the_best_score():
    for seed in range(40):
        rng = random.Random(1000 + seed)
        table = full_roster()
        vpa = {pid: rng.uniform(-0.02, 0.03) for pid in table}
        before = sv.solve(*problem(table, vpa)).best.score
        table["NEW"] = " ".join(rng.sample(list(POSITIONS), 3))
        vpa["NEW"] = rng.uniform(-0.02, 0.03)
        after = sv.solve(*problem(table, vpa)).best.score
        assert after >= before


def test_zero_weights_equal_pure_batting():
    feas, scores = random_problem(3)
    players = feas.players
    vpa = dict(zip(players, scores.batting.iloc[0] / 4.2, strict=True))
    defense = pd.DataFrame(1.5, index=players, columns=list(FIELD_POSITIONS))
    pure = sv.build_scores(players, vpa, 4.2)
    zero = sv.build_scores(
        players, vpa, 4.2, weights=dict.fromkeys(FIELD_POSITIONS, 0.0), defense=defense
    )
    a, b = sv.solve(feas, pure, k=3), sv.solve(feas, zero, k=3)
    assert [lu.assignment for lu in a.lineups] == [lu.assignment for lu in b.lineups]
    assert [lu.score for lu in a.lineups] == [lu.score for lu in b.lineups]


def test_weight_moves_the_better_fielder_into_the_position():
    table = full_roster(X1="SS")
    vpa = {**dict.fromkeys(table, 0.0), "X1": 0.01}
    defense = pd.DataFrame(0.0, index=list(table), columns=list(FIELD_POSITIONS))
    defense.loc["P5", "SS"] = 2.0  # P5 是原本的游擊
    pure = sv.solve(*problem(table, vpa)).best
    weighted = sv.solve(*problem(table, vpa, weights={"SS": 0.06}, defense=defense)).best
    assert pure.assignment["SS"] == "X1"
    assert weighted.assignment["SS"] == "P5"
    assert weighted.defense_preference == pytest.approx(0.12)
    assert weighted.score == pytest.approx(weighted.batting + weighted.defense_preference)


def test_score_is_not_rounded():
    table = full_roster(X1="SS")
    vpa = {**dict.fromkeys(table, 0.0), "X1": 1e-12}
    best = sv.solve(*problem(table, vpa)).best
    assert best.assignment["SS"] == "X1"
    assert best.score == pytest.approx(4e-12, rel=1e-9)


def test_exact_ties_are_reproducible():
    table = full_roster(X1="SS", X2="SS")
    runs = {tuple(sv.solve(*problem(table)).best.assignment.items()) for _ in range(5)}
    assert len(runs) == 1
    # 輸入順序不同，結果仍相同（內部依 player_id 排序）
    shuffled = dict(reversed(list(table.items())))
    assert tuple(sv.solve(*problem(shuffled)).best.assignment.items()) in runs


# --- 可行矩陣與排除原因 ---


def test_unavailable_player_is_excluded_with_reason():
    feas, scores = problem(full_roster(X1="SS"), unavailable=["P5"])
    assert not feas.matrix["P5"].any()
    assert feas.reasons("P5", "SS") == [sv.AVAILABILITY]
    assert sv.solve(feas, scores).best.assignment["SS"] == "X1"


def test_fixed_starter_is_respected_both_ways():
    table = full_roster(X1="SS 2B")
    vpa = {**dict.fromkeys(table, 0.0), "X1": 0.05}
    feas, scores = problem(table, vpa, fixed={"2B": "X1"})
    best = sv.solve(feas, scores).best
    assert best.assignment["2B"] == "X1"
    assert feas.reasons("X1", "SS") == [sv.FIXED]
    assert feas.reasons("P3", "2B") == [sv.FIXED]


def test_exclusion_reasons_are_recorded_separately():
    table = full_roster(X1="SS")
    coach = pd.DataFrame(True, index=list(table), columns=list(POSITIONS))
    coach.loc["X1", "SS"] = False
    feas = sv.build_feasibility(
        list(table), eligible(table), unavailable=["X1"], coach_allowed=coach
    )
    assert feas.reasons("X1", "SS") == [sv.AVAILABILITY, sv.MIN_STARTS]
    assert feas.reasons("X1", "C") == [sv.ELIGIBILITY, sv.AVAILABILITY]
    assert set(feas.exclusions["reason"].unique()) <= set(sv.REASONS)


def test_coach_threshold_without_dh_column_does_not_block_dh():
    table = full_roster()
    coach = eligible(table)[list(FIELD_POSITIONS)]
    feas = sv.build_feasibility(list(table), eligible(table), coach_allowed=coach)
    assert feas.matrix.at["DH", "P9"]


# --- 無解 ---


def test_fewer_than_nine_players_is_infeasible_without_scores():
    table = {pid: " ".join(POSITIONS) for pid in ("A", "B", "C1", "D", "E", "F", "G", "H")}
    result = sv.solve(*problem(table))
    assert not result.feasible
    assert result.lineups == ()
    with pytest.raises(ValueError):
        _ = result.best
    (shortage,) = result.infeasibility.shortages
    assert shortage.kind == sv.SHARED_SHORTAGE
    assert shortage.missing == 1
    assert len(shortage.positions) == 9


def test_position_without_candidates():
    table = full_roster()
    result = sv.solve(*problem(table, unavailable=["P1"]))
    assert not result.feasible
    assert result.infeasibility.shortages == (sv.Shortage(sv.NO_CANDIDATE, ("C",), (), 1),)


def test_two_positions_sharing_one_candidate():
    table = full_roster()
    table["P3"] = "2B SS"  # 二壘手兼游擊
    del table["P5"]  # 沒有專職游擊
    table["X1"] = "DH"
    result = sv.solve(*problem(table))
    assert not result.feasible
    (shortage,) = result.infeasibility.shortages
    assert shortage.kind == sv.SHARED_SHORTAGE
    assert shortage.positions == ("2B", "SS")
    assert shortage.candidates == ("P3",)
    assert shortage.missing == 1


def test_infeasibility_lists_players_blocked_only_by_coach_threshold():
    table = full_roster(X1="SS")
    coach = eligible(table)
    coach.loc[["P5", "X1"], "SS"] = False
    feas = sv.build_feasibility(list(table), eligible(table), coach_allowed=coach)
    scores = sv.build_scores(list(table), dict.fromkeys(table, 0.0), 4.0)
    result = sv.solve(feas, scores)
    assert not result.feasible
    assert result.infeasibility.shortages[0].positions == ("SS",)
    assert sorted(result.infeasibility.coach_excluded["player_id"]) == ["P5", "X1"]


def test_fixed_starter_who_is_unavailable_makes_position_infeasible():
    table = full_roster(X1="SS")
    result = sv.solve(*problem(table, unavailable=["P5"], fixed={"SS": "P5"}))
    assert not result.feasible
    assert result.infeasibility.shortages[0].positions == ("SS",)


# --- 輸入檢查 ---


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"a": 0}, "a 必須大於 0"),
        ({"a": float("nan")}, "有限數"),
        ({"weights": {"DH": 0.03}}, "DH 固定為 0"),
        ({"weights": {"SS": -0.01}}, "不可為負"),
        ({"weights": {"SS": 0.03}}, "需要守備分數"),
    ],
)
def test_score_inputs_are_validated(kwargs, message):
    table = full_roster()
    args = {"a": 4.0, **kwargs}
    with pytest.raises(ValueError, match=message):
        sv.build_scores(list(table), dict.fromkeys(table, 0.0), args.pop("a"), **args)


def test_missing_projection_is_an_error_not_zero():
    table = full_roster()
    with pytest.raises(ValueError, match="不補造預測"):
        sv.build_scores(list(table), {"P1": 0.0}, 4.0)


def test_feasibility_inputs_are_validated():
    table = full_roster()
    with pytest.raises(ValueError, match="不在名單中"):
        sv.build_feasibility(list(table), eligible(table), unavailable=["NOPE"])
    with pytest.raises(ValueError, match="兩個守位"):
        sv.build_feasibility(list(table), eligible(table), fixed={"SS": "P5", "2B": "P5"})
    with pytest.raises(ValueError, match="缺少球員"):
        sv.build_feasibility([*table, "NEW"], eligible(table))
    with pytest.raises(ValueError, match="重複"):
        sv.build_feasibility(["P1", "P1"], eligible(table))
    with pytest.raises(ValueError, match="k 必須"):
        sv.solve(*problem(table), k=0)


# --- 假資料示範 ---


def test_fake_data_shortstop_absence():
    roster = fake_data.fake_roster()["player_id"]
    rule = eligibility.EligibilityRule(metric="games", min_value=dict.fromkeys(FIELD_POSITIONS, 5))
    elig = eligibility.build_eligibility(fake_data.fake_fielding(), roster, rule).matrix()
    scores = sv.build_scores(roster, fake_data.fake_value_per_pa(), fake_data.FAKE_PA_PER_GAME)
    healthy = sv.solve(sv.build_feasibility(roster, elig), scores).best
    absent = sv.solve(sv.build_feasibility(roster, elig, unavailable=["FK005"]), scores).best
    assert healthy.assignment["SS"] == "FK005"
    assert absent.assignment["SS"] in {"FK004", "FK007"}  # FK012 游擊紀錄未達門檻
    assert absent.score < healthy.score


def test_cli_runs(capsys):
    sv.main(["--unavailable", "FK005", "-k", "2"])
    out = capsys.readouterr().out
    assert "最佳配置" in out and "FK005" in out
