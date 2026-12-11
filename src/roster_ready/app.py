"""陣容有備 Streamlit 介面。

啟動：

- 假資料：`uv run streamlit run src/roster_ready/app.py`
- 真實交接檔（參數和 `python -m roster_ready.outage` 相同，見 `handoff.py`）：

      uv run streamlit run src/roster_ready/app.py -- --team <team_id> --as-of <YYYY-MM-DD> \
          --cutoff <YYYY-MM-DD> --model-version <v> --defense-version <v> --a <a>

  名單檔的「不可用」與「固定先發」是名單設定的初始值，畫面上仍可改。
- 真實案例（`cpbl.case_handoff` 產生的案例索引）：名單設定上方可以切換案例。

      uv run streamlit run src/roster_ready/app.py -- --case-index data/processed/case_handoffs.json

四個畫面：名單設定、缺陣測試（含純打擊／加權並列、球場圖與翻轉區間）、補強比較、結果說明（理由卡，#23）。
點球場圖上的球員會開球員資訊視窗。計算都在 `scenario.py`、`reinforcement.py`、`reason_card.py`、
`player.py`，這裡只處理輸入與呈現。
外觀是 Apple 風格：主題在 `.streamlit/config.toml`，config 做不到的部分在 `theme.css`。
"""

from __future__ import annotations

import argparse
import dataclasses
import html
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pandas as pd
import streamlit as st

from roster_ready import (
    changes,
    charts,
    coach,
    eligibility,
    fake_data,
    handoff,
    player,
    reason_card,
    rebas_media,
    reinforcement,
    scenario,
)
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
from roster_ready.outage_export import (
    CASE_KINDS,
    REBAS_SOURCE,
    SYNTHETIC_SOURCE,
    export_json,
)

ROOT = scenario.ROOT
THEME_CSS = Path(__file__).with_name("theme.css")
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
# 提示框圖示（Material Symbols，線條風格）
ICON_INFO = ":material/info:"
ICON_WARNING = ":material/warning:"
ICON_ERROR = ":material/cancel:"
ICON_SUCCESS = ":material/check_circle:"
# 表格底色和球場圖膠囊一致：移防淡藍、新進先發淡紫；補強比較排第一淺灰。見 theme.css 語意色
STATE_BG = {
    "moved": f"background-color: {charts.MOVED}",
    "new": f"background-color: {charts.NEW}",
}
CHANGE_LEGEND = "淡藍底：移防；淡紫底：新進先發"
LEVEL_COLUMN = "教練重視"
BEST_BG = "background-color: #f2f2f7"
BASIS_MARKS = {
    RECORD: "✓",
    DH_DEFAULT: "○",
    OVERRIDE_ADD: "＋",
    OVERRIDE_REMOVE: "✗",
    BELOW_THRESHOLD: "",
    NO_RECORD: "",
}


def data_argv(argv: Sequence[str] | None = None) -> tuple[str, ...]:
    """`streamlit run app.py -- 參數` 的參數。

    不是從 streamlit 啟動（例如 pytest 的 AppTest，`sys.argv` 是 pytest 的）時沒有參數。
    """
    argv = sys.argv if argv is None else argv
    if not argv or Path(argv[0]).name != Path(__file__).name:
        return ()
    return tuple(argv[1:])


def data_source(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="streamlit run src/roster_ready/app.py --", exit_on_error=False
    )
    handoff.add_source_arguments(parser, ROOT)
    parser.add_argument("--case-index", type=Path, help="真實案例索引（cpbl.case_handoff 產生）")
    try:
        args, unknown = parser.parse_known_args(list(argv))
    except argparse.ArgumentError as e:
        raise ValueError(f"參數不對：{e}") from e
    if unknown:
        raise ValueError(f"看不懂的參數 {unknown}")
    if args.case_index is not None:
        given = [handoff.option_flag(n) for n in handoff.SOURCE_OPTIONS if getattr(args, n)]
        if given:
            raise ValueError(f"--case-index 不能和 {' '.join(given)} 一起用")
    return args


CASE_KEYS: tuple[str, ...] = (
    "case_id",
    "team_id",
    "as_of_date",
    "cutoff_date",
    "model_version",
    "defense_version",
    "a",
)


def case_index(argv: Sequence[str]) -> list[dict]:
    """`--case-index` 的案例清單；沒有給時回傳空清單。"""
    args = data_source(argv)
    if args.case_index is None:
        return []
    path = args.case_index if args.case_index.is_absolute() else args.root / args.case_index
    try:
        cases = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"讀不了案例索引 {path}：{e}") from e
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"案例索引 {path.name} 沒有案例")
    for case in cases:
        lacking = [k for k in CASE_KEYS if not isinstance(case, dict) or k not in case]
        if lacking:
            raise ValueError(f"案例索引 {path.name} 的案例缺少 {lacking}")
    return cases


def case_label(case: Mapping) -> str:
    absent = "、".join(case.get("absent_names") or case.get("absent") or [])
    team = case.get("team_name") or case["team_id"]
    return f"{case['case_id']}｜{team}｜{absent} 缺陣｜{case['as_of_date']}"


RULE_FILE = ROOT / "config/eligibility.toml"


def file_stamp(source: handoff.Source) -> tuple[tuple[str, int, int] | None, ...]:
    """交接檔與資格規則的（路徑, 修改時間, 大小）。放進快取條件，檔案改了就重新讀、重新檢查。"""
    paths = (
        source.players,
        source.fielding,
        source.projections,
        source.projections_meta,
        source.defense,
        source.defense_meta,
        source.roster,
        source.overrides,
        source.candidates,
        RULE_FILE,
    )
    stamps = []
    for path in paths:
        try:
            st_ = path.stat()
        except OSError:
            stamps.append(None)
            continue
        stamps.append((str(path), st_.st_mtime_ns, st_.st_size))
    return tuple(stamps)


def load_data(
    argv: tuple[str, ...], case: Mapping | None = None
) -> tuple[scenario.Inputs, tuple[str, ...], dict[str, str], tuple]:
    """回傳（輸入, 名單檔的不可用球員, 名單檔的固定先發, 資料版本）。沒有參數時用假資料。

    `case` 是案例索引裡選中的案例（`--case-index`）；給了就讀那個案例的交接檔。
    資料版本是參數加上檔案的修改時間與大小；版本變了，`reset_player_state` 清掉舊名單的畫面狀態。
    """
    args = data_source(argv)
    if case is not None:
        source = handoff.Source(
            args.root,
            case["team_id"],
            case["as_of_date"],
            case["cutoff_date"],
            case["model_version"],
            case["defense_version"],
        )
        stamp = file_stamp(source)
        return (*_real_data(source, float(case["a"]), stamp), (argv, case["case_id"], stamp))
    source = handoff.source_from_args(args)
    if source is None:
        return (*_fake_data(), ("fake",))
    stamp = file_stamp(source)
    return (*_real_data(source, args.a, stamp), (argv, stamp))


# 教練設定與情境種類和名單無關，換資料時保留；其他畫面狀態（名單表的編輯、缺陣選擇、
# 上次的缺陣比較、球員視窗、球場圖選取等）都依球員，換資料時清掉。
KEEP_ON_NEW_DATA = ("level_", "gate_", "example", "case_kind", "case_pick", "data_version")


