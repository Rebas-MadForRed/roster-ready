"""球場圖（`charts.field_data`／`field_chart`）、球員資訊（`player.profile`）與畫面上的球員視窗。"""

import dataclasses
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from roster_ready import charts, coach, fake_data, player, rebas_media, reinforcement, scenario
from roster_ready.eligibility import POSITIONS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def inputs():
    return scenario.fake_inputs(ROOT)


@pytest.fixture(scope="module")
def sc():
    scale = coach.load_level_scale(ROOT / "config/coach_levels.toml")
    levels = coach.load_settings(ROOT / "config/coach_settings/example_balanced.toml").level
    return scenario.Scenario(dict(levels), scale, absent=("FK005",))


@pytest.fixture(scope="module")
def report(inputs, sc):
    return scenario.run(inputs, sc)


# --- 球場圖資料 ---


def test_field_marks_changed_seat_and_absent_player(report):
    base = report.healthy.weighted.best.assignment
    now = report.outage.weighted.best.assignment
    data = charts.field_data(base, now, report.names, report.scenario.absent)
    pills = data["pills"].set_index("position")
    assert list(pills.index) == list(POSITIONS)
    # 假游擊缺陣後只有 SS 換人，由板凳的人補上：淡紫底（新進先發）只在那一席
    changed = [p for p in POSITIONS if base[p] != now[p]]
    assert changed == ["SS"]
    assert list(pills.index[pills["state"] != "same"]) == changed
    assert pills.at["SS", "state"] == "new"
    assert pills.at["SS", "player_id"] == now["SS"]
    # 缺陣註記寫在原守位下方，可點的 player_id 是缺陣的人
    notes = data["notes"]
    assert list(notes["position"]) == ["SS"]
    assert list(notes["player_id"]) == ["FK005"]
    assert notes["name"].iloc[0] == "假游擊 缺陣"
    # 從板凳進來的人不畫箭頭
    assert data["arrows"].empty and data["heads"].empty


def test_field_draws_arrow_only_for_position_changes(report):
    base = dict(report.healthy.weighted.best.assignment)
    now = dict(base)
    now["RF"], now["LF"] = base["LF"], "FK011"
    assert charts.field_moves(base, now) == [(base["LF"], "LF", "RF")]
    data = charts.field_data(base, now, report.names)
    assert list(data["heads"]["player_id"]) == [base["LF"]]
    # 箭頭的點不進到兩端的膠囊裡
    for x, y in zip(data["arrows"]["x"], data["arrows"]["y"], strict=True):
        for pos in ("LF", "RF"):
            cx, cy = charts.FIELD_XY[pos]
            assert abs(x - cx) > 50 or abs(y - cy) > charts.PILL_H / 2


def test_field_empty_seat_and_single_point(report):
    base = report.healthy.weighted.best.assignment
    now = {**base, "SS": None}
    data = charts.field_data(base, now, report.names, single_points=("2B", "DH"))
    pills = data["pills"].set_index("position")
    assert pills.at["SS", "state"] == "empty"
    assert pills.at["SS", "name"] == charts.EMPTY_LABEL
    assert pills.at["SS", "player_id"] == ""
    # DH 不標單點依賴
    assert len(data["badges"]) == 1


def test_field_marks_fixed_starter_and_unavailable(report):
    base = report.healthy.weighted.best.assignment
    now = {**base, "3B": "FK007"}
    data = charts.field_data(
        base, now, report.names, (base["3B"],), gone_label="不可上場", fixed=("C",)
    )
    assert list(data["notes"]["name"]) == [f"{report.names[base['3B']]} 不可上場"]
    pin = data["pins"].iloc[0]
    assert len(data["pins"]) == 1 and pin["x"] == charts.FIELD_XY["C"][0]
    # 「固定」在膠囊上緣之上，不壓到守位字
    assert pin["y"] < charts.FIELD_XY["C"][1] - charts.PILL_H / 2
    assert charts.field_data(base, base, report.names)["pins"].empty


