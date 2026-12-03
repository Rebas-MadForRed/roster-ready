"""教練設定、先發場次門檻、純打擊／加權並列與翻轉區間（#22）。"""

import itertools
import math
import random
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from roster_ready import coach, fake_data
from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS

ROOT = Path(__file__).resolve().parents[1]
TAU = sv.TOLERANCE


def eligible(table: dict[str, str]) -> pd.DataFrame:
    rows = {pid: [pos in spec.split() for pos in POSITIONS] for pid, spec in table.items()}
    return pd.DataFrame.from_dict(rows, orient="index", columns=list(POSITIONS))


# --- 設定檔 ---


def test_example_settings_load_and_map_to_weights():
    scale = coach.load_level_scale(ROOT / "config/coach_levels.toml")
    assert scale.is_example
    assert dict(scale.weights) == {"offense": 0.0, "balanced": 0.03, "defense": 0.06}
    settings = coach.load_all_settings(ROOT / "config/coach_settings")
    assert set(settings) == {"example_offense", "example_balanced", "example_defense"}
    # 資料交接約定 3.8 的範例設定表
    expected = {
        "example_offense": dict.fromkeys(FIELD_POSITIONS, "offense"),
        "example_balanced": dict.fromkeys(FIELD_POSITIONS, "offense")
        | {"C": "defense", "SS": "defense", "2B": "balanced", "CF": "balanced"},
        "example_defense": dict.fromkeys(FIELD_POSITIONS, "offense")
        | {"C": "defense", "SS": "defense", "2B": "defense", "CF": "defense"}
        | {"3B": "balanced", "RF": "balanced"},
    }
    for sid, levels in expected.items():
        assert settings[sid].is_example
        assert dict(settings[sid].level) == levels
        assert settings[sid].weights(scale) == {p: scale.weights[lv] for p, lv in levels.items()}
    assert settings["example_offense"].weights(scale) == dict.fromkeys(FIELD_POSITIONS, 0.0)
    assert settings["example_offense"].min_starts == {}
    assert settings["example_balanced"].min_starts == {}
    assert settings["example_defense"].min_starts == {"C": 10}


def test_settings_are_validated():
    levels = dict.fromkeys(FIELD_POSITIONS, "balanced")
    with pytest.raises(ValueError, match="八個守位"):
        coach.CoachSettings("x", {**levels, "DH": "balanced"})
    with pytest.raises(ValueError, match="等級必須"):
        coach.CoachSettings("x", {**levels, "SS": "heavy"})
    with pytest.raises(ValueError, match="min_starts"):
        coach.CoachSettings("x", levels, {"SS": 0})
    with pytest.raises(ValueError, match="DH 不設"):
        coach.CoachSettings("x", levels, {"DH": 10})
    with pytest.raises(ValueError, match="等級必須"):
        coach.CoachSettings("x", {**levels, "SS": "batting"})  # 契約名稱是 offense
    with pytest.raises(ValueError, match="setting_id"):
        coach.CoachSettings("", levels)
    with pytest.raises(ValueError, match="is_example"):
        coach.CoachSettings("x", levels, is_example="false")
    with pytest.raises(ValueError, match="note"):
        coach.CoachSettings("x", levels, note=123)
    with pytest.raises(ValueError, match="重打擊 ≤ 平衡 ≤ 重守備"):
        coach.LevelScale({"offense": 0.0, "balanced": 0.07, "defense": 0.06})
    with pytest.raises(ValueError, match="不可為負"):
        coach.LevelScale({"offense": -0.01, "balanced": 0.03, "defense": 0.06})
    with pytest.raises(ValueError, match="is_example"):
        coach.LevelScale({"offense": 0.0, "balanced": 0.03, "defense": 0.06}, is_example=1)


def test_setting_id_must_match_file_name(tmp_path):
    path = tmp_path / "mine.toml"
    path.write_text(
        'setting_id = "other"\n[level]\n' + "".join(f'{p} = "offense"\n' for p in FIELD_POSITIONS)
    )
    with pytest.raises(ValueError, match="檔名"):
        coach.load_settings(path)


# --- 先發場次門檻 ---


def fake_feasibility(min_starts=None, unavailable=()):
    from roster_ready import eligibility

    roster = list(fake_data.fake_roster()["player_id"])
    fielding = fake_data.fake_fielding()
    rule = eligibility.EligibilityRule(metric="games", min_value=dict.fromkeys(FIELD_POSITIONS, 5))
    elig = eligibility.build_eligibility(fielding, roster, rule).matrix()
    allowed = None
    if min_starts is not None:
        allowed = coach.coach_allowed(coach.starts_by_position(fielding, roster), min_starts)
    return roster, sv.build_feasibility(
        roster, elig, unavailable=unavailable, coach_allowed=allowed
    )


