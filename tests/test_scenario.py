"""介面背後的情境計算（#11、#22）與 Streamlit 畫面的煙霧測試。"""

import dataclasses
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from roster_ready import coach, outage_export, reason_card, scenario
from roster_ready.eligibility import FIELD_POSITIONS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def inputs():
    return scenario.fake_inputs(ROOT)


@pytest.fixture(scope="module")
def scale():
    return coach.load_level_scale(ROOT / "config/coach_levels.toml")


def levels(name: str) -> dict[str, str]:
    return dict(coach.load_settings(ROOT / f"config/coach_settings/{name}.toml").level)


def test_shortstop_absence_report(inputs, scale):
    sc = scenario.Scenario(levels("example_defense"), scale, absent=("FK005",))
    report = scenario.run(inputs, sc)
    assert report.healthy.pure.best.assignment["SS"] == "FK005"
    out = report.outage.weighted.best
    assert "FK005" not in out.players
    cost = report.cost()
    assert cost["batting_loss"] > 0
    assert cost["batting_loss"] == pytest.approx(report.healthy.weighted.best.batting - out.batting)
    moves = {m.player_id: m for m in report.moves()}
    assert moves["FK005"].absent and moves["FK005"].before == "SS" and moves["FK005"].after == ""
    assert moves["FK007"].after == "SS"
    depth = report.depth().set_index("position")
    assert depth.at["SS", "count"] == 2 and not depth.at["SS", "single_point"]
    assert "FK005" not in depth.at["SS", "players"]


def test_single_point_dependency_is_flagged(inputs, scale):
    # FK001、FK002 是僅有的兩名捕手；FK002 缺陣後捕手只剩 FK001。
    sc = scenario.Scenario(levels("example_offense"), scale, absent=("FK002",))
    depth = scenario.run(inputs, sc).depth().set_index("position")
    assert depth.at["C", "count"] == 1 and depth.at["C", "single_point"]
    assert depth.at["C", "players"] == ("FK001",)


def test_offense_example_equals_pure_batting(inputs, scale):
    sc = scenario.Scenario(levels("example_offense"), scale, absent=("FK005",))
    report = scenario.run(inputs, sc)
    for plan in (report.healthy, report.outage):
        assert plan.weighted.best.assignment == plan.pure.best.assignment
    assert report.cost(weighted=True) == report.cost(weighted=False)


def test_threshold_infeasibility_reaches_the_report(inputs, scale):
    sc = scenario.Scenario(
        levels("example_balanced"), scale, min_starts={"SS": 30}, absent=("FK005",)
    )
    report = scenario.run(inputs, sc)
    assert report.healthy.feasible
    assert not report.outage.feasible
    assert report.cost() is None and report.moves() == []
    excluded = report.outage.pure.infeasibility.coach_excluded
    assert set(excluded["player_id"]) == {"FK004", "FK007"}


def test_unavailable_applies_to_both_and_fixed_absent_player_is_dropped(inputs, scale):
    sc = scenario.Scenario(
        levels("example_balanced"),
        scale,
        unavailable=("FK013",),
        fixed={"SS": "FK005", "2B": "FK007"},
        absent=("FK005",),
    )
    report = scenario.run(inputs, sc)
    assert "FK013" not in report.healthy.pure.best.players
    assert report.healthy.pure.best.assignment["SS"] == "FK005"
    assert report.outage.feasible  # 缺陣的 FK005 不再固定在游擊
    assert report.outage.weighted.best.assignment["2B"] == "FK007"


def test_flips_use_outage_feasibility(inputs, scale):
    sc = scenario.Scenario(levels("example_defense"), scale, absent=("FK005",))
    result = scenario.run(inputs, sc).flips("2B")
    assert result.high == pytest.approx(0.12)
    assert [s.lineup.assignment["2B"] for s in result.segments] == ["FK004", "FK015"]