def reset_player_state(version: tuple) -> None:
    """同一個 session 裡資料改了（例如名單檔更新）就清掉依球員的畫面狀態。

    名單表的編輯以列號記住，舊的缺陣比較存的是舊名單的 ID；沿用會套到別人或查不到人。
    """
    previous = st.session_state.get("data_version")
    if previous is not None and previous != version:
        for key in list(st.session_state):
            if not str(key).startswith(KEEP_ON_NEW_DATA):
                del st.session_state[key]
    st.session_state["data_version"] = version


@st.cache_data(show_spinner="讀取資料…")
def _fake_data() -> tuple[scenario.Inputs, tuple[str, ...], dict[str, str]]:
    return scenario.fake_inputs(), (), {}


@st.cache_data(show_spinner="讀取資料…")
def _real_data(
    source: handoff.Source, a: float, stamp: tuple
) -> tuple[scenario.Inputs, tuple[str, ...], dict[str, str]]:
    """`stamp` 只當快取條件，函式裡不用：檔案變了 `stamp` 就不同，Streamlit 會重算。

    名稱不能以底線開頭，否則 Streamlit 不把它算進快取條件。
    """
    del stamp
    try:
        rule = eligibility.load_rule(RULE_FILE)
    except Exception as e:
        raise ValueError(f"讀不了資格規則 {RULE_FILE}：{type(e).__name__}: {e}") from e
    loaded = handoff.load(source, a, rule)
    return loaded.inputs, loaded.unavailable, dict(loaded.fixed)


@st.cache_data
def load_settings() -> tuple[coach.LevelScale, dict[str, coach.CoachSettings]]:
    return coach.load_level_scale(LEVELS_FILE), coach.load_all_settings(SETTINGS_DIR)


def jersey_numbers(inputs: scenario.Inputs) -> dict[str, int]:
    """背號頭像用的背號。真實資料的背號來源還沒定，沒有背號時頭像顯示人形。"""
    return dict(fake_data.FAKE_JERSEY_NO) if inputs.is_fake else {}


def pos_label(pos: str) -> str:
    return f"{pos} {POSITION_NAMES[pos]}"


def page_head(key: str, title: str, lede: str) -> None:
    """分頁頂端：標題和一句說明排在同一行，留給下面的結果更多版面。產品名放在側欄頂端。"""
    with st.container(
        key=f"page_head_{key}", horizontal=True, vertical_alignment="bottom", gap="medium"
    ):
        st.title(title, anchor=False, width="content")
        st.caption(lede)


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
    scale: coach.LevelScale, settings: dict[str, coach.CoachSettings], *, defense_v2: bool = False
) -> tuple[dict[str, str], dict[str, int]]:
    sb = st.sidebar
    sb.caption("陣容有備 Roster Ready")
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
    with sb.container(key="levels_group", gap=None):
        for pos in FIELD_POSITIONS:
            with st.container(
                horizontal=True,
                vertical_alignment="center",
                horizontal_alignment="distribute",
                wrap=False,
            ):
                st.markdown(
                    f"{pos}<small>{POSITION_NAMES[pos]}</small>",
                    unsafe_allow_html=True,
                    width="content",
                )
                levels[pos] = st.segmented_control(
                    pos_label(pos),
                    list(coach.LEVELS),
                    key=f"level_{pos}",
                    format_func=labels.get,
                    selection_mode="single",
                    required=True,
                    label_visibility="collapsed",
                )
    w = scale.weights
    table = "範例換算表" if scale.is_example else "換算表"
    defense_unit = "每 1 點守備指數" if defense_v2 else "每 1 標準差守備信任"
    sb.caption(
        f"背後換算（{table}，每場得分／{defense_unit}）："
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

NOT_FIXED = "不固定"  # 名單表「固定先發」的預設值；空值（None 或空字串）在表格上會顯示英文 None。


def roster_tab(
    inputs: scenario.Inputs,
    listed_unavailable: tuple[str, ...] = (),
    listed_fixed: dict[str, str] | None = None,
) -> tuple[tuple[str, ...], dict[str, str], list[str]]:
    """回傳（不可用球員, 固定先發, 衝突訊息）。有衝突時不求解，避免默默丟掉硬限制。

    `listed_unavailable`、`listed_fixed` 是名單檔上的狀態，當作表格的初始值。
    """
    st.subheader("今天的名單")
    st.caption("取消勾選「可上場」表示當天不可用（傷病、輪休）；健康基準與缺陣測試都會套用。")
    base = inputs.players[["player_id", "player_name"]].copy()
    base["value_per_game"] = inputs.value_per_pa.reindex(base["player_id"]).to_numpy() * inputs.a
    base["available"] = ~base["player_id"].isin(listed_unavailable)
    fixed_at = {pid: pos for pos, pid in (listed_fixed or {}).items()}
    base["fixed"] = [fixed_at.get(pid, NOT_FIXED) for pid in base["player_id"]]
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
                help="模型預估的每場得分，相對聯盟平均。",
            ),
            "available": st.column_config.CheckboxColumn("可上場"),
            "fixed": st.column_config.SelectboxColumn(
                "固定先發",
                options=[NOT_FIXED, *POSITIONS],
                required=True,
                help="指定此人一定守這個位置。",
            ),
        },
        width="stretch",
    )
    unavailable = tuple(edited.loc[~edited["available"], "player_id"])
    fixed_rows = edited[edited["fixed"].fillna(NOT_FIXED) != NOT_FIXED]
    fixed: dict[str, str] = {}
    conflicts: list[str] = []
    for pid, pos in zip(fixed_rows["player_id"], fixed_rows["fixed"], strict=True):
        if pos in fixed:
            conflicts.append(f"{pos} 同時指定給 {inputs.names[fixed[pos]]} 和 {inputs.names[pid]}")
            continue
        fixed[pos] = pid
    for msg in conflicts:
        st.error(f"固定先發衝突：{msg}。請只保留一位，修正前不計算推薦。", icon=ICON_ERROR)
    for pos, pid in fixed.items():
        if pid in unavailable:
            st.warning(f"{inputs.names[pid]} 不可上場，忽略「固定守 {pos}」。", icon=ICON_WARNING)
    return unavailable, fixed, conflicts


def roster_field_section(
    inputs: scenario.Inputs, sc: scenario.Scenario, report: scenario.Report
) -> None:
    """今天名單的健康基準陣容（目前教練設定，還沒有模擬缺陣）。

    改了「可上場」或「固定先發」時，和名單未調整時比較：移防淡藍底、新進先發淡紫底、不可上場灰字、
    固定先發標「固定」。沒改時只畫陣容，不標變動。
    """
    st.subheader("今天名單的健康基準陣容")
    if not report.healthy.feasible:
        show_infeasible(report.healthy.pure, report.names, "健康基準")
        return
    now = report.healthy.weighted.best
    if sc.unavailable or sc.fixed:
        default = scenario.run(inputs, dataclasses.replace(sc, unavailable=(), fixed={}))
        base = default.healthy.weighted.best.assignment if default.healthy.feasible else {}
        st.caption("還沒有模擬缺陣；和名單未調整時的健康基準比較（目前教練設定）。")
    else:
        base = now.assignment
        st.caption(
            "還沒有模擬缺陣；目前教練設定下的先發與守位。"
            "取消「可上場」或指定「固定先發」後，會標出和名單未調整時的差別。"
        )
    field_section(
        "roster_field",
        base,
        now,
        report,
        base_label="名單未調整時",
        label="今天名單的健康基準守備位置",
        gone=sc.unavailable,
        gone_label="不可上場",
        fixed=tuple(pos for pos, pid in sc.fixed.items() if now.assignment.get(pos) == pid),
    )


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
    st.error("\n".join(lines), icon=ICON_ERROR)


