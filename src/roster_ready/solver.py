"""單場九席指派求解器（#10）。

依 docs/architecture.md「目標函數」與「求解規格」：

1. `build_feasibility` 建立「守位 × 球員」的布林可行矩陣，四種排除原因（紀錄資格、可用性、
   固定先發、教練門檻 `min_starts`）分開記錄。
2. `build_scores` 算出每個配對的分數 `a × value_per_pa ＋ w_p × 守備分數`，單位都是每場得分；
   DH 的權重固定為 0。權重全為 0 即純打擊。
3. `solve` 先用二分圖最大匹配確認九席排得滿。排不滿時回報無解原因，不回傳任何分數；排得滿時，
   不可行配對的成本設為 `+inf`，用 SciPy `linear_sum_assignment` 求最佳解，再用 Murty 分割法
   依分數由高到低列出配置。
4. 次佳方案的定義（D13，採 Codex 在 #28 建議的 C）：`solve` 的列表以「上場九人」去重，
   每份名單只保留它分數最高的排法，所以第 2 名起一定換了人。同一批九人的其他守位排法由
   `arrangements` 另外列出。翻轉區間（#22）仍以完整守位配置計算，不受這個去重影響。

主分數不取整。完全同分時，結果由固定輸入順序決定（守位 C 到 DH、球員依 `player_id`），
可重現，但不保證是字典序最小的配置。首版不加「少移防、多經驗」等次級偏好（D13）。

數值約定：
- `linear_sum_assignment` 以一般浮點運算求解，回報的分數以 `math.fsum` 計算，兩者在近似同分時
  可能差幾個 ulp。比較時沿用 architecture.md 翻轉區間的 τ（`TOLERANCE`，每場 1e-9 分），
  分差在 τ 以內視為同分。
- 每個配對的分數限制在 ±`MAX_ABS_SCORE`（每場 10 分）以內；真實值遠小於此（例如 4.2 × 0.05 ≈
  0.2）。超出範圍多半是單位錯誤（例如把每 600 打席得分當成每打席），直接報錯。所有分數表在
  求解前都轉成 float64 並重新檢查（見 `_normalize`）。
- 在這個範圍內，名單的代表排法和該名單真正的最高分排法相差不超過 τ，列表分數在 τ 內非遞增。
  這不是嚴格證明：九席總分的加總誤差約為 15 × 10 × 2⁻⁵² ≈ 3e-14 的量級，LSA 內部的 reduced
  cost、potential 運算也只多出同量級的誤差，和 τ 相差約四個數量級；並以接近上限、刻意製造大量
  抵銷與近似同分的窮舉測試支持。範圍外的輸入不接受。
- 搜尋依各子問題回報的浮點分數排序，完全相等才依產生順序。結果不做事後排序，所以 `solve(k=j)`
  一定是 `solve(k=K)`（j < K）的前綴，最佳配置不隨 k 改變。
"""

from __future__ import annotations

import argparse
import heapq
import itertools
import math
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment
from scipy.sparse import csr_array
from scipy.sparse.csgraph import maximum_bipartite_matching

from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS

# 排除原因
ELIGIBILITY = "eligibility"  # 紀錄資格（含人工覆寫）不符
AVAILABILITY = "availability"  # 當天不可用（傷病、輪休等）
FIXED = "fixed"  # 固定先發：該守位已指定他人，或此人已固定在其他守位
MIN_STARTS = "min_starts"  # 未達教練門檻（#22）
REASONS: tuple[str, ...] = (ELIGIBILITY, AVAILABILITY, FIXED, MIN_STARTS)

# 分差在此以內視為同分（每場得分），與 architecture.md 翻轉區間的 τ 預設相同。
TOLERANCE = 1e-9
# 每個配對分數的絕對值上限（每場得分）。讓浮點誤差遠小於 TOLERANCE，也用來抓單位錯誤。
MAX_ABS_SCORE = 10.0
# 打擊與守備偏好兩個分量各自的絕對值上限。分量可以超過 MAX_ABS_SCORE 而相加後落在範圍內，
# 這裡只防加總溢位和明顯的單位錯誤。
MAX_ABS_COMPONENT = 1_000.0

