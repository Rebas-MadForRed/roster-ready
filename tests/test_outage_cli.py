"""交接檔讀取（handoff）與命令列缺陣壓力測試（outage，#11）。"""

import json
import re
from pathlib import Path

import pandas as pd
import pytest

from roster_ready import (
    coach,
    eligibility,
    fake_data,
    handoff,
    outage,
    reinforcement,
    scenario,
)
from roster_ready.eligibility import FIELD_POSITIONS

ROOT = Path(__file__).resolve().parents[1]
A = fake_data.FAKE_PA_PER_GAME


@pytest.fixture(scope="module")
def rule():
    return eligibility.load_rule(ROOT / "config/eligibility.toml")


@pytest.fixture
def src(tmp_path):
    return handoff.write_fake(tmp_path)


def cli_args(source: handoff.Source, *absent: str, extra=()):
    return [
        "--root",
        str(source.root),
        "--team",
        source.team_id,
        "--as-of",
        source.as_of_date,
        "--cutoff",
        source.cutoff_date,
        "--model-version",
        source.model_version,
        "--defense-version",
        source.defense_version,
        "--a",
        str(A),
        "--absent",
        *absent,
        *extra,
    ]


def edit_json(path: Path, **changes):
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(changes)
    path.write_text(json.dumps(data), encoding="utf-8")


def set_roster(source: handoff.Source, **columns: dict[str, str]):
    """改名單檔：`columns` 是 欄位 → {player_id: 新值}，沒列到的球員不變。"""
    roster = pd.read_csv(source.roster, dtype=str, keep_default_na=False)
    for column, values in columns.items():
        roster[column] = [
            values.get(pid, old)
            for pid, old in zip(roster["player_id"], roster[column], strict=True)
        ]
    roster.to_csv(source.roster, index=False)


# --- handoff ---


def test_fake_handoff_round_trip_matches_fake_inputs(src, rule):
    assert src.cutoff_date == src.as_of_date  # 截止日不含當日，可以等於名單日期
    loaded = handoff.load(src, A, rule)
    inputs, fake = loaded.inputs, scenario.fake_inputs(ROOT)
    roster = list(fake_data.fake_roster()["player_id"])
    assert inputs.roster == roster
    assert inputs.names == {p: fake.names[p] for p in roster}
    pd.testing.assert_series_equal(
        inputs.value_per_pa.sort_index(), fake.value_per_pa[roster].sort_index(), check_names=False
    )
    pd.testing.assert_frame_equal(inputs.defense, fake.defense.loc[roster], check_names=False)
    # 沒寫進 defense_scores 的配對以 0 代理並標為缺資料，有寫的（包括 0.0）不算缺。
    assert ("FK007", "2B") not in loaded.defense_missing  # 有紀錄的 0.0
    assert ("FK014", "SS") in loaded.defense_missing
    assert len(loaded.defense_missing) == len(roster) * len(FIELD_POSITIONS) - len(
        fake_data._DEFENSE
    )
    assert loaded.unavailable == () and loaded.fixed == {}

    # 求解結果和直接用假資料一樣。
    s = coach.load_all_settings(ROOT / "config/coach_settings")["example_defense"]
    scale = coach.load_level_scale(ROOT / "config/coach_levels.toml")
    sc = scenario.Scenario(dict(s.level), scale, dict(s.min_starts), absent=("FK005",))
    got, want = scenario.run(inputs, sc), scenario.run(fake, sc)
    for plan in ("healthy", "outage"):
        for kind in ("pure", "weighted"):
            g = getattr(getattr(got, plan), kind).best
            w = getattr(getattr(want, plan), kind).best
            assert g.assignment == w.assignment
            assert g.score == pytest.approx(w.score)


def test_roster_status_and_fixed_position(src, rule):
    set_roster(src, status={"FK013": "unavailable"}, fixed_position={"FK007": "2B"})
    loaded = handoff.load(src, A, rule)
    assert loaded.unavailable == ("FK013",)
    assert loaded.fixed == {"2B": "FK007"}