def test_export_attribution(inputs, scale):
    # 真實資料標示 Rebas Open Data 與 ODC-By 1.0；合成資料不宣稱任何資料授權。
    sc = scenario.Scenario(levels("example_balanced"), scale, absent=("FK005",))
    fake = json.loads(outage_export.export_json(scenario.run(inputs, sc)))["data"]
    assert fake["synthetic"] is True
    assert fake["source"] is None and fake["license"] is None and fake["attribution"] is None
    assert "合成示範資料" in fake["note"]

    real_inputs = dataclasses.replace(inputs, is_fake=False, label="測試用真實標記")
    real = json.loads(outage_export.export_json(scenario.run(real_inputs, sc)))["data"]
    assert real["synthetic"] is False
    assert real["source"] == {
        "name": "Rebas Open Data",
        "url": "https://github.com/rebas-tw/rebas.tw-open-data",
    }
    assert real["license"]["name"] == "ODC-By 1.0"
    assert "Rebas Open Data" in real["attribution"] and "ODC-By 1.0" in real["attribution"]
    assert real["note"] is None


def test_export_case_kind(inputs, scale):
    # #11：假設的缺陣情境要在匯出資料標明；預設假設，假資料不能標成真實案例。
    sc = scenario.Scenario(levels("example_balanced"), scale, absent=("FK002", "FK005"))
    fake_report = scenario.run(inputs, sc)
    payload = json.loads(outage_export.export_json(fake_report))
    assert payload["assumptions"]["case_kind"] == "hypothetical"
    with pytest.raises(ValueError, match="假資料"):
        outage_export.export_json(fake_report, "real")
    with pytest.raises(ValueError, match="case_kind"):
        outage_export.export_json(fake_report, "guess")

    real_report = scenario.run(dataclasses.replace(inputs, is_fake=False), sc)
    for kind in outage_export.CASE_KINDS:
        payload = json.loads(outage_export.export_json(real_report, kind))
        assert payload["assumptions"]["case_kind"] == kind


def test_unknown_players_are_rejected(inputs, scale):
    with pytest.raises(ValueError, match="缺陣"):
        scenario.run(inputs, scenario.Scenario(levels("example_offense"), scale, absent=("X",)))


# --- Streamlit 畫面 ---


def app() -> AppTest:
    return AppTest.from_file(str(ROOT / "src/roster_ready/app.py"), default_timeout=60)


def test_app_default_view_runs():
    at = app().run()
    assert not at.exception
    assert any("假資料" in w.value for w in at.warning)
    assert [m.label for m in at.metric] == ["進攻・加權推薦", "進攻・純打擊", "守備偏好分・加權"]
    pref = at.metric[2]
    assert pref.value.endswith(" 點") and pref.delta.endswith(" 點")
    assert reason_card.PREFERENCE_NOTE in pref.proto.help
    assert "聯盟平均" not in pref.proto.help  # 守備分數沒有重新置中
    assert at.selectbox(key="example").value == "example_balanced"
    assert at.sidebar.segmented_control  # 每個守位都能選等級
    assert [at.segmented_control(key=f"level_{p}").value for p in FIELD_POSITIONS] == [
        levels("example_balanced")[p] for p in FIELD_POSITIONS
    ]


def test_app_outage_states_the_cost_in_one_sentence(inputs, scale):
    """缺陣頁指標卡上方用一句話寫代價：和結果說明同一句（只計進攻，偏好分另列）。"""
    at = app().run()
    cost = scenario.run(
        inputs, scenario.Scenario(levels("example_balanced"), scale, absent=("FK005",))
    ).cost()
    sentence = [m.value for m in at.markdown if "照目前教練設定排" in m.value]
    pref = cost["preference_outage"] - cost["preference_healthy"]
    assert sentence == [
        (
            "假游擊缺陣後，照目前教練設定排："
            f"每場少打 **{cost['batting_loss']:.3f}** 分（只計進攻）；"
            f"守備偏好分較原本陣容 {pref:+.3f} 點，另列。"
        ).replace("-", "−")
    ]
    # 沒有選缺陣球員時不寫這句
    at.multiselect(key="absent").set_value([]).run()
    assert not any("照目前教練設定排" in m.value for m in at.markdown)


def test_app_has_no_code_names_on_screen():
    """畫面文字不出現程式變數名或數學符號（投影給教練看）；細節留在 tooltip。"""
    at = app().run()
    visible = [c.value for c in at.caption] + [m.value for m in at.markdown]
    for word in ("value_per_pa", "τ", "a ×", "w ×", "case_kind"):
        assert not any(word in text for text in visible), word