# 無解類型
NO_CANDIDATE = "no_candidate"  # 該守位沒有任何可行人選
SHARED_SHORTAGE = "shared_shortage"  # 數個守位共用的可行人選不夠分


@dataclass(frozen=True)
class Feasibility:
    """可行矩陣與排除原因。

    - `matrix`：守位（C 到 DH）×球員（依 `player_id` 排序）的布林表。
    - `exclusions`：每個被排除的「球員 × 守位 × 原因」一列；同一配對可能有多個原因。
    """

    matrix: pd.DataFrame
    exclusions: pd.DataFrame

    @property
    def players(self) -> list[str]:
        return list(self.matrix.columns)

    def reasons(self, player_id: str, position: str) -> list[str]:
        e = self.exclusions
        hit = e[(e.player_id == player_id) & (e.position == position)]
        return hit["reason"].tolist()


@dataclass(frozen=True)
class Scores:
    """每個「守位 × 球員」配對的分數（每場得分），以及拆開的兩項。"""

    total: pd.DataFrame
    batting: pd.DataFrame
    defense_preference: pd.DataFrame


@dataclass(frozen=True)
class Lineup:
    """一套九席配置。`assignment` 依 C 到 DH 排列。"""

    assignment: dict[str, str]
    score: float
    batting: float
    defense_preference: float

    @property
    def players(self) -> frozenset[str]:
        return frozenset(self.assignment.values())

    def table(self, scores: Scores) -> pd.DataFrame:
        rows = [
            {
                "position": pos,
                "player_id": pid,
                "batting": scores.batting.at[pos, pid],
                "defense_preference": scores.defense_preference.at[pos, pid],
                "score": scores.total.at[pos, pid],
            }
            for pos, pid in self.assignment.items()
        ]
        return pd.DataFrame(rows)


@dataclass(frozen=True)
class Shortage:
    """一組無法同時排滿的守位。

    `missing` 是這組守位還缺幾人：`len(positions) - len(candidates)`。
    """

    kind: str
    positions: tuple[str, ...]
    candidates: tuple[str, ...]
    missing: int


@dataclass(frozen=True)
class Infeasibility:
    """無解說明。`coach_excluded` 列出受影響守位上「只因教練門檻」被排除的球員。"""

    shortages: tuple[Shortage, ...]
    coach_excluded: pd.DataFrame


@dataclass(frozen=True)
class SolveResult:
    """求解結果。

    - `lineups`：不同上場名單的最佳排法，依分數由高到低；第一套即最佳配置。
    - `complete`：是否已湊滿 k 份名單，或確認沒有其他名單。搜尋達 `max_searched` 仍未湊滿時為
      False：已列出的就是前幾名（在容差內），尚未找到的名單分數都不會更高；搜尋剛好在上限停下時，
      也可能其實已經沒有其他名單，只是還沒確認。
    - `searched`：搜尋過的完整配置數。
    - `k`：要求的名單份數。
    """

    feasibility: Feasibility
    scores: Scores
    lineups: tuple[Lineup, ...]
    infeasibility: Infeasibility | None
    complete: bool = True
    searched: int = 0
    k: int = 1

    @property
    def feasible(self) -> bool:
        return self.infeasibility is None

    @property
    def best(self) -> Lineup:
        if not self.feasible:
            raise ValueError("無解，沒有最佳配置")
        return self.lineups[0]


# --- 可行矩陣 ---


def _player_order(players: Iterable[str]) -> list[str]:
    players = list(players)
    if not players:
        raise ValueError("名單是空的")
    if any(not isinstance(p, str) or not p for p in players):
        raise ValueError("player_id 必須是非空字串")
    if len(set(players)) != len(players):
        raise ValueError("名單中有重複的 player_id")
    return sorted(players)