@pytest.mark.parametrize(
    ("breaks", "message"),
    [
        (lambda s: edit_json(s.projections_meta, n_draws=100), "n_draws"),
        (lambda s: edit_json(s.projections_meta, method="bayes"), "method"),
        (lambda s: edit_json(s.projections_meta, train_cutoff_date="2026-08-01"), "train_cutoff"),
        (lambda s: edit_json(s.defense_meta, model_version="other"), "model_version"),
        (lambda s: edit_json(s.defense_meta, cutoff_date="2026-06-01"), "cutoff_date"),
        (lambda s: edit_json(s.defense_meta, tier="conversion"), "tier"),
        (
            lambda s: edit_json(s.defense_meta, fielding_source="x/2026-07-01.parquet"),
            "{path, sha256}",
        ),
        (
            lambda s: edit_json(
                s.defense_meta,
                fielding_source={**handoff.fielding_source(s), "path": "other/2026-07-01.parquet"},
            ),
            "fielding_source.path",
        ),
        (
            lambda s: edit_json(
                s.defense_meta, fielding_source={**handoff.fielding_source(s), "sha256": "0" * 64}
            ),
            "sha256",
        ),
        (lambda s: edit_json(s.projections_meta, target_season=2027), "target_season"),
        (
            lambda s: pd.read_parquet(s.projections)
            .assign(target_season=2027)
            .to_parquet(s.projections, index=False),
            "target_season 應全為",
        ),
        (
            lambda s: pd.read_parquet(s.projections)
            .query("player_id != 'FK005'")
            .to_parquet(s.projections, index=False),
            "未知球員不補造預測",
        ),
        (
            lambda s: pd.read_parquet(s.fielding)
            .assign(cutoff_date="2026-06-30")
            .to_parquet(s.fielding, index=False),
            "fielding 的 cutoff_date",
        ),
        (
            lambda s: pd.read_parquet(s.defense)
            .assign(tier="conversion")
            .to_parquet(s.defense, index=False),
            "第一層",
        ),
        (lambda s: set_roster(s, status={"FK005": "injured"}), "status"),
        (lambda s: set_roster(s, fixed_position={"FK004": "SS", "FK007": "SS"}), "SS 同時固定給"),
        (
            lambda s: set_roster(
                s, status={"FK005": "unavailable"}, fixed_position={"FK005": "SS"}
            ),
            "不可用的球員不能固定先發",
        ),
        (lambda s: set_roster(s, player_id={"FK015": "ZZ9"}), "不在 players 裡"),
    ],
)
def test_handoff_rejects_inconsistent_files(src, rule, breaks, message):
    breaks(src)
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.load(src, A, rule)


def add_player(source: handoff.Source, pid: str, value_per_pa: float):
    """在 players 與 projections 加一位不在名單上的球員（例如他隊球員）。"""
    players = pd.read_parquet(source.players)
    extra = pd.DataFrame({"player_id": [pid], "player_name": ["他隊球員"]})
    pd.concat([players, extra], ignore_index=True).to_parquet(source.players, index=False)
    proj = pd.read_parquet(source.projections)
    row = proj.iloc[[0]].assign(player_id=pid, value_per_pa=value_per_pa)
    pd.concat([proj, row], ignore_index=True).to_parquet(source.projections, index=False)


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_handoff_checks_whole_projection_table(src, rule, bad):
    # 交接檢查 4：整份 value_per_pa 都不能有空值或無限值，不只名單球員。
    add_player(src, "OT001", bad)
    with pytest.raises(handoff.HandoffError, match=r"空值或無限值 \['OT001'\]"):
        handoff.load(src, A, rule)


def test_fielding_from_other_teams_counts_and_sha_is_rechecked(src, rule):
    # 守位經驗跨隊累計：假救火游擊在他隊守過 10 場 SS，就有 SS 紀錄資格。
    fielding = pd.read_parquet(src.fielding)
    other = fielding.iloc[[0]].assign(
        player_id="FK012", team_id="OTHER", season=2026, position="SS", games=10, starts=8
    )
    pd.concat([fielding, other], ignore_index=True).to_parquet(src.fielding, index=False)
    with pytest.raises(handoff.HandoffError, match="sha256"):  # fielding 換了，meta 要跟著更新
        handoff.load(src, A, rule)
    edit_json(src.defense_meta, fielding_source=handoff.fielding_source(src))
    inputs = handoff.load(src, A, rule).inputs
    _, elig = scenario.eligibility_matrix(inputs)
    assert elig.at["FK012", "SS"]