def test_app_fixed_starter_defaults_to_not_fixed_and_can_be_cleared():
    """固定先發預設「不固定」，不是 None；設了再改回不固定就不算固定，留下的固定先發照樣生效。"""
    at = app().run()
    editor = next(d for d in at.dataframe if "fixed" in d.value.columns)
    assert (editor.value["fixed"] == "不固定").all()
    at.session_state["roster_editor"] = {
        "edited_rows": {0: {"fixed": "C"}, 1: {"fixed": "C"}},
        "added_rows": [],
        "deleted_rows": [],
    }
    at.run()
    assert any("固定先發衝突" in e.value for e in at.error)
    # 把 FK001 改回不固定，只留 FK002（假捕手乙）固定守 C：平常 C 是假捕手甲。
    at.session_state["roster_editor"] = {
        "edited_rows": {0: {"fixed": "不固定"}, 1: {"fixed": "C"}},
        "added_rows": [],
        "deleted_rows": [],
    }
    at.run()
    assert not at.exception and not at.error and at.metric
    lineup = next(d.value for d in at.dataframe if "缺陣後・加權" in d.value.columns)
    assert set(lineup.drop(columns="教練重視").iloc[0]) == {"假捕手乙"}


def test_double_absence_download(inputs, scale):
    at = app().run()
    for absent, feasible in [(("FK002", "FK005"), True), (("FK001", "FK002"), False)]:
        at.multiselect(key="absent").set_value(list(absent)).run()
        assert not at.exception
        assert [item.proto.label for item in at.get("download_button")] == ["下載缺陣結果與設定"]
        assert bool(at.metric) == feasible
        sc = scenario.Scenario(levels("example_balanced"), scale, absent=absent)
        payload = json.loads(outage_export.export_json(scenario.run(inputs, sc)))
        assert payload["data"]["synthetic"] is True
        assert payload["data"]["source"] is None and payload["data"]["license"] is None
        assert payload["assumptions"]["absent"] == list(absent)
        assert payload["assumptions"]["case_kind"] == "hypothetical"
        assert payload["assumptions"]["position_weights"] == sc.weights
        assert payload["healthy"]["weighted"]["feasible"]
        result = payload["outage"]["weighted"]
        assert result["feasible"] == feasible
        if feasible:
            assert len(result["lineup"]) == 9
            assert set(absent).isdisjoint(row["player_id"] for row in result["lineup"])
            assert payload["cost"]["weighted"] is not None
        else:
            assert any(shortage["positions"] == ["C"] for shortage in result["shortages"])
            assert "lineup" not in result
            assert payload["cost"]["weighted"] is None


def test_app_labels_fake_data_and_hypothetical_case():
    at = app().run()
    assert not at.exception
    sidebar = " ".join(c.value for c in at.sidebar.caption)
    assert "合成示範資料" in sidebar and "ODC-By" not in sidebar
    kind = at.segmented_control(key="case_kind")
    assert kind.value == "hypothetical" and kind.proto.disabled
    assert any(c.value.startswith("假設情境") for c in at.caption)
    assert any("**情境**：假設情境" in m.value for m in at.markdown)


def test_app_real_data_can_mark_real_case(monkeypatch):
    # 真實資料時才能選「真實缺陣案例」；側欄改標 Rebas Open Data 與授權。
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
        assert outage_export.REBAS_SOURCE["attribution"] in sidebar
        kind = at.segmented_control(key="case_kind")
        assert kind.value == "hypothetical" and not kind.proto.disabled
        kind.set_value("real").run()
        assert not at.exception
        assert any(c.value.startswith("真實缺陣案例") for c in at.caption)
        assert any("**情境**：真實缺陣案例" in m.value for m in at.markdown)

        # Codex 審查：固定先發衝突時切換不會畫出來，修正後仍要保留「真實」，不能默默改回假設。
        conflict = {"edited_rows": {0: {"fixed": "C"}, 1: {"fixed": "C"}}}
        at.session_state["roster_editor"] = {**conflict, "added_rows": [], "deleted_rows": []}
        at.run()
        assert any("固定先發衝突" in e.value for e in at.error)
        at.session_state["roster_editor"] = {
            "edited_rows": {},
            "added_rows": [],
            "deleted_rows": [],
        }
        at.run()
        assert not at.exception
        assert at.segmented_control(key="case_kind").value == "real"
        assert any("**情境**：真實缺陣案例" in m.value for m in at.markdown)
    finally:
        st.cache_data.clear()
        st.cache_resource.clear()


