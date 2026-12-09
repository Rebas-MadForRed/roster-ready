"""介面用的圖表（Altair）。只負責呈現，資料都來自 `coach`／`scenario` 的計算結果。

放在 `app.py` 之外，測試可以直接匯入，不必跑整個 Streamlit 畫面。
"""

from __future__ import annotations

import math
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


# --- 球場圖（設計系統 FieldDiagram） ---
#
# 俯視球場，本壘在下。座標是 640 寬的畫布單位，y 向下增加；只畫 y 60–536（外野弧線以上沒有東西）。
# 守位膠囊的變動底色、移防箭頭、缺陣灰字、單點依賴的意思和表格相同；球場只用淺灰線條，
# 不畫綠草地和土色內野，避免顏色被讀成好壞。

# SS 和 2B 同一列；兩者拉開到 168，520 寬時兩個六字名字的膠囊也不重疊（Codex #47）。
FIELD_XY: dict[str, tuple[float, float]] = {
    "C": (320, 494),
    "1B": (446, 336),
    "2B": (404, 246),
    "3B": (194, 336),
    "SS": (236, 246),
    "LF": (150, 168),
    "CF": (320, 96),
    "RF": (490, 168),
    "DH": (572, 494),
}
FIELD_X = (0.0, 640.0)
FIELD_Y = (60.0, 536.0)
FIELD_WIDTH = 520  # 像素；高度依比例。1280 寬時旁邊還放得下 290 像素的說明欄
FIELD_K = FIELD_WIDTH / (FIELD_X[1] - FIELD_X[0])  # 每個畫布單位幾像素
PILL_H = 50
FIELD_LINE = "#c7c7cc"
FIELD_FILL = "#f5f5f7"
CARD = "#ffffff"
# 語意色（Apple 系統色），和 theme.css 的 --rr-* 同值；一種顏色只代表一件事。
# 換人類型：藍＝移防（基準裡有先發、換了守位）、紫＝新進先發（從板凳或補強進來）。
MOVED = "#dbe7f7"
MOVED_STROKE = "#5e9be6"
NEW = "#e8e7fb"
NEW_STROKE = "#8d8be6"
# 教練偏好：圓點用系統色。DH 沒有守備偏好，不畫圓點。
LEVEL_DOT = {"offense": "#ff9500", "balanced": "#8e8e93", "defense": "#30b0c7"}
LEVEL_INK = {"offense": "#c93400", "balanced": "#636366", "defense": "#007a8a"}
STATES = ("same", "moved", "new", "empty")
ERROR_BG = "#fdecec"
ERROR_INK = "#b3261e"
WARN_BG = "#fff6dc"
WARN_INK = "#7a4f00"
EMPTY_LABEL = "❌ 無人可排"
SINGLE_POINT_LABEL = "⚠ 單點依賴"
FIXED_LABEL = "固定"


def text_width(text: str, size: float) -> float:
    """估計文字寬度（像素）：中日韓字與 emoji 一字一個字級寬，其他約 0.56 個。"""
    return sum(size if ord(ch) > 255 else size * 0.56 for ch in text)


def change_state(base: Mapping[str, str | None], now: Mapping[str, str | None], pos: str) -> str:
    """`now` 的這個守位和 `base` 比。

    same 沒換人；moved 基準裡的先發換來這裡；new 基準裡不是先發；empty 排不滿。
    """
    pid = now.get(pos)
    if not pid:
        return "empty"
    if base.get(pos) == pid:
        return "same"
    return "moved" if pid in {p for p in base.values() if p} else "new"


def field_moves(
    base: Mapping[str, str | None], now: Mapping[str, str | None]
) -> list[tuple[str, str, str]]:
    """兩套配置都先發、但換了守位的球員：(player_id, 原守位, 新守位)。從板凳進來的人不畫箭頭。"""
    before = {pid: pos for pos, pid in base.items() if pid}
    out = []
    for pos, pid in now.items():
        if pid and pid in before and before[pid] != pos:
            out.append((pid, before[pid], pos))
    return out


