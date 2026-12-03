"""陣容有備 Streamlit 介面。

啟動：`uv run streamlit run src/roster_ready/app.py`

目前兩個畫面：名單設定、缺陣測試（含純打擊／加權並列與翻轉區間）。補強比較與理由卡（#23）
之後加入。計算都在 `scenario.py`，這裡只處理輸入與呈現。
"""

from __future__ import annotations

import dataclasses

import pandas as pd
import streamlit as st

from roster_ready import coach, scenario
from roster_ready import solver as sv
from roster_ready.eligibility import (
    BELOW_THRESHOLD,
    DH_DEFAULT,
    FIELD_POSITIONS,
    NO_RECORD,
    OVERRIDE_ADD,
    OVERRIDE_REMOVE,
    POSITIONS,
    RECORD,
)

ROOT = scenario.ROOT
SETTINGS_DIR = ROOT / "config/coach_settings"
LEVELS_FILE = ROOT / "config/coach_levels.toml"
THRESHOLD_CHOICES = ("不設", "至少 10 場", "至少 30 場", "自訂")
POSITION_NAMES = {
    "C": "捕手",
    "1B": "一壘",
    "2B": "二壘",
    "3B": "三壘",
    "SS": "游擊",
    "LF": "左外",
    "CF": "中外",
    "RF": "右外",
    "DH": "指定打擊",
}
EXAMPLE_NAMES = {
    "example_offense": "重打擊（範例）",
    "example_balanced": "平衡（範例）",
    "example_defense": "重守備（範例）",
}
BASIS_MARKS = {
    RECORD: "✓",
    DH_DEFAULT: "○",
    OVERRIDE_ADD: "＋",
    OVERRIDE_REMOVE: "✗",
    BELOW_THRESHOLD: "",
    NO_RECORD: "",
}


@st.cache_data
def load_inputs() -> scenario.Inputs:
    return scenario.fake_inputs()


@st.cache_data
def load_settings() -> tuple[coach.LevelScale, dict[str, coach.CoachSettings]]:
    return coach.load_level_scale(LEVELS_FILE), coach.load_all_settings(SETTINGS_DIR)


def pos_label(pos: str) -> str:
    return f"{pos} {POSITION_NAMES[pos]}"


# --- 教練設定（側欄） ---


def apply_example(settings: dict[str, coach.CoachSettings]) -> None:
    chosen = settings[st.session_state["example"]]
    for pos in FIELD_POSITIONS:
        st.session_state[f"level_{pos}"] = chosen.level[pos]
        n = chosen.min_starts.get(pos)
        if n is None:
            st.session_state[f"gate_{pos}"] = "不設"
        elif n in (10, 30):
            st.session_state[f"gate_{pos}"] = f"至少 {n} 場"
        else:
            st.session_state[f"gate_{pos}"] = "自訂"
            st.session_state[f"gate_n_{pos}"] = n


def coach_sidebar(
    scale: coach.LevelScale, settings: dict[str, coach.CoachSettings]
) -> tuple[dict[str, str], dict[str, int]]:
    sb = st.sidebar
    sb.header("教練設定")
    if "example" not in st.session_state:
        st.session_state["example"] = "example_balanced"
        apply_example(settings)
    sb.selectbox(
        "從範例開始",
        list(settings),
        key="example",
        format_func=lambda sid: EXAMPLE_NAMES.get(sid, sid),
        on_change=apply_example,
        args=(settings,),
        help="範例只是起點，不是建議值。選了之後可以逐守位調整。",
    )
    labels = coach.LEVEL_LABELS
    sb.subheader("各守位重視什麼")
    levels = {}
    for pos in FIELD_POSITIONS:
        levels[pos] = sb.segmented_control(
            pos_label(pos),
            list(coach.LEVELS),
            key=f"level_{pos}",
            format_func=labels.get,
            selection_mode="single",
            required=True,
        )
    w = scale.weights
    table = "範例換算表" if scale.is_example else "換算表"
    sb.caption(
        f"背後換算（{table}，每場得分／每 1 標準差守備信任）："
        f"重打擊 {w['offense']:g}、平衡 {w['balanced']:g}、重守備 {w['defense']:g}。"
        "守備加權是教練偏好，不是預估少失分。"
    )

    sb.subheader("先發場次門檻")
    sb.caption("硬限制：累計先發未達門檻的球員不排該守位，與紀錄資格分開顯示；無解時不自動放寬。")
    gates = {}
    with sb.expander(
        "設定門檻",
        expanded=any(st.session_state.get(f"gate_{p}", "不設") != "不設" for p in FIELD_POSITIONS),
    ):
        for pos in FIELD_POSITIONS:
            choice = st.selectbox(pos_label(pos), THRESHOLD_CHOICES, key=f"gate_{pos}")
            if choice == "自訂":
                gates[pos] = int(
                    st.number_input(
                        f"{pos} 至少幾場先發", min_value=1, step=1, value=20, key=f"gate_n_{pos}"
                    )
                )
            elif choice != "不設":
                gates[pos] = int(choice.split()[1])
    return levels, gates