def lineup_columns(report: scenario.Report) -> dict[str, dict[str, str]]:
    h, o = report.healthy, report.outage
    return {
        "健康基準（加權）": h.weighted.best.assignment,
        "缺陣後・純打擊": o.pure.best.assignment,
        "缺陣後・加權": o.weighted.best.assignment,
    }


def level_text(levels: Mapping[str, str], pos: str) -> str:
    return coach.LEVEL_LABELS[levels[pos]] if pos in levels and pos != "DH" else "—"


def lineup_table(report: scenario.Report) -> pd.DataFrame:
    """陣容比較表：第一欄是各守位的教練重視（DH 沒有守備偏好，標 —），其後三套配置。"""
    names, levels = report.names, report.scenario.levels
    frame = pd.DataFrame(
        {k: {pos: names[v[pos]] for pos in POSITIONS} for k, v in lineup_columns(report).items()}
    )
    frame.insert(0, LEVEL_COLUMN, [level_text(levels, pos) for pos in POSITIONS])
    frame.index = [pos_label(p) for p in POSITIONS]
    return frame


def level_style(levels: Mapping[str, str], pos: str) -> str:
    """偏好欄的字色：橘＝重打擊、灰＝平衡、青＝重守備，和側欄、球場圖圓點一致。"""
    if pos == "DH" or pos not in levels:
        return f"color: {charts.TICK}"
    return f"color: {charts.LEVEL_INK[levels[pos]]}; font-weight: 600"


def lineup_styles(report: scenario.Report) -> pd.DataFrame:
    """陣容比較表的樣式：和健康基準比，移防淡藍、新進先發淡紫；粗體是純打擊與加權推薦不同。"""
    cols = lineup_columns(report)
    base, pure, weighted = cols.values()
    levels = report.scenario.levels
    rows = []
    for pos in POSITIONS:
        row = {LEVEL_COLUMN: level_style(levels, pos), next(iter(cols)): ""}
        for name, assign in list(cols.items())[1:]:
            row[name] = STATE_BG.get(charts.change_state(base, assign, pos), "")
        if pure[pos] != weighted[pos]:
            row["缺陣後・加權"] = "; ".join(filter(None, [row["缺陣後・加權"], "font-weight: 700"]))
        rows.append(row)
    return pd.DataFrame(rows, index=[pos_label(p) for p in POSITIONS])


def outage_tab(
    inputs: scenario.Inputs, sc: scenario.Scenario, unavailable
) -> tuple[tuple[str, ...], str]:
    """缺陣測試分頁；回傳選定的缺陣球員與情境種類，給補強比較與結果說明沿用。"""
    absent = absent_picker(inputs, unavailable)
    report = scenario.run(inputs, dataclasses.replace(sc, absent=absent))
    outage_body(report)
    # 情境種類只影響下載資料的標示，放在結果下面，第一個畫面留給結果。
    st.subheader("下載")
    kind = case_kind_picker(inputs)
    st.download_button(
        "下載缺陣結果與設定",
        data=export_json(report, kind),
        file_name="roster-ready-outage.json",
        mime="application/json",
        on_click="ignore",
    )
    return absent, kind


def case_kind_picker(inputs: scenario.Inputs) -> str:
    """假設情境或真實缺陣案例；預設假設，假資料只能是假設。"""
    if inputs.is_fake or "case_kind" not in st.session_state:
        st.session_state["case_kind"] = "hypothetical"
    kind = st.segmented_control(
        "這次缺陣是",
        list(CASE_KINDS),
        key="case_kind",
        format_func=CASE_KINDS.get,
        required=True,
        disabled=inputs.is_fake,
        help="選「真實缺陣案例」前，請確認這次缺陣真的發生過。假資料一律是假設情境。",
        # 固定先發衝突時不會畫出來；保留選擇，修正後不回到預設。
        persist_state="page",
    )
    if kind == "hypothetical":
        st.caption("假設情境：這次缺陣不是實際發生的事件；下載的資料也標為假設。")
    else:
        st.caption("真實缺陣案例：下載的資料標為真實。")
    return kind


def absent_picker(inputs: scenario.Inputs, unavailable) -> tuple[str, ...]:
    names = inputs.names
    choices = [p for p in inputs.roster if p not in unavailable]
    if "absent" not in st.session_state:
        st.session_state["absent"] = [p for p in ("FK005",) if p in choices]
    # 名單上改成不可用的人不能再選；球員資訊視窗加進來的人也要在選項內
    st.session_state["absent"] = [p for p in st.session_state["absent"] if p in choices]
    absent = st.multiselect(
        "模擬哪些球員缺陣",
        choices,
        format_func=lambda p: f"{names[p]}（{p}）",
        key="absent",
        # 固定先發衝突時不會畫出來；保留選擇，修正後不回到預設。
        persist_state="page",
    )
    return tuple(absent)