def edit_parquet(path: Path, **columns):
    """改 parquet 的整欄；值可以是常數、list 或 pandas array。"""
    table = pd.read_parquet(path)
    table.assign(**{k: (v(table) if callable(v) else v) for k, v in columns.items()}).to_parquet(
        path, index=False
    )


def with_na(dtype, value):
    return lambda t: pd.array([pd.NA] + [value] * (len(t) - 1), dtype=dtype)


@pytest.mark.parametrize(
    ("table", "columns", "message"),
    [
        ("projections", {"draw": with_na("Int64", 0)}, "draw = 0"),
        ("projections", {"target_season": with_na("Int64", 2026)}, "target_season"),
        ("projections", {"target_season": "2026"}, "target_season"),
        ("projections", {"target_season": 2026.0}, "target_season"),
        ("projections", {"value_per_pa": lambda t: t["value_per_pa"].astype(str)}, "空值或無限值"),
        ("projections", {"value_per_pa": lambda t: t["value_per_pa"] > 0}, "空值或無限值"),
        ("defense", {"score": lambda t: t["score"].astype(str)}, "score 不是有限數值"),
        ("defense", {"score": lambda t: t["score"] > 0}, "score 不是有限數值"),
    ],
)
def test_handoff_rejects_wrong_types(src, rule, table, columns, message):
    # Codex 二審：缺值、字串、布林不能混過去，也不能讓程式丟出 traceback。
    edit_parquet(getattr(src, table), **columns)
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.load(src, A, rule)


@pytest.mark.parametrize(
    ("table", "column", "values", "message"),
    [
        ("fielding", "position", [None, "BAD"], "不合法的守位"),
        ("defense", "position", [None, "BAD"], "不合法的守位"),
        ("players", "player_name", [None], "player_name 必須是非空字串"),
        ("players", "player_id", [None], "player_id 必須是非空字串"),
    ],
)
def test_handoff_bad_values_are_reported_not_raised(src, rule, table, column, values, message):
    # Codex 三審：缺值與混合型別要回報交接錯誤，不能丟出 TypeError。
    path = getattr(src, table)
    frame = pd.read_parquet(path)
    frame[column] = frame[column].astype(object)
    for i, v in enumerate(values):
        frame.at[i, column] = v
    frame.to_parquet(path, index=False)
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.load(src, A, rule)


@pytest.mark.parametrize(
    ("table", "column", "values", "message"),
    [
        ("fielding", "player_id", [None, "BAD"], "fielding 的 player_id 必須是非空字串"),
        ("fielding", "team_id", [None], "team_id 必須是非空字串"),
        ("projections", "player_id", [None], "player_id 必須是非空字串"),
        ("defense", "player_id", [None], "player_id 必須是非空字串"),
        ("fielding", "player_id", [["FK001"]], "fielding 的 player_id 必須是非空字串"),
    ],
)
def test_handoff_ids_and_types_never_crash(src, rule, table, column, values, message):
    # Codex 四審：ID 缺值、混合型別、list 都回報交接錯誤，CLI 不會丟 traceback。
    path = getattr(src, table)
    frame = pd.read_parquet(path)
    frame[column] = frame[column].astype(object)
    for i, v in enumerate(values):
        frame.at[i, column] = v
    if table == "fielding" and isinstance(values[0], list):
        frame[column] = [v if isinstance(v, list) else [v] for v in frame[column]]
    frame.to_parquet(path, index=False)
    if table == "fielding":
        edit_json(src.defense_meta, fielding_source=handoff.fielding_source(src))
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.load(src, A, rule)


@pytest.mark.parametrize(
    ("column", "value", "message"),
    [
        ("sample_pa", "oops", "sample_pa 必須是非負整數"),
        ("sample_pa", -1, "sample_pa 必須是非負整數"),
        ("shrunk", "oops", "shrunk 必須是布林值"),
    ],
)
def test_handoff_defense_side_columns(src, rule, column, value, message):
    edit_parquet(src.defense, **{column: value})
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.load(src, A, rule)