def test_field_pills_on_the_same_row_do_not_overlap(report):
    """Codex #47：球場圖縮成 520 寬後，SS「假外部工具人」和 2B「假內野替補」的膠囊重疊。

    九個守位都放六字名字，任兩個高度重疊的膠囊（含點選區）左右也不能相交。
    """
    base = report.healthy.weighted.best.assignment
    long_names = {pid: "六個字的名字" for pid in base.values()}
    pills = charts.field_data(base, base, long_names)["pills"]
    rows = list(pills.itertuples())
    for i, a in enumerate(rows):
        for b in rows[i + 1 :]:
            if a.y1 < b.y2 and b.y1 < a.y2:
                assert a.x2 <= b.x1 or b.x2 <= a.x1, (a.position, b.position)


def test_field_pill_fits_long_name(report):
    base = report.healthy.weighted.best.assignment
    data = charts.field_data(base, base, {**report.names, base["DH"]: "很長很長的名字六字"})
    dh = data["pills"].set_index("position").loc["DH"]
    width_px = (dh["x2"] - dh["x1"]) * charts.FIELD_K
    assert width_px >= charts.text_width("很長很長的名字六字", 17)


def test_field_chart_has_click_selection(report):
    base = report.healthy.weighted.best.assignment
    data = charts.field_data(base, report.outage.weighted.best.assignment, report.names, ("FK005",))
    spec = charts.field_chart(data).to_dict()
    params = spec.get("params", []) + [
        p for layer in spec["layer"] for p in layer.get("params", [])
    ]
    assert [p["name"] for p in params] == ["player"]
    assert params[0]["select"]["fields"] == ["player_id"]
    assert spec["width"] == charts.FIELD_WIDTH
    # 點選層在最上面，涵蓋九個有人的膠囊與缺陣註記
    hits = spec["datasets"][spec["layer"][-1]["data"]["name"]]
    assert sorted(h["player_id"] for h in hits) == sorted([*data["pills"]["player_id"], "FK005"])


# --- 球員資訊 ---


def test_profile_starter_absent_bench(report):
    now = report.outage.weighted.best
    starter = player.profile(report, "FK007", now, fake_data.FAKE_JERSEY_NO)
    assert starter.role == "先發 SS"
    assert starter.jersey_no == 13
    assert starter.defense_trust == pytest.approx(0.6)
    assert starter.level == "重守備"  # 平衡（範例）的 SS
    assert starter.offense_per_game == pytest.approx(-0.005 * 4.2)
    assert [r.position for r in starter.eligible] == ["2B", "3B", "SS"]
    assert all(r.source == "紀錄" and r.starts for r in starter.eligible)

    absent = player.profile(report, "FK005", now)
    assert absent.role == "缺陣" and absent.position is None and absent.jersey_no is None
    assert absent.defense_trust is None and absent.level is None

    bench = player.profile(report, "FK014", now)
    assert bench.role == "板凳"
    assert bench.eligible == ()  # 假新人沒有守備紀錄，只能 DH


def test_profile_candidate_uses_candidate_table(inputs, sc):
    result = reinforcement.compare(inputs, sc, inputs.candidates)
    opt = next(o for o in result.options if o.candidate.candidate_id == "X-002")
    info = player.profile(opt.report, "X-002", opt.lineup(), {}, opt.candidate)
    assert info.role == "補強候選人"
    assert info.offense_source == "假設"
    assert info.jersey_no is None
    assert {r.source for r in info.eligible} == {"假設"}
    assert all(r.starts is None for r in info.eligible)


# --- 畫面 ---


def app() -> AppTest:
    return AppTest.from_file(str(ROOT / "src/roster_ready/app.py"), default_timeout=60)


def test_app_opens_player_dialog_and_simulates_absence():
    at = app().run()
    assert not at.exception
    assert at.multiselect(key="absent").value == ["FK005"]
    # 點球場圖等同設定 sheet；視窗打開後按「模擬他缺陣」
    at.session_state["sheet"] = ("outage_field", "FK007")
    at.run()
    assert not at.exception
    assert any("會加到「缺陣測試」" in c.value for c in at.caption)
    # 假資料不是 Rebas 球員：不放照片，也不連到 Rebas 球員頁
    sheet = [h.proto.body for h in at.get("html") if 'class="rr-who"' in h.proto.body]
    assert sheet and "rebas.tw" not in sheet[0] and "<img" not in sheet[0]
    at.button[0].click().run()
    assert not at.exception
    assert at.multiselect(key="absent").value == ["FK005", "FK007"]