def outage_body(report: scenario.Report) -> None:
    """第一個畫面：一句話代價，下面是球場圖，旁邊是最近一次調整、缺陣守位的理由和移防鏈。

    1280×720 時這一塊（代價到球場圖）在同一個畫面裡，改側欄設定不必捲動就看得到變化。
    指標卡、陣容比較和翻轉區間放在下面。
    """
    names = report.names
    sc = report.scenario
    change = change_note(report)
    if not report.healthy.feasible:
        show_infeasible(report.healthy.pure, names, "健康基準")
        return
    if not report.outage.feasible:
        show_infeasible(report.outage.pure, names, "缺陣後")
        depth_section(report)
        return

    cost = report.cost(weighted=True)
    pure_cost = report.cost(weighted=False)
    if sc.absent:
        who = "、".join(names[p] for p in sc.absent)
        st.container(key="outage_cost").markdown(
            f"{who}缺陣後，照目前教練設定排：{reason_card.cost_text(cost)}"
        )

    # 球場圖固定寬度；空間不夠時右欄自動換到下一行，不壓縮球場圖
    row = st.container(horizontal=True, wrap=True, gap="small", key="outage_field_row")
    left, right = row.container(width=charts.FIELD_WIDTH), row.container(width=290)
    with left:
        depth = report.depth()
        field_section(
            "outage_field",
            report.healthy.weighted.best.assignment,
            report.outage.weighted.best,
            report,
            single_points=tuple(depth.loc[depth["single_point"], "position"]),
            base_label="健康基準",
            label="缺陣後加權推薦的守備位置",
        )
    with right:
        if change:
            with st.container(key="outage_change"):
                st.markdown("**最近一次調整**")
                st.markdown("\n".join(f"- {k}：{v}" for k, v in change))
        vacated_reasons(report)
        moves_section(report)

    diff = coach.compare(report.outage.pure.best, report.outage.weighted.best)
    if diff.same:
        st.info("在目前的教練設定下，加權推薦和純打擊相同。", icon=ICON_INFO)
    else:
        parts = [f"{pos} 純打擊排 {names[a]}，加權改排 {names[b]}" for pos, a, b in diff.changed]
        st.info("加權與純打擊的差異：" + "；".join(parts) + "。", icon=ICON_INFO)
    st.caption(
        "大字是缺陣後的數值：進攻是相對聯盟平均的每場得分，守備偏好是目前教練設定下的點數。"
        "下方小字是和原本陣容（健康基準）相差多少。"
    )
    m1, m2, m3 = st.columns(3)
    m1.metric(
        "進攻・加權推薦",
        f"{cost['batting_outage']:+.3f}",
        delta=f"{-cost['batting_loss']:+.3f} 每場",
        delta_color="off",
        help="只計進攻：九人每場得分加總，相對聯盟平均。固定 Marcel 是點估計，沒有可信區間。",
    )
    m2.metric(
        "進攻・純打擊",
        f"{pure_cost['batting_outage']:+.3f}",
        delta=f"{-pure_cost['batting_loss']:+.3f} 每場",
        delta_color="off",
    )
    m3 = m3.container(key="metric_preference")
    m3.metric(
        "守備偏好分・加權",
        f"{cost['preference_outage']:+.3f} 點",
        delta=f"{cost['preference_outage'] - cost['preference_healthy']:+.3f} 點",
        delta_color="off",
        help=(
            f"守備重視權重 × {report.inputs.defense_label}，加總九個守位。"
            f"{reason_card.PREFERENCE_NOTE}"
        ),
    )

    st.subheader("陣容比較")
    st.caption(
        f"和健康基準比，{CHANGE_LEGEND}；粗體：純打擊與加權推薦不同的守位。"
        "教練重視的顏色和側欄一致：橘＝重打擊、灰＝平衡、青＝重守備。"
    )
    frame = lineup_table(report)
    styles = lineup_styles(report)
    st.dataframe(frame.style.apply(lambda _: styles, axis=None), width="stretch")

    depth_section(report)
    flip_section(report)


def change_note(report: scenario.Report) -> tuple[tuple[str, str], ...] | None:
    """和上一次執行比，設定變了就更新「最近一次調整」；沒變（例如只切換翻轉守位）就沿用。"""
    now = changes.snapshot(report)
    prev = st.session_state.get("outage_last")
    if prev is not None:
        note = changes.describe(prev, now, report.names)
        if note is not None:
            st.session_state["outage_change"] = note
    st.session_state["outage_last"] = now
    return st.session_state.get("outage_change")


def vacated_reasons(report: scenario.Report) -> None:
    """缺陣球員原本守位的一句理由（完整理由卡在「結果說明」）。"""
    names = report.names
    healthy = report.healthy.weighted.best.assignment
    vacated = [pos for pos in POSITIONS if healthy[pos] in report.scenario.absent]
    if not vacated:
        return
    expl = reason_card.explain(report)
    with st.container(key="outage_reason"):
        for pos in vacated:
            card = expl.card(pos)
            st.markdown(f"**{pos} 為什麼排{names[card.pick.player_id]}**")
            st.markdown(reason_card.reason_text(card, names))
        st.caption("完整理由卡在「結果說明」。")


def moves_section(report: scenario.Report) -> None:
    st.subheader("移防鏈")
    st.caption("健康基準 → 缺陣後，加權推薦。")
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
    st.container(key="moves").markdown("\n".join(lines) if lines else "陣容不變。")


def field_section(
    key: str,
    base: dict[str, str],
    now: sv.Lineup,
    report: scenario.Report,
    *,
    single_points: tuple[str, ...] = (),
    base_label: str,
    label: str,
    candidate: reinforcement.CandidateInfo | None = None,
    gone: tuple[str, ...] | None = None,
    gone_label: str = "缺陣",
    fixed: tuple[str, ...] = (),
) -> None:
    """球場圖（設計系統 FieldDiagram）。點守位或缺陣註記開球員資訊視窗。

    圖表的選取狀態會一直留著，所以每次點選後換一個 key（nonce），讓下一次點同一人也能再開。
    """
    names = dict(report.names)
    if candidate is not None:
        names[candidate.candidate_id] = candidate.name
    gone = report.scenario.absent if gone is None else gone
    data = charts.field_data(
        base,
        now.assignment,
        names,
        gone,
        single_points,
        gone_label=gone_label,
        fixed=fixed,
        levels=report.scenario.levels,
    )
    nonce = st.session_state.get(f"{key}_nonce", 0)
    chart_key = f"{key}_{nonce}"

    def picked() -> None:
        chosen = st.session_state[chart_key].selection.get("player") or []
        if chosen:
            st.session_state["sheet"] = (key, chosen[0]["player_id"])
            st.session_state[f"{key}_nonce"] = nonce + 1

    st.altair_chart(
        charts.field_chart(data, label),
        key=chart_key,
        on_select=picked,
        selection_mode="player",
        width="content",
    )
    legend = []
    states = set(data["pills"]["state"])
    kinds = [
        txt
        for st_, txt in (("moved", "淡藍底＝移防"), ("new", "淡紫底＝新進先發"))
        if st_ in states
    ]
    if kinds:
        legend.append(f"和{base_label}比：{'、'.join(kinds)}")
    legend.append("位置旁圓點：橘＝重打擊、灰＝平衡、青＝重守備")
    if not data["heads"].empty:
        legend.append("箭頭：移防")
    if not data["notes"].empty:
        legend.append(f"灰字：{gone_label}（原守此位）")
    if not data["pins"].empty:
        legend.append("固定：名單設定指定的先發")
    if single_points:
        legend.append("⚠：只剩一人能守")
    legend.append("點球員看資訊")
    st.caption("；".join(legend) + "。")

    sheet = st.session_state.get("sheet")
    if sheet and sheet[0] == key:
        del st.session_state["sheet"]
        info = player.profile(report, sheet[1], now, jersey_numbers(report.inputs), candidate)
        player_dialog(
            info,
            sheet[1] not in report.scenario.unavailable,
            defense_v2=bool(report.inputs.defense_v2_note),
            rebas=rebas_media.has_rebas_page(
                info.player_id, is_fake=report.inputs.is_fake, is_candidate=info.is_candidate
            ),
        )


def avatar_html(info: player.Profile, *, rebas: bool = False) -> str:
    """球員頭像（設計系統 Avatar）。

    `rebas` 為真（真實資料、Rebas 球員 ID）時疊上 Rebas 球員照片（野球革命已授權），
    名字下方加 Rebas 球員頁連結。照片載入失敗時圖是空的，露出底下的背號或人形。
    """
    # 人形用 CSS 背景圖（`.rr-avatar.person`）：st.html 的消毒會拿掉內嵌 <svg>。
    kind = "rr-avatar person" if info.jersey_no is None else "rr-avatar"
    if info.jersey_no is None:
        inner = ""
        label = f"{info.name}，沒有背號"
    else:
        inner = f'<span class="n">{info.jersey_no}</span>'
        label = f"{info.name}，背號 {info.jersey_no}"
    link = ""
    if rebas:
        src = rebas_media.photo_src(info.player_id)
        inner += f'<img src="{html.escape(src)}" alt="" loading="lazy">'
        label = f"{info.name} 的照片"
        url = rebas_media.player_url(info.player_id)
        link = (
            f'<p class="link"><a href="{html.escape(url)}" target="_blank" '
            'rel="noopener noreferrer">在 Rebas 看完整數據 ↗</a></p>'
            f'<p class="credit">{html.escape(rebas_media.PHOTO_CREDIT)}</p>'
        )
    sub = (f"背號 {info.jersey_no}・" if info.jersey_no is not None else "") + info.player_id
    return (
        '<div class="rr-who">'
        f'<span class="{kind}" role="img" aria-label="{html.escape(label)}">{inner}</span>'
        f'<div><p class="role">{html.escape(info.role)}</p>'
        f'<p class="name">{html.escape(info.name)}</p>'
        f'<p class="sub">{html.escape(sub)}</p>{link}</div></div>'
    )


