"""介面背後的情境計算（缺陣測試、#11；教練設定、#22）。

Streamlit 畫面（`app.py`）只負責輸入與呈現；這裡把「名單＋教練設定＋缺陣」算成一份報告，
方便測試，也讓終端機與介面用同一套邏輯。

- 健康基準：只套用名單上的當天狀態（不可用、固定先發），不含這次測試的缺陣球員。
- 缺陣後：再把測試的缺陣球員設為不可用。
- 兩者都分別以純打擊與目前教練設定（加權）求解；代價只計進攻（每場得分），
  守備偏好分另列，不和進攻相加成「得失分」（architecture.md「可解釋性」）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from roster_ready import coach, eligibility
from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Inputs:
    """一份名單的所有輸入。`players` 至少有 player_id、player_name。"""

    players: pd.DataFrame
    fielding: pd.DataFrame
    value_per_pa: pd.Series
    defense: pd.DataFrame
    a: float
    rule: eligibility.EligibilityRule
    overrides: pd.DataFrame | None = None
    is_fake: bool = False
    label: str = ""

    @property
    def roster(self) -> list[str]:
        return list(self.players["player_id"])

    @property
    def names(self) -> dict[str, str]:
        return dict(zip(self.players["player_id"], self.players["player_name"], strict=True))


def fake_inputs(root: Path = ROOT) -> Inputs:
    """B 線開發用的假資料名單（`fake_data`），資格門檻讀 `config/eligibility.toml`。"""
    from roster_ready import fake_data

    return Inputs(
        players=fake_data.fake_players(),
        fielding=fake_data.fake_fielding(),
        value_per_pa=fake_data.fake_value_per_pa(),
        defense=fake_data.fake_defense(),
        a=fake_data.FAKE_PA_PER_GAME,
        rule=eligibility.load_rule(root / "config/eligibility.toml"),
        is_fake=True,
        label=f"假資料（{fake_data.FAKE_TEAM_ID}，截止 {fake_data.FAKE_CUTOFF_DATE}）",
    )


@dataclass(frozen=True)
class Scenario:
    """使用者在畫面上的選擇。

    - `unavailable`、`fixed`：名單上當天的狀態（健康基準也套用）。
    - `absent`：這次壓力測試的缺陣球員（只在缺陣後套用）。
    - `levels`、`min_starts`：教練設定；`scale` 是等級換算表。
    """

    levels: Mapping[str, str]
    scale: coach.LevelScale
    min_starts: Mapping[str, int] = field(default_factory=dict)
    unavailable: tuple[str, ...] = ()
    fixed: Mapping[str, str] = field(default_factory=dict)
    absent: tuple[str, ...] = ()

    @property
    def weights(self) -> dict[str, float]:
        return {pos: float(self.scale.weights[self.levels[pos]]) for pos in FIELD_POSITIONS}


@dataclass(frozen=True)
class Plan:
    """一種情境（健康或缺陣後）下的可行矩陣與兩種求解結果。"""

    feasibility: sv.Feasibility
    pure: sv.SolveResult
    weighted: sv.SolveResult

    @property
    def feasible(self) -> bool:
        return self.pure.feasible


@dataclass(frozen=True)
class Move:
    """從健康基準到缺陣後，一位球員的變動。`before`／`after` 為空字串表示不在先發。"""

    player_id: str
    before: str
    after: str
    absent: bool = False


@dataclass(frozen=True)
class Report:
    inputs: Inputs
    scenario: Scenario
    eligibility: eligibility.EligibilityResult
    starts: pd.DataFrame
    healthy: Plan
    outage: Plan

    @property
    def names(self) -> dict[str, str]:
        return self.inputs.names

    def depth(self) -> pd.DataFrame:
        """缺陣後各守位還能排的人數；只剩一人標為單點依賴（#11）。"""
        matrix = self.outage.feasibility.matrix
        rows = []
        for pos in POSITIONS:
            who = [pid for pid in matrix.columns if matrix.at[pos, pid]]
            rows.append(
                {
                    "position": pos,
                    "count": len(who),
                    "players": tuple(who),
                    "single_point": len(who) == 1,
                }
            )
        return pd.DataFrame(rows)

    def moves(self, weighted: bool = True) -> list[Move]:
        """健康基準 → 缺陣後的移防鏈（同一種求解方式比較）。"""
        if not (self.healthy.feasible and self.outage.feasible):
            return []
        pick = (lambda p: p.weighted) if weighted else (lambda p: p.pure)  # noqa: E731
        before = {pid: pos for pos, pid in pick(self.healthy).best.assignment.items()}
        after = {pid: pos for pos, pid in pick(self.outage).best.assignment.items()}
        absent = set(self.scenario.absent)
        out = []
        for pid in [*before, *(p for p in after if p not in before)]:
            b, a = before.get(pid, ""), after.get(pid, "")
            if b != a:
                out.append(Move(pid, b, a, pid in absent))
        order = {pos: i for i, pos in enumerate(POSITIONS)}
        return sorted(out, key=lambda m: order.get(m.after or m.before, 99))

    def cost(self, weighted: bool = True) -> dict[str, float] | None:
        """缺陣代價（每場）：進攻只計 a × value_per_pa；守備偏好分另列。無解時為 None。"""
        if not (self.healthy.feasible and self.outage.feasible):
            return None
        pick = (lambda p: p.weighted) if weighted else (lambda p: p.pure)  # noqa: E731
        h, o = pick(self.healthy).best, pick(self.outage).best
        return {
            "batting_healthy": h.batting,
            "batting_outage": o.batting,
            "batting_loss": h.batting - o.batting,
            "preference_healthy": h.defense_preference,
            "preference_outage": o.defense_preference,
        }

    def flips(self, position: str, high: float | None = None) -> coach.FlipResult:
        """缺陣後，只改 `position` 的權重時推薦何時改變。"""
        high = 2 * self.scenario.scale.weights["defense"] if high is None else high
        if high <= 0:
            raise ValueError("重守備權重為 0，沒有可掃描的範圍")
        inp = self.inputs
        return coach.flip_intervals(
            self.outage.feasibility,
            inp.roster,
            inp.value_per_pa,
            inp.a,
            self.scenario.weights,
            inp.defense,
            position,
            high=high,
        )


