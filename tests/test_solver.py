"""單場九席指派求解器（#10）。"""

import itertools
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


def enumerate_lineups(feas: sv.Feasibility, scores: sv.Scores) -> dict[tuple[str, ...], float]:
    """窮舉所有可行配置（依 C 到 DH 的球員序列）及其分數。"""
    mask = feas.matrix.to_numpy()
    total = scores.total.to_numpy()
    players = feas.players
    out: dict[tuple[str, ...], float] = {}

    def visit(i: int, picked: tuple[int, ...]) -> None:
        if i == len(POSITIONS):
            key = tuple(players[j] for j in picked)
            out[key] = math.fsum(total[r, j] for r, j in enumerate(picked))
            return
        for j in np.flatnonzero(mask[i]):
            if j not in picked:
                visit(i + 1, (*picked, int(j)))

    visit(0, ())
    return out


def best_by_roster(lineups: dict[tuple[str, ...], float]) -> dict[frozenset[str], float]:
    """依上場九人分組，取每組最高分（選項 C 的名單分數 F(S)）。"""
    out: dict[frozenset[str], float] = {}
    for assignment, score in lineups.items():
        key = frozenset(assignment)
        out[key] = max(out.get(key, -math.inf), score)
    return out


TAU = sv.TOLERANCE


def close(x: float, y: float) -> bool:
    """只用絕對容差 τ（pytest.approx 預設還有 rel=1e-6，太寬）。"""
    return abs(x - y) <= TAU


def nonincreasing(values: list[float]) -> bool:
    """在 τ 內非遞增。"""
    return all(later <= earlier + TAU for earlier, later in itertools.pairwise(values))


def check_roster_list(result: sv.SolveResult, groups: dict[frozenset[str], float], k: int) -> None:
    """名單列表須和窮舉一致（容差 τ 內）。

    名單不重複；每份名單的分數 = 其排法的實際分數，且和該名單最高分相差 ≤ τ；列表在 τ 內非遞增；
    比第 k 名高出 τ 以上的名單一定入選；k 大於名單數時列出全部。
    """
    total = result.scores.total
    rosters = [lu.players for lu in result.lineups]
    assert len(rosters) == len(set(rosters))
    assert len(rosters) == min(k, len(groups))
    for lu in result.lineups:
        assert len(lu.players) == 9
        for pos, pid in lu.assignment.items():
            assert result.feasibility.matrix.at[pos, pid]
        assert lu.score == math.fsum(total.at[pos, pid] for pos, pid in lu.assignment.items())
        assert close(lu.score, groups[lu.players])
    values = [lu.score for lu in result.lineups]
    assert nonincreasing(values)
    expected = sorted(groups.values(), reverse=True)[:k]
    assert all(close(x, y) for x, y in zip(sorted(values, reverse=True), expected, strict=True))
    floor = min(values)
    assert {r for r, v in groups.items() if v > floor + TAU} <= set(rosters)
    if len(groups) <= k:
        assert set(rosters) == set(groups)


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
        groups = best_by_roster(enumerate_lineups(feas, scores))
        result = sv.solve(feas, scores, k=5)
        if not groups:
            assert not result.feasible
            continue
        checked += 1
        assert result.complete
        check_roster_list(result, groups, 5)
    assert checked >= 20


def test_large_k_lists_every_roster_once():
    feas, scores = problem(full_roster(X1="C 1B", X2="SS 2B"), {"X1": 0.01, "X2": 0.02})
    groups = best_by_roster(enumerate_lineups(feas, scores))
    result = sv.solve(feas, scores, k=len(groups) + 5)
    assert result.complete
    check_roster_list(result, groups, len(groups) + 5)


def tie_heavy_problem(seed: int, weights: bool = False):
    """四個變動守位、五位多守位候選人，分數刻意只有兩種值以製造大量同分。"""
    rng = random.Random(500 + seed)
    table = full_roster()
    for pos in ("2B", "SS", "LF", "CF"):
        table.pop(f"P{POSITIONS.index(pos) + 1}")
    for n in range(5):
        table[f"X{n}"] = " ".join(rng.sample(["2B", "SS", "LF", "CF"], rng.randint(1, 3)))
    vpa = {pid: rng.choice([0.0, 0.01]) for pid in table}
    if not weights:
        return problem(table, vpa)
    defense = pd.DataFrame(
        {pos: [rng.choice([0.0, 1.0]) for _ in table] for pos in FIELD_POSITIONS}, index=list(table)
    )
    return problem(table, vpa, weights={"SS": 0.03, "CF": 0.03}, defense=defense)


