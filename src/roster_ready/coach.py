"""教練設定、先發場次門檻、純打擊／加權並列與翻轉區間（#22）。

依 docs/architecture.md「教練設定」：

- 教練對每個守位選重打擊、平衡或重守備（`LEVELS`），背後依等級換算表（D8）換成權重 `w_p`。
  範例設定放在 `config/coach_settings/`，換算表在 `config/coach_levels.toml`；兩者都只是範例，
  畫面標示「範例」，不是建議值。
- 先發場次門檻 `min_starts`（D11）是硬限制，與紀錄資格分開記錄；造成無解時照樣回報，不自動放寬。
- 翻轉區間：固定其他設定，只改一個守位的 `w_p`，用分數直線交點遞迴找出推薦改變的權重。
  每套固定配置的分數是 `w_p` 的一次函數，最佳分數是這些直線的上包絡（凸、分段線性）。

權重不影響可行性：可行矩陣只由資格、可用性、固定先發與門檻決定，所以同一份可行矩陣在任何權重下
可行性相同，無解時翻轉區間不求解。
"""

from __future__ import annotations

import argparse
import math
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS, validate_fielding

LEVELS: tuple[str, ...] = ("offense", "balanced", "defense")  # 資料交接約定 3.8
LEVEL_LABELS: dict[str, str] = {"offense": "重打擊", "balanced": "平衡", "defense": "重守備"}


# --- 設定 ---


@dataclass(frozen=True)
class LevelScale:
    """等級換算表（D8）：每個等級對應的權重，單位為每場得分／每 1 標準差守備分數。"""

    weights: Mapping[str, float]
    is_example: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.is_example, bool):
            raise ValueError(f"is_example 必須是 true 或 false，收到 {self.is_example!r}")
        if set(self.weights) != set(LEVELS):
            raise ValueError(f"等級換算表必須剛好設定 {LEVELS}，收到 {sorted(self.weights)}")
        for level, value in self.weights.items():
            value = sv._finite(value, f"{level} 的權重")
            if value < 0:
                raise ValueError(f"{level} 的權重不可為負，收到 {value}")
        if not self.weights["offense"] <= self.weights["balanced"] <= self.weights["defense"]:
            raise ValueError("等級權重須滿足 重打擊 ≤ 平衡 ≤ 重守備")


@dataclass(frozen=True)
class CoachSettings:
    """一組教練設定（資料交接約定 3.8 `coach_settings`）。

    - `level`：八個守位各自的等級；DH 沒有守備，不設定。
    - `min_starts`：守位 → 先發場次門檻；省略的守位不設門檻。
    """

    setting_id: str
    level: Mapping[str, str]
    min_starts: Mapping[str, int] = field(default_factory=dict)
    is_example: bool = True
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.setting_id, str) or not self.setting_id:
            raise ValueError(f"setting_id 必須是非空字串，收到 {self.setting_id!r}")
        # is_example 決定畫面是否標示「範例」，不接受字串 "false" 之類的值被當成真。
        if not isinstance(self.is_example, bool):
            raise ValueError(f"is_example 必須是 true 或 false，收到 {self.is_example!r}")
        if not isinstance(self.note, str):
            raise ValueError(f"note 必須是字串，收到 {self.note!r}")
        if set(self.level) != set(FIELD_POSITIONS):
            missing = sorted(set(FIELD_POSITIONS) - set(self.level))
            extra = sorted(set(self.level) - set(FIELD_POSITIONS))
            raise ValueError(f"八個守位的等級都要設定；缺少 {missing}，多出 {extra}")
        bad = {pos: lv for pos, lv in self.level.items() if lv not in LEVELS}
        if bad:
            raise ValueError(f"等級必須是 {LEVELS} 之一，收到 {bad}")
        _check_min_starts(self.min_starts)

    def weights(self, scale: LevelScale) -> dict[str, float]:
        return {pos: float(scale.weights[self.level[pos]]) for pos in FIELD_POSITIONS}


def _check_min_starts(min_starts: Mapping[str, int]) -> None:
    extra = sorted(set(min_starts) - set(FIELD_POSITIONS))
    if extra:
        raise ValueError(f"門檻只能設定八個守位（DH 不設），收到 {extra}")
    for pos, value in min_starts.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{pos} 的 min_starts 必須是 ≥ 1 的整數，收到 {value!r}")