# --- 名單設定 ---


def roster_tab(inputs: scenario.Inputs) -> tuple[tuple[str, ...], dict[str, str], list[str]]:
    """回傳（不可用球員, 固定先發, 衝突訊息）。有衝突時不求解，避免默默丟掉硬限制。"""
    st.subheader("今天的名單")
    st.caption("取消勾選「可上場」表示當天不可用（傷病、輪休）；健康基準與缺陣測試都會套用。")
    base = inputs.players[["player_id", "player_name"]].copy()
    base["value_per_game"] = inputs.value_per_pa.reindex(base["player_id"]).to_numpy() * inputs.a
    base["available"] = True
    base["fixed"] = None
    edited = st.data_editor(
        base,
        key="roster_editor",
        hide_index=True,
        disabled=["player_id", "player_name", "value_per_game"],
        column_config={
            "player_id": "ID",
            "player_name": "球員",
            "value_per_game": st.column_config.NumberColumn(
                "進攻價值（每場得分）",
                format="%+.3f",
                help="a × value_per_pa，相對聯盟平均。",
            ),
            "available": st.column_config.CheckboxColumn("可上場"),
            "fixed": st.column_config.SelectboxColumn(
                "固定先發", options=list(POSITIONS), help="指定此人一定守這個位置。"
            ),
        },
        width="stretch",
    )
    unavailable = tuple(edited.loc[~edited["available"], "player_id"])
    fixed_rows = edited.dropna(subset=["fixed"])
    fixed: dict[str, str] = {}
    conflicts: list[str] = []
    for pid, pos in zip(fixed_rows["player_id"], fixed_rows["fixed"], strict=True):
        if pos in fixed:
            conflicts.append(f"{pos} 同時指定給 {inputs.names[fixed[pos]]} 和 {inputs.names[pid]}")
            continue
        fixed[pos] = pid
    for msg in conflicts:
        st.error(f"固定先發衝突：{msg}。請只保留一位，修正前不計算推薦。")
    for pos, pid in fixed.items():
        if pid in unavailable:
            st.warning(f"{inputs.names[pid]} 不可上場，忽略「固定守 {pos}」。")
    return unavailable, fixed, conflicts


def eligibility_section(report: scenario.Report) -> None:
    st.subheader("守位資格")
    st.caption(
        "紀錄資格：✓ 達門檻、○ DH 預設、＋ 人工新增、✗ 人工移除。"
        "數字是累計先發場次；被教練門檻擋下的格子標 ⛔。兩者分開判斷。"
    )
    table = report.eligibility.table
    marks = table.assign(mark=table["basis"].map(BASIS_MARKS)).pivot(
        index="player_id", columns="position", values="mark"
    )
    marks = marks.reindex(index=report.inputs.roster, columns=list(POSITIONS))
    gates = report.scenario.min_starts
    starts = report.starts
    for pid in marks.index:
        for pos in FIELD_POSITIONS:
            n = int(starts.at[pid, pos])
            cell = marks.at[pid, pos]
            if n:
                cell = f"{cell} {n}".strip()
            if pos in gates and n < gates[pos] and marks.at[pid, pos] in ("✓", "＋"):
                cell = f"{cell} ⛔"
            marks.at[pid, pos] = cell
    marks.index = [f"{report.names[p]}（{p}）" for p in marks.index]
    st.dataframe(marks, width="stretch")
    if gates:
        st.caption("門檻：" + "、".join(f"{pos} ≥ {n} 場先發" for pos, n in gates.items()))


# --- 缺陣測試 ---