@pytest.mark.parametrize("weights", [False, True])
def test_roster_list_with_heavy_ties(weights):
    checked = 0
    for seed in range(60):
        feas, scores = tie_heavy_problem(seed, weights)
        groups = best_by_roster(enumerate_lineups(feas, scores))
        for k in (1, 2, 200):
            result = sv.solve(feas, scores, k=k)
            if not groups:
                assert not result.feasible
                continue
            check_roster_list(result, groups, k)
        checked += bool(groups)
    assert checked >= 30


@pytest.mark.parametrize("weights", [False, True])
def test_arrangements_enumerate_exact_lineups_of_one_roster(weights):
    """同一批人的排法：和窮舉的配置集合完全相同、不重複、非遞增，包含名單列表中的排法。"""
    checked = 0
    for seed in range(60):
        feas, scores = tie_heavy_problem(seed, weights)
        lineups = enumerate_lineups(feas, scores)
        if not lineups:
            continue
        for roster in sv.solve(feas, scores, k=200).lineups:
            expected = {a: v for a, v in lineups.items() if frozenset(a) == roster.players}
            got = sv.arrangements(feas, scores, roster.players, k=1000)
            keys = [tuple(lu.assignment.values()) for lu in got]
            assert len(keys) == len(set(keys))
            assert set(keys) == set(expected)
            assert nonincreasing([lu.score for lu in got])
            assert close(got[0].score, roster.score)
            assert tuple(roster.assignment.values()) in set(keys)
            checked += 1
    assert checked >= 100


def test_second_place_always_changes_a_player():
    """純打擊、九人都能守多個位置時，第 2 名仍要換人，不能只是同一批人換守位。"""
    table = {f"P{i}": "2B SS 3B" if i in (3, 4, 5) else pos for i, pos in enumerate(POSITIONS, 1)}
    table["X1"] = "3B"
    vpa = {**dict.fromkeys(table, 0.02), "X1": 0.0}
    result = sv.solve(*problem(table, vpa), k=2)
    first, second = result.lineups
    assert second.players != first.players
    assert "X1" in second.players and len(second.players - first.players) == 1
    same = sv.arrangements(result.feasibility, result.scores, first.players, k=10)
    assert len(same) > 1 and all(lu.score == first.score for lu in same)


def test_exactly_nine_players_give_one_roster():
    table = {
        f"P{i}": "1B 2B 3B SS DH" if i in (2, 3, 4, 5, 9) else pos
        for i, pos in enumerate(POSITIONS, 1)
    }
    feas, scores = problem(table)
    result = sv.solve(feas, scores, k=5)
    assert len(result.lineups) == 1 and result.complete
    assert len(sv.arrangements(feas, scores, result.best.players, k=1000)) == 120  # 5!


def test_nonzero_weights_keep_highest_arrangement_of_a_roster():
    table = full_roster()
    table["P4"], table["P5"] = "3B SS", "3B SS"
    defense = pd.DataFrame(0.0, index=list(table), columns=list(FIELD_POSITIONS))
    defense.loc["P4", "SS"] = 2.0  # P4 守游擊信任度高
    feas, scores = problem(table, weights={"SS": 0.06}, defense=defense)
    result = sv.solve(feas, scores, k=3)
    assert len(result.lineups) == 1
    assert result.best.assignment["SS"] == "P4"
    worse = sv.arrangements(feas, scores, result.best.players, k=3)
    assert [lu.assignment["SS"] for lu in worse] == ["P4", "P5"]
    assert worse[1].score < worse[0].score


def test_search_cap_marks_result_incomplete():
    # 九人都能守 C 以外的七個野手位置：同一名單有 7! 種排法，第 2 份名單要很久才出現
    spread = "1B 2B 3B SS LF CF RF"
    table = {f"P{i}": spread for i in range(2, 9)}
    table.update({"P1": "C", "P9": "DH", "X1": "DH"})
    vpa = {**dict.fromkeys(table, 0.0), "X1": -0.01}
    feas, scores = problem(table, vpa)
    capped = sv.solve(feas, scores, k=2, max_searched=50)
    assert not capped.complete and capped.searched == 50
    assert len(capped.lineups) == 1
    full = sv.solve(feas, scores, k=2)
    assert full.complete and len(full.lineups) == 2
    assert full.lineups[1].players - full.lineups[0].players == {"X1"}