def test_starts_sum_over_selected_seasons():
    fielding = fake_data.fake_fielding()
    players = ["FK005", "FK014"]
    both = coach.starts_by_position(fielding, players)
    only_2026 = coach.starts_by_position(fielding, players, seasons=[2026])
    assert both.at["FK005", "SS"] == 110 * 85 // 100 + 50 * 85 // 100
    assert only_2026.at["FK005", "SS"] == 50 * 85 // 100
    assert (both.loc["FK014"] == 0).all()  # 新人沒有紀錄
    assert list(both.columns) == list(FIELD_POSITIONS)
    with pytest.raises(ValueError, match="seasons"):
        coach.starts_by_position(fielding, players, seasons=[])


@pytest.mark.parametrize("threshold", [1, 10, 30, 100])
def test_threshold_only_shrinks_feasible_set(threshold):
    _, base = fake_feasibility()
    _, gated = fake_feasibility({"SS": threshold, "2B": threshold})
    assert not (gated.matrix & ~base.matrix).any().any()
    assert gated.matrix.loc[["C", "1B", "3B", "LF", "CF", "RF", "DH"]].equals(
        base.matrix.loc[["C", "1B", "3B", "LF", "CF", "RF", "DH"]]
    )


def test_threshold_causing_infeasibility_is_reported_not_relaxed():
    # FK005 缺陣後游擊只剩 FK004（先發 9 場）、FK007（先發 23 場）；門檻 30 讓游擊無人可排。
    roster, feas = fake_feasibility({"SS": 30}, unavailable=["FK005"])
    scores = sv.build_scores(roster, fake_data.fake_value_per_pa(), fake_data.FAKE_PA_PER_GAME)
    result = sv.solve(feas, scores)
    assert not result.feasible
    assert [s.positions for s in result.infeasibility.shortages] == [("SS",)]
    blocked = set(result.infeasibility.coach_excluded["player_id"])
    assert blocked == {"FK004", "FK007"}
    assert set(feas.reasons("FK004", "SS")) == {sv.MIN_STARTS}


def test_example_offense_matches_pure_batting():
    roster, feas = fake_feasibility(unavailable=["FK005"])
    scale = coach.load_level_scale(ROOT / "config/coach_levels.toml")
    setting = coach.load_settings(ROOT / "config/coach_settings/example_offense.toml")
    vpa, a = fake_data.fake_value_per_pa(), fake_data.FAKE_PA_PER_GAME
    pure = sv.solve(feas, sv.build_scores(roster, vpa, a)).best
    weighted = sv.solve(
        feas,
        sv.build_scores(
            roster, vpa, a, weights=setting.weights(scale), defense=fake_data.fake_defense()
        ),
    ).best
    assert weighted.assignment == pure.assignment
    assert weighted.score == pure.score
    assert coach.compare(pure, weighted).same


def test_compare_marks_changed_positions_and_players():
    roster, feas = fake_feasibility(unavailable=["FK005"])
    vpa, a = fake_data.fake_value_per_pa(), fake_data.FAKE_PA_PER_GAME
    pure = sv.solve(feas, sv.build_scores(roster, vpa, a)).best
    weights = dict.fromkeys(FIELD_POSITIONS, 0.06)
    heavy = sv.solve(
        feas, sv.build_scores(roster, vpa, a, weights=weights, defense=fake_data.fake_defense())
    ).best
    diff = coach.compare(pure, heavy)
    assert diff.changed == (("2B", "FK004", "FK015"),)
    assert diff.only_first == ("FK004",) and diff.only_second == ("FK015",)
    text = coach.format_comparison(pure, heavy)
    assert "差異守位：2B" in text and "換入 FK015" in text


# --- 翻轉區間：手寫案例 ---

# 八位固定先發（只能守自己的位置），游擊由候選人競爭。
FIXED_EIGHT = {f"P{i}": pos for i, pos in enumerate(POSITIONS, start=1) if pos != "SS"}


