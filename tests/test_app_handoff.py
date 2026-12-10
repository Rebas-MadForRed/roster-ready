"""Streamlit 介面讀真實交接檔（#11：接上 CPBL 名單）。交接檔用 `handoff.write_fake` 寫出。"""

import json
import sys
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from roster_ready import eligibility, fake_data, handoff

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src/roster_ready/app.py"


def source_args(src: handoff.Source) -> list[str]:
    return [
        *["--root", str(src.root), "--team", src.team_id, "--as-of", src.as_of_date],
        *["--cutoff", src.cutoff_date, "--model-version", src.model_version],
        *["--defense-version", src.defense_version, "--a", str(fake_data.FAKE_PA_PER_GAME)],
    ]


def absent_options(at: AppTest) -> list[str]:
    """缺陣選單的選項（AppTest 給的是顯示文字「姓名（ID）」，取出 ID）。"""
    return [o.rsplit("（", 1)[1].rstrip("）") for o in at.multiselect(key="absent").options]


def run_app(monkeypatch, *args: str) -> AppTest:
    # `streamlit run app.py -- 參數` 時 sys.argv 是 [app.py, 參數…]。
    monkeypatch.setattr(sys, "argv", [str(APP), *args])
    return AppTest.from_file(str(APP), default_timeout=60).run()


@pytest.fixture
def src(tmp_path):
    return handoff.write_fake(tmp_path)


def set_roster(src: handoff.Source, column: str, values: dict[str, str]) -> None:
    roster = pd.read_csv(src.roster, dtype=str, keep_default_na=False)
    pairs = zip(roster["player_id"], roster[column], strict=True)
    roster[column] = [values.get(p, old) for p, old in pairs]
    roster.to_csv(src.roster, index=False)


def test_app_reads_handoff_files(monkeypatch, src):
    at = run_app(monkeypatch, *source_args(src))
    assert not at.exception and not at.error
    # 不是假資料：沒有假資料警告，側欄寫出資料來源與 Rebas 授權，情境種類可以選真實。
    assert not any("假資料" in w.value for w in at.warning)
    sidebar = " ".join(c.value for c in at.sidebar.caption)
    assert f"資料：FAKE1 名單 {src.as_of_date}（資料截止 {src.cutoff_date}" in sidebar
    assert "ODC-By 1.0" in sidebar
    assert not at.segmented_control(key="case_kind").disabled
    assert at.metric


def test_app_starts_from_roster_status_and_fixed(monkeypatch, src):
    set_roster(src, "status", {"FK005": "unavailable"})
    set_roster(src, "fixed_position", {"FK002": "C"})
    at = run_app(monkeypatch, *source_args(src))
    assert not at.exception and not at.error
    editor = next(d for d in at.dataframe if "fixed" in d.value.columns).value.set_index(
        "player_id"
    )
    assert not editor.at["FK005", "available"] and editor["available"].sum() == len(editor) - 1
    assert editor.at["FK002", "fixed"] == "C"
    assert (editor.drop(index="FK002")["fixed"] == "不固定").all()
    # 名單上不可用的人不能選成缺陣；固定先發照名單套用（平常 C 是假捕手甲）。
    assert "FK005" not in absent_options(at) and "FK004" in absent_options(at)
    lineup = next(d.value for d in at.dataframe if "缺陣後・加權" in d.value.columns)
    assert set(lineup.drop(columns="教練重視").iloc[0]) == {"假捕手乙"}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (["--model-version", "typo"], "找不到交接檔"),
        (["--a", "abc"], "參數不對"),
        (["--bogus", "1"], "看不懂的參數"),
    ],
)
def test_app_reports_unreadable_data(monkeypatch, src, change, message):
    args = source_args(src)
    if change[0] in args:
        args[args.index(change[0]) + 1] = change[1]
    else:
        args += change
    at = run_app(monkeypatch, *args)
    assert not at.exception
    assert any(message in e.value for e in at.error)
    assert not at.metric


def test_app_partial_arguments(monkeypatch, src):
    at = run_app(monkeypatch, "--team", src.team_id)
    assert any("真實資料還需要 --as-of --cutoff" in e.value for e in at.error)


def test_app_without_arguments_uses_fake_data(monkeypatch):
    # pytest 自己的參數不能被當成 app 參數：只有 sys.argv[0] 是 app.py 時才讀。
    monkeypatch.setattr(sys, "argv", ["pytest", "-q", "--team", "X"])
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception and not at.error
    assert any("假資料" in w.value for w in at.warning)