def test_k_one_does_no_extra_search(monkeypatch):
    feas, scores = problem(full_roster(X1="SS 2B", X2="C"))
    calls = []
    real = sv._assign
    monkeypatch.setattr(sv, "_assign", lambda cost: calls.append(1) or real(cost))
    result = sv.solve(feas, scores)
    assert result.searched == 1
    assert len(calls) == 1  # 只求解根問題，沒有展開子問題


def test_smaller_k_is_a_prefix_of_larger_k():
    """Codex review #28（6bbacf1）：最佳名單不可隨 k 改變；solve(k=j) 必須是 solve(k=K) 的前綴。"""
    for seed in [*range(150), 468, 589, 599]:
        feas, scores = random_problem(seed)
        full = sv.solve(feas, scores, k=5)
        if not full.feasible:
            continue
        for j in range(1, 5):
            part = sv.solve(feas, scores, k=j)
            assert [lu.assignment for lu in part.lineups] == [
                lu.assignment for lu in full.lineups[:j]
            ]


def test_near_tie_seed_599_best_does_not_depend_on_k():
    """Codex review #28：兩份名單相差 1 ulp，k=1 與 k=2 原本選出不同的最佳名單。"""
    feas, scores = random_problem(599)
    assert len({sv.solve(feas, scores, k=k).best.players for k in (1, 2, 5)}) == 1


def test_near_tie_seed_468_representative_within_tau():
    """代表排法比名單真正最高分低幾個 ulp，須在 τ 內。"""
    feas, scores = random_problem(468)
    groups = best_by_roster(enumerate_lineups(feas, scores))
    for lu in sv.solve(feas, scores, k=5).lineups:
        assert close(lu.score, groups[lu.players])


def test_near_tie_seed_589_no_negative_gap_in_cli():
    """同一批人的其他排法高 1 ulp 時，畫面不可出現「少 -0.0000」。"""
    feas, scores = random_problem(589)
    result = sv.solve(feas, scores)
    same = sv.arrangements(feas, scores, result.best.players, k=5)
    assert "-0.0000" not in sv.format_result(result, None, same)


def test_scores_outside_supported_range_are_rejected():
    """Codex review #28（bc86d98）：範圍外的分數讓 τ 保證不成立，必須報錯而不是默默給錯結果。"""
    table = full_roster()
    with pytest.raises(ValueError, match="上限"):
        sv.build_scores(list(table), {**dict.fromkeys(table, 0.0), "P1": 3.0}, 4.2)  # 12.6 分
    # Codex 反例一：守備分數 1e16 的抵銷
    table.update(dict.fromkeys(["P1", "P2", "P3"], "C 1B 2B"))
    defense = pd.DataFrame(0.0, index=list(table), columns=list(FIELD_POSITIONS))
    defense.loc[["P1", "P2", "P3"], ["C", "1B", "2B"]] = [
        [0, -1e16, 1],
        [1e16, 1, 1e16],
        [1e16, 0, -1e16],
    ]
    with pytest.raises(ValueError, match="上限"):
        problem(table, weights={"C": 1, "1B": 1, "2B": 1}, defense=defense)
    # Codex 反例二：直接把分數表放大 2**30 後交給 solve
    feas, scores = random_problem(599)
    scaled = sv.Scores(
        *(x * 2**30 for x in (scores.total, scores.batting, scores.defense_preference))
    )
    with pytest.raises(ValueError, match="上限"):
        sv.solve(feas, scaled)
    with pytest.raises(ValueError, match="上限"):
        sv.arrangements(feas, scaled, sv.solve(feas, scores).best.players)


def test_tau_guarantees_hold_near_the_score_limit():
    """分數接近上限時，代表排法與名單最高分仍在 τ 內，列表在 τ 內非遞增。"""
    for seed in range(40):
        rng = random.Random(9000 + seed)
        players = [f"R{j:02d}" for j in range(11)]
        table = {p: " ".join(pos for pos in POSITIONS if rng.random() < 0.35) for p in players}
        vpa = {p: rng.uniform(-2.0, 2.0) for p in players}  # 4.2 × 2 ≈ 8.4 分
        defense = pd.DataFrame(
            {pos: [rng.uniform(-10, 10) for _ in players] for pos in FIELD_POSITIONS}, index=players
        )
        feas, scores = problem(table, vpa, a=4.2, weights={"SS": 0.15, "C": 0.15}, defense=defense)
        groups = best_by_roster(enumerate_lineups(feas, scores))
        result = sv.solve(feas, scores, k=4)
        if not groups:
            continue
        check_roster_list(result, groups, 4)
        for lu in result.lineups:
            got = sv.arrangements(feas, scores, lu.players, k=50)
            assert nonincreasing([x.score for x in got])
            assert close(got[0].score, groups[lu.players])