def ss_problem(candidates: dict[str, tuple[float, float]], extra=None):
    """候選人 {player_id: (value_per_pa, 游擊守備分數)}；a = 1，其他守位權重 0。"""
    table = {**FIXED_EIGHT, **dict.fromkeys(candidates, "SS"), **(extra or {})}
    players = list(table)
    vpa = {p: 0.0 for p in players} | {p: v for p, (v, _) in candidates.items()}
    defense = pd.DataFrame(0.0, index=players, columns=list(FIELD_POSITIONS))
    for p, (_, d) in candidates.items():
        defense.at[p, "SS"] = d
    feas = sv.build_feasibility(players, eligible(table))
    return feas, players, vpa, defense


def flips(candidates, high=0.1, **kwargs):
    feas, players, vpa, defense = ss_problem(candidates, kwargs.pop("extra", None))
    return coach.flip_intervals(feas, players, vpa, 1.0, {}, defense, "SS", high=high, **kwargs)


def ss_of(lineup: sv.Lineup) -> str:
    return lineup.assignment["SS"]


def test_no_flip():
    result = flips({"A": (0.03, 1.0), "B": (0.0, 0.0)})
    assert result.unchanged and result.flips == ()
    assert ss_of(result.segments[0].lineup) == "A"
    assert "推薦不變" in coach.format_flips(result)


def test_single_flip_at_intersection():
    result = flips({"A": (0.03, 0.0), "B": (0.0, 1.0)})
    assert result.flips == pytest.approx((0.03,), abs=1e-12)
    assert [ss_of(s.lineup) for s in result.segments] == ["A", "B"]


def test_middle_lineup_only_best_in_narrow_interval():
    # 甲 0.03；乙 0.02 + 0.5w；丙 w → 甲 [0, .02]、乙 [.02, .04]、丙 [.04, .1]。
    result = flips({"A": (0.03, 0.0), "B": (0.02, 0.5), "C": (0.0, 1.0)})
    assert [ss_of(s.lineup) for s in result.segments] == ["A", "B", "C"]
    assert result.flips == pytest.approx((0.02, 0.04), abs=1e-12)
    assert result.solves <= 2 * 2 + 1


def test_third_lineup_tied_only_at_the_intersection():
    # 乙的直線剛好通過甲、丙的交點 w = .03，斜率介於兩者之間：只在這一點同分。
    result = flips({"A": (0.03, 0.0), "B": (0.015, 0.5), "C": (0.0, 1.0)})
    assert [ss_of(s.lineup) for s in result.segments] == ["A", "C"]
    assert result.flips == pytest.approx((0.03,), abs=1e-12)
    # 求解器在交點可能回傳乙（點上同分）或甲／丙；回傳乙時必須標示為點上同分。
    for p in result.point_ties:
        assert ss_of(p.lineup) == "B" and p.w == pytest.approx(0.03, abs=1e-12)


def test_flip_at_range_end_is_an_endpoint_tie_not_a_flip():
    result = flips({"A": (0.03, 0.0), "B": (0.0, 0.3)})  # 交點 w = .1 = 上界
    assert result.unchanged
    assert ss_of(result.segments[0].lineup) == "A"
    # 求解器在上界可能回傳甲或乙（同分依輸入順序）；回傳乙時列為端點同分。
    assert all((ss_of(p.lineup), p.w) == ("B", 0.1) for p in result.point_ties)


def test_flip_at_range_start_is_an_endpoint_tie_not_a_flip():
    result = flips({"A": (0.03, 0.0), "B": (0.03, 1.0)})  # w = 0 時同分
    assert result.unchanged
    assert ss_of(result.segments[0].lineup) == "B"


def test_coincident_lines_within_tolerance_are_listed_as_ties():
    # 兩線在整段相差 < τ：視為整段同分，不列翻轉；被併掉的一方最多高 τ。
    result = flips({"A": (0.03, 0.0), "B": (0.03 - 1e-12, 1e-10)})
    assert result.unchanged
    seg = result.segments[0]
    assert {ss_of(seg.lineup), *map(ss_of, seg.ties)} == {"A", "B"}


def test_narrow_interval_within_tolerance_may_be_merged():
    # Codex 在 #29 的反例：乙只在約 1.6e-8 寬的區間最佳，且最多只高 4e-10 < τ，可合法併掉。
    candidates = {"A": (0.03, 0.0), "B": (0.015 + 4e-10, 0.5), "C": (0.0, 1.0)}
    result = flips(candidates)
    feas, players, vpa, defense = ss_problem(candidates)
    lines = all_lines(feas, players, vpa, 1.0, {}, defense, "SS")
    pieces = upper_envelope(lines, 0.0, 0.1)
    assert len(pieces) == 3 and 0 < piece_margin(lines, pieces[1]) <= TAU
    # 實作可以列兩個翻轉點或併成一個；併掉時，每段推薦在段內最多比最佳低 τ。
    assert len(result.flips) in (1, 2)
    for seg in result.segments:
        mine = next(ln for ln in lines if ln[2][POSITIONS.index("SS")] == ss_of(seg.lineup))
        for w in (seg.start, seg.end):
            best = max(ln[1] + w * ln[0] for ln in lines)
            assert mine[1] + w * mine[0] >= best - TAU - EPS