def _bool_table(table: pd.DataFrame, players: list[str], name: str, *, fill_dh: bool) -> np.ndarray:
    """把「球員 × 守位」的布林表依標籤對齊成 守位 × 球員 陣列。"""
    missing_players = sorted(set(players) - set(table.index))
    if missing_players:
        raise ValueError(f"{name} 缺少球員 {missing_players}")
    columns = list(POSITIONS)
    if fill_dh and "DH" not in table.columns:
        table = table.assign(DH=True)
    missing_positions = [p for p in columns if p not in table.columns]
    if missing_positions:
        raise ValueError(f"{name} 缺少守位 {missing_positions}")
    aligned = table.loc[players, columns]
    if aligned.isna().any().any():
        raise ValueError(f"{name} 有空值")
    values = aligned.to_numpy()
    if values.dtype != bool:
        raise ValueError(f"{name} 必須是布林值")
    return values.T.copy()


def build_feasibility(
    players: Iterable[str],
    eligible: pd.DataFrame,
    *,
    unavailable: Iterable[str] = (),
    fixed: Mapping[str, str] | None = None,
    coach_allowed: pd.DataFrame | None = None,
) -> Feasibility:
    """建立可行矩陣。

    - `eligible`：球員 × 九席的紀錄資格（`EligibilityResult.matrix()`），依標籤對齊。
    - `unavailable`：當天不可用的球員。
    - `fixed`：固定先發，`{守位: player_id}`。該守位只能是此人，此人也只能在該守位。
    - `coach_allowed`：球員 × 守位，是否達到教練門檻 `min_starts`（#22）；省略表示不設門檻，
      缺 DH 欄時 DH 視為無門檻。
    """
    order = _player_order(players)
    unavailable = set(unavailable)
    unknown = sorted(unavailable - set(order))
    if unknown:
        raise ValueError(f"不可用名單有不在名單中的球員 {unknown}")
    fixed = dict(fixed or {})
    bad_positions = sorted(set(fixed) - set(POSITIONS))
    if bad_positions:
        raise ValueError(f"固定先發有不合法的守位 {bad_positions}")
    unknown = sorted(set(fixed.values()) - set(order))
    if unknown:
        raise ValueError(f"固定先發有不在名單中的球員 {unknown}")
    if len(set(fixed.values())) != len(fixed):
        raise ValueError("同一位球員不能固定在兩個守位")

    shape = (len(POSITIONS), len(order))
    masks = {
        ELIGIBILITY: ~_bool_table(eligible, order, "eligible", fill_dh=False),
        AVAILABILITY: np.zeros(shape, dtype=bool),
        FIXED: np.zeros(shape, dtype=bool),
        MIN_STARTS: np.zeros(shape, dtype=bool),
    }
    col = {pid: j for j, pid in enumerate(order)}
    row = {pos: i for i, pos in enumerate(POSITIONS)}
    for pid in unavailable:
        masks[AVAILABILITY][:, col[pid]] = True
    for pos, pid in fixed.items():
        i, j = row[pos], col[pid]
        masks[FIXED][i, :] = True
        masks[FIXED][:, j] = True
        masks[FIXED][i, j] = False
    if coach_allowed is not None:
        masks[MIN_STARTS] = ~_bool_table(coach_allowed, order, "coach_allowed", fill_dh=True)

    excluded = np.zeros(shape, dtype=bool)
    rows = []
    for reason in REASONS:
        excluded |= masks[reason]
        for i, j in zip(*np.nonzero(masks[reason]), strict=True):
            rows.append((order[j], POSITIONS[i], reason))
    exclusions = pd.DataFrame(rows, columns=["player_id", "position", "reason"])
    exclusions["reason"] = pd.Categorical(exclusions["reason"], categories=REASONS, ordered=True)
    exclusions = exclusions.sort_values(["position", "player_id", "reason"], key=_position_key)
    matrix = pd.DataFrame(~excluded, index=list(POSITIONS), columns=order)
    return Feasibility(matrix=matrix, exclusions=exclusions.reset_index(drop=True))