def show_infeasible(result: sv.SolveResult, names: dict[str, str], title: str) -> None:
    lines = [f"**{title}：九席排不滿。**"]
    for s in result.infeasibility.shortages:
        if s.kind == sv.NO_CANDIDATE:
            lines.append(f"- {pos_label(s.positions[0])}：沒有任何可行人選")
        else:
            who = "、".join(names[p] for p in s.candidates) or "（無）"
            where = "、".join(s.positions)
            lines.append(f"- {where}：可行人選只有 {who}，還缺 {s.missing} 人")
    coach_only = result.infeasibility.coach_excluded
    if not coach_only.empty:
        lines.append("只因先發場次門檻被排除：")
        lines += [f"- {r.position}：{names[r.player_id]}" for r in coach_only.itertuples()]
    st.error("\n".join(lines))


def lineup_table(report: scenario.Report) -> pd.DataFrame:
    names = report.names
    h, o = report.healthy, report.outage
    cols = {
        "健康基準（加權）": h.weighted.best.assignment,
        "缺陣後・純打擊": o.pure.best.assignment,
        "缺陣後・加權": o.weighted.best.assignment,
    }
    frame = pd.DataFrame({k: {pos: names[v[pos]] for pos in POSITIONS} for k, v in cols.items()})
    frame.index = [pos_label(p) for p in POSITIONS]
    return frame


def highlight_changes(frame: pd.DataFrame) -> pd.DataFrame:
    base = frame.iloc[:, 0]
    styles = pd.DataFrame("", index=frame.index, columns=frame.columns)
    for col in frame.columns[1:]:
        styles.loc[frame[col] != base, col] = "background-color: rgba(255, 196, 0, 0.25)"
    styles.loc[frame.iloc[:, 1] != frame.iloc[:, 2], frame.columns[2]] += "; font-weight: 700"
    return styles


def outage_tab(inputs: scenario.Inputs, sc: scenario.Scenario, unavailable) -> None:
    names = inputs.names
    choices = [p for p in inputs.roster if p not in unavailable]
    absent = st.multiselect(
        "模擬哪些球員缺陣",
        choices,
        default=[p for p in ("FK005",) if p in choices],
        format_func=lambda p: f"{names[p]}（{p}）",
        key="absent",
    )
    sc = dataclasses.replace(sc, absent=tuple(absent))
    report = scenario.run(inputs, sc)
    if not report.healthy.feasible:
        show_infeasible(report.healthy.pure, names, "健康基準")
        return
    if not report.outage.feasible:
        show_infeasible(report.outage.pure, names, "缺陣後")
        depth_section(report)
        return

    cost = report.cost(weighted=True)
    pure_cost = report.cost(weighted=False)
    st.caption("缺陣後每場得分（相對聯盟平均）；下方小字是相較健康基準的變化。")
    m1, m2, m3 = st.columns(3)
    m1.metric(
        "進攻・加權推薦",
        f"{cost['batting_outage']:+.3f}",
        delta=f"{-cost['batting_loss']:+.3f} 每場",
        delta_color="off",
        help="只計進攻：九人 a × value_per_pa 加總，相對聯盟平均。固定 Marcel 沒有可信區間。",
    )
    m2.metric(
        "進攻・純打擊",
        f"{pure_cost['batting_outage']:+.3f}",
        delta=f"{-pure_cost['batting_loss']:+.3f} 每場",
        delta_color="off",
    )
    m3.metric(
        "守備偏好分・加權",
        f"{cost['preference_outage']:+.3f}",
        delta=f"{cost['preference_outage'] - cost['preference_healthy']:+.3f}",
        delta_color="off",
        help="w × 守備信任分數，代表教練偏好，不是預估少失分；不和進攻相加。",
    )

    st.subheader("陣容比較")
    st.caption("黃底：和健康基準不同；粗體：純打擊與加權推薦不同的守位。")
    frame = lineup_table(report)
    st.dataframe(frame.style.apply(highlight_changes, axis=None), width="stretch")
    diff = coach.compare(report.outage.pure.best, report.outage.weighted.best)
    if diff.same:
        st.info("在目前的教練設定下，加權推薦和純打擊相同。")
    else:
        parts = [f"{pos} 純打擊排 {names[a]}，加權改排 {names[b]}" for pos, a, b in diff.changed]
        st.info("加權與純打擊的差異：" + "；".join(parts) + "。")

    moves_section(report)
    depth_section(report)
    flip_section(report)


def moves_section(report: scenario.Report) -> None:
    st.subheader("移防鏈（健康基準 → 缺陣後，加權推薦）")
    names = report.names
    lines = []
    for m in report.moves(weighted=True):
        who = names[m.player_id]
        if m.absent:
            lines.append(f"- {who} 缺陣（原守 {m.before}）")
        elif not m.before:
            lines.append(f"- {who} 進入先發，守 {m.after}")
        elif not m.after:
            lines.append(f"- {who} 退出先發（原守 {m.before}）")
        else:
            lines.append(f"- {who}：{m.before} → {m.after}")
    st.markdown("\n".join(lines) if lines else "陣容不變。")