def set_absent(player_id: str, on: bool) -> None:
    current = list(st.session_state.get("absent", []))
    if on and player_id not in current:
        current.append(player_id)
    if not on:
        current = [p for p in current if p != player_id]
    st.session_state["absent"] = current


@st.dialog("球員資訊")
def player_dialog(
    info: player.Profile, can_simulate: bool, *, defense_v2: bool = False, rebas: bool = False
) -> None:
    """球員資訊視窗（設計系統 PlayerSheet）。只列已經算好的數字，不另外估計。"""
    st.html(avatar_html(info, rebas=rebas))
    rows = [
        ("進攻（每場，相對聯盟平均）", f"{info.offense_per_game:+.3f}（{info.offense_source}）")
    ]
    if info.position and info.position != "DH":
        unit = "（指數）" if defense_v2 else " SD（模型）"
        trust = (
            "沒有資料（以 0 代理）"
            if info.defense_trust is None
            else f"{info.defense_trust:+.1f}{unit}"
        )
        label = "守備指數" if defense_v2 else "守備信任"
        if info.quality_note:
            trust += f"（{info.quality_note}）"
        rows.append((f"{info.position} {label}", trust))
        rows.append((f"{info.position} 目前設定", info.level or "—"))
    with st.container(key="sheet_facts", gap=None):
        for k, v in rows:
            st.markdown(
                f"<span>{html.escape(k)}</span><b>{html.escape(v)}</b>", unsafe_allow_html=True
            )
    st.markdown("**可守守位**")
    if info.eligible:
        frame = pd.DataFrame(
            {
                "守位": [
                    r.position + ("（今天）" if r.position == info.position else "")
                    for r in info.eligible
                ],
                "累計先發": [r.starts for r in info.eligible],
                "來源": [r.source for r in info.eligible],
            }
        )
        if defense_v2:
            frame["評價備註"] = [r.quality_note for r in info.eligible]
        st.dataframe(
            frame,
            hide_index=True,
            width="stretch",
            column_config={"累計先發": st.column_config.NumberColumn(format="%d 場")},
        )
    else:
        st.caption("沒有守位資格（只能 DH）。")
    if info.is_candidate:
        if info.note:
            st.caption(info.note)
        return
    if info.role == "缺陣":
        if st.button("取消缺陣", on_click=set_absent, args=(info.player_id, False)):
            st.rerun()
    elif can_simulate:
        if st.button("模擬他缺陣", on_click=set_absent, args=(info.player_id, True)):
            st.rerun()
        st.caption("會加到「缺陣測試」的缺陣名單，補強比較也沿用。")


def depth_section(report: scenario.Report) -> None:
    st.subheader("缺陣後各守位還能排誰")
    names = report.names
    depth = report.depth()
    sc = report.scenario
    everyone = {p for p in report.inputs.roster if p not in sc.unavailable and p not in sc.absent}

    def who(players) -> str:
        # DH 通常人人都能排；全列出來會超出欄寬，改寫成一句
        if len(players) > 3 and set(players) == everyone:
            return "所有可上場的球員"
        return "、".join(names[p] for p in players)

    view = pd.DataFrame(
        {
            "守位": [pos_label(p) for p in depth["position"]],
            "可排人數": depth["count"],
            "人選": [who(ps) for ps in depth["players"]],
            "提醒": [
                "⚠ 單點依賴" if s else ("❌ 無人可排" if c == 0 else "")
                for s, c in zip(depth["single_point"], depth["count"], strict=True)
            ],
        }
    )
    st.dataframe(
        view,
        hide_index=True,
        width="stretch",
        column_config={
            "守位": st.column_config.TextColumn(width="small"),
            "可排人數": st.column_config.NumberColumn(width="small"),
            "人選": st.column_config.TextColumn(width="large"),
        },
    )


def weighted_changes_section(report: scenario.Report) -> None:
    pure, weighted = report.outage.pure, report.outage.weighted
    changed = coach.compare(pure.best, weighted.best).changed
    if not changed:
        return
    scores = weighted.scores
    names = report.names
    with st.expander("加權改排的守位與分數"):
        st.caption("分數是各球員在該守位的貢獻。完整推薦取決於九席配置。")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "守位": pos_label(pos),
                        "配置": label,
                        "球員": names[pid],
                        "進攻（每場得分）": scores.batting.at[pos, pid],
                        "守備偏好分（點）": scores.defense_preference.at[pos, pid],
                    }
                    for pos, a, b in changed
                    for label, pid in (("純打擊", a), ("加權", b))
                ]
            ),
            hide_index=True,
        )