def load_level_scale(path: Path) -> LevelScale:
    with path.open("rb") as f:
        raw = tomllib.load(f)
    return LevelScale(weights=dict(raw["weights"]), is_example=raw.get("is_example", True))


def load_settings(path: Path) -> CoachSettings:
    with path.open("rb") as f:
        raw = tomllib.load(f)
    setting_id = raw["setting_id"]
    if setting_id != path.stem:
        raise ValueError(f"{path} 的 setting_id 必須和檔名相同，收到 {setting_id!r}")
    return CoachSettings(
        setting_id=setting_id,
        level=dict(raw["level"]),
        min_starts=dict(raw.get("min_starts", {})),
        is_example=raw.get("is_example", True),
        note=raw.get("note", ""),
    )


def load_all_settings(directory: Path) -> dict[str, CoachSettings]:
    return {p.stem: load_settings(p) for p in sorted(directory.glob("*.toml"))}


# --- 先發場次門檻 ---


def starts_by_position(
    fielding: pd.DataFrame, players: Iterable[str], seasons: Iterable[int] | None = None
) -> pd.DataFrame:
    """球員 × 八守位的累計先發場次（跨隊、跨季加總，沒有紀錄為 0）。

    累計哪些球季屬 D11，由呼叫端指定；省略表示用 fielding 中的所有球季。
    """
    players = list(players)
    used = validate_fielding(fielding)
    if seasons is not None:
        seasons = list(seasons)
        if not seasons:
            raise ValueError("seasons 不可為空；要用全部球季請省略")
        used = used[used["season"].isin(seasons)]
    table = used.pivot_table(
        index="player_id", columns="position", values="starts", aggfunc="sum", fill_value=0
    )
    return table.reindex(index=players, columns=list(FIELD_POSITIONS), fill_value=0).astype(int)


def coach_allowed(starts: pd.DataFrame, min_starts: Mapping[str, int]) -> pd.DataFrame:
    """球員 × 九席是否達到門檻；未設門檻的守位與 DH 全為 True。給 `build_feasibility` 的
    `coach_allowed` 用。門檻對所有人適用，包含靠人工覆寫取得資格的球員（D11 待確認）。"""
    _check_min_starts(min_starts)
    allowed = pd.DataFrame(True, index=starts.index, columns=list(POSITIONS))
    for pos, threshold in min_starts.items():
        allowed[pos] = starts[pos] >= threshold
    return allowed


# --- 並列比較 ---


@dataclass(frozen=True)
class Comparison:
    """兩套配置的差異：`changed` 為 (守位, 甲方球員, 乙方球員)，依 C 到 DH。"""

    changed: tuple[tuple[str, str, str], ...]
    only_first: tuple[str, ...]
    only_second: tuple[str, ...]

    @property
    def same(self) -> bool:
        return not self.changed


def compare(first: sv.Lineup, second: sv.Lineup) -> Comparison:
    changed = tuple(
        (pos, first.assignment[pos], second.assignment[pos])
        for pos in POSITIONS
        if first.assignment[pos] != second.assignment[pos]
    )
    return Comparison(
        changed=changed,
        only_first=tuple(sorted(first.players - second.players)),
        only_second=tuple(sorted(second.players - first.players)),
    )


# --- 翻轉區間 ---


@dataclass(frozen=True)
class Line:
    """一套配置的分數直線：在權重 w 時分數為 `intercept + w × slope`。"""

    lineup: sv.Lineup
    slope: float
    intercept: float

    def at(self, w: float) -> float:
        return self.intercept + w * self.slope


@dataclass(frozen=True)
class Segment:
    """權重落在 [start, end] 時推薦 `lineup`；`ties` 是整段同分（直線重合）的其他配置。"""

    start: float
    end: float
    lineup: sv.Lineup
    ties: tuple[sv.Lineup, ...] = ()


@dataclass(frozen=True)
class PointTie:
    """只在權重 `w` 這一點和推薦同分的配置（斜率不同，不另成區間）。"""

    w: float
    lineup: sv.Lineup