def two_way_problem():
    """P1、P2 都能守 C、1B；P2 守 1B 守備分數最高。"""
    table = full_roster()
    table.update(P1="C 1B", P2="C 1B")
    defense = pd.DataFrame(0.0, index=list(table), columns=list(FIELD_POSITIONS))
    defense.loc[["P1", "P2"], ["C", "1B"]] = [[0, 1], [1, 1]]
    return problem(table, weights={"C": 1, "1B": 1}, defense=defense)


def test_unsigned_integer_scores_are_converted_before_negation():
    """Codex review #28（9721aea）：uint8 的 1 取負變 255，會選錯配置。"""
    feas, scores = two_way_problem()
    as_uint = sv.Scores(
        *(x.astype("uint8") for x in (scores.total, scores.batting, scores.defense_preference))
    )
    groups = best_by_roster(enumerate_lineups(feas, scores))
    result = sv.solve(feas, as_uint)
    assert result.best.score == groups[result.best.players] == 2.0
    assert result.scores.total.dtypes.eq(np.float64).all()
    assert [lu.score for lu in sv.arrangements(feas, as_uint, result.best.players, k=2)] == [
        2.0,
        1.0,
    ]


@pytest.mark.parametrize("name", ["total", "batting", "defense_preference"])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_non_finite_values_in_any_score_table_are_rejected(name, bad):
    feas, scores = problem(full_roster())
    tables = {n: getattr(scores, n).copy() for n in ("total", "batting", "defense_preference")}
    tables[name].iloc[0, 0] = bad
    with pytest.raises(ValueError, match="有限數"):
        sv.solve(feas, sv.Scores(**tables))


def test_component_overflow_and_mismatch_are_rejected():
    feas, scores = problem(full_roster())
    zero = scores.total * 0
    huge = sv.Scores(zero, zero + 1e308, zero - 1e308)  # total = 0，但分量加總會溢位
    with pytest.raises(ValueError, match="上限"):
        sv.solve(feas, huge)
    mismatch = sv.Scores(zero + 1.0, zero, zero)  # total ≠ batting + defense_preference
    with pytest.raises(ValueError, match="必須等於"):
        sv.solve(feas, mismatch)
    with pytest.raises(ValueError, match="實數型別"):
        sv.solve(feas, sv.Scores(zero.astype(bool), zero, zero))


def with_object_cell(frame: pd.DataFrame, value: object) -> pd.DataFrame:
    out = frame.astype(object)
    out.iloc[0, 0] = value
    return out


@pytest.mark.parametrize("name", ["total", "batting", "defense_preference"])
@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda z: z.astype(complex), id="complex"),
        pytest.param(lambda z: with_object_cell(z, True), id="object-bool"),
        pytest.param(lambda z: with_object_cell(z, "1"), id="object-str"),
        pytest.param(lambda z: z.astype(bool), id="bool"),
    ],
)
def test_non_real_dtypes_are_rejected_not_coerced(name, make):
    """Codex review #28（7a756fe）：complex 的虛部、object 欄的 True 或 "1" 不可被默默轉成數字。"""
    feas, scores = problem(full_roster())
    zero = scores.total * 0
    tables = {n: zero.copy() for n in ("total", "batting", "defense_preference")}
    tables[name] = make(zero)
    for call in (
        lambda sc: sv.solve(feas, sc),
        lambda sc: sv.arrangements(feas, sc, feas.players[:9]),
    ):
        with pytest.raises(ValueError, match="實數型別"):
            call(sv.Scores(**tables))


def test_nullable_numeric_dtypes_are_accepted_without_missing_values():
    feas, scores = problem(full_roster())
    zero = scores.total * 0
    as_int = zero.astype("Int64")
    assert sv.solve(feas, sv.Scores(as_int, as_int, zero.astype("Float64"))).feasible
    with_na = as_int.copy()
    with_na.iloc[0, 0] = pd.NA
    with pytest.raises(ValueError):
        sv.solve(feas, sv.Scores(with_na, as_int, zero))


