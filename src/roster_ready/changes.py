"""缺陣測試的「最近一次調整」：比較上一次和這一次的設定與推薦，說明改了什麼、推薦怎麼變。

畫面每次重新執行都存一份快照；設定不同時才產生說明。只描述已經算好的推薦與缺陣代價，
不另外估計。進攻差距和守備偏好分不相加；這裡只列進攻（守備偏好分在一句話代價裡另列）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from roster_ready import coach, scenario
from roster_ready import solver as sv
from roster_ready.eligibility import FIELD_POSITIONS, POSITIONS


@dataclass(frozen=True)
class Snapshot:
    levels: tuple[tuple[str, str], ...]
    min_starts: tuple[tuple[str, int], ...]
    unavailable: tuple[str, ...]
    fixed: tuple[tuple[str, str], ...]
    absent: tuple[str, ...]
    lineup: tuple[tuple[str, str], ...] | None  # 缺陣後加權推薦；排不滿時為 None
    batting_loss: float | None  # 健康基準 − 缺陣後（加權），正數是少打；排不滿時為 None

    @property
    def settings(self) -> tuple:
        return (self.levels, self.min_starts, self.unavailable, self.fixed, self.absent)


def snapshot(report: scenario.Report) -> Snapshot:
    sc = report.scenario
    feasible = report.healthy.feasible and report.outage.feasible
    best = report.outage.weighted.best if feasible else None
    return Snapshot(
        levels=tuple(sorted(sc.levels.items())),
        min_starts=tuple(sorted(sc.min_starts.items())),
        unavailable=tuple(sorted(sc.unavailable)),
        fixed=tuple(sorted(sc.fixed.items())),
        absent=tuple(sorted(sc.absent)),
        lineup=tuple((p, best.assignment[p]) for p in POSITIONS) if best else None,
        batting_loss=report.cost(weighted=True)["batting_loss"] if feasible else None,
    )


def describe(
    prev: Snapshot, now: Snapshot, names: Mapping[str, str]
) -> tuple[tuple[str, str], ...] | None:
    """（標題, 內容）列；設定沒變時為 None。"""
    if prev.settings == now.settings:
        return None
    return (
        ("改了什麼", "；".join(setting_changes(prev, now, names))),
        ("推薦變化", lineup_change(prev, now, names)),
        ("缺陣代價", cost_change(prev, now)),
    )


def setting_changes(prev: Snapshot, now: Snapshot, names: Mapping[str, str]) -> list[str]:
    out = []
    before, after = dict(prev.levels), dict(now.levels)
    for pos in FIELD_POSITIONS:
        a, b = before.get(pos), after.get(pos)
        if a != b and a and b:
            out.append(f"{pos} {coach.LEVEL_LABELS[a]} → {coach.LEVEL_LABELS[b]}")
    before, after = dict(prev.min_starts), dict(now.min_starts)
    for pos in FIELD_POSITIONS:
        if before.get(pos) != after.get(pos):
            out.append(f"{pos} 門檻 {_gate(before.get(pos))} → {_gate(after.get(pos))}")
    out += [f"加入缺陣：{names[p]}" for p in now.absent if p not in prev.absent]
    out += [f"取消缺陣：{names[p]}" for p in prev.absent if p not in now.absent]
    out += [f"{names[p]} 改為不可上場" for p in now.unavailable if p not in prev.unavailable]
    out += [f"{names[p]} 恢復可上場" for p in prev.unavailable if p not in now.unavailable]
    before, after = dict(prev.fixed), dict(now.fixed)
    for pos in POSITIONS:
        a, b = before.get(pos), after.get(pos)
        if a == b:
            continue
        if a:
            out.append(f"取消固定 {names[a]} 守 {pos}")
        if b:
            out.append(f"固定 {names[b]} 守 {pos}")
    return out


def lineup_change(prev: Snapshot, now: Snapshot, names: Mapping[str, str]) -> str:
    if now.lineup is None:
        return "九席排不滿，沒有推薦先發。"
    if prev.lineup is None:
        return "原本九席排不滿，現在排得出推薦先發。"
    before = dict(prev.lineup)
    moved = [
        f"{pos} {names[before[pos]]} → {names[pid]}"
        for pos, pid in now.lineup
        if before[pos] != pid
    ]
    return "、".join(moved) if moved else "推薦陣容不變。"


def cost_change(prev: Snapshot, now: Snapshot) -> str:
    if prev.batting_loss is None or now.batting_loss is None:
        return "排不滿時沒有缺陣代價。"
    a, b = prev.batting_loss, now.batting_loss
    if abs(a - b) <= sv.TOLERANCE:
        return f"{_loss(b)}，不變（只計進攻）。"
    return f"{_loss(a)} → {_loss(b)}（只計進攻）。"


def _loss(x: float) -> str:
    if abs(x) <= sv.TOLERANCE:
        return "和健康時相同"
    return f"每場{'少' if x > 0 else '多'}打 {abs(x):.3f} 分"


def _gate(n: int | None) -> str:
    return "不設" if n is None else f"至少 {n} 場"