def test_handoff_unreadable_parquet(src, rule, capsys):
    src.projections.write_bytes(b"not a parquet file")
    with pytest.raises(handoff.HandoffError, match="讀不了 marcel-2026-fake.parquet"):
        handoff.load(src, A, rule)
    assert outage.main(cli_args(src, "FK005")) == 2
    assert "讀不了" in capsys.readouterr().err


@pytest.mark.parametrize("column", ["games", "starts", "season"])
def test_handoff_fielding_counts_must_be_integers(src, rule, column):
    edit_parquet(src.fielding, **{column: True})
    edit_json(src.defense_meta, fielding_source=handoff.fielding_source(src))
    with pytest.raises(handoff.HandoffError, match=f"fielding 的 {column} 必須是整數"):
        handoff.load(src, A, rule)


@pytest.mark.parametrize("content", ["[]", "null", "2026"])
def test_handoff_meta_must_be_object(src, rule, content):
    src.defense_meta.write_text(content, encoding="utf-8")
    with pytest.raises(handoff.HandoffError, match="必須是 JSON 物件"):
        handoff.load(src, A, rule)


@pytest.mark.parametrize(("key", "value"), [("target_season", 2026.0), ("n_draws", True)])
def test_handoff_meta_types(src, rule, key, value):
    edit_json(src.projections_meta, **{key: value})
    with pytest.raises(handoff.HandoffError, match=key):
        handoff.load(src, A, rule)


def test_handoff_lists_every_problem(src, rule):
    edit_json(src.projections_meta, n_draws=100)
    edit_json(src.defense_meta, tier="conversion")
    with pytest.raises(handoff.HandoffError) as e:
        handoff.load(src, A, rule)
    assert "n_draws" in str(e.value) and "tier" in str(e.value)


def test_handoff_dates_files_and_a(src, rule):
    late = handoff.Source(**{**src.__dict__, "cutoff_date": "2026-07-02"})
    with pytest.raises(handoff.HandoffError, match="晚於名單日期"):
        handoff.load(late, A, rule)
    with pytest.raises(handoff.HandoffError, match="YYYY-MM-DD"):
        handoff.load(handoff.Source(**{**src.__dict__, "as_of_date": "7/1"}), A, rule)
    src.defense.unlink()
    with pytest.raises(handoff.HandoffError, match="找不到交接檔"):
        handoff.load(src, A, rule)
    for bad in (0, -1.0, float("nan"), True, "4.2"):
        with pytest.raises(handoff.HandoffError, match="a（每個棒次"):
            handoff.load(src, bad, rule)


# --- 命令列 ---


def test_cli_fake_single_absence(capsys):
    assert outage.main(["--fake", "--absent", "FK005"]) == 0
    out = capsys.readouterr().out
    assert "缺陣：假游擊（FK005），健康時守 SS" in out
    assert "假工具人 進入先發，守 SS" in out
    assert "純打擊：少打 0.126 分" in out
    assert re.search(
        r"守備偏好分 [+-]\d\.\d{3} → [+-]\d\.\d{3} 點（較原本陣容 [+-]\d\.\d{3} 點，", out
    )
    assert "聯盟平均）" not in out  # 守備分數沒有重新置中，不宣稱相對聯盟平均
    assert "不是預估少失分" in out and "沒有可信區間" in out
    assert "單點依賴：無" in out


def test_cli_handoff_double_absence_by_name(src, capsys):
    assert outage.main(cli_args(src, "假左外", "FK012")) == 0
    out = capsys.readouterr().out
    assert "FAKE1 名單 2026-07-01" in out
    assert "假救火游擊（FK012），健康時不先發" in out
    # 推薦陣容用到的缺資料守位要標出來。
    assert "以 0（同守位平均）代理：LF 假外野替補" in out


def test_cli_single_point_dependency(capsys):
    assert outage.main(["--fake", "--absent", "FK005", "FK007"]) == 0
    out = capsys.readouterr().out
    assert "← 單點依賴" in out
    assert "單點依賴：SS（只剩假二壘）" in out