def test_misordered_score_tables_are_rejected():
    feas, scores = problem(full_roster())
    reordered = scores.defense_preference[list(reversed(scores.defense_preference.columns))]
    with pytest.raises(ValueError, match="順序"):
        sv.solve(feas, sv.Scores(scores.total, scores.batting, reordered))
    with pytest.raises(ValueError, match="順序"):
        sv.arrangements(feas, sv.Scores(scores.total, scores.batting, reordered), feas.players[:9])


def test_score_limit_is_inclusive():
    feas, scores = problem(full_roster())
    zero = scores.total * 0
    edge = zero.copy()
    edge.iloc[0, 0] = sv.MAX_ABS_SCORE
    assert sv.solve(feas, sv.Scores(edge, edge, zero)).feasible
    edge.iloc[0, 0] = np.nextafter(sv.MAX_ABS_SCORE, np.inf)
    with pytest.raises(ValueError, match="上限"):
        sv.solve(feas, sv.Scores(edge, edge, zero))


def test_tau_guarantees_with_dense_cancellation_near_the_limit():
    """六個守位由六人互換（720 種排法）；分數取接近 ±10 的離散值再加 ulp 擾動。

    刻意製造大量抵銷與近似同分，和窮舉比對 τ 保證。
    """
    shared = ["C", "1B", "2B", "3B", "SS", "LF"]
    for seed in range(30):
        rng = random.Random(7000 + seed)
        table = full_roster()
        for i in range(1, 7):
            table[f"P{i}"] = " ".join(shared)
        table["X1"] = " ".join(rng.sample(shared, 3))
        players = list(table)
        defense = pd.DataFrame(0.0, index=players, columns=list(FIELD_POSITIONS))
        for pid in players:
            for pos in shared:
                value = rng.choice([-9.5, -4.75, 0.0, 4.75, 9.5])
                defense.at[pid, pos] = value + rng.choice([-1, 0, 1]) * 2e-15
        feas, scores = problem(table, a=1.0, weights=dict.fromkeys(shared, 1.0), defense=defense)
        groups = best_by_roster(enumerate_lineups(feas, scores))
        result = sv.solve(feas, scores, k=3)
        check_roster_list(result, groups, 3)
        for lu in result.lineups:
            got = sv.arrangements(feas, scores, lu.players, k=1000)
            assert nonincreasing([x.score for x in got])
            assert close(got[0].score, groups[lu.players])


def lineup_with_score(score: float) -> sv.Lineup:
    return sv.Lineup(dict(zip(POSITIONS, "ABCDEFGHI", strict=True)), score, score, 0.0)


@pytest.mark.parametrize(
    ("delta", "expected"),
    [
        (0.0, "同分"),
        (TAU, "同分"),
        (-TAU, "同分"),
        (np.nextafter(TAU, 1.0), "少 0.0000"),
        (-np.nextafter(TAU, 1.0), "多 0.0000"),
        (-2.0, "多 2.0000"),
        (0.0126, "少 0.0126"),
    ],
)
def test_gap_note_uses_absolute_tolerance(delta, expected):
    """Codex review #28（bc86d98）：超過 τ 的反向差距不可標成「同分」。以 0 為基準避開表示誤差。"""
    best = lineup_with_score(0.0)
    assert sv._gap_note(best, lineup_with_score(-delta)) == expected


def test_search_cap_boundaries():
    two_rosters = full_roster(X1="DH")
    feas, scores = problem(two_rosters, {"X1": -0.01})
    exact = sv.solve(feas, scores, k=2, max_searched=2)
    assert exact.complete and len(exact.lineups) == 2  # 剛好在上限湊滿：完整
    single = full_roster()
    feas, scores = problem(single)
    capped = sv.solve(feas, scores, k=2, max_searched=1)
    assert not capped.complete and len(capped.lineups) == 1  # 停在上限：尚未確認沒有其他名單
    exhausted = sv.solve(feas, scores, k=2, max_searched=10)
    assert exhausted.complete and len(exhausted.lineups) == 1  # 搜完確認只有一份名單


def test_arrangements_input_checks():
    feas, scores = problem(full_roster(X1="SS"))
    with pytest.raises(ValueError, match="剛好 9 人"):
        sv.arrangements(feas, scores, ["P1"])
    with pytest.raises(ValueError, match="不在可行矩陣中"):
        sv.arrangements(feas, scores, [*[f"P{i}" for i in range(1, 9)], "NOPE"])
    with pytest.raises(ValueError, match="無法排滿"):
        sv.arrangements(feas, scores, [*[f"P{i}" for i in range(2, 10)], "X1"])  # 沒有捕手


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