def _position_key(series: pd.Series) -> pd.Series:
    if series.name == "position":
        return series.map({pos: i for i, pos in enumerate(POSITIONS)})
    return series


# --- 分數 ---


def _finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, np.number)):
        raise ValueError(f"{name} 必須是數字，收到 {value!r}")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} 必須是有限數，收到 {value!r}")
    return value


def build_scores(
    players: Iterable[str],
    value_per_pa: Mapping[str, float] | pd.Series,
    a: float,
    *,
    weights: Mapping[str, float] | None = None,
    defense: pd.DataFrame | None = None,
) -> Scores:
    """每個配對的分數 `a × value_per_pa ＋ w_p × 守備分數`（每場得分）。

    - `value_per_pa`：每打席得分、相對聯盟平均（D1）。名單中每位球員都要有，不補造預測。
    - `a`：每個棒次每場的平均打席數，九席共用。
    - `weights`：八個守位的 `w_p`（每場得分／每 1 標準差），省略的守位為 0；DH 不得設定。
    - `defense`：球員 × 守位的守備信任分數。權重非 0 的守位，每位球員都要有值。
    """
    order = _player_order(players)
    a = _finite(a, "a")
    if a <= 0:
        raise ValueError(f"a 必須大於 0，收到 {a}")
    vpa = pd.Series(value_per_pa, dtype=object)
    missing = sorted(set(order) - set(vpa.index))
    if missing:
        raise ValueError(f"value_per_pa 缺少球員 {missing}；未知球員不補造預測")
    vpa = np.array([_finite(vpa[pid], f"{pid} 的 value_per_pa") for pid in order])

    weights = dict(weights or {})
    bad = sorted(set(weights) - set(FIELD_POSITIONS))
    if bad:
        raise ValueError(f"權重只能設定八個守位（DH 固定為 0），收到 {bad}")
    w = np.zeros(len(POSITIONS))
    for pos, value in weights.items():
        value = _finite(value, f"{pos} 的權重")
        if value < 0:
            raise ValueError(f"{pos} 的權重不可為負，收到 {value}")
        w[POSITIONS.index(pos)] = value

    d = np.zeros((len(POSITIONS), len(order)))
    for i, pos in enumerate(POSITIONS):
        if w[i] == 0:
            continue
        if defense is None or pos not in defense.columns:
            raise ValueError(f"{pos} 的權重不是 0，需要守備分數")
        lacking = sorted(set(order) - set(defense.index))
        if lacking:
            raise ValueError(f"守備分數缺少球員 {lacking}")
        for j, pid in enumerate(order):
            d[i, j] = _finite(defense.at[pid, pos], f"{pid} {pos} 的守備分數")

    with np.errstate(over="ignore", invalid="ignore"):
        batting = np.tile(a * vpa, (len(POSITIONS), 1))
        preference = w[:, None] * d
        total = batting + preference
    if not np.isfinite(total).all():
        raise ValueError(
            "輸入數值過大，計算後的分數溢位；請確認 a、value_per_pa、權重與守備分數的單位"
        )
    _check_range(total)
    frame = lambda values: pd.DataFrame(values, index=list(POSITIONS), columns=order)  # noqa: E731
    return Scores(
        total=frame(total),
        batting=frame(batting),
        defense_preference=frame(preference),
    )


# --- 求解 ---


def _matching(mask: np.ndarray) -> np.ndarray:
    """守位（列）對球員（欄）的最大匹配；未匹配為 -1。"""
    return maximum_bipartite_matching(csr_array(mask.astype(np.int8)), perm_type="column")