def flip_section(report: scenario.Report) -> None:
    weighted_changes_section(report)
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
        # 固定先發衝突時不會畫出來；保留選擇，修正後不回到預設。
        persist_state="page",
    )
    result = report.flips(pos)
    st.caption(
        f"掃描 {pos} 權重 0 到 {high:g}（重守備的兩倍）；只重新求解，不重跑模型。",
        help=f"差距在 {sv.TOLERANCE:g} 每場得分以內視為同分，不列為翻轉。",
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
        st.success(f"推薦不變：{pos} 權重在 0 到 {high:g} 之間都由 {who} 先發。", icon=ICON_SUCCESS)
    else:
        flips = "、".join(f"{x:.4f}" for x in result.flips)
        st.warning(
            f"{pos} 的推薦會在權重 {flips} 改變；目前設定為 {current:g}。", icon=ICON_WARNING
        )
    st.altair_chart(charts.flip_timeline(result, pos, names, marks, current), width="stretch")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    for p in result.point_ties:
        st.caption(f"權重 {p.w:.4f} 這一點：{names[p.lineup.assignment[pos]]} 同分。")


# --- 補強比較 ---


def candidate_label(info: reinforcement.CandidateInfo) -> str:
    return source_label(info.name, info.candidate_id, info.positions_assumed, info.value_assumed)


def source_label(name: str, cid: str, positions_assumed: bool, value_assumed: bool) -> str:
    tags = []
    if positions_assumed:
        tags.append("守位假設")
    if value_assumed:
        tags.append("能力假設")
    return f"{name}（{cid}）" + (f"〔{'、'.join(tags)}〕" if tags else "")


# 真實案例的候選人是事後挑的（缺陣日之後才上一軍、守位用整季紀錄），不是當時可用的名單。
HINDSIGHT_NOTE = (
    "事後假設情境：候選人是用缺陣日之後的資訊預選的（之後才上一軍的人，守位用整季紀錄），"
    "缺陣當天不一定能升上來。這裡比較的是「如果當時有這些人」，不是當時可用名單的回測。"
)


def reinforcement_tab(inputs: scenario.Inputs, sc: scenario.Scenario, hindsight: bool) -> None:
    """`hindsight`：真實資料的真實案例（從案例索引開，或使用者選了真實缺陣案例）；
    這時候選人是事後挑的，用了缺陣日之後的資訊。"""
    names = inputs.names
    if inputs.candidates is None or inputs.candidates.empty:
        st.info(
            "沒有補強候選人資料（data/manual/candidates_{球隊}_{名單日期}.csv）。", icon=ICON_INFO
        )
        return
    table = reinforcement.validate_candidates(inputs.candidates)
    who = "、".join(names[p] for p in sc.absent) or "（未選缺陣球員，與健康名單比較）"
    st.caption(f"情境沿用「缺陣測試」與側欄設定。缺陣：{who}。每位候選人分別加入名單後重新求解。")
    if hindsight:
        st.warning(HINDSIGHT_NOTE, icon=":material/history:")

    labels = {
        str(row["candidate_id"]): source_label(
            str(row["name"]),
            str(row["candidate_id"]),
            *reinforcement.assumption_flags(inputs, row),
        )
        for _, row in table.iterrows()
    }
    ids = list(table["candidate_id"])
    # 換案例時 reset_player_state 會清掉 "candidates"，但瀏覽器（persist_state）還留著上一案的選擇，
    # 只給 default 時畫面會顯示上一案的人。和缺陣選擇一樣，每次都把值寫進 session_state。
    if "candidates" not in st.session_state:
        st.session_state["candidates"] = ids
    st.session_state["candidates"] = [c for c in st.session_state["candidates"] if c in ids]
    chosen = st.multiselect(
        "比較哪些候選人",
        ids,
        format_func=labels.__getitem__,
        key="candidates",
        # 固定先發衝突時不會畫出來；保留選擇，修正後不回到預設。
        persist_state="page",
    )
    if not chosen:
        st.info("請至少選一位候選人。", icon=ICON_INFO)
        return
    result = reinforcement.compare(inputs, sc, inputs.candidates, chosen)

    mode = st.segmented_control(
        "比較依據",
        ["加權", "純打擊"],
        default="加權",
        key="reinforce_mode",
        # 固定先發衝突時不會畫出來；保留選擇，修正後不回到預設。
        persist_state="page",
        format_func=lambda m: "目前教練設定（加權）" if m == "加權" else "純打擊",
        required=True,
    )
    weighted = mode != "純打擊"
    summary_section(result, weighted)
    candidates_section(result)
    detail_section(result, weighted)


def candidates_section(result: reinforcement.Comparison) -> None:
    """候選人資料收在比較表下面；假設標籤已經在多選和比較表的名字上。"""
    notes = []
    for opt in result.options:
        c = opt.candidate
        if c.listed_not_eligible:
            listed = "、".join(c.listed_not_eligible)
            notes.append(
                f"{c.name}：候選人表列出的 {listed} 沒有資格（紀錄未達門檻或人工移除），不排。"
            )
        if c.defense_missing:
            notes.append(
                f"{c.name}：{'、'.join(c.defense_missing)} 沒有"
                f"{result.base.report.inputs.defense_label}，以 0（平均）代理。"
            )
    title = "候選人資料（可守守位、能力來源）" + (f"・{len(notes)} 則備註" if notes else "")
    with st.expander(title):
        candidates_table(result)
        for note in notes:
            st.caption(note)


def candidates_table(result: reinforcement.Comparison) -> None:
    rows = []
    a = result.base.report.inputs.a
    for opt in result.options:
        c = opt.candidate
        rows.append(
            {
                "候選人": f"{c.name}（{c.candidate_id}）",
                "可守守位": "、".join(c.eligible_positions) or "（只能 DH）",
                "守位來源": "假設" if c.positions_assumed else "紀錄",
                "進攻價值（每場）": c.value_per_pa * a,
                "能力來源": "假設" if c.value_assumed else "模型",
                "備註": c.note,
            }
        )
    st.dataframe(
        pd.DataFrame(rows),
        hide_index=True,
        width="stretch",
        column_config={
            "進攻價值（每場）": st.column_config.NumberColumn(format="%+.3f"),
        },
    )


def summary_section(result: reinforcement.Comparison, weighted: bool) -> None:
    st.subheader("比較")
    if not result.base.feasible:
        st.error("不補強時九席排不滿。下表標出哪些候選人能補上缺口。", icon=ICON_ERROR)
    summary = result.summary(weighted)
    labels = ["不補強"] + [candidate_label(o.candidate) for o in result.options]
    rows = []
    for label, (_, r), opt in zip(
        labels, summary.iterrows(), (result.base, *result.options), strict=True
    ):
        if not r["feasible"]:
            rows.append({"選項": label, "先發守位": "九席排不滿"})
            continue
        if opt.candidate is None:
            where = "—"
        else:
            where = r["starts_at"] if isinstance(r["starts_at"], str) else "不先發"
            if r["fills_gap"]:
                where += "（補上缺口）"
        rows.append(
            {
                "選項": label,
                "先發守位": where,
                "進攻（每場）": r["batting"],
                "相較不補強": r["recovered"],
                "距健康基準": r["gap_to_healthy"],
                "守備偏好分（點）": r["preference"],
                "移防人數": r["moves"],
            }
        )
    if weighted:
        st.caption(
            "依目前教練設定（加權）的配置分數排序。★ 是配置分數最高的選項，"
            "不一定是進攻回升最多的人。"
        )
    else:
        st.caption("顯示純打擊排出的陣容；順序沿用加權配置分數的排名，方便和加權結果對照。")
    frame = pd.DataFrame(rows)
    best = next((i for i, o in enumerate(result.options, start=1) if o.feasible), None)
    if best is not None and weighted:
        frame.loc[best, "選項"] = "★ " + frame.loc[best, "選項"]
    number = st.column_config.NumberColumn(format="%+.3f")
    styled = frame.style
    if best is not None and weighted:
        styled = styled.apply(lambda row: [BEST_BG if row.name == best else ""] * len(row), axis=1)
    st.dataframe(
        styled,
        hide_index=True,
        width="stretch",
        column_config={
            "進攻（每場）": number,
            "相較不補強": number,
            "距健康基準": number,
            "守備偏好分（點）": number,
        },
    )
    st.caption(
        "進攻是每場得分（相對聯盟平均），只計進攻。「相較不補強」正數表示進攻回升；"
        "「距健康基準」正數表示還差多少。守備偏好分是教練偏好，不是少失分，不和進攻相加。"
    )


def detail_section(result: reinforcement.Comparison, weighted: bool) -> None:
    st.subheader("單一候選人細節")
    options = {o.candidate.candidate_id: o for o in result.options}
    cid = st.selectbox(
        "看哪一位",
        list(options),
        format_func=lambda c: candidate_label(options[c].candidate),
        key="reinforce_detail",
        # 固定先發衝突時不會畫出來；保留選擇，修正後不回到預設。
        persist_state="page",
    )
    opt = options[cid]
    names = {**result.base.report.names, cid: opt.candidate.name}
    if not opt.feasible:
        show_infeasible(opt.plan.pure, names, "加入後")
        return
    after = opt.lineup(weighted)
    where = opt.position_of_candidate(weighted)
    if where is None:
        why = reinforcement.not_starting_reason(opt, weighted)
        st.info(f"在目前設定下，{opt.candidate.name} 不會先發：{why}。", icon=ICON_INFO)
    else:
        st.success(f"{opt.candidate.name} 先發守 {pos_label(where)}。", icon=ICON_SUCCESS)
    if not result.base.feasible:
        frame = pd.DataFrame(
            {"補強後": {pos_label(p): names[after.assignment[p]] for p in POSITIONS}}
        )
        st.dataframe(frame, width="stretch")
        return
    before = result.base.lineup(weighted)
    row = st.container(horizontal=True, wrap=True, gap="medium", key="detail_field_row")
    left, right = row.container(width=charts.FIELD_WIDTH), row.container(width=320)
    with left:
        field_section(
            "detail_field",
            before.assignment,
            after,
            opt.report,
            base_label="不補強",
            label=f"補強後（{opt.candidate.name}）的守備位置",
            candidate=opt.candidate,
        )
    right.markdown("**移防**")
    frame = pd.DataFrame(
        {
            "不補強": {pos_label(p): names[before.assignment[p]] for p in POSITIONS},
            "補強後": {pos_label(p): names[after.assignment[p]] for p in POSITIONS},
        }
    )

    def mark(f: pd.DataFrame) -> pd.DataFrame:
        styles = pd.DataFrame("", index=f.index, columns=f.columns)
        styles["補強後"] = [
            STATE_BG.get(charts.change_state(before.assignment, after.assignment, p), "")
            for p in POSITIONS
        ]
        return styles

    lines = []
    for m in scenario.diff_moves(before, after):
        who = names[m.player_id]
        if not m.before:
            lines.append(f"- {who} 進入先發，守 {m.after}")
        elif not m.after:
            lines.append(f"- {who} 退出先發（原守 {m.before}）")
        else:
            lines.append(f"- {who}：{m.before} → {m.after}")
    right.container(key="detail_moves").markdown("\n".join(lines) if lines else "陣容不變。")
    st.caption(f"和不補強比，{CHANGE_LEGEND}。")
    st.dataframe(frame.style.apply(mark, axis=None), width="stretch")


# --- 結果說明（理由卡，#23） ---


def explain_tab(
    inputs: scenario.Inputs,
    sc: scenario.Scenario,
    settings: dict[str, coach.CoachSettings],
    case_kind: str,
) -> None:
    names = inputs.names
    report = scenario.run(inputs, sc)
    expl = reason_card.explain(report)
    st.container(key="verdict").markdown(reason_card.headline(expl, names))
    if not expl.feasible:
        if not report.healthy.feasible:
            show_infeasible(report.healthy.pure, names, "健康基準")
        else:
            show_infeasible(report.outage.pure, names, "缺陣後")
        st.caption("排不滿時沒有推薦先發，所以沒有理由卡。")
        return

    setting_id = reason_card.matching_setting(sc, settings)
    with st.container(key="explain_settings"):
        st.subheader("這次的設定")
        rows = reason_card.settings_rows(expl, setting_id, EXAMPLE_NAMES)
        rows.insert(1, ("情境", CASE_KINDS[case_kind]))
        st.markdown("\n".join(f"- **{k}**：{v}" for k, v in rows))
        st.caption(" ".join(reason_card.standing_notes(inputs)))

    st.subheader("為什麼換人")
    defense_label = inputs.defense_label
    if not expl.changed:
        st.info("和健康基準相比沒有守位換人。", icon=ICON_INFO)
    for card in expl.changed:
        why_card(card, names, "守備信任（SD）" if not inputs.defense_v2_note else defense_label)

    st.subheader("其他守位")
    st.caption("粗體：只改這個守位的等級就會換人。")
    view = other_positions(expl.unchanged, names).set_index("守位")
    bold = {pos_label(c.position): c.level_sensitive for c in expl.unchanged}
    # st.table 會自動換行；st.dataframe 的長句欄位在窄螢幕會被截掉。
    with st.container(key="other_positions"):  # theme.css：只讓最後一欄換行
        st.table(
            view.style.apply(
                lambda r: ["font-weight: 700" if bold[r.name] else ""] * len(r), axis=1
            )
        )
    # 提醒是整句話，放在表格最右欄會被截到看不見；改列在表格下面。
    for c in expl.unchanged:
        if c.warnings:
            st.caption(f"⚠ {pos_label(c.position)}：" + "；".join(c.warnings))

    with st.expander("每個守位的完整數字"):
        st.dataframe(full_numbers(expl, names, defense_label), hide_index=True, width="stretch")
        st.caption(
            "次佳：把推薦人選從這個守位拿掉後重新求解的最佳配置；差距是整套陣容（含連鎖移防），"
            "推薦配置 − 次佳配置。進攻與守備偏好分分開列，不相加。"
        )
        # 翻轉提示是整句話，放在表格欄位裡會被截斷；逐守位列在表格下面。
        st.markdown("**翻轉提示與提醒**")
        st.markdown("\n".join(full_notes(expl, names)))


def _num(x: float | None, digits: int = 3) -> str:
    if x is None:
        return "—"
    return f"{x:+.{digits}f}".replace("-", "−")


def why_card(card: reason_card.Card, names: dict[str, str], defense_label: str) -> None:
    pick, alt = card.pick, card.alternative
    with st.container(border=True, key=f"why_{card.position}"):
        moved = any(m.player_id == pick.player_id and m.before for m in card.moves)
        tag, kind = ("移防", "moved") if moved else ("新進先發", "new")
        st.markdown(
            f"#### {html.escape(pos_label(card.position))}・{html.escape(names[pick.player_id])}"
            f'<span class="rr-tag rr-tag-{kind}">{tag}</span>',
            unsafe_allow_html=True,
        )
        st.markdown(reason_card.reason_text(card, names))
        left, right = st.columns(2, gap="large")
        rows = {"進攻（每場）": [_num(pick.batting)]}
        if not pick.is_dh:
            rows[defense_label] = [_trust(pick)]
            rows[f"守備偏好分（點，× {pick.weight:g}）"] = [_num(pick.preference)]
        columns = [names[pick.player_id]]
        if alt is not None:
            columns.append(f"{names[alt.side.player_id]}（次佳）")
            rows["進攻（每場）"].append(_num(alt.side.batting))
            if not pick.is_dh:
                rows[defense_label].append(_trust(alt.side))
                rows[f"守備偏好分（點，× {pick.weight:g}）"].append(_num(alt.side.preference))
        left.dataframe(pd.DataFrame(rows, index=columns).T, width="stretch")
        left.caption(
            "各列分開看，不加總。這是這個守位的兩人；連鎖移防的影響算在上面那句的整套差距裡。"
        )
        facts = [
            "**移防**：" + ("；".join(reason_card.move_text(m, names) for m in card.moves) or "無"),
            f"**健康時**：{names[card.healthy_player]} 守 {card.position}",
            f"**改設定會怎樣**：{reason_card.level_text(card, names)}",
            f"**翻轉提示**：{reason_card.flip_text(card, names)}",
        ]
        if card.gate_excluded:
            who = "、".join(names[p] for p in card.gate_excluded)
            facts.append(f"**只因門檻被排除**：{who}")
        right.markdown("\n\n".join(facts))
        for w in card.warnings:
            right.caption(f"⚠ {w}")


def _trust(side: reason_card.Side) -> str:
    if side.trust is None:
        return "—"
    if side.trust_missing:
        return "缺資料（以 0 代理）"
    value = _num(side.trust, 1)
    return f"{value}（{side.quality_note}）" if side.quality_note else value


def _no_alternative(card: reason_card.Card) -> str:
    return "固定先發" if card.fixed else "無人可替"


def other_positions(cards: tuple[reason_card.Card, ...], names: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "守位": [pos_label(c.position) for c in cards],
            "先發": [names[c.pick.player_id] for c in cards],
            "進攻（每場）": [_num(c.pick.batting) for c in cards],
            "次佳": [
                f"{names[c.alternative.side.player_id]}（{_num(c.alternative.side.batting)}）"
                if c.alternative
                else _no_alternative(c)
                for c in cards
            ],
            "改設定會不會換人": [reason_card.level_text(c, names) for c in cards],
        }
    )


