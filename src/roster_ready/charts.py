"""介面用的圖表（Altair）。只負責呈現，資料都來自 `coach`／`scenario` 的計算結果。

放在 `app.py` 之外，測試可以直接匯入，不必跑整個 Streamlit 畫面。
"""

from __future__ import annotations

from collections.abc import Mapping

import altair as alt
import pandas as pd

from roster_ready import coach

# 設計系統 tokens：區段深淺交替只用來分開相鄰區段，不代表好壞
SEG_COLORS = ("#d7e6fa", "#ffffff")
INK = "#1d1d1f"
INK_MUTED = "#636366"
TICK = "#8e8e93"
PRIMARY = "#0071e3"
PRIMARY_INK = "#0058b9"


def flip_timeline_data(
    result: coach.FlipResult,
    pos: str,
    names: Mapping[str, str],
    marks: Mapping[float, str],
    current: float,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """翻轉時間軸的三份資料：區段、等級刻度、目前設定。

    區段和下方表格同一來源（`result.segments`），所以推薦人選與起訖一致。
    """
    segs = pd.DataFrame(
        {
            "start": [s.start for s in result.segments],
            "end": [s.end for s in result.segments],
            "who": [names[s.lineup.assignment[pos]] for s in result.segments],
            "band": [i % 2 for i in range(len(result.segments))],
        }
    )
    segs["mid"] = (segs["start"] + segs["end"]) / 2
    ticks = pd.DataFrame({"w": list(marks), "label": [f"{lab} {w:g}" for w, lab in marks.items()]})
    now = pd.DataFrame({"w": [current], "label": ["目前"]})
    return segs, ticks, now


def flip_timeline(
    result: coach.FlipResult,
    pos: str,
    names: Mapping[str, str],
    marks: Mapping[float, str],
    current: float,
) -> alt.LayerChart:
    """翻轉時間軸：各區段的推薦人選、等級刻度（虛線）、目前設定（藍線）。"""
    if not result.segments:
        raise ValueError("沒有區段（無解），不畫翻轉時間軸")
    segs, ticks, now = flip_timeline_data(result, pos, names, marks, current)
    domain = alt.Scale(domain=[result.segments[0].start, result.segments[-1].end], nice=False)
    bars = (
        alt.Chart(segs)
        .mark_bar(height=44, stroke="#ffffff", strokeWidth=1)
        .encode(
            x=alt.X("start:Q", title=None, axis=None, scale=domain),
            x2="end:Q",
            color=alt.Color("band:N", scale=alt.Scale(range=list(SEG_COLORS)), legend=None),
            tooltip=[alt.Tooltip("who:N", title=f"{pos} 推薦")],
        )
    )
    labels = (
        alt.Chart(segs)
        .mark_text(fontSize=14, fontWeight=600, color=INK)
        .encode(x=alt.X("mid:Q", axis=None), text="who:N")
    )
    rules = (
        alt.Chart(ticks).mark_rule(strokeDash=[3, 3], color=TICK).encode(x=alt.X("w:Q", axis=None))
    )
    # 最左邊的刻度靠左對齊，避免文字被切掉
    tick_text = alt.layer(
        *(
            alt.Chart(ticks)
            .transform_filter(f"datum.w {op} 0")
            .mark_text(dy=40, fontSize=12, color=INK_MUTED, align=align)
            .encode(x=alt.X("w:Q", axis=None), text="label:N")
            for op, align in (("==", "left"), (">", "center"))
        )
    )
    now_rule = alt.Chart(now).mark_rule(color=PRIMARY, strokeWidth=2).encode(x="w:Q")
    now_text = (
        alt.Chart(now)
        .mark_text(dy=-34, fontSize=12, fontWeight=700, color=PRIMARY_INK)
        .encode(x="w:Q", text="label:N")
    )
    return (
        alt.layer(bars, labels, rules, tick_text, now_rule, now_text)
        .properties(height=110)
        .configure_view(stroke=None)
        .configure(background="transparent")
    )