def _diagnose(feasibility: Feasibility) -> Infeasibility:
    mask = feasibility.matrix.to_numpy()
    players = feasibility.players
    shortages: list[Shortage] = []
    empty = ~mask.any(axis=1)
    for i in np.flatnonzero(empty):
        shortages.append(Shortage(NO_CANDIDATE, (POSITIONS[i],), (), 1))

    rest = mask.copy()
    rest[empty, :] = False
    match = _matching(rest)
    owner = {int(j): i for i, j in enumerate(match) if j >= 0}
    groups: list[tuple[set[int], set[int]]] = []
    for start in np.flatnonzero((match < 0) & ~empty):
        # 從未匹配守位沿交錯路徑走：可達守位 S 的可行人選 T 都已被 S 內其他守位佔用，|T| < |S|。
        seen_pos, seen_player, queue = {int(start)}, set(), [int(start)]
        while queue:
            i = queue.pop()
            for j in np.flatnonzero(rest[i]):
                if j in seen_player:
                    continue
                seen_player.add(int(j))
                k = owner[int(j)]
                if k not in seen_pos:
                    seen_pos.add(k)
                    queue.append(k)
        # 新的樹可能同時連到好幾個既有群組，全部併成一組。既有群組的守位彼此不相交，
        # 所以只會併到和這棵樹相交的群組，一輪就夠。
        kept = []
        for group_pos, group_player in groups:
            if group_pos & seen_pos:
                seen_pos |= group_pos
                seen_player |= group_player
            else:
                kept.append((group_pos, group_player))
        groups = [*kept, (seen_pos, seen_player)]
    for pos_idx, player_idx in groups:
        shortages.append(
            Shortage(
                SHARED_SHORTAGE,
                tuple(POSITIONS[i] for i in sorted(pos_idx)),
                tuple(players[j] for j in sorted(player_idx)),
                len(pos_idx) - len(player_idx),
            )
        )
    shortages.sort(key=lambda s: POSITIONS.index(s.positions[0]))

    affected = {pos for s in shortages for pos in s.positions}
    e = feasibility.exclusions
    only_coach = (
        e[e.position.isin(affected)]
        .groupby(["player_id", "position"], observed=True)["reason"]
        .agg(lambda r: set(r) == {MIN_STARTS})
    )
    coach = only_coach[only_coach].reset_index()[["player_id", "position"]]
    return Infeasibility(shortages=tuple(shortages), coach_excluded=coach)


def _assign(cost: np.ndarray) -> np.ndarray | None:
    """回傳每個守位指派的球員欄號；排不滿九席時回傳 None。"""
    finite = np.isfinite(cost)
    if (_matching(finite) < 0).any():
        return None
    rows, cols = linear_sum_assignment(cost)
    if len(rows) != cost.shape[0] or not finite[rows, cols].all():
        return None
    out = np.empty(cost.shape[0], dtype=int)
    out[rows] = cols
    return out


def _lineup(cols: np.ndarray, scores: Scores) -> Lineup:
    total, batting, pref = (
        s.to_numpy() for s in (scores.total, scores.batting, scores.defense_preference)
    )
    idx = np.arange(len(POSITIONS))
    players = scores.total.columns
    return Lineup(
        assignment={POSITIONS[i]: players[cols[i]] for i in idx},
        score=math.fsum(total[idx, cols]),
        batting=math.fsum(batting[idx, cols]),
        defense_preference=math.fsum(pref[idx, cols]),
    )


def _check_range(total: np.ndarray) -> None:
    worst = float(np.abs(total).max())
    if worst > MAX_ABS_SCORE:
        raise ValueError(
            f"配對分數的絕對值最大為 {worst:g}，超過每場 {MAX_ABS_SCORE:g} 分的上限；"
            "請確認 a、value_per_pa、權重與守備分數的單位"
        )


def _is_real_dtype(dtype: object) -> bool:
    types = pd.api.types
    return (
        types.is_numeric_dtype(dtype)
        and not types.is_bool_dtype(dtype)
        and not types.is_complex_dtype(dtype)
    )


