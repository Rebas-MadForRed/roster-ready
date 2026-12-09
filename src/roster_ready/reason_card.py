"""推薦理由卡（#23）：說明缺陣後加權推薦的每個守位「派誰、為什麼」。

依 docs/architecture.md「可解釋性」：

- 分數拆解：進攻價值（a × value_per_pa，每場得分）、守備信任分數、權重造成的偏好加分分開列，
  不相加成「得失分」。
- 次佳人選：把這位球員從這個守位拿掉後重新求解，取得的最佳配置在這個守位排誰。因為會連帶
  移動其他人，比較的是整套陣容的差距，不是兩人單獨相減。
- 翻轉提示：只改這個守位的等級（其他設定不變）時推誰，以及翻轉點（`coach.flip_intervals`）。
- 代價只計進攻；固定 Marcel 沒有可信區間，畫面照實寫，不另外估計區間。
- 只用求解器實際用到的量，不另算其他打擊指標。

這裡只整理數字，畫面在 `app.py`。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from roster_ready import coach, scenario
from roster_ready import solver as sv
from roster_ready.cpbl.defense_v2 import QUALITY_NOTES
from roster_ready.eligibility import FIELD_POSITIONS, OVERRIDE_ADD, POSITIONS

# 樣本警示：這個守位的累計先發少於此數時標「低樣本」。
# ⚠ 暫定值，待人決定（和 D10 守備信任的收縮規則一起定）；只影響提示文字，不影響求解。
LOW_SAMPLE_STARTS = 20
PREFERENCE_NOTE = "偏好分表示教練願意用多少進攻去換守備，並非預估少失分。"


# 不論情境都要附的限制說明（architecture.md「資料限制」）。
def standing_notes(inputs: scenario.Inputs) -> tuple[str, ...]:
    defense = (
        "守備指數由 80% 守備品質與 20% 守位經驗組成。"
        if inputs.defense_v2_method
        else "守備信任分數衡量守位經驗。"
    )
    return (
        "進攻用固定 Marcel 點估計，沒有可信區間；代價只計進攻。",
        defense + PREFERENCE_NOTE,
        "守位資格與經驗使用 2025–2026 截止日前的逐打席守備紀錄。",
    )


@dataclass(frozen=True)
class Side:
    """一位球員在一個守位上的分數拆解（每場得分）。DH 沒有守備，`trust`、`weight` 為 None。"""

    player_id: str
    position: str
    batting: float
    trust: float | None
    trust_missing: bool  # 守備信任分數缺資料（NaN），求解時以 0 代理
    weight: float | None
    preference: float  # weight × trust；DH 為 0
    quality_note: str = ""

    @property
    def is_dh(self) -> bool:
        return self.position == "DH"


@dataclass(frozen=True)
class Alternative:
    """不派推薦人選守這個位置時的最佳配置。

    `batting_gap`、`preference_gap` 是「推薦配置 − 這套配置」的整套陣容差距；推薦配置是最佳解，
    所以兩者相加不會小於 −τ。`moves` 是這套配置相對推薦配置的其他變動（連鎖移防）。
    """

    side: Side
    lineup: sv.Lineup
    batting_gap: float
    preference_gap: float
    moves: tuple[scenario.Move, ...]


@dataclass(frozen=True)
class LevelPick:
    """只把這個守位改成某個等級時，這個守位推誰。"""

    level: str
    weight: float
    player_id: str
    current: bool


@dataclass(frozen=True)
class Card:
    position: str
    pick: Side
    healthy_player: str  # 健康基準（加權）這個守位的人
    level: str | None  # 目前等級；DH 為 None
    alternative: Alternative | None  # None：沒有其他可行配置
    moves: tuple[scenario.Move, ...]  # 健康基準 → 推薦，和這個守位有關的變動
    by_level: tuple[LevelPick, ...]  # DH 為空
    flips: coach.FlipResult | None  # DH 為 None
    gate_excluded: tuple[str, ...]  # 有資格、可上場，只因先發場次門檻被排除
    starts: int | None  # 這個守位的累計先發；DH 為 None
    warnings: tuple[str, ...]
    fixed: bool = False  # 這個守位在名單設定裡固定由推薦人選先發

    @property
    def changed(self) -> bool:
        return self.pick.player_id != self.healthy_player

    @property
    def level_sensitive(self) -> bool:
        """改成其他等級時，這個守位會不會換人。"""
        return any(lp.player_id != self.pick.player_id for lp in self.by_level)


@dataclass(frozen=True)
class Explanation:
    report: scenario.Report
    cards: tuple[Card, ...]  # C 到 DH；無解時為空

    @property
    def feasible(self) -> bool:
        return bool(self.cards)

    @property
    def changed(self) -> tuple[Card, ...]:
        return tuple(c for c in self.cards if c.changed)

    @property
    def unchanged(self) -> tuple[Card, ...]:
        return tuple(c for c in self.cards if not c.changed)

    def card(self, position: str) -> Card:
        return next(c for c in self.cards if c.position == position)


def explain(report: scenario.Report) -> Explanation:
    """缺陣後加權推薦的理由卡。健康基準或缺陣後無解時沒有卡片。"""
    if not (report.healthy.feasible and report.outage.feasible):
        return Explanation(report, ())
    inputs, sc = report.inputs, report.scenario
    weights = sc.weights
    best = report.outage.weighted.best
    healthy = report.healthy.weighted.best
    scores = sv.build_scores(
        inputs.roster, inputs.value_per_pa, inputs.a, weights=weights, defense=inputs.defense
    )
    all_moves = report.moves(weighted=True)
    cards = []
    for pos in POSITIONS:
        pid = best.assignment[pos]
        dh = pos == "DH"
        cards.append(
            Card(
                position=pos,
                pick=_side(report, pid, pos),
                healthy_player=healthy.assignment[pos],
                level=None if dh else sc.levels[pos],
                alternative=_alternative(report, best, scores, pos),
                moves=tuple(m for m in all_moves if pos in (m.before, m.after)),
                by_level=() if dh else _by_level(report, pos),
                flips=None if dh or _no_scan(sc) else report.flips(pos),
                gate_excluded=_gate_excluded(report.outage.feasibility, pos),
                starts=None if dh else _starts(report, pid, pos),
                warnings=_warnings(report, pid, pos),
                fixed=sc.fixed.get(pos) == pid,
            )
        )
    return Explanation(report, tuple(cards))


def _no_scan(sc: scenario.Scenario) -> bool:
    return sc.scale.weights["defense"] <= 0


def _side(report: scenario.Report, player_id: str, position: str) -> Side:
    inputs = report.inputs
    batting = inputs.a * float(inputs.value_per_pa[player_id])
    if position == "DH":
        return Side(player_id, position, batting, None, False, None, 0.0)
    weight = report.scenario.weights[position]
    raw = float(inputs.defense.at[player_id, position]) if player_id in inputs.defense.index else 0
    # 只有分數本身缺資料才算缺資料：交接檔標示以 0 代理的配對（`Inputs.defense_missing`），
    # 或分數是 NaN。先發 0 場但有分數（例如人工假設的守位）照實顯示分數，另以低樣本提示。
    missing = math.isnan(raw) or (player_id, position) in inputs.defense_missing
    trust = 0.0 if math.isnan(raw) else raw  # 求解時缺資料以 0 代理（solver.build_scores）
    status = inputs.defense_quality_status.get((player_id, position), "")
    return Side(
        player_id,
        position,
        batting,
        trust,
        missing,
        weight,
        weight * trust,
        QUALITY_NOTES.get(status, ""),
    )


def _starts(report: scenario.Report, player_id: str, position: str) -> int | None:
    starts = report.starts
    if player_id not in starts.index or position not in starts.columns:
        return None
    return int(starts.at[player_id, position])


def _alternative(
    report: scenario.Report, best: sv.Lineup, scores: sv.Scores, position: str
) -> Alternative | None:
    feas = report.outage.feasibility
    pid = best.assignment[position]
    matrix = feas.matrix.copy()
    matrix.at[position, pid] = False
    result = sv.solve(sv.Feasibility(matrix, feas.exclusions), scores)
    if not result.feasible:
        return None
    alt = result.best
    return Alternative(
        side=_side(report, alt.assignment[position], position),
        lineup=alt,
        batting_gap=best.batting - alt.batting,
        preference_gap=best.defense_preference - alt.defense_preference,
        # 次佳人選移入、推薦人選退出先發是比較本身，不列為連鎖；推薦人選改守別處照列。
        moves=tuple(
            m
            for m in scenario.diff_moves(best, alt)
            if m.after != position and not (m.player_id == pid and not m.after)
        ),
    )


def _by_level(report: scenario.Report, position: str) -> tuple[LevelPick, ...]:
    inputs, sc = report.inputs, report.scenario
    out = []
    for level in coach.LEVELS:
        w = float(sc.scale.weights[level])
        scores = sv.build_scores(
            inputs.roster,
            inputs.value_per_pa,
            inputs.a,
            weights={**sc.weights, position: w},
            defense=inputs.defense,
        )
        lineup = sv.solve(report.outage.feasibility, scores).best
        out.append(LevelPick(level, w, lineup.assignment[position], level == sc.levels[position]))
    return tuple(out)


def _gate_excluded(feas: sv.Feasibility, position: str) -> tuple[str, ...]:
    e = feas.exclusions[feas.exclusions["position"] == position]
    reasons = e.groupby("player_id", observed=True)["reason"].agg(lambda r: set(r.astype(str)))
    return tuple(sorted(pid for pid, rs in reasons.items() if rs == {sv.MIN_STARTS}))


def _warnings(report: scenario.Report, player_id: str, position: str) -> tuple[str, ...]:
    if position == "DH":
        return ()
    out = []
    t = report.eligibility.table
    row = t[(t["player_id"] == player_id) & (t["position"] == position)]
    assumed = position in report.inputs.assumed_positions.get(player_id, ())
    if assumed or (not row.empty and row["basis"].iloc[0] == OVERRIDE_ADD):
        out.append("守位資格是人工假設，不是紀錄")
    starts = _starts(report, player_id, position)
    side = _side(report, player_id, position)
    if side.trust_missing:
        out.append(f"這個守位的{report.inputs.defense_label}缺資料，求解時以 0（同守位平均）代理")
    if side.quality_note:
        out.append(side.quality_note)
    if not side.trust_missing and starts is not None and starts < LOW_SAMPLE_STARTS:
        out.append(f"低樣本：這個守位累計先發 {starts} 場（少於 {LOW_SAMPLE_STARTS} 場）")
    return tuple(out)


# --- 文字 ---


def signed(x: float) -> str:
    return f"{x:+.3f}".replace("-", "−")


def _more_less(x: float, what: str, unit: str) -> str:
    if abs(x) <= sv.TOLERANCE:
        return f"{what}相同"
    return f"{what}{'多' if x > 0 else '少'} {abs(x):.3f} {unit}"


def matching_setting(
    sc: scenario.Scenario, settings: Mapping[str, coach.CoachSettings]
) -> str | None:
    """目前的等級與門檻剛好等於哪一組設定；都不是時為 None（使用者自行調整）。"""
    for sid, s in settings.items():
        if dict(s.level) == dict(sc.levels) and dict(s.min_starts) == dict(sc.min_starts):
            return sid
    return None


def headline(expl: Explanation, names: Mapping[str, str]) -> str:
    """一句話結論（markdown）。"""
    sc = expl.report.scenario
    who = "、".join(names[p] for p in sc.absent)
    if not expl.feasible:
        return f"{who or '目前名單'}缺陣後九席排不滿，沒有推薦先發。"
    if not sc.absent:
        return "沒有選缺陣球員，以下說明健康基準的推薦。"
    tail = cost_text(expl.report.cost(weighted=True))
    changed = expl.changed
    if not changed:
        return f"{who}缺陣後陣容不變。" + tail
    entering = [m for m in expl.report.moves(weighted=True) if not m.before and m.after]
    parts = [f"**{names[m.player_id]}**進入先發守 {m.after}" for m in entering]
    where = "、".join(f"**{c.position}**" for c in changed)
    lead = f"{who}缺陣後，九個守位有 {len(changed)} 個換人（{where}）"
    lead += "：" + "、".join(parts) + "。" if parts else "。"
    return lead + tail


def cost_text(cost: Mapping[str, float]) -> str:
    """缺陣代價一句話（markdown）：進攻差距和守備偏好分變化分開列，不相加。"""
    return (
        f"{_batting_change(cost['batting_loss'])}（只計進攻）；守備偏好分較原本陣容 "
        f"{signed(cost['preference_outage'] - cost['preference_healthy'])} 點，另列。"
    )


def _batting_change(loss: float) -> str:
    """健康基準 − 缺陣後的進攻差距（正數是少打）。"""
    if abs(loss) <= sv.TOLERANCE:
        return "每場進攻和健康時相同"
    return f"每場{'少' if loss > 0 else '多'}打 **{abs(loss):.3f}** 分"


def move_text(m: scenario.Move, names: Mapping[str, str]) -> str:
    who = names[m.player_id]
    if m.absent:
        return f"{who} 缺陣（原守 {m.before}）"
    if not m.before:
        return f"{who} 進入先發，守 {m.after}"
    if not m.after:
        return f"{who} 退出先發（原守 {m.before}）"
    return f"{who}：{m.before} → {m.after}"


def reason_text(card: Card, names: Mapping[str, str]) -> str:
    """一句話理由：推薦人選相較次佳配置，整套陣容的進攻與偏好分差距（兩項都列，不相加）。"""
    pos, pid = card.position, card.pick.player_id
    who = names[pid]
    alt = card.alternative
    if alt is None:
        if card.fixed:
            return f"{pos} 固定由{who}先發（名單設定），沒有比較次佳人選。"
        return f"目前限制下，{pos} 改派別人九席就排不滿，沒有次佳人選可比。"
    other = names[alt.side.player_id]
    db, dp = alt.batting_gap, alt.preference_gap
    chain = f"（連帶 {'、'.join(move_text(m, names) for m in alt.moves)}）" if alt.moves else ""
    head = f"和次佳的{other}{chain}比，整套陣容每場"
    zero_b, zero_p = abs(db) <= sv.TOLERANCE, abs(dp) <= sv.TOLERANCE
    gaps = (
        _more_less(db, "進攻", "分")
        if zero_p
        else f"{_more_less(db, '進攻', '分')}、{_more_less(dp, '守備偏好分', '點')}"
    )
    if zero_b and zero_p:
        return head + "進攻與守備偏好分都相同；兩套同分，依固定順序（球員編號）排他。"
    if abs(db + dp) <= sv.TOLERANCE:
        return head + f"{gaps}，加權後兩套同分（差距在同分容差內）；依固定順序（球員編號）排他。"
    if db >= -sv.TOLERANCE and dp >= -sv.TOLERANCE:
        return head + gaps + ("，所以推他。" if zero_b or zero_p else "，兩項都不輸。")
    if db < 0:
        # 偏好分的領先不是來自這個守位本身（例如 SS 設重打擊、權重 0，領先來自連帶移防的 2B），
        # 就不說是這個守位的設定讓他上。
        own = card.pick.preference - alt.side.preference
        why = (
            "連帶移防守位的守備偏好分差距比較大"
            if card.pick.is_dh or own <= sv.TOLERANCE
            else f"{pos} 設成「{coach.LEVEL_LABELS[card.level]}」"
        )
        return (
            head
            + f"{_more_less(db, '進攻', '分')}，但{_more_less(dp, '守備偏好分', '點')}；"
            + f"{why}，所以推他。"
        )
    where = "" if card.pick.is_dh else f"在「{coach.LEVEL_LABELS[card.level]}」下"
    return (
        head + f"{_more_less(db, '進攻', '分')}，{_more_less(dp, '守備偏好分', '點')}；"
        f"{where}進攻的差距比較大，所以推他。"
    )


def level_text(card: Card, names: Mapping[str, str]) -> str:
    """改成其他等級會不會換人。"""
    if card.pick.is_dh:
        return "DH 不看守備，等級不影響。"
    others = [lp for lp in card.by_level if lp.player_id != card.pick.player_id]
    if not others:
        return "三個等級都不換人。"
    return "；".join(
        f"改成「{coach.LEVEL_LABELS[lp.level]}」會換成{names[lp.player_id]}" for lp in others
    )


def flip_text(card: Card, names: Mapping[str, str]) -> str:
    """翻轉提示：權重落在哪些區間時改推別人；整段同分、單點同分照實列出。"""
    pos = card.position
    if card.pick.is_dh:
        return "DH 不看守備，沒有翻轉區間。"
    f = card.flips
    if f is None:
        return "換算表的重守備權重為 0，沒有可掃描的範圍。"
    if f.infeasibility is not None:
        return "無解，權重不影響可行性。"
    me = card.pick.player_id
    current = card.pick.weight

    def tied_names(seg: coach.Segment) -> str:
        return _unique_names(
            (t.assignment[pos] for t in seg.ties), names, exclude=seg.lineup.assignment[pos]
        )

    def tied(seg: coach.Segment) -> str:
        others = tied_names(seg)
        return f"（{others}整段同分）" if others else ""

    def contains(seg: coach.Segment) -> bool:
        return seg.start - sv.TOLERANCE <= current <= seg.end + sv.TOLERANCE

    def holds(seg: coach.Segment) -> bool:
        """這段推的是目前人選，或目前人選和這段整段同分。"""
        return seg.lineup.assignment[pos] == me or any(t.assignment[pos] == me for t in seg.ties)

    here = [seg for seg in f.segments if contains(seg)]
    on_flip = [w for w in f.flips if abs(w - current) <= sv.TOLERANCE]
    # 目前人選只在這個權重點上同分（例如權重 0 時進攻相同、守備不同）：區段照求解器的配置寫，
    # 另外說明為什麼這一點排他。
    point_only = not on_flip and not any(holds(seg) for seg in here)

    parts = []
    if f.unchanged and f.segments[0].lineup.assignment[pos] == me:
        seg = f.segments[0]
        parts.append(f"{pos} 權重在 {f.low:g} 到 {f.high:g} 之間都推{names[me]}{tied(seg)}")
    else:
        parts.append(f"目前權重 {current:g} 推{names[me]}")
        if point_only:
            rivals = _unique_names((seg.lineup.assignment[pos] for seg in here), names, exclude=me)
            parts.append(
                f"這個權重剛好是同分點，{names[me]}和{rivals}同分，依固定順序（球員編號）排他"
            )
        for seg in f.segments:
            who = seg.lineup.assignment[pos]
            if who == me:
                if contains(seg) and tied_names(seg):
                    parts.append(f"目前這段{tied_names(seg)}和他整段同分")
                continue
            verb = "推" if contains(seg) else "改推"
            parts.append(f"權重 {seg.start:.4f}–{seg.end:.4f} {verb}{names[who]}{tied(seg)}")
        if on_flip:
            parts.append(f"目前權重剛好在翻轉點 {on_flip[0]:.4f}，兩邊同分")
    for p in f.point_ties:
        who = p.lineup.assignment[pos]
        if who != me:
            parts.append(f"權重剛好 {p.w:.4f} 時{names[who]}也同分")
    head, *rest = parts
    return "；".join([head, *rest]) + "。"


def _unique_names(pids, names: Mapping[str, str], exclude: str) -> str:
    seen: list[str] = []
    for pid in pids:
        if pid != exclude and pid not in seen:
            seen.append(pid)
    return "、".join(names[p] for p in seen)


def settings_rows(
    expl: Explanation, setting_id: str | None, setting_names: Mapping[str, str]
) -> list[tuple[str, str]]:
    """「這次的設定」清單：（標題, 內容）。"""
    sc = expl.report.scenario
    names = expl.report.names
    rows = [("缺陣", "、".join(names[p] for p in sc.absent) or "（未選）")]
    if sc.unavailable:
        rows.append(("當天不可用", "、".join(names[p] for p in sc.unavailable)))
    if sc.fixed:
        off = set(sc.absent) | set(sc.unavailable)
        rows.append(
            (
                "固定先發",
                "、".join(
                    f"{p} {names[pid]}" + ("（缺陣，未套用）" if pid in off else "")
                    for p, pid in sc.fixed.items()
                ),
            )
        )
    label = setting_names.get(setting_id, setting_id) if setting_id else "自行調整"
    rows.append(("教練設定", label))
    rows.append(
        (
            "各守位等級",
            "、".join(f"{p} {coach.LEVEL_LABELS[sc.levels[p]]}" for p in FIELD_POSITIONS),
        )
    )
    scale = sc.scale.weights
    tag = "（範例換算表）" if sc.scale.is_example else ""
    rows.append(
        (
            "等級換算",
            "、".join(f"{coach.LEVEL_LABELS[lv]} {scale[lv]:g}" for lv in coach.LEVELS) + tag,
        )
    )
    gates = "、".join(f"{p} ≥ {n} 場" for p, n in sc.min_starts.items())
    rows.append(("先發場次門檻", gates or "不設"))
    excluded = [f"{c.position} {names[p]}" for c in expl.cards for p in c.gate_excluded]
    if excluded:
        rows.append(("只因門檻被排除", "、".join(excluded)))
    return rows