@dataclass(frozen=True)
class FlipResult:
    """一個守位的翻轉區間。

    `segments` 依權重排序、彼此相接；相鄰兩段的接點就是翻轉點（`flips`）。只列出差距超過 τ 的
    翻轉：差距在 τ 以內的配置可能併入相鄰區間，在該區間內比報告的推薦每場最多高 τ 分。
    無解時 `infeasibility` 不為 None、`segments` 為空。
    """

    position: str
    low: float
    high: float
    segments: tuple[Segment, ...]
    point_ties: tuple[PointTie, ...]
    infeasibility: sv.Infeasibility | None = None
    solves: int = 0

    @property
    def flips(self) -> tuple[float, ...]:
        return tuple(s.end for s in self.segments[:-1])

    @property
    def unchanged(self) -> bool:
        return len(self.segments) == 1


def _line(lineup: sv.Lineup, scores: sv.Scores, position: str, defense: pd.DataFrame) -> Line:
    pid = lineup.assignment[position]
    slope = float(defense.at[pid, position])
    rest = [
        scores.batting.at[pos, p] + (scores.defense_preference.at[pos, p] if pos != position else 0)
        for pos, p in lineup.assignment.items()
    ]
    return Line(lineup, slope, math.fsum(rest))


def _same(x: Line, y: Line) -> bool:
    return x.lineup.assignment == y.lineup.assignment


def _parallel(x: Line, y: Line, span: float) -> bool:
    """兩線在掃描範圍內的差距變化不超過 τ，視為平行（整段同分或整段一高一低）。"""
    return abs(x.slope - y.slope) * span <= sv.TOLERANCE


def flip_intervals(
    feasibility: sv.Feasibility,
    players: Iterable[str],
    value_per_pa: Mapping[str, float] | pd.Series,
    a: float,
    weights: Mapping[str, float],
    defense: pd.DataFrame,
    position: str,
    *,
    high: float,
    low: float = 0.0,
    max_solves: int = 200,
) -> FlipResult:
    """只改 `position` 的權重，在 [low, high] 內找出推薦改變的權重（architecture.md「教練設定」）。

    其他守位的權重、名單、可行矩陣都固定；只重新求解，不重跑模型。
    """
    if position not in FIELD_POSITIONS:
        raise ValueError(f"只能對八個守位求翻轉區間，收到 {position!r}")
    low, high = sv._finite(low, "low"), sv._finite(high, "high")
    if not 0 <= low < high:
        raise ValueError(f"掃描範圍須滿足 0 ≤ low < high，收到 [{low}, {high}]")
    players = list(players)
    base = dict(weights)
    counter = {"n": 0}

    def best_at(w: float) -> Line | sv.SolveResult:
        counter["n"] += 1
        if counter["n"] > max_solves:
            raise RuntimeError(f"翻轉區間求解超過 {max_solves} 次，請確認輸入")
        scores = sv.build_scores(
            players, value_per_pa, a, weights={**base, position: w}, defense=defense
        )
        result = sv.solve(feasibility, scores)
        if not result.feasible:
            return result
        return _line(result.best, scores, position, defense)

    left = best_at(low)
    if isinstance(left, sv.SolveResult):
        return FlipResult(position, low, high, (), (), left.infeasibility, counter["n"])
    right = best_at(high)
    span = high - low
    segments: list[Segment] = []
    points: list[PointTie] = []

    def recurse(wl: float, lo: Line, wr: float, hi: Line) -> None:
        # 前提：lo 在 wl 最佳、hi 在 wr 最佳。
        if _same(lo, hi):
            segments.append(Segment(wl, wr, lo.lineup))
            return
        if lo.at(wr) >= hi.at(wr) - sv.TOLERANCE:  # lo 在右端也最佳
            if _parallel(lo, hi, span):
                segments.append(Segment(wl, wr, lo.lineup, (hi.lineup,)))
            else:
                segments.append(Segment(wl, wr, lo.lineup))
                points.append(PointTie(wr, hi.lineup))
            return
        if hi.at(wl) >= lo.at(wl) - sv.TOLERANCE:  # hi 在左端也最佳
            if _parallel(lo, hi, span):
                segments.append(Segment(wl, wr, hi.lineup, (lo.lineup,)))
            else:
                points.append(PointTie(wl, lo.lineup))
                segments.append(Segment(wl, wr, hi.lineup))
            return
        # 兩端各自嚴格較好（差距 > τ），凸性保證 hi 斜率較大，交點在 (wl, wr) 內。
        x = (lo.intercept - hi.intercept) / (hi.slope - lo.slope)
        x = min(max(x, wl), wr)
        mid = best_at(x)
        if mid.at(x) > max(lo.at(x), hi.at(x)) + sv.TOLERANCE and wl < x < wr:
            recurse(wl, lo, x, mid)
            recurse(x, mid, wr, hi)
            return
        segments.append(Segment(wl, x, lo.lineup))
        segments.append(Segment(x, wr, hi.lineup))
        if not (_same(mid, lo) or _same(mid, hi)):
            if _parallel(mid, lo, span):
                segments[-2] = Segment(wl, x, lo.lineup, (mid.lineup,))
            elif _parallel(mid, hi, span):
                segments[-1] = Segment(x, wr, hi.lineup, (mid.lineup,))
            else:
                points.append(PointTie(x, mid.lineup))

    recurse(low, left, high, right)
    return FlipResult(position, low, high, *_tidy(segments, points), solves=counter["n"])