def _normalize(feasibility: Feasibility, scores: Scores) -> Scores:
    """檢查 `Scores` 的三張表，回傳轉成 float64 的副本，之後的計算一律用這份。

    `Scores` 也可能不是由 `build_scores` 產生，所以這裡把所有假設重新驗一次：三張表的守位與
    球員順序都和可行矩陣一致；欄位型別必須是整數或浮點（不接受 bool、complex、object，避免
    True 或數字字串被默默轉成數字、虛部被丟掉）；轉成 float64 後都是有限數（避免無號整數取負時
    溢位）；分量的絕對值不超過 `MAX_ABS_COMPONENT`，加總不會溢位；`total` 在
    ±`MAX_ABS_SCORE` 以內，且等於兩個分量相加（容差 τ）。
    """
    tables = {}
    for name in ("total", "batting", "defense_preference"):
        frame = getattr(scores, name)
        if list(frame.index) != list(POSITIONS) or list(frame.columns) != feasibility.players:
            raise ValueError(f"分數 {name} 的守位或球員順序和可行矩陣不一致")
        if not all(_is_real_dtype(t) for t in frame.dtypes):
            kinds = sorted({str(t) for t in frame.dtypes if not _is_real_dtype(t)})
            raise ValueError(f"分數 {name} 必須是實數型別（整數或浮點），不接受 {kinds}")
        try:
            values = frame.to_numpy(dtype=np.float64)
        except (TypeError, ValueError) as err:
            raise ValueError(f"分數 {name} 必須是數字") from err
        if not np.isfinite(values).all():
            raise ValueError(f"分數 {name} 必須全部是有限數")
        tables[name] = values
    for name in ("batting", "defense_preference"):
        worst = float(np.abs(tables[name]).max())
        if worst > MAX_ABS_COMPONENT:
            raise ValueError(
                f"分數 {name} 的絕對值最大為 {worst:g}，超過 {MAX_ABS_COMPONENT:g} 的上限"
            )
    _check_range(tables["total"])
    mismatch = np.abs(tables["total"] - (tables["batting"] + tables["defense_preference"]))
    if float(mismatch.max()) > TOLERANCE:
        raise ValueError("分數 total 必須等於 batting + defense_preference")
    frame = lambda values: pd.DataFrame(values, index=list(POSITIONS), columns=feasibility.players)  # noqa: E731
    return Scores(*(frame(tables[n]) for n in ("total", "batting", "defense_preference")))


def _check_k(k: int, name: str = "k") -> None:
    if isinstance(k, bool) or not isinstance(k, int) or k < 1:
        raise ValueError(f"{name} 必須是 ≥ 1 的整數，收到 {k!r}")


def _ranked(mask: np.ndarray, scores: Scores) -> Iterator[np.ndarray]:
    """Murty 分割：依完整配置分數由高到低逐一產生配置（每個守位指派的球員欄號）。

    每個子問題 = 必選配對 + 禁止配對。同分依產生順序，結果可重現。子問題在下一個配置被
    取用時才展開，所以只取第一套時不做多餘的求解。
    """
    base = np.where(mask, -scores.total.to_numpy(), np.inf)
    heap: list[tuple[float, int, np.ndarray, dict[int, int], frozenset[tuple[int, int]]]] = []
    counter = itertools.count()

    def push(forced: dict[int, int], forbidden: frozenset[tuple[int, int]]) -> None:
        cost = base.copy()
        for i, j in forbidden:
            cost[i, j] = np.inf
        for i, j in forced.items():
            keep = cost[i, j]
            cost[i, :] = np.inf
            cost[:, j] = np.inf
            cost[i, j] = keep
        cols = _assign(cost)
        if cols is not None:
            score = _lineup(cols, scores).score
            heapq.heappush(heap, (-score, next(counter), cols, forced, forbidden))

    push({}, frozenset())
    while heap:
        _, _, cols, forced, forbidden = heapq.heappop(heap)
        yield cols
        fixed_so_far = dict(forced)
        for i in range(len(POSITIONS)):
            if i in forced:
                continue
            push(dict(fixed_so_far), forbidden | {(i, int(cols[i]))})
            fixed_so_far[i] = int(cols[i])