def test_app_real_data_dialog_links_rebas_and_credits_photo(monkeypatch):
    # 真實資料：名單球員視窗有照片、Rebas 連結與照片來源；側欄也標照片來源
    import streamlit as st

    fake = scenario.fake_inputs

    def real_inputs(*args, **kwargs):
        return dataclasses.replace(fake(*args, **kwargs), is_fake=False)

    monkeypatch.setattr(scenario, "fake_inputs", real_inputs)
    st.cache_data.clear()
    st.cache_resource.clear()
    try:
        at = app().run()
        assert not at.exception
        sidebar = " ".join(c.value for c in at.sidebar.caption)
        assert rebas_media.PHOTO_CREDIT in sidebar
        at.session_state["sheet"] = ("outage_field", "FK007")
        at.run()
        assert not at.exception
        sheet = [h.proto.body for h in at.get("html") if 'class="rr-who"' in h.proto.body]
        assert sheet
        assert "https://www.rebas.tw/player/FK007" in sheet[0]
        assert "<img" in sheet[0] and rebas_media.PHOTO_CREDIT in sheet[0]
    finally:
        st.cache_data.clear()
        st.cache_resource.clear()


def test_app_dialog_offers_undo_for_absent_player():
    at = app().run()
    at.session_state["sheet"] = ("outage_field", "FK005")
    at.run()
    assert not at.exception
    assert [b.label for b in at.button] == ["取消缺陣"]
    at.button[0].click().run()
    assert at.multiselect(key="absent").value == []


def test_jersey_numbers_cover_fake_roster(inputs):
    numbers = fake_data.FAKE_JERSEY_NO
    assert set(inputs.roster) <= set(numbers)
    assert len(set(numbers.values())) == len(numbers)  # 背號不重複


def test_arrow_stops_at_wide_pill_edge(report):
    """長名字的膠囊比預設寬，箭頭仍停在膠囊外（Codex #33）。"""
    base = dict(report.healthy.weighted.best.assignment)
    now = {**base, "SS": base["3B"], "3B": "FK015"}
    names = {**report.names, base["3B"]: "很長很長的名字六字"}
    data = charts.field_data(base, now, names)
    pills = data["pills"].set_index("position")
    assert len(data["heads"]) == 1
    head = data["heads"].iloc[0]
    ss = pills.loc["SS"]
    inside = ss["x1"] < head["x"] < ss["x2"] and ss["y1"] < head["y"] < ss["y2"]
    assert not inside


def test_arrow_skipped_when_pills_touch(report):
    base = dict(report.healthy.weighted.best.assignment)
    now = {**base, "SS": base["2B"], "2B": "FK015"}
    names = {**report.names, base["2B"]: "非常非常非常長的名字", "FK015": "也是很長很長的名字"}
    data = charts.field_data(base, now, names)
    assert data["heads"].empty  # 不崩潰；變動仍以底色標示
    states = data["pills"].set_index("position")["state"]
    assert states["SS"] == "moved" and states["2B"] == "new"
    assert (states.drop(["SS", "2B"]) == "same").all()
    charts.field_chart(data).to_dict()


def test_change_state_separates_moved_from_new_starter():
    base = {"SS": "a", "2B": "b", "3B": "c"}
    now = {"SS": "b", "2B": "x", "3B": "c", "C": None}
    assert [charts.change_state(base, now, p) for p in ("SS", "2B", "3B", "C")] == [
        "moved",
        "new",
        "same",
        "empty",
    ]


def test_field_level_dots_skip_dh(report):
    base = report.healthy.weighted.best.assignment
    levels = report.scenario.levels
    pills = charts.field_data(base, base, report.names, levels=levels)["pills"]
    pills = pills.set_index("position")
    assert pills.at["DH", "level"] == ""
    assert all(pills.at[p, "level"] == levels[p] for p in POSITIONS if p != "DH")
    # 圓點在位置代號左邊、膠囊裡面
    assert ((pills["dot_x"] < pills["x"]) & (pills["dot_x"] > pills["x1"])).all()
    chart = charts.field_chart(charts.field_data(base, base, report.names, levels=levels))
    spec = chart.to_dict()
    circles = [i for i, layer in enumerate(spec["layer"]) if _mark(layer) == "circle"]
    assert len(circles) == 1
    # 圓點直接給色碼（scale 為 null），不建比例尺；否則圖層共用 color 比例尺，球員名字會被染成偏好色
    color = spec["layer"][circles[0]]["encoding"]["color"]
    assert color["field"] == "dot" and "scale" in color and color["scale"] is None
    dots = chart.layer[circles[0]].data.set_index("position")
    assert all(dots.at[p, "dot"] == charts.LEVEL_DOT[levels[p]] for p in dots.index)
    # 有比例尺的 color 只剩膠囊狀態，值域裡不會混進色碼
    domains = [
        layer["encoding"]["color"]["scale"]["domain"]
        for layer in spec["layer"]
        if (layer.get("encoding", {}).get("color") or {}).get("scale")
    ]
    assert domains and all(d == list(charts.STATES) for d in domains)