def _tidy(
    segments: list[Segment], points: list[PointTie]
) -> tuple[tuple[Segment, ...], tuple[PointTie, ...]]:
    """去掉長度為 0 的段（轉成點上同分）、合併相鄰的同一配置、去除重複。"""
    kept: list[Segment] = []
    for seg in segments:
        if seg.end <= seg.start:
            points.append(PointTie(seg.start, seg.lineup))
            continue
        if kept and kept[-1].lineup.assignment == seg.lineup.assignment:
            prev = kept.pop()
            ties = _unique((*prev.ties, *seg.ties))
            seg = Segment(prev.start, seg.end, prev.lineup, ties)
        kept.append(seg)
    seen: set[tuple[float, tuple]] = set()
    unique_points = []
    for p in sorted(points, key=lambda p: p.w):
        key = (p.w, tuple(p.lineup.assignment.items()))
        if key in seen:
            continue
        # 和某段推薦相同的配置在該點本來就最佳，不另列。
        if any(
            s.start <= p.w <= s.end and s.lineup.assignment == p.lineup.assignment for s in kept
        ):
            continue
        seen.add(key)
        unique_points.append(p)
    return tuple(kept), tuple(unique_points)


def _unique(lineups: Iterable[sv.Lineup]) -> tuple[sv.Lineup, ...]:
    out, seen = [], set()
    for lu in lineups:
        key = tuple(lu.assignment.items())
        if key not in seen:
            seen.add(key)
            out.append(lu)
    return tuple(out)


# --- 終端機示範 ---


def _label(names: Mapping[str, str]) -> Callable[[str], str]:
    return lambda pid: f"{pid} {names.get(pid, '')}".rstrip()


def format_comparison(
    pure: sv.Lineup, weighted: sv.Lineup, names: Mapping[str, str] | None = None
) -> str:
    label = _label(names or {})
    diff = compare(pure, weighted)
    lines = [f"{'守位':<4}{'純打擊':<16}{'加權後':<16}"]
    for pos in POSITIONS:
        mark = " ◀" if pure.assignment[pos] != weighted.assignment[pos] else ""
        lines.append(
            f"{pos:<6}{label(pure.assignment[pos]):<16}{label(weighted.assignment[pos]):<16}{mark}"
        )
    lines.append(
        f"打擊分數：純打擊 {pure.batting:+.4f}，加權後 {weighted.batting:+.4f}（每場得分）"
    )
    if diff.same:
        lines.append("兩者相同。")
    else:
        if diff.only_first or diff.only_second:
            lines.append(
                f"加權後換入 {'、'.join(map(label, diff.only_second)) or '（無）'}；"
                f"換出 {'、'.join(map(label, diff.only_first)) or '（無）'}"
            )
        lines.append(f"差異守位：{'、'.join(pos for pos, _, _ in diff.changed)}")
    return "\n".join(lines)