def test_app_keeps_choices_through_fixed_starter_conflict():
    # 固定先發衝突時，缺陣測試以下的選單都不會畫出來；修正後要保留原本的選擇，不能回到預設。
    at = app().run()
    at.multiselect(key="absent").set_value(["FK002", "FK006"]).run()
    at.selectbox(key="flip_pos").select("2B").run()
    at.segmented_control(key="reinforce_mode").set_value("純打擊").run()
    chosen = at.multiselect(key="candidates").value[:2]
    at.multiselect(key="candidates").set_value(chosen).run()
    assert at.selectbox(key="reinforce_detail").value == chosen[0]
    at.selectbox(key="reinforce_detail").select(chosen[1]).run()
    assert not at.exception

    at.session_state["roster_editor"] = {
        "edited_rows": {0: {"fixed": "C"}, 1: {"fixed": "C"}},
        "added_rows": [],
        "deleted_rows": [],
    }
    at.run()
    assert any("固定先發衝突" in e.value for e in at.error)
    at.session_state["roster_editor"] = {"edited_rows": {}, "added_rows": [], "deleted_rows": []}
    at.run()
    assert not at.exception
    assert at.multiselect(key="absent").value == ["FK002", "FK006"]
    assert at.selectbox(key="flip_pos").value == "2B"
    assert at.multiselect(key="candidates").value == chosen
    assert at.segmented_control(key="reinforce_mode").value == "純打擊"
    assert at.selectbox(key="reinforce_detail").value == chosen[1]


def test_app_switching_example_updates_levels_and_gate():
    at = app().run()
    at.selectbox(key="example").select("example_defense").run()
    assert not at.exception
    assert at.segmented_control(key="level_2B").value == "defense"
    assert at.selectbox(key="gate_C").value == "至少 10 場"


def test_app_shows_infeasibility_from_threshold():
    at = app().run()
    at.selectbox(key="gate_SS").select("至少 30 場").run()
    assert not at.exception
    assert any("九席排不滿" in e.value and "門檻" in e.value for e in at.error)


def test_app_flip_position_can_change(inputs, scale):
    at = app().run()
    at.selectbox(key="flip_pos").select("2B").run()
    assert not at.exception
    sc = scenario.Scenario(levels("example_balanced"), scale, absent=("FK005",))
    segments = scenario.run(inputs, sc).flips("2B").segments
    expected = [inputs.names[s.lineup.assignment["2B"]] for s in segments]
    assert len(expected) == 2  # 假資料在平衡設定下，2B 有一次翻轉
    table = next(df.value for df in at.dataframe if "2B 推薦" in df.value.columns)
    assert list(table["2B 推薦"]) == expected


def test_app_stops_on_conflicting_fixed_starters():
    at = app().run()
    # 讓 FK001、FK002 都固定守 C：應顯示衝突並且不輸出推薦。
    at.session_state["roster_editor"] = {
        "edited_rows": {0: {"fixed": "C"}, 1: {"fixed": "C"}},
        "added_rows": [],
        "deleted_rows": [],
    }
    at.run()
    assert not at.exception
    assert any("固定先發衝突" in e.value for e in at.error)
    assert not at.metric


def _in_order(node) -> list:
    """依畫面順序展開 AppTest 元素樹。"""
    out = []
    for child in getattr(node, "children", {}).values():
        out.append(child)
        out.extend(_in_order(child))
    return out


def _index(elements, kind: str, test) -> int:
    return next(
        i
        for i, e in enumerate(elements)
        if type(e).__name__ == kind and test(getattr(e, "value", ""))
    )


def test_app_outage_first_screen_order():
    """缺陣頁：一句話代價 → 球場圖旁的理由與移防鏈 → 指標卡 → 翻轉區間 → 最後是情境與下載。"""
    at = app().run()
    elements = _in_order(at.tabs[1])
    cost = _index(elements, "Markdown", lambda v: "照目前教練設定排" in v)
    reason = _index(elements, "Markdown", lambda v: v.startswith("**SS 為什麼排"))
    moves = _index(elements, "Subheader", lambda v: v == "移防鏈")
    metric = next(i for i, e in enumerate(elements) if type(e).__name__ == "Metric")
    flip = _index(elements, "Subheader", lambda v: v.startswith("翻轉區間"))
    download = _index(elements, "Subheader", lambda v: v == "下載")
    kind = next(i for i, e in enumerate(elements) if getattr(e, "key", None) == "case_kind")
    assert cost < reason < moves < metric < flip < download < kind
    # 頁首只剩標題和一句說明；產品名在側欄
    assert "陣容有備 Roster Ready" in [c.value for c in at.sidebar.caption]