def test_exactly_identical_candidates_do_not_flip():
    result = flips({"A": (0.03, 0.5), "B": (0.03, 0.5)})
    assert result.unchanged


def test_chain_move_is_shown():
    # 乙只能守游擊；丙守游擊或二壘。重視游擊守備時丙改守游擊，二壘換成丁（連鎖移防）。
    table = {p: pos for p, pos in FIXED_EIGHT.items() if pos != "2B"}
    table |= {"B": "SS", "C": "SS 2B", "D": "2B"}
    players = list(table)
    vpa = dict.fromkeys(players, 0.0) | {"B": 0.02, "C": 0.02, "D": -0.01}
    defense = pd.DataFrame(0.0, index=players, columns=list(FIELD_POSITIONS))
    defense.at["C", "SS"] = 1.0
    feas = sv.build_feasibility(players, eligible(table))
    result = coach.flip_intervals(feas, players, vpa, 1.0, {}, defense, "SS", high=0.1)
    first, second = (s.lineup for s in result.segments)
    assert (first.assignment["SS"], first.assignment["2B"]) == ("B", "C")
    assert (second.assignment["SS"], second.assignment["2B"]) == ("C", "D")
    text = coach.format_flips(result)
    assert "SS B→C" in text and "2B C→D" in text


def test_infeasible_problem_returns_infeasibility_without_solving_more():
    table = {p: pos for p, pos in FIXED_EIGHT.items()}  # 沒有游擊
    players = list(table)
    feas = sv.build_feasibility(players, eligible(table))
    defense = pd.DataFrame(0.0, index=players, columns=list(FIELD_POSITIONS))
    result = coach.flip_intervals(
        feas, players, dict.fromkeys(players, 0.0), 1.0, {}, defense, "SS", high=0.1
    )
    assert result.infeasibility is not None and result.segments == ()
    assert result.solves == 1
    assert "無解" in coach.format_flips(result)


def test_flip_input_checks():
    feas, players, vpa, defense = ss_problem({"A": (0.0, 0.0)})
    with pytest.raises(ValueError, match="八個守位"):
        coach.flip_intervals(feas, players, vpa, 1.0, {}, defense, "DH", high=0.1)
    with pytest.raises(ValueError, match="low < high"):
        coach.flip_intervals(feas, players, vpa, 1.0, {}, defense, "SS", high=0.0)


# --- 翻轉區間：和逐點窮舉對照 ---


def all_lines(feas, players, vpa, a, weights, defense, position):
    """窮舉每套可行配置的分數直線 (slope, intercept, assignment)。"""
    base = sv.build_scores(players, vpa, a, weights={**weights, position: 0.0}, defense=defense)
    total = base.total.to_numpy()
    mask = feas.matrix.to_numpy()
    row = POSITIONS.index(position)
    out = []

    def visit(i, picked):
        if i == len(POSITIONS):
            intercept = math.fsum(total[r, j] for r, j in enumerate(picked))
            slope = float(defense.at[players_sorted[picked[row]], position])
            out.append((slope, intercept, tuple(players_sorted[j] for j in picked)))
            return
        for j in np.flatnonzero(mask[i]):
            if j not in picked:
                visit(i + 1, (*picked, int(j)))

    players_sorted = feas.players
    visit(0, ())
    return out


EPS = 1e-12  # 窮舉用的權重／斜率比較容差；隨機資料的斜率是 0.5 的倍數，直線分數相差遠大於此


def upper_envelope(lines, low, high):
    """上包絡在 [low, high] 的各段 (start, end, line)，依權重排序；同值時取斜率較大的線。"""
    value = lambda ln, w: ln[1] + w * ln[0]  # noqa: E731
    top = max(value(ln, low) for ln in lines)
    current = max((ln for ln in lines if value(ln, low) >= top - EPS), key=lambda ln: ln[0])
    w, pieces = low, []
    while True:
        steeper = [ln for ln in lines if ln[0] > current[0] + EPS]
        cross = [((current[1] - ln[1]) / (ln[0] - current[0]), ln) for ln in steeper]
        cross = [(x, ln) for x, ln in cross if x > w + EPS]
        x = min((c[0] for c in cross), default=high)
        if x >= high - EPS:
            pieces.append((w, high, current))
            return pieces
        pieces.append((w, x, current))
        current = max((ln for c, ln in cross if c <= x + EPS), key=lambda ln: ln[0])
        w = x