def test_tree_bridging_two_shortage_groups_merges_them():
    """Codex review #28：第三棵交錯樹同時連到兩個既有群組時，三者要併成一組。"""
    table = {"A": "C 2B SS", "B": "1B 3B SS", "D": "LF", "E": "CF", "F": "RF", "G": "DH"}
    table.update({"X": "", "Y": "", "Z": ""})
    result = sv.solve(*problem(table))
    assert result.infeasibility.shortages == (
        sv.Shortage(sv.SHARED_SHORTAGE, ("C", "1B", "2B", "3B", "SS"), ("A", "B"), 3),
    )


def test_shortage_groups_never_overlap_on_random_problems():
    for seed in range(200):
        feas, scores = random_problem(seed, n_players=10, density=0.2)
        result = sv.solve(feas, scores)
        if result.feasible:
            continue
        seen: set[str] = set()
        for shortage in result.infeasibility.shortages:
            assert not seen & set(shortage.positions)
            seen |= set(shortage.positions)
            assert shortage.missing == len(shortage.positions) - len(shortage.candidates) > 0
            # candidates 必須是這組守位的完整可行人選集合
            rows = feas.matrix.loc[list(shortage.positions)]
            assert set(rows.columns[rows.any(axis=0)]) == set(shortage.candidates)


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


def test_overflowing_scores_are_rejected():
    """Codex review #28：原始值有限、乘完溢位時要報錯，不可回傳「可行但沒有配置」。"""
    table = full_roster()
    with pytest.raises(ValueError, match="溢位"):
        sv.build_scores(list(table), dict.fromkeys(table, 1e308), 4.2)


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), "0.1", None])
@pytest.mark.parametrize("where", ["value_per_pa", "weights", "defense"])
def test_non_numeric_or_non_finite_inputs_are_rejected(bad, where):
    table = full_roster()
    players = list(table)
    vpa = dict.fromkeys(players, 0.0)
    weights = {"SS": 0.03}
    defense = pd.DataFrame(0.0, index=players, columns=list(FIELD_POSITIONS), dtype=object)
    if where == "value_per_pa":
        vpa["P1"] = bad
    elif where == "weights":
        weights["SS"] = bad
    else:
        defense.loc["P5", "SS"] = bad
    with pytest.raises(ValueError):
        sv.build_scores(players, vpa, 4.0, weights=weights, defense=defense)


def test_multiple_fixed_starters():
    table = full_roster(X1="SS 2B", X2="C 1B")
    vpa = {**dict.fromkeys(table, 0.0), "X1": 0.05, "X2": 0.05}
    best = sv.solve(*problem(table, vpa, fixed={"2B": "X1", "1B": "X2", "SS": "P5"})).best
    assert (best.assignment["2B"], best.assignment["1B"], best.assignment["SS"]) == (
        "X1",
        "X2",
        "P5",
    )


def test_fixed_at_ineligible_position_is_infeasible_not_forced():
    table = full_roster(X1="2B")
    feas, scores = problem(table, fixed={"SS": "X1"})
    result = sv.solve(feas, scores)
    assert not result.feasible
    assert result.infeasibility.shortages[0].positions == ("SS",)
    assert feas.reasons("X1", "SS") == [sv.ELIGIBILITY]


def test_unknown_fixed_player_or_position_is_rejected():
    table = full_roster()
    with pytest.raises(ValueError, match="不在名單中"):
        sv.build_feasibility(list(table), eligible(table), fixed={"SS": "NOPE"})
    with pytest.raises(ValueError, match="不合法的守位"):
        sv.build_feasibility(list(table), eligible(table), fixed={"P": "P1"})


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
    sv.main(["--unavailable", "FK005", "-k", "3"])
    out = capsys.readouterr().out
    assert "最佳配置" in out and "FK005" in out
    assert "同一批人的其他守位排法：" in out
    assert "2B FK007 假工具人、SS FK004 假二壘（同分）" in out
    assert "換入 FK012 假救火游擊；換出 FK006 假三壘" in out
    assert "-0.0000" not in out and "⚠" not in out


def test_format_warns_when_search_is_incomplete():
    spread = "1B 2B 3B SS LF CF RF"
    table = {f"P{i}": spread for i in range(2, 9)}
    table.update({"P1": "C", "P9": "DH", "X1": "DH"})
    result = sv.solve(*problem(table, {"X1": -0.01}), k=2, max_searched=50)
    out = sv.format_result(result)
    assert "只找到 1 份名單（要求 2 份）" in out