def depth_section(report: scenario.Report) -> None:
    st.subheader("缺陣後各守位還能排誰")
    names = report.names
    depth = report.depth()
    view = pd.DataFrame(
        {
            "守位": [pos_label(p) for p in depth["position"]],
            "可排人數": depth["count"],
            "人選": ["、".join(names[p] for p in ps) for ps in depth["players"]],
            "提醒": [
                "⚠ 單點依賴" if s else ("❌ 無人可排" if c == 0 else "")
                for s, c in zip(depth["single_point"], depth["count"], strict=True)
            ],
        }
    )
    st.dataframe(view, hide_index=True, width="stretch")


def flip_section(report: scenario.Report) -> None:
    st.subheader("翻轉區間：推薦對守備重視程度有多敏感")
    names = report.names
    scale = report.scenario.scale
    high = 2 * scale.weights["defense"]
    if high <= 0:
        st.caption("換算表的重守備權重為 0，沒有可掃描的範圍。")
        return
    pos = st.selectbox(
        "只改這個守位的權重，其他設定不變",
        list(FIELD_POSITIONS),
        index=FIELD_POSITIONS.index("SS"),
        format_func=pos_label,
        key="flip_pos",
    )
    result = report.flips(pos)
    st.caption(
        f"掃描 {pos} 權重 0 到 {high:g}（重守備的兩倍）。只列出差距超過 τ = {sv.TOLERANCE:g} "
        "每場得分的翻轉；只重新求解，不重跑模型。"
    )
    marks = {scale.weights[lv]: coach.LEVEL_LABELS[lv] for lv in coach.LEVELS}
    rows = []
    for i, seg in enumerate(result.segments):
        prev = result.segments[i - 1].lineup if i else None
        moves = (
            "、".join(
                f"{p} {names[prev.assignment[p]]}→{names[seg.lineup.assignment[p]]}"
                for p in POSITIONS
                if prev.assignment[p] != seg.lineup.assignment[p]
            )
            if prev
            else ""
        )
        inside = [lab for w, lab in marks.items() if seg.start <= w <= seg.end]
        rows.append(
            {
                "權重區間": f"{seg.start:.4f} – {seg.end:.4f}",
                "包含的等級": "、".join(inside),
                f"{pos} 推薦": names[seg.lineup.assignment[pos]],
                "相較前一段的變動": moves,
                "整段同分": "、".join(names[t.assignment[pos]] for t in seg.ties),
            }
        )
    current = report.scenario.weights[pos]
    if result.unchanged:
        who = names[result.segments[0].lineup.assignment[pos]]
        st.success(f"推薦不變：{pos} 權重在 0 到 {high:g} 之間都由 {who} 先發。")
    else:
        flips = "、".join(f"{x:.4f}" for x in result.flips)
        st.warning(f"{pos} 的推薦會在權重 {flips} 改變；目前設定為 {current:g}。")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    for p in result.point_ties:
        st.caption(f"權重 {p.w:.4f} 這一點：{names[p.lineup.assignment[pos]]} 同分。")


# --- 主程式 ---


def main() -> None:
    st.set_page_config(page_title="陣容有備 Roster Ready", page_icon="⚾", layout="wide")
    inputs = load_inputs()
    scale, settings = load_settings()
    st.title("陣容有備 Roster Ready")
    if inputs.is_fake:
        st.warning(f"目前使用{inputs.label}，球員與數字都不是真實資料。", icon="🧪")
    levels, gates = coach_sidebar(scale, settings)
    st.sidebar.caption("資料來源：Rebas Open Data（ODC-By 1.0）。")

    roster, outage = st.tabs(["名單設定", "缺陣測試"])
    with roster:
        unavailable, fixed, conflicts = roster_tab(inputs)
    if conflicts:
        with outage:
            st.error("名單設定的固定先發有衝突，請先修正。")
        return
    sc = scenario.Scenario(
        levels=levels,
        scale=scale,
        min_starts=gates,
        unavailable=unavailable,
        fixed={p: pid for p, pid in fixed.items() if pid not in unavailable},
    )
    with roster:
        eligibility_section(scenario.run(inputs, sc))
    with outage:
        outage_tab(inputs, sc, unavailable)


main()