def test_handoff_puts_defense_missing_into_inputs(src):
    rule = eligibility.load_rule(ROOT / "config/eligibility.toml")
    loaded = handoff.load(src, fake_data.FAKE_PA_PER_GAME, rule)
    # 理由卡讀 `Inputs.defense_missing` 判斷守備分數是不是以 0 代理。
    assert loaded.inputs.defense_missing == loaded.defense_missing
    assert loaded.defense_missing


def test_app_reloads_when_handoff_files_change(monkeypatch, src):
    # Codex 審查：快取不能只看參數；同一天改了名單檔，重新整理要讀到新名單。
    args = source_args(src)
    assert "FK005" in absent_options(run_app(monkeypatch, *args))
    set_roster(src, "status", {"FK005": "unavailable"})
    at = run_app(monkeypatch, *args)
    assert not at.exception
    assert "FK005" not in absent_options(at)
    # 檔案改壞了也要重新檢查，不沿用舊結果。
    src.roster.write_text("player_id\nFK001\n", encoding="utf-8")
    assert any("缺少欄位" in e.value for e in run_app(monkeypatch, *args).error)


def test_same_session_resets_player_state_when_data_changes(monkeypatch, src):
    # Codex 審查：同一個 session 裡名單檔改了，舊的編輯與缺陣比較不能套到新名單上。
    at = run_app(monkeypatch, *source_args(src))
    at.segmented_control(key="level_C").set_value("offense")
    at.multiselect(key="absent").set_value(["FK005"]).run()
    at.multiselect(key="absent").set_value(["FK004"]).run()  # 留下「上次的缺陣比較」
    at.session_state["roster_editor"] = {
        "edited_rows": {0: {"available": False}},
        "added_rows": [],
        "deleted_rows": [],
    }
    at.run()
    assert not at.exception
    # 名單檔換順序、拿掉 FK004：舊的列號編輯會對到別人，舊的缺陣比較會查不到人。
    roster = pd.read_csv(src.roster, dtype=str, keep_default_na=False)
    roster[roster["player_id"] != "FK004"].iloc[::-1].to_csv(src.roster, index=False)
    at.run()
    assert not at.exception and not at.error
    editor = next(d for d in at.dataframe if "fixed" in d.value.columns).value
    assert editor["available"].all()  # 名單檔沒有人不可用；舊編輯沒有套到別人
    assert "FK004" not in absent_options(at)
    # 教練設定和資料無關，保留。
    assert at.segmented_control(key="level_C").value == "offense"


def test_same_session_reorder_does_not_move_roster_edits(monkeypatch, src):
    # Codex 審查：人數不變、只換順序時，列號編輯最容易對到別人。AppTest 的表格值不含編輯，
    # 所以看編輯的效果：不可用的人會從缺陣選單消失。
    at = run_app(monkeypatch, *source_args(src))
    at.session_state["roster_editor"] = {
        "edited_rows": {0: {"available": False}},  # 第 0 列是 FK001
        "added_rows": [],
        "deleted_rows": [],
    }
    at.run()
    assert "FK001" not in absent_options(at) and "FK015" in absent_options(at)
    roster = pd.read_csv(src.roster, dtype=str, keep_default_na=False)
    roster.iloc[::-1].to_csv(src.roster, index=False)  # 第 0 列變成 FK015
    at.run()
    assert not at.exception and not at.error
    options = absent_options(at)
    assert "FK001" in options and "FK015" in options


def write_case_index(src: handoff.Source) -> Path:
    """兩個案例：同一份假交接檔，第二案名單日期晚一天、FK005 不可用。"""
    later = "2026-07-02"
    roster = pd.read_csv(src.roster, dtype=str, keep_default_na=False)
    roster["as_of_date"] = later
    roster.loc[roster["player_id"] == "FK005", "status"] = "unavailable"
    roster.to_csv(src.root / f"data/manual/roster_{src.team_id}_{later}.csv", index=False)
    base = {
        "team_id": src.team_id,
        "cutoff_date": src.cutoff_date,
        "model_version": src.model_version,
        "defense_version": src.defense_version,
        "a": fake_data.FAKE_PA_PER_GAME,
    }
    cases = [
        {**base, "case_id": "c1", "as_of_date": src.as_of_date, "absent_names": ["甲"]},
        {**base, "case_id": "c2", "as_of_date": later, "absent_names": ["乙"], "note": "說明"},
    ]
    path = src.root / "case_handoffs.json"
    path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")
    return path