def _mark(layer: dict) -> str:
    mark = layer.get("mark")
    return mark.get("type") if isinstance(mark, dict) else mark


def test_candidate_missing_defense_is_not_reported_as_model(inputs, sc):
    """候選人目前守位缺守備資料時回報 None（畫面寫「沒有資料」），
    不把代理的 0 標成模型（Codex #33）。"""
    result = reinforcement.compare(inputs, sc, inputs.candidates)
    by_id = {o.candidate.candidate_id: o for o in result.options}
    x003 = by_id["X-003"]
    pos = x003.position_of_candidate()
    assert pos in x003.candidate.defense_missing
    info = player.profile(x003.report, "X-003", x003.lineup(), {}, x003.candidate)
    assert info.defense_trust is None
    fk101 = by_id["FK101"]
    assert fk101.position_of_candidate() not in fk101.candidate.defense_missing
    info = player.profile(fk101.report, "FK101", fk101.lineup(), {}, fk101.candidate)
    assert info.defense_trust == pytest.approx(1.0)


def test_app_drops_absent_player_marked_unavailable():
    """缺陣名單裡的人在名單設定被取消「可上場」時，從缺陣多選移除而不是報錯。"""
    at = app().run()
    at.session_state["absent"] = ["FK005", "FK007"]
    at.run()
    at.session_state["roster_editor"] = {
        "edited_rows": {6: {"available": False}},
        "added_rows": [],
        "deleted_rows": [],
    }
    at.run()
    assert not at.exception
    assert at.multiselect(key="absent").value == ["FK005"]


def test_roster_player_proxy_zero_is_reported_missing(inputs, sc):
    """名單球員在沒有守備分數的守位（以 0 代理）回報「沒有資料」（Codex #33）。

    FK003 缺陣、補 FK101 時 FK015 守 1B；假資料沒給 FK015 的 1B 分數。
    """
    out_1b = dataclasses.replace(sc, absent=("FK003",))
    result = reinforcement.compare(inputs, out_1b, inputs.candidates)
    opt = next(o for o in result.options if o.candidate.candidate_id == "FK101")
    assert opt.lineup().assignment["1B"] == "FK015"
    assert ("FK015", "1B") in inputs.defense_missing
    assert player.profile(opt.report, "FK015", opt.lineup()).defense_trust is None


def test_explicit_zero_defense_is_kept_as_model(inputs, sc):
    """假資料明寫的 0.0（FK007 守 2B）是模型分數，不是缺資料。"""
    assert ("FK007", "2B") not in inputs.defense_missing
    report = scenario.run(inputs, sc)
    now = {**report.outage.weighted.best.assignment, "2B": "FK007", "SS": "FK004"}
    lineup = dataclasses.replace(report.outage.weighted.best, assignment=now)
    assert player.profile(report, "FK007", lineup).defense_trust == 0.0


def test_defense_missing_matches_fake_table(inputs):
    table = inputs.defense
    for pid, pos in inputs.defense_missing:
        assert table.at[pid, pos] == 0.0
    assert ("FK001", "C") not in inputs.defense_missing


def test_lineup_table_shows_coach_level_column():
    """陣容比較表第一欄是教練重視（和側欄同一組字），DH 沒有守備偏好標 —。

    底色由 `charts.change_state` 決定，和球場圖膠囊同一套規則（見上面的測試）。
    """
    at = AppTest.from_file(str(ROOT / "src/roster_ready/app.py"), default_timeout=60).run()
    assert not at.exception
    lineup = next(d.value for d in at.dataframe if "缺陣後・加權" in d.value.columns)
    assert lineup.columns[0] == "教練重視"
    assert lineup.at["DH 指定打擊", "教練重視"] == "—"
    assert set(lineup["教練重視"].drop("DH 指定打擊")) <= set(coach.LEVEL_LABELS.values())