def field_data(
    base: Mapping[str, str | None],
    now: Mapping[str, str | None],
    names: Mapping[str, str],
    absent: tuple[str, ...] = (),
    single_points: tuple[str, ...] = (),
    *,
    gone_label: str = "缺陣",
    fixed: tuple[str, ...] = (),
    levels: Mapping[str, str] | None = None,
) -> dict[str, pd.DataFrame]:
    """球場圖各圖層的資料：膠囊、缺陣註記、單點依賴、固定先發、移防箭頭。

    `base` 是比較基準（健康基準或「不補強」），`now` 是要畫的配置；值為 None 表示這席排不滿。
    膠囊的 `state`：same 沒換人、moved 基準裡的先發換到這裡、new 基準裡不是先發、empty 排不滿。
    `levels` 是各守位的教練偏好（coach.LEVELS），位置代號旁畫對應顏色的圓點。
    `absent` 裡的人原本守的位置加灰字註記（`gone_label`，名單設定用「不可上場」）；
    `fixed` 是名單設定固定先發的守位，膠囊上緣加「固定」。
    """
    pills, notes, badges, pins = [], [], [], []
    levels = levels or {}
    halves: dict[str, float] = {}  # 每個膠囊的半寬（畫布單位），箭頭依實際邊界裁切
    for pos, (x, y) in FIELD_XY.items():
        pid = now.get(pos)
        name = names.get(pid, pid) if pid else EMPTY_LABEL
        state = change_state(base, now, pos)
        half = max(84.0, text_width(name, 17) / FIELD_K + 28) / 2
        halves[pos] = half
        pills.append(
            {
                "position": pos,
                "player_id": pid or "",
                "name": name,
                "state": state,
                "x": x,
                "y": y,
                "x1": x - half,
                "x2": x + half,
                "y1": y - PILL_H / 2,
                "y2": y + PILL_H / 2,
                "pos_y": y - 9,
                "name_y": y + 11,
                "level": levels.get(pos, "") if pos != "DH" else "",
                "dot_x": x - (text_width(pos, 12) / 2 + 8) / FIELD_K,
            }
        )
        gone = base.get(pos)
        if gone and gone in absent and gone != pid:
            note = f"{names.get(gone, gone)} {gone_label}"
            nhalf = (text_width(note, 14) / FIELD_K + 16) / 2
            top = y + PILL_H / 2 + 4
            notes.append(
                {
                    "position": pos,
                    "player_id": gone,
                    "name": note,
                    "x": x,
                    "y": top + 11,
                    "x1": x - nhalf,
                    "x2": x + nhalf,
                    "y1": top,
                    "y2": top + 22,
                    "sx1": x - nhalf + 8,
                    "sx2": x + nhalf - 8,
                }
            )
        if pos != "DH" and pos in single_points:
            bx = x + half - 8
            badges.append(
                {"x": bx + 38, "y": y - PILL_H / 2, "x1": bx - 4, "x2": bx + 82, "label": ""}
            )
        if pid and pos in fixed:
            phalf = (text_width(FIXED_LABEL, 12) / FIELD_K + 16) / 2
            pins.append({"x": x, "y": y - PILL_H / 2 - 4, "x1": x - phalf, "x2": x + phalf})
    arrows, heads = [], []
    for i, (pid, a, b) in enumerate(field_moves(base, now)):
        (ax, ay), (bx, by) = FIELD_XY[a], FIELD_XY[b]
        mx, my, dx, dy = (ax + bx) / 2, (ay + by) / 2, bx - ax, by - ay
        length = (dx * dx + dy * dy) ** 0.5
        cx, cy = mx - dy / length * 40, my + dx / length * 40
        if cy < my:  # 弧線往下彎，避開上方的膠囊
            cx, cy = mx + dy / length * 40, my - dx / length * 40
        pts = [_quad((ax, ay), (cx, cy), (bx, by), t / 24) for t in range(25)]
        pts = [
            p
            for p in pts
            if _outside_pill(p, (ax, ay), halves[a]) and _outside_pill(p, (bx, by), halves[b])
        ]
        if len(pts) < 2:  # 兩個膠囊寬到幾乎相接時畫不下箭頭；移防鏈仍有文字
            continue
        for j, (px, py) in enumerate(pts):
            arrows.append({"move": i, "order": j, "x": px, "y": py})
        (px, py), (qx, qy) = pts[-2], pts[-1]
        angle = math.degrees(math.atan2(qx - px, -(qy - py)))
        heads.append({"move": i, "x": qx, "y": qy, "angle": angle, "player_id": pid})
    return {
        "pills": pd.DataFrame(pills),
        "notes": pd.DataFrame(notes, columns=list(NOTE_COLUMNS)),
        "badges": pd.DataFrame(badges, columns=["x", "y", "x1", "x2", "label"]),
        "pins": pd.DataFrame(pins, columns=["x", "y", "x1", "x2"]),
        "arrows": pd.DataFrame(arrows, columns=["move", "order", "x", "y"]),
        "heads": pd.DataFrame(heads, columns=["move", "x", "y", "angle", "player_id"]),
    }


NOTE_COLUMNS = ("position", "player_id", "name", "x", "y", "x1", "x2", "y1", "y2", "sx1", "sx2")