def test_app_switches_real_cases(monkeypatch, src):
    path = write_case_index(src)
    at = run_app(monkeypatch, "--root", str(src.root), "--case-index", str(path))
    assert not at.exception and not at.error
    assert at.selectbox(key="case_pick").value == "c1"
    assert "FK005" in absent_options(at)
    assert any("甲" in c.value for c in at.caption)
    at.segmented_control(key="level_C").set_value("offense")
    at.selectbox(key="case_pick").set_value("c2").run()
    assert not at.exception and not at.error
    assert "FK005" not in absent_options(at)  # 第二案的名單檔
    assert any("乙" in c.value for c in at.caption)
    assert any("說明：說明" in c.value for c in at.caption)
    sidebar = " ".join(c.value for c in at.sidebar.caption)
    assert "名單 2026-07-02" in sidebar
    assert at.segmented_control(key="level_C").value == "offense"  # 教練設定保留


def test_case_switch_resets_candidate_picker(monkeypatch, src):
    """換案例後「比較哪些候選人」換成新案例的候選人，不留上一案的選擇。

    原本只給 default，伺服器端清掉了，瀏覽器（persist_state）卻把上一案的人顯示回來；
    現在每次都把值寫進 session_state。瀏覽器端的顯示另以 Playwright 確認。
    """
    path = write_case_index(src)
    columns = ["candidate_id", "name", "positions", "positions_source", "value_per_pa", "note"]
    pd.DataFrame(
        [
            ("OLD01", "舊甲", "LF", "assumed", 0.004, "c1"),
            ("OLD02", "舊乙", "C", "assumed", 0.0, "c1"),
        ],
        columns=columns,
    ).to_csv(src.candidates, index=False)
    pd.DataFrame([("NEW01", "新甲", "SS", "assumed", 0.002, "c2")], columns=columns).to_csv(
        src.root / f"data/manual/candidates_{src.team_id}_2026-07-02.csv", index=False
    )
    at = run_app(monkeypatch, "--root", str(src.root), "--case-index", str(path))
    assert not at.exception and not at.error
    assert at.multiselect(key="candidates").value == ["OLD01", "OLD02"]
    at.multiselect(key="candidates").set_value(["OLD02"]).run()
    assert at.multiselect(key="candidates").value == ["OLD02"]  # 同一案保留使用者的選擇
    at.selectbox(key="case_pick").set_value("c2").run()
    assert not at.exception and not at.error
    assert at.session_state["candidates"] == ["NEW01"]
    assert at.multiselect(key="candidates").value == ["NEW01"]


def test_broken_case_keeps_case_picker(monkeypatch, src):
    """Codex 審查（#56）：某案交接檔缺檔時仍留著案例選單，能切回可用的案例。"""
    path = write_case_index(src)
    (src.root / f"data/manual/roster_{src.team_id}_2026-07-02.csv").unlink()
    at = run_app(monkeypatch, "--root", str(src.root), "--case-index", str(path))
    assert not at.exception and not at.error
    at.selectbox(key="case_pick").set_value("c2").run()
    assert not at.exception
    assert any("讀不了資料" in e.value for e in at.error)
    assert at.selectbox(key="case_pick").value == "c2"  # 錯誤畫面仍有選單
    at.selectbox(key="case_pick").set_value("c1").run()
    assert not at.exception and not at.error
    assert at.selectbox(key="case_pick").value == "c1"
    assert "FK005" in absent_options(at)


def test_case_index_rejects_mixed_and_broken(monkeypatch, src):
    path = write_case_index(src)
    at = run_app(monkeypatch, "--case-index", str(path), "--team", src.team_id)
    assert any("不能和 --team 一起用" in e.value for e in at.error)
    path.write_text(json.dumps([{"case_id": "c1"}]), encoding="utf-8")
    at = run_app(monkeypatch, "--case-index", str(path))
    assert any("缺少" in e.value for e in at.error)


def test_real_case_candidates_marked_hindsight(monkeypatch, src):
    """Codex 審查（#58）：真實案例的補強候選人用了缺陣日之後的資訊，補強比較要明標事後假設。"""
    path = write_case_index(src)
    pd.DataFrame(
        [("NEW01", "外部球員", "LF", "assumed", 0.004, "預選")],
        columns=["candidate_id", "name", "positions", "positions_source", "value_per_pa", "note"],
    ).to_csv(src.candidates, index=False)
    at = run_app(monkeypatch, "--root", str(src.root), "--case-index", str(path))
    assert not at.exception and not at.error
    assert any("事後假設情境" in w.value for w in at.warning)
    # 同一份候選檔直接用參數載入：選了真實缺陣案例就同樣標示，假設情境不標。
    at = run_app(monkeypatch, *source_args(src))
    assert not at.exception and not at.error
    assert at.multiselect(key="candidates").value == ["NEW01"]
    assert not any("事後假設情境" in w.value for w in at.warning)
    at.segmented_control(key="case_kind").set_value("real").run()
    assert not at.exception and not at.error
    assert any("事後假設情境" in w.value for w in at.warning)