def full_numbers(
    expl: reason_card.Explanation, names: dict[str, str], defense_label: str
) -> pd.DataFrame:
    rows = []
    for c in expl.cards:
        alt = c.alternative
        rows.append(
            {
                "守位": c.position,
                "推薦": names[c.pick.player_id],
                "進攻": _num(c.pick.batting),
                defense_label: _trust(c.pick),
                "權重": "—" if c.pick.weight is None else f"{c.pick.weight:g}",
                "偏好分（點）": "—" if c.pick.is_dh else _num(c.pick.preference),
                # 混用數字和「—」會讓 Arrow 轉換失敗（main 上原本的警告），統一用文字
                "累計先發": "—" if c.starts is None else str(c.starts),
                "次佳": names[alt.side.player_id] if alt else _no_alternative(c),
                "整套進攻差": _num(alt.batting_gap) if alt else "—",
                "整套偏好分差（點）": _num(alt.preference_gap) if alt else "—",
            }
        )
    return pd.DataFrame(rows)


def full_notes(expl: reason_card.Explanation, names: dict[str, str]) -> list[str]:
    return [
        f"- **{c.position}**：{reason_card.flip_text(c, names)}"
        + "".join(f" ⚠ {w}" for w in c.warnings)
        for c in expl.cards
    ]