def _quad(a, c, b, t):
    u = 1 - t
    return (
        u * u * a[0] + 2 * u * t * c[0] + t * t * b[0],
        u * u * a[1] + 2 * u * t * c[1] + t * t * b[1],
    )


def _outside_pill(p, center, half: float, pad: float = 6) -> bool:
    return abs(p[0] - center[0]) > half + pad or abs(p[1] - center[1]) > PILL_H / 2 + pad


def _field_ground() -> list[alt.Chart]:
    """球場底圖：界內區、內野菱形、內野弧線、壘包、DH 虛線框。"""
    xs = [60 + i * 520 / 104 for i in range(105)]
    fair = pd.DataFrame(
        {
            "x": xs,
            # 下緣是兩條界線，上緣是外野弧線（二次貝茲曲線 (60,210)–(320,-70)–(580,210)）
            "lo": [470 - abs(x - 320) for x in xs],
            "hi": [_arc_y(x) for x in xs],
        }
    )
    ix = [232 + i * 176 / 88 for i in range(89)]
    infield = pd.DataFrame(
        {"x": ix, "lo": [470 - abs(x - 320) for x in ix], "hi": [294 + abs(x - 320) for x in ix]}
    )
    arc = pd.DataFrame(
        [
            {
                "order": i,
                **dict(
                    zip(("x", "y"), _quad((196, 346), (320, 210), (444, 346), i / 30), strict=True)
                ),
            }
            for i in range(31)
        ]
    )
    bases = pd.DataFrame({"x": [408, 320, 232, 320], "y": [382, 294, 382, 472]})
    dh = pd.DataFrame({"x1": [508], "x2": [636], "y1": [462], "y2": [530]})
    band = {"x": _fx("x"), "y": _fy("lo"), "y2": "hi:Q"}
    return [
        alt.Chart(fair)
        .mark_area(fill=FIELD_FILL, stroke=FIELD_LINE, strokeWidth=1.5)
        .encode(**band),
        alt.Chart(infield).mark_area(fill=CARD, stroke=FIELD_LINE, strokeWidth=1.5).encode(**band),
        alt.Chart(arc)
        .mark_line(stroke="#d1d1d6", strokeWidth=1.5, strokeDash=[4, 5])
        .encode(x=_fx("x"), y=_fy("y"), order="order:Q"),
        alt.Chart(bases)
        .mark_point(
            shape="square",
            angle=45,
            size=110,
            filled=True,
            fill=CARD,
            stroke="#aeaeb2",
            strokeWidth=1.5,
        )
        .encode(x=_fx("x"), y=_fy("y")),
        alt.Chart(dh)
        .mark_rect(fill=None, stroke="#d1d1d6", strokeWidth=1.5, strokeDash=[4, 4], cornerRadius=12)
        .encode(x=_fx("x1"), x2="x2:Q", y=_fy("y1"), y2="y2:Q"),
    ]


def _arc_y(x: float) -> float:
    # 對 (60,210)–(320,-70)–(580,210) 的二次曲線，x 對 t 是線性的：x = 60 + 520 t
    t = (x - 60) / 520
    return (1 - t) ** 2 * 210 + 2 * (1 - t) * t * -70 + t * t * 210


def _fx(field: str) -> alt.X:
    return alt.X(
        f"{field}:Q", scale=alt.Scale(domain=list(FIELD_X), nice=False, zero=False), axis=None
    )


def _fy(field: str) -> alt.Y:
    return alt.Y(
        f"{field}:Q",
        scale=alt.Scale(domain=list(FIELD_Y), nice=False, zero=False, reverse=True),
        axis=None,
    )