def format_flips(result: FlipResult, names: Mapping[str, str] | None = None) -> str:
    label = _label(names or {})
    pos = result.position
    head = f"{pos} 權重 {result.low:g}–{result.high:g}（只列差距超過 τ 的翻轉）"
    if result.infeasibility is not None:
        return f"{head}：無解，權重不影響可行性。"
    lines = [head]
    if result.unchanged:
        seg = result.segments[0]
        lines.append(f"推薦不變：{pos} 由 {label(seg.lineup.assignment[pos])} 先發")
    for i, seg in enumerate(result.segments):
        text = f"- {seg.start:.4f} ～ {seg.end:.4f}：{pos} {label(seg.lineup.assignment[pos])}"
        if i > 0:
            prev = result.segments[i - 1].lineup
            moves = [
                f"{p} {label(prev.assignment[p])}→{label(seg.lineup.assignment[p])}"
                for p in POSITIONS
                if prev.assignment[p] != seg.lineup.assignment[p]
            ]
            text += f"（相較前一段：{'、'.join(moves)}）"
        lines.append(text)
        for tie in seg.ties:
            lines.append(f"  整段同分：{pos} {label(tie.assignment[pos])}")
    for p in result.point_ties:
        lines.append(f"- 在 {p.w:.4f} 這一點同分：{pos} {label(p.lineup.assignment[pos])}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    from roster_ready import eligibility, fake_data

    parser = argparse.ArgumentParser(
        description="教練設定、純打擊／加權並列與翻轉區間（#22，假資料）"
    )
    parser.add_argument(
        "--setting", default="example_balanced", help="config/coach_settings/ 的設定 id"
    )
    parser.add_argument("--settings-dir", type=Path, default=Path("config/coach_settings"))
    parser.add_argument("--levels", type=Path, default=Path("config/coach_levels.toml"))
    parser.add_argument("--eligibility", type=Path, default=Path("config/eligibility.toml"))
    parser.add_argument("--unavailable", nargs="*", default=[])
    parser.add_argument("--flip", nargs="*", default=["SS"], help="要算翻轉區間的守位")
    args = parser.parse_args(argv)

    scale = load_level_scale(args.levels)
    settings = load_all_settings(args.settings_dir)
    if args.setting not in settings:
        parser.error(f"找不到設定 {args.setting}；可用 {sorted(settings)}")
    setting = settings[args.setting]

    roster = list(fake_data.fake_roster()["player_id"])
    fielding = fake_data.fake_fielding()
    names = dict(fake_data.fake_players().itertuples(index=False))
    rule = eligibility.load_rule(args.eligibility)
    elig = eligibility.build_eligibility(fielding, roster, rule).matrix()
    allowed = coach_allowed(starts_by_position(fielding, roster, rule.seasons), setting.min_starts)
    feas = sv.build_feasibility(roster, elig, unavailable=args.unavailable, coach_allowed=allowed)
    vpa, a, defense = (
        fake_data.fake_value_per_pa(),
        fake_data.FAKE_PA_PER_GAME,
        fake_data.fake_defense(),
    )
    weights = setting.weights(scale)

    tag = "（範例）" if setting.is_example else ""
    print(f"（使用假資料）設定 {setting.setting_id}{tag}：")
    print("  " + "、".join(f"{p} {LEVEL_LABELS[setting.level[p]]}" for p in FIELD_POSITIONS))
    if setting.min_starts:
        print("  先發場次門檻：" + "、".join(f"{p} ≥ {n}" for p, n in setting.min_starts.items()))
    if args.unavailable:
        print("缺陣：" + "、".join(_label(names)(p) for p in args.unavailable))

    pure = sv.solve(feas, sv.build_scores(roster, vpa, a))
    if not pure.feasible:
        print(sv.format_result(pure, names))
        return
    weighted = sv.solve(feas, sv.build_scores(roster, vpa, a, weights=weights, defense=defense))
    print(format_comparison(pure.best, weighted.best, names))
    high = 2 * scale.weights["defense"]
    for pos in args.flip:
        print()
        result = flip_intervals(feas, roster, vpa, a, weights, defense, pos, high=high)
        print(format_flips(result, names))


if __name__ == "__main__":
    main()