def case_picker(cases: list[dict], picked: Mapping) -> None:
    """名單設定上方的真實案例選單。換案例會重新讀交接檔，依球員的畫面狀態跟著清掉。"""
    ids = [c["case_id"] for c in cases]
    labels = {c["case_id"]: case_label(c) for c in cases}
    st.selectbox(
        "真實案例",
        ids,
        index=ids.index(picked["case_id"]),
        key="case_pick",
        format_func=labels.__getitem__,
        help="名單是缺陣日當天的名單；資料只用缺陣日之前（不含當日）。",
    )
    absent = "、".join(picked.get("absent_names") or picked.get("absent") or [])
    lines = [
        f"缺陣日 {picked['as_of_date']}：{absent}。到「缺陣測試」選他，就是這個案例。",
    ]
    if picked.get("note"):
        lines.append(f"說明：{picked['note']}")
    if picked.get("no_projection"):
        lines.append("沒有進攻預估、未列入名單（不補造）：" + "、".join(picked["no_projection"]))
    lines.append("名單由比賽紀錄自動推出：當季缺陣日前出賽過的人，待人工確認。")
    st.caption("  \n".join(lines))


# --- 主程式 ---


def main() -> None:
    st.set_page_config(page_title="陣容有備 Roster Ready", page_icon="⚾", layout="wide")
    st.html(f"<style>{THEME_CSS.read_text(encoding='utf-8')}</style>")
    # HandoffError 也是 ValueError；設定檔讀不了也回報，不丟 traceback。
    try:
        cases = case_index(data_argv())
    except ValueError as e:
        st.error(f"讀不了資料：{e}", icon=ICON_ERROR)
        st.stop()
    by_id = {c["case_id"]: c for c in cases}
    picked = by_id.get(st.session_state.get("case_pick"), cases[0] if cases else None)
    try:
        inputs, listed_unavailable, listed_fixed, version = load_data(data_argv(), picked)
    except ValueError as e:
        st.error(f"讀不了資料：{e}", icon=ICON_ERROR)
        if cases:  # 某一案的交接檔壞了，留著案例選單，切回可用的案例不必重開
            case_picker(cases, picked)
        st.stop()
    reset_player_state(version)
    scale, settings = load_settings()
    if inputs.is_fake:
        st.warning(f"目前使用{inputs.label}，球員與數字都不是真實資料。", icon=":material/science:")
    if inputs.defense_v2_note:
        render_note = st.warning if inputs.defense_v2_synthetic else st.caption
        render_note(inputs.defense_v2_note + "。缺評價的品質部分採同守位平均。")
    levels, gates = coach_sidebar(scale, settings, defense_v2=bool(inputs.defense_v2_note))
    if not inputs.is_fake:
        st.sidebar.caption(f"資料：{inputs.label}")
    # 假資料不是 Rebas Open Data，不宣稱授權；文字和匯出的 JSON 一致（#38）。
    st.sidebar.caption(SYNTHETIC_SOURCE["note"] if inputs.is_fake else REBAS_SOURCE["attribution"])
    if not inputs.is_fake:
        st.sidebar.caption(rebas_media.PHOTO_CREDIT + "。")

    roster, outage, reinforce, explain = st.tabs(["名單設定", "缺陣測試", "補強比較", "結果說明"])
    with roster:
        page_head("roster", "名單設定", "今天誰能上、誰固定先發，以及每個人過去守過哪些位置。")
        if cases:
            case_picker(cases, picked)
        unavailable, fixed, conflicts = roster_tab(inputs, listed_unavailable, listed_fixed)
    with outage:
        page_head("outage", "缺陣測試", "少了誰，誰補上，每場少打多少分。")
    with reinforce:
        page_head("reinforce", "補強比較", "每位候選人分別加入名單，看能補回多少。")
    with explain:
        page_head("explain", "結果說明", "先看結論，再看換人的理由；其他守位一表看完。")
    if conflicts:
        for tab in (outage, reinforce, explain):
            with tab:
                st.error("名單設定的固定先發有衝突，請先修正。", icon=ICON_ERROR)
        return
    sc = scenario.Scenario(
        levels=levels,
        scale=scale,
        min_starts=gates,
        unavailable=unavailable,
        fixed={p: pid for p, pid in fixed.items() if pid not in unavailable},
    )
    with roster:
        report = scenario.run(inputs, sc)
        roster_field_section(inputs, sc, report)
        eligibility_section(report)
    with outage:
        absent, case_kind = outage_tab(inputs, sc, unavailable)
    with reinforce:
        hindsight = not inputs.is_fake and (picked is not None or case_kind == "real")
        reinforcement_tab(inputs, dataclasses.replace(sc, absent=absent), hindsight)
    with explain:
        explain_tab(inputs, dataclasses.replace(sc, absent=absent), settings, case_kind)


main()