def solve(
    feasibility: Feasibility, scores: Scores, *, k: int = 1, max_searched: int = 20_000
) -> SolveResult:
    """列出分數最高的 k 份不同上場名單，每份附它分數最高的守位排法。

    依完整配置分數由高到低搜尋，第一次遇到的九人名單就是該名單的最高分排法；同一批人的
    其他排法跳過（改用 `arrangements` 查看）。搜尋超過 `max_searched` 套完整配置仍沒湊滿 k 份
    名單時停止，並把 `complete` 設為 False，不冒充完整的前 k 名。

    無解時 `lineups` 為空，只回傳 `infeasibility`，不回傳分數。
    """
    _check_k(k)
    _check_k(max_searched, "max_searched")
    scores = _normalize(feasibility, scores)
    mask = feasibility.matrix.to_numpy()
    if (_matching(mask) < 0).any():
        return SolveResult(feasibility, scores, (), _diagnose(feasibility), k=k)

    lineups: list[Lineup] = []
    seen: set[frozenset[str]] = set()
    searched, complete = 0, True
    for cols in _ranked(mask, scores):
        searched += 1
        lineup = _lineup(cols, scores)
        if lineup.players not in seen:
            seen.add(lineup.players)
            lineups.append(lineup)
        if len(lineups) == k:
            break
        if searched >= max_searched:
            complete = False
            break
    if not lineups:
        # 匹配已確認排得滿、分數也都有限，走到這裡代表求解器本身出錯，不可回報成「可行但沒有配置」。
        raise RuntimeError("可行矩陣排得滿，但求解器沒有回傳配置")
    # 不做事後排序：近似同分（差距 ≤ TOLERANCE）依搜尋順序排列，solve(k) 才會是 solve(K) 的前綴。
    return SolveResult(feasibility, scores, tuple(lineups), None, complete, searched, k)


def arrangements(
    feasibility: Feasibility, scores: Scores, players: Iterable[str], *, k: int = 5
) -> tuple[Lineup, ...]:
    """同一批九人的守位排法，依分數由高到低，至多 k 套。

    第一套的分數和該名單在 `solve` 中的分數相差不超過 `TOLERANCE`；同分時第一套不一定和 `solve`
    選出的排法相同（兩者在不同的子問題上求解），呈現時以 `solve` 的排法為準，其餘列為「其他排法」。
    """
    _check_k(k)
    scores = _normalize(feasibility, scores)
    players = set(players)
    if len(players) != len(POSITIONS):
        raise ValueError(f"上場名單必須剛好 {len(POSITIONS)} 人，收到 {len(players)} 人")
    unknown = sorted(players - set(feasibility.players))
    if unknown:
        raise ValueError(f"上場名單有不在可行矩陣中的球員 {unknown}")
    mask = feasibility.matrix.to_numpy() & feasibility.matrix.columns.isin(players)[None, :]
    if (_matching(mask) < 0).any():
        raise ValueError("這九人無法排滿九席")
    return tuple(_lineup(cols, scores) for cols in itertools.islice(_ranked(mask, scores), k))


# --- 終端機示範 ---


def _gap_note(reference: Lineup, other: Lineup, prefix: str = "") -> str:
    """和參考配置比較的文字。|差距| ≤ τ 才算同分；反向超過 τ 照實寫「多」，不掩蓋精度問題。"""
    gap = reference.score - other.score
    if abs(gap) <= TOLERANCE:
        return "與最佳同分" if prefix else "同分"
    return f"{prefix}{'少' if gap > 0 else '多'} {abs(gap):.4f}"