def test_app_outage_shows_the_last_change():
    """演示腳本：SS 先設重打擊，再改平衡；球場圖旁寫出改了什麼、推薦和代價怎麼變。"""
    at = app().run()
    assert not any("最近一次調整" in m.value for m in at.markdown)
    at.segmented_control(key="level_SS").set_value("offense").run()
    at.segmented_control(key="level_SS").set_value("balanced").run()
    note = next(m.value for m in at.markdown if "改了什麼" in m.value)
    assert "SS 重打擊 → 平衡" in note
    assert "SS 假二壘 → 假工具人" in note
    assert "每場少打 0.155 分 → 每場少打 0.126 分" in note
    assert any(m.value == "**SS 為什麼排假工具人**" for m in at.markdown)
    # 只切換翻轉守位（不改設定）時，說明沿用上一次的調整
    at.selectbox(key="flip_pos").set_value("2B").run()
    assert any("SS 重打擊 → 平衡" in m.value for m in at.markdown)
    # 兩名捕手都缺陣（排不滿）不畫說明欄；恢復後說明比較的是排不滿那一次
    at.multiselect(key="absent").set_value(["FK001", "FK002"]).run()
    assert not at.exception and not any("改了什麼" in m.value for m in at.markdown)
    at.multiselect(key="absent").set_value(["FK005"]).run()
    note = next(m.value for m in at.markdown if "改了什麼" in m.value)
    assert "原本九席排不滿，現在排得出推薦先發" in note
    assert "排不滿時沒有缺陣代價" in note


def test_app_roster_field_always_shows_and_marks_roster_changes():
    """名單設定的球場圖一直顯示；改了可上場或固定先發才標出差別，固定先發標「固定」。"""
    at = app().run()
    heading = "今天名單的健康基準陣容"
    assert heading in [h.value for h in at.tabs[0].subheader]
    captions = [c.value for c in at.tabs[0].caption]
    assert any(c.startswith("還沒有模擬缺陣；目前教練設定下的先發與守位") for c in captions)
    assert not any("灰字：不可上場" in c or "固定：名單設定" in c for c in captions)
    legend = next(c for c in captions if c.endswith("點球員看資訊。"))
    assert "淡藍底" not in legend and "淡紫底" not in legend  # 沒有變動時圖例不寫底色
    assert "位置旁圓點：橘＝重打擊、灰＝平衡、青＝重守備" in legend
    at.session_state["roster_editor"] = {
        "edited_rows": {5: {"available": False}, 1: {"fixed": "C"}},
        "added_rows": [],
        "deleted_rows": [],
    }
    at.run()
    assert not at.exception
    assert heading in [h.value for h in at.tabs[0].subheader]
    legend = next(c.value for c in at.tabs[0].caption if c.value.endswith("點球員看資訊。"))
    assert "和名單未調整時比：" in legend and "淡紫底＝新進先發" in legend
    assert "灰字：不可上場" in legend and "固定：名單設定指定的先發" in legend


def test_app_long_text_is_not_squeezed_into_table_cells():
    """表格欄位放不下整句話：DH 人選改寫成一句；翻轉提示不放在完整數字表裡，改列在表格下面。"""
    at = app().run()
    depth = next(d.value for d in at.dataframe if "可排人數" in d.value.columns)
    dh = depth.set_index("守位").loc["DH 指定打擊"]
    assert dh["人選"] == "所有可上場的球員" and dh["可排人數"] > 3
    full = next(d.value for d in at.dataframe if "整套進攻差" in d.value.columns)
    assert "翻轉提示" not in full.columns and "提醒" not in full.columns
    other = next(t.value for t in at.table if "改設定會不會換人" in t.value.columns)
    assert "提醒" not in other.columns  # 提醒改列在表格下面
    assert {"偏好分（點）", "整套偏好分差（點）"} <= set(full.columns)
    notes = next(m.value for m in at.tabs[3].markdown if m.value.startswith("- **C**："))
    assert notes.count("\n- **") == 8  # 九個守位各一行