def test_cli_infeasible_reports_shortage_without_cost(capsys):
    assert outage.main(["--fake", "--absent", "FK001", "FK002"]) == 0
    out = capsys.readouterr().out
    assert "缺陣後：九席排不滿" in out and "C：沒有任何可行人選" in out
    assert "少打" not in out and "移防鏈" not in out


def test_cli_fixed_starter_absent(src, capsys):
    # 固定先發的人缺陣：缺陣後不套用固定，照常改排。
    set_roster(src, fixed_position={"FK005": "SS"})
    assert outage.main(cli_args(src, "FK005")) == 0
    out = capsys.readouterr().out
    assert "固定先發：SS 假游擊（缺陣，未套用）" in out
    assert "假工具人 進入先發，守 SS" in out


def test_cli_healthy_infeasible(src, capsys):
    set_roster(src, status={"FK001": "unavailable", "FK002": "unavailable"})
    assert outage.main(cli_args(src, "FK005")) == 0
    out = capsys.readouterr().out
    assert "健康基準：九席排不滿" in out and "C：沒有任何可行人選" in out
    assert "少打" not in out and "單點依賴" not in out


def test_cli_fake_uses_given_eligibility_rule(tmp_path, capsys):
    text = (ROOT / "config/eligibility.toml").read_text(encoding="utf-8")
    strict = tmp_path / "eligibility.toml"
    strict.write_text(text.replace("= 5\n", "= 999999\n"), encoding="utf-8")
    assert outage.main(["--fake", "--absent", "FK005", "--eligibility", str(strict)]) == 0
    assert "九席排不滿" in capsys.readouterr().out


def test_cli_errors(src, capsys):
    assert outage.main(["--fake", "--absent", "不存在"]) == 2
    assert "找不到" in capsys.readouterr().err
    assert outage.main(["--fake", "--absent", "FK005", "--setting", "nope"]) == 2
    set_roster(src, status={"FK005": "unavailable"})
    assert outage.main(cli_args(src, "FK005")) == 2
    assert "已在名單標為不可用" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        outage.main(["--team", "FAKE1", "--absent", "FK005"])  # 真實資料缺參數
    assert "--a" in capsys.readouterr().err


def test_resolve_players():
    names = {"P1": "王", "P2": "陳", "P3": "陳"}
    assert outage.resolve_players(["P1", "王", "P2"], names) == ("P1", "P2")
    with pytest.raises(ValueError, match="同名多人"):
        outage.resolve_players(["陳"], names)


def test_handoff_unexpected_type_error_becomes_handoff_error(src, rule, monkeypatch):
    # 安全網：各項檢查沒預料到的型別錯誤也回報成交接錯誤（CLI 只捕捉 ValueError）。
    def boom(*_):
        raise TypeError("unhashable type: 'list'")

    monkeypatch.setattr(handoff, "_defense", boom)
    with pytest.raises(handoff.HandoffError, match="資料型別不對.*unhashable"):
        handoff.load(src, A, rule)


def test_handoff_rejects_fielding_after_cutoff(src, rule):
    # Codex 五審：截止日 2026-07-01，fielding 不能有 2027 球季的紀錄（時間洩漏）。
    fielding = pd.read_parquet(src.fielding)
    late = fielding.iloc[[0]].assign(season=2027)
    pd.concat([fielding, late], ignore_index=True).to_parquet(src.fielding, index=False)
    edit_json(src.defense_meta, fielding_source=handoff.fielding_source(src))
    with pytest.raises(handoff.HandoffError, match=r"之後的球季 \[2027\]"):
        handoff.load(src, A, rule)


@pytest.mark.parametrize("which", ["roster", "projections_meta", "defense_meta"])
def test_handoff_unreadable_csv_or_json(src, rule, which, capsys):
    path = getattr(src, which)
    path.unlink()
    path.mkdir()  # 路徑存在但是目錄
    with pytest.raises(handoff.HandoffError, match=f"讀不了 {path.name}"):
        handoff.load(src, A, rule)
    assert outage.main(cli_args(src, "FK005")) == 2
    assert "讀不了" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ([2027], r"之後的球季 \[2027\]"),
        ([2025, 2026, 2027], r"之後的球季 \[2027\]"),
        ([], "非空的整數球季清單"),
        (["2025"], "非空的整數球季清單"),
        (None, "非空的整數球季清單"),
    ],
)
def test_handoff_train_seasons(src, rule, value, message):
    # Codex 六審：訓練球季不能晚於訓練截止日（時間洩漏）。
    edit_json(src.projections_meta, train_seasons=value)
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.load(src, A, rule)