def piece_margin(lines, piece):
    """這一段的直線比其他所有直線（重合的除外）最多高多少。

    差值是凹函數，最大值落在區段端點或其他直線上包絡的轉折點。margin ≤ τ 的段，實作可以合法
    併入相鄰區間（architecture.md「教練設定」）。
    """
    start, end, mine = piece
    value = lambda ln, w: ln[1] + w * ln[0]  # noqa: E731
    others = [ln for ln in lines if abs(ln[0] - mine[0]) > EPS or abs(ln[1] - mine[1]) > EPS]
    if not others:
        return math.inf
    points = {start, end} | {p[0] for p in upper_envelope(others, start, end)}
    return max(value(mine, w) - max(value(ln, w) for ln in others) for w in points)


def random_flip_problem(seed):
    rng = random.Random(seed)
    players = [f"R{j:02d}" for j in range(11)]
    table = {p: " ".join(pos for pos in POSITIONS if rng.random() < 0.35) for p in players}
    vpa = {p: rng.choice([-0.02, -0.01, 0.0, 0.01, 0.02, 0.03]) for p in players}
    weights = {pos: rng.choice([0.0, 0.03, 0.06]) for pos in FIELD_POSITIONS}
    defense = pd.DataFrame(
        {
            pos: [rng.choice([-2.0, -1.0, 0.0, 0.5, 1.0, 2.0]) for _ in players]
            for pos in POSITIONS[:8]
        },
        index=players,
    )
    feas = sv.build_feasibility(players, eligible(table))
    position = rng.choice(FIELD_POSITIONS)
    return feas, players, vpa, weights, defense, position


@pytest.mark.parametrize("high", [0.12, 0.4])
@pytest.mark.parametrize("seed", range(150))
def test_flip_intervals_match_brute_force(seed, high):
    feas, players, vpa, weights, defense, position = random_flip_problem(seed)
    lines = all_lines(feas, players, vpa, 4.2, weights, defense, position)
    result = coach.flip_intervals(feas, players, vpa, 4.2, weights, defense, position, high=high)
    if not lines:
        assert result.infeasibility is not None
        return
    assert result.infeasibility is None
    segs = result.segments
    assert segs[0].start == 0.0 and segs[-1].end == high
    assert all(x.end == y.start for x, y in itertools.pairwise(segs))
    # 相鄰兩段的推薦確實不同
    assert all(x.lineup.assignment != y.lineup.assignment for x, y in itertools.pairwise(segs))
    pieces = upper_envelope(lines, 0.0, high)
    expected = [p[1] for p in pieces[:-1]]
    # 回報的翻轉點一定是包絡的轉折點；只有領先不超過 τ 的段可以被併掉，其餘都要列出。
    assert all(any(abs(f - x) <= 1e-9 for x in expected) for f in result.flips)
    if all(piece_margin(lines, p) > TAU for p in pieces):
        assert result.flips == pytest.approx(tuple(expected), abs=1e-9)
    # 每段推薦在段內（含端點與中點）都是最佳，被併掉的配置最多高 τ
    by_assignment = {ln[2]: ln for ln in lines}
    for seg in segs:
        mine = by_assignment[tuple(seg.lineup.assignment[p] for p in POSITIONS)]
        for w in (seg.start, (seg.start + seg.end) / 2, seg.end):
            best = max(ln[1] + w * ln[0] for ln in lines)
            assert mine[1] + w * mine[0] >= best - TAU - 1e-12
    for p in result.point_ties:
        tied = by_assignment[tuple(p.lineup.assignment[q] for q in POSITIONS)]
        best = max(ln[1] + p.w * ln[0] for ln in lines)
        assert tied[1] + p.w * tied[0] >= best - TAU - 1e-12


# --- 終端機示範 ---


def test_cli_runs(capsys, monkeypatch):
    monkeypatch.chdir(ROOT)
    coach.main(["--setting", "example_defense", "--unavailable", "FK005", "--flip", "2B"])
    out = capsys.readouterr().out
    assert "（範例）" in out
    assert "差異守位：2B" in out
    assert "2B FK004 假二壘→FK015 假內野替補" in out