def _plan(inputs: Inputs, elig: pd.DataFrame, allowed, scenario, unavailable) -> Plan:
    # 缺陣的人不能固定先發：只保留仍可上場者的固定守位。
    off = set(unavailable)
    fixed = {pos: pid for pos, pid in scenario.fixed.items() if pid not in off}
    feas = sv.build_feasibility(
        inputs.roster, elig, unavailable=unavailable, fixed=fixed, coach_allowed=allowed
    )
    pure = sv.build_scores(inputs.roster, inputs.value_per_pa, inputs.a)
    weighted = sv.build_scores(
        inputs.roster,
        inputs.value_per_pa,
        inputs.a,
        weights=scenario.weights,
        defense=inputs.defense,
    )
    return Plan(feas, sv.solve(feas, pure), sv.solve(feas, weighted))


def run(inputs: Inputs, scenario: Scenario) -> Report:
    roster = inputs.roster
    _check_players(roster, scenario.unavailable, "不可用")
    _check_players(roster, scenario.absent, "缺陣")
    result = eligibility.build_eligibility(inputs.fielding, roster, inputs.rule, inputs.overrides)
    elig = result.matrix()
    starts = coach.starts_by_position(inputs.fielding, roster, inputs.rule.seasons)
    allowed = coach.coach_allowed(starts, scenario.min_starts)
    healthy = _plan(inputs, elig, allowed, scenario, scenario.unavailable)
    outage_off = tuple(dict.fromkeys((*scenario.unavailable, *scenario.absent)))
    outage = _plan(inputs, elig, allowed, scenario, outage_off)
    return Report(inputs, scenario, result, starts, healthy, outage)


def _check_players(roster: Iterable[str], chosen: Iterable[str], what: str) -> None:
    unknown = sorted(set(chosen) - set(roster))
    if unknown:
        raise ValueError(f"{what}名單有不在名單中的球員 {unknown}")