def format_result(
    result: SolveResult,
    names: Mapping[str, str] | None = None,
    same_players: Iterable[Lineup] = (),
) -> str:
    """終端機輸出。`same_players` 是最佳名單的其他排法（`arrangements` 的結果，含最佳排法）。"""
    names = names or {}
    label = lambda pid: f"{pid} {names.get(pid, '')}".rstrip()  # noqa: E731
    if not result.feasible:
        lines = ["無解：九席排不滿。"]
        for s in result.infeasibility.shortages:
            if s.kind == NO_CANDIDATE:
                lines.append(f"- {s.positions[0]}：沒有任何可行人選")
            else:
                who = "、".join(label(p) for p in s.candidates) or "（無）"
                lines.append(f"- {'、'.join(s.positions)}：可行人選只有 {who}，還缺 {s.missing} 人")
        coach = result.infeasibility.coach_excluded
        if not coach.empty:
            lines.append("受影響守位上只因教練門檻被排除：")
            lines += [f"- {r.position}：{label(r.player_id)}" for r in coach.itertuples()]
        return "\n".join(lines)

    best = result.best
    lines = []
    for rank, lineup in enumerate(result.lineups, start=1):
        head = "最佳配置" if rank == 1 else f"第 {rank} 名（{_gap_note(best, lineup, '比最佳')}）"
        lines.append(f"{head}　每場 {lineup.score:+.4f} 分")
        if rank > 1:
            entered = "、".join(label(p) for p in sorted(lineup.players - best.players))
            left = "、".join(label(p) for p in sorted(best.players - lineup.players))
            lines.append(f"換入 {entered}；換出 {left}")
        table = lineup.table(result.scores)
        table["player"] = table["player_id"].map(label)
        lines.append(
            table[["position", "player", "batting", "defense_preference", "score"]].to_string(
                index=False, float_format=lambda x: f"{x:+.4f}"
            )
        )
        lines.append("")
        if rank == 1:
            others = [lu for lu in same_players if lu.assignment != best.assignment]
            if others:
                lines.append("同一批人的其他守位排法：")
                for lu in others:
                    moved = [
                        f"{pos} {label(pid)}"
                        for pos, pid in lu.assignment.items()
                        if best.assignment[pos] != pid
                    ]
                    lines.append(f"- {'、'.join(moved)}（{_gap_note(best, lu)}）")
                lines.append("")
    if not result.complete:
        lines.append(
            f"⚠ 搜尋了 {result.searched} 套配置，只找到 {len(result.lineups)} 份名單"
            f"（要求 {result.k} 份）；以上就是前幾名，但可能還有分數較低、未列出的名單。"
        )
    return "\n".join(lines).rstrip()


def main(argv: list[str] | None = None) -> None:
    from roster_ready import eligibility, fake_data

    parser = argparse.ArgumentParser(description="單場九席指派（#10），目前使用假資料")
    parser.add_argument("--config", type=Path, default=Path("config/eligibility.toml"))
    parser.add_argument("--unavailable", nargs="*", default=[], help="當天不可用的 player_id")
    parser.add_argument("--fixed", nargs="*", default=[], help="固定先發，格式 POS=player_id")
    parser.add_argument("--a", type=float, default=fake_data.FAKE_PA_PER_GAME)
    parser.add_argument("-k", type=int, default=3, help="列出幾份不同的上場名單")
    args = parser.parse_args(argv)

    fixed = dict(item.split("=", 1) for item in args.fixed)
    roster = fake_data.fake_roster()["player_id"]
    rule = eligibility.load_rule(args.config)
    elig = eligibility.build_eligibility(fake_data.fake_fielding(), roster, rule).matrix()
    feas = build_feasibility(roster, elig, unavailable=args.unavailable, fixed=fixed)
    scores = build_scores(roster, fake_data.fake_value_per_pa(), args.a)
    names = dict(fake_data.fake_players().itertuples(index=False))
    print(f"（使用假資料；純打擊，a = {args.a}）")
    if args.unavailable:
        print("缺陣：" + "、".join(f"{p} {names.get(p, '')}" for p in args.unavailable))
    result = solve(feas, scores, k=args.k)
    same = arrangements(feas, scores, result.best.players, k=3) if result.feasible else ()
    print(format_result(result, names, same))


if __name__ == "__main__":
    main()