def test_handoff_bad_overrides_file(src, rule):
    src.overrides.parent.mkdir(parents=True, exist_ok=True)
    src.overrides.mkdir()
    with pytest.raises(handoff.HandoffError, match="讀不了 eligibility_overrides.csv"):
        handoff.load(src, A, rule)


@pytest.mark.parametrize(
    "extra",
    [
        ["--eligibility", str(ROOT / "config/coach_levels.toml")],  # 格式不對
        ["--eligibility", str(ROOT / "config")],  # 目錄
        ["--levels", str(ROOT / "config")],
    ],
)
def test_cli_bad_config_files_exit_2(extra, capsys):
    assert outage.main(["--fake", "--absent", "FK005", *extra]) == 2
    assert "讀不了" in capsys.readouterr().err
    # 設定資料夾不存在：沒有任何設定，報「找不到教練設定」。
    assert outage.main(["--fake", "--absent", "FK005", "--settings-dir", str(ROOT / "nope")]) == 2
    assert "找不到教練設定" in capsys.readouterr().err


# --- 補強候選人 ---


def write_candidates(source: handoff.Source, rows: list[tuple]) -> None:
    pd.DataFrame(
        rows,
        columns=["candidate_id", "name", "positions", "positions_source", "value_per_pa", "note"],
    ).to_csv(source.candidates, index=False)


def test_handoff_without_candidates_file(src, rule):
    assert handoff.load(src, A, rule).inputs.candidates is None


def test_handoff_reads_candidates(src, rule):
    add_player(src, "OT001", 0.012)  # 有預測的他隊球員
    write_candidates(
        src,
        [
            ("OT001", "他隊球員", "SS;2B", "assumed", None, "有預測"),
            ("NEW01", "外部球員", "LF", "assumed", 0.004, "沒有預測，填假設值"),
        ],
    )
    inputs = handoff.load(src, A, rule).inputs
    assert list(inputs.candidates["candidate_id"]) == ["OT001", "NEW01"]
    assert inputs.value_per_pa["OT001"] == pytest.approx(0.012)
    assert "NEW01" not in inputs.value_per_pa.index  # 沒有預測：補強比較才用表上的假設值
    assert "OT001" not in inputs.roster
    # 候選人沒有守備紀錄：留空，補強比較以 0 代理並標示缺資料。
    assert inputs.defense.loc["OT001"].isna().all()

    s = coach.load_all_settings(ROOT / "config/coach_settings")["example_defense"]
    scale = coach.load_level_scale(ROOT / "config/coach_levels.toml")
    sc = scenario.Scenario(dict(s.level), scale, dict(s.min_starts), absent=("FK005",))
    result = reinforcement.compare(inputs, sc, inputs.candidates)
    infos = {o.candidate.candidate_id: o.candidate for o in result.options}
    assert not infos["OT001"].value_assumed and infos["NEW01"].value_assumed
    assert infos["OT001"].positions_assumed
    assert "SS" in infos["OT001"].defense_missing


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([("FK005", "名單上的人", "SS", "assumed", None, "")], "已在名單上"),
        ([("NEW01", "外部球員", "LF", "assumed", None, "")], "不補造預測"),
        ([("NEW01", "外部球員", "", "record", 0.01, "")], "不在 players 裡"),
        ([("NEW01", "外部球員", "DH", "assumed", 0.01, "")], "不合法的守位"),
        # Codex 審查（#58）：無投影候選人的人工能力值不能是 ±inf，交接時就擋下並列出 ID。
        ([("NEW01", "外部球員", "LF", "assumed", float("inf"), "")], r"有限數.*NEW01"),
        ([("NEW01", "外部球員", "LF", "assumed", float("-inf"), "")], r"有限數.*NEW01"),
    ],
)
def test_handoff_rejects_bad_candidates(src, rule, rows, message):
    write_candidates(src, rows)
    with pytest.raises(handoff.HandoffError, match=message):
        handoff.load(src, A, rule)