def field_chart(data: Mapping[str, pd.DataFrame], label: str = "守備位置圖") -> alt.LayerChart:
    """球場圖。最上層是透明的點選層：點守位膠囊或缺陣註記，選取參數 `player` 回傳 player_id。

    Streamlit：`st.altair_chart(chart, on_select=..., selection_mode="player")`。
    """
    pills, notes, badges = data["pills"], data["notes"], data["badges"]
    domain = list(STATES)
    fill = alt.Color(
        "state:N",
        scale=alt.Scale(domain=domain, range=[CARD, MOVED, NEW, ERROR_BG]),
        legend=None,
    )
    stroke = alt.Stroke(
        "state:N",
        scale=alt.Scale(domain=domain, range=["#d8d8dc", MOVED_STROKE, NEW_STROKE, ERROR_INK]),
        legend=None,
    )
    stroke_width = alt.StrokeWidth(
        "state:N", scale=alt.Scale(domain=domain, range=[1, 1.5, 1.5, 1.5]), legend=None
    )
    text_color = alt.Color(
        "state:N",
        scale=alt.Scale(domain=domain, range=[INK, INK, INK, ERROR_INK]),
        legend=None,
    )
    box = {"x": _fx("x1"), "x2": "x2:Q", "y": _fy("y1"), "y2": "y2:Q"}
    layers = _field_ground()
    if not data["arrows"].empty:
        layers += [
            alt.Chart(data["arrows"])
            .mark_line(stroke=INK, strokeWidth=2)
            .encode(x=_fx("x"), y=_fy("y"), detail="move:N", order="order:Q"),
            alt.Chart(data["heads"])
            .mark_point(shape="triangle", size=90, filled=True, fill=INK, stroke=None, opacity=1)
            .encode(x=_fx("x"), y=_fy("y"), angle=alt.Angle("angle:Q", scale=None)),
        ]
    layers += [
        alt.Chart(pills)
        .mark_rect(cornerRadius=12)
        .encode(**box, fill=fill, stroke=stroke, strokeWidth=stroke_width),
        alt.Chart(pills)
        .mark_text(fontSize=12, fontWeight=600, color=INK_MUTED, baseline="middle")
        .encode(x=_fx("x"), y=_fy("pos_y"), text="position:N"),
    ]
    dots = pills[pills["level"] != ""]
    if not dots.empty:
        # 直接給色碼（scale=None）：圖層共用 color 比例尺，用 level 當比例尺會把名字也染色
        dots = dots.assign(dot=dots["level"].map(LEVEL_DOT))
        layers.append(
            alt.Chart(dots)
            .mark_circle(size=50, opacity=1)
            .encode(x=_fx("dot_x"), y=_fy("pos_y"), color=alt.Color("dot:N", scale=None))
        )
    layers += [
        alt.Chart(pills)
        .mark_text(fontSize=17, fontWeight=600, baseline="middle")
        .encode(x=_fx("x"), y=_fy("name_y"), text="name:N", color=text_color),
    ]
    if not notes.empty:
        layers += [
            alt.Chart(notes)
            .mark_rect(cornerRadius=6, fill=CARD, stroke="#e3e3e6", strokeWidth=1)
            .encode(**box),
            alt.Chart(notes)
            .mark_text(fontSize=14, color=INK_MUTED, baseline="middle")
            .encode(x=_fx("x"), y=_fy("y"), text="name:N"),
            # Vega 的文字不支援刪除線，用一條細線代替
            alt.Chart(notes)
            .mark_rule(color=INK_MUTED, strokeWidth=1)
            .encode(x=_fx("sx1"), x2="sx2:Q", y=_fy("y")),
        ]
    if not badges.empty:
        badges = badges.assign(label=SINGLE_POINT_LABEL, y1=badges["y"] - 12, y2=badges["y"] + 12)
        layers += [
            alt.Chart(badges)
            .mark_rect(cornerRadius=12, fill=WARN_BG, stroke="#d9c48f", strokeWidth=1)
            .encode(**box),
            alt.Chart(badges)
            .mark_text(fontSize=12, fontWeight=600, color=WARN_INK, baseline="middle")
            .encode(x=_fx("x"), y=_fy("y"), text="label:N"),
        ]
    pins = data.get("pins")
    if pins is not None and not pins.empty:
        pins = pins.assign(label=FIXED_LABEL, y1=pins["y"] - 12, y2=pins["y"] + 12)
        layers += [
            alt.Chart(pins)
            .mark_rect(cornerRadius=12, fill=CARD, stroke=INK_MUTED, strokeWidth=1)
            .encode(**box),
            alt.Chart(pins)
            .mark_text(fontSize=12, fontWeight=600, color=INK, baseline="middle")
            .encode(x=_fx("x"), y=_fy("y"), text="label:N"),
        ]
    # 點選層：在所有圖層之上，透明，涵蓋膠囊與缺陣註記
    hits = pd.concat(
        [
            pills.loc[pills["player_id"] != "", ["player_id", "name", "x1", "x2", "y1", "y2"]],
            notes[["player_id", "name", "x1", "x2", "y1", "y2"]],
        ],
        ignore_index=True,
    )
    pick = alt.selection_point(name="player", fields=["player_id"], on="click", empty=False)
    layers.append(
        alt.Chart(hits)
        .mark_rect(fill="#ffffff", fillOpacity=0.001, cursor="pointer")
        .encode(**box, tooltip=[alt.Tooltip("name:N", title="點開看資訊")])
        .add_params(pick)
    )
    height = round(FIELD_K * (FIELD_Y[1] - FIELD_Y[0]))
    return (
        alt.layer(*layers)
        .properties(width=FIELD_WIDTH, height=height, description=label)
        .configure_view(stroke=None)
        .configure(background="transparent")
    )
