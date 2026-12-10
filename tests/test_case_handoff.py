import datetime as dt
import json

import pandas as pd
import pytest

from roster_ready.cpbl import case_handoff
from roster_ready.real_cases import Game

HOME = ["H1", "H2", "H3", "H4", "H5", "H6", "H7", "H8", "H9"]
AWAY = ["A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9"]


def box(prefix, names, pa=4):
    return [
        {"order": i + 1, "playerId": f"{prefix}{i + 1}", "playerName": n, "PA": pa}
        for i, n in enumerate(names)
    ]


def pas(fielders, n=2, batter="x", hand="R"):
    return [{"fielderNames": list(fielders), "batterName": batter, "batterHand": hand}] * n


def game(day, gid="G1", home_fielders=None, away_fielders=None, extra_home=()):
    # 守備陣容：投手 + 8 個守位；home 的 DH 是 H9（不在守備陣容裡）。
    home_fielders = home_fielders or ["P", *HOME[:8]]
    away_fielders = away_fielders or ["Q", *AWAY[:8]]
    home_box = box("h", HOME) + [dict(r) for r in extra_home]
    return Game(
        gid,
        dt.datetime.fromisoformat(f"{day} 18:35"),
        1,
        {
            "homeTeam": "主隊",
            "awayTeam": "客隊",
            "homeTeamId": "HOME",
            "awayTeamId": "AWAY",
            "homeBatterBox": home_box,
            "awayBatterBox": box("a", AWAY),
            # home 守備時是 away 進攻
            "awayPAList": pas(home_fielders, batter="A1", hand="L"),
            "homePAList": pas(away_fielders, batter="H1"),
            "homePitcherBox": [{"playerId": "hp"}],
            "awayPitcherBox": [{"playerId": "ap"}],
        },
    )


def test_fielding_counts_before_cutoff_only():
    games = [game("2026-04-01", "G1"), game("2026-04-02", "G2"), game("2026-04-03", "G3")]
    table, report = case_handoff.fielding_table(games, dt.date(2026, 4, 3))
    assert report.games == 2
    row = table[(table.player_id == "h1") & (table.position == "C")].iloc[0]
    assert (row.games, row.pa_fielded, row.starts, row.season) == (2, 4, 2, 2026)
    assert row.team_id == "HOME" and row.cutoff_date == "2026-04-03"
    assert "h9" not in set(table.player_id)  # DH 不列入 fielding
    assert set(table.position) == {"C", "1B", "2B", "3B", "SS", "LF", "CF", "RF"}


def test_fielding_skips_empty_and_reports_unknown_names():
    fielders = ["P", "", "H2", "H3", "H4", "H5", "H6", "H7", "沒這人"]
    table, report = case_handoff.fielding_table(
        [game("2025-05-01", home_fielders=fielders)], dt.date(2025, 6, 1)
    )
    assert report.empty_slots == 2  # 兩個打席的捕手空值
    assert report.unresolved[("G1", "HOME", "沒這人", "不在打擊成績表")] == 2
    home = table[table.team_id == "HOME"]
    assert set(home.position) == {"1B", "2B", "3B", "SS", "LF", "CF"}


def test_fielding_skips_games_without_fielders():
    g = game("2024-05-01")
    for pa in g.data["awayPAList"]:
        pa["fielderNames"] = None
    table, report = case_handoff.fielding_table([g], dt.date(2024, 6, 1))
    assert table.empty and report.no_fielders == ["G1"]


def test_roster_drops_unprojected_and_pitchers():
    pitcher = {"order": 9, "playerId": "hp", "playerName": "投手", "PA": 1}
    games = [
        game("2026-04-01", extra_home=[pitcher]),
        game("2025-09-01", "OLD"),  # 上一季不算
    ]
    games[1].data["homeBatterBox"].append({"playerId": "old", "playerName": "舊人", "PA": 3})
    fielding, _ = case_handoff.fielding_table(games, dt.date(2026, 4, 2))
    projected = {f"h{i}" for i in range(1, 9)}  # h9 沒有預測
    draft = case_handoff.roster_table(games, "HOME", dt.date(2026, 4, 2), projected, fielding)
    assert list(draft.table.player_id) == sorted(projected)
    assert set(draft.table.status) == {"available"}
    assert set(draft.table.as_of_date) == {"2026-04-02"}
    assert draft.no_projection == (("h9", "H9", 4),)
    assert draft.pitchers == (("hp", "投手"),)


def test_players_table_names_and_hands():
    players = case_handoff.players_table([game("2026-04-01")])
    a1 = players.set_index("player_id").loc["a1"]
    assert a1.player_name == "A1" and a1.bats == "L"
    assert (a1.first_season, a1.last_season) == (2026, 2026)
    assert pd.isna(players.set_index("player_id").loc["a2", "bats"])


def test_lineup_slot_pa():
    assert case_handoff.lineup_slot_pa([game("2025-04-01")], {2025}) == pytest.approx(4.0)
    with pytest.raises(ValueError):
        case_handoff.lineup_slot_pa([game("2025-04-01")], {2024})


def write_projection(root):
    folder = root / "artifacts/projections"
    folder.mkdir(parents=True)
    pd.DataFrame(
        {
            "model_version": "m",
            "player_id": ["h1", "h2"],
            "target_season": 2026,
            "draw": 0,
            "value_per_pa": [0.01, -0.02],
        }
    ).to_parquet(folder / "m.parquet", index=False)
    meta = {
        "model_version": "m",
        "method": "marcel",
        "train_seasons": [2023, 2024, 2025],
        "train_cutoff_date": "2026-01-01",
        "target_season": 2026,
        "n_draws": 1,
    }
    (folder / "m.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def test_stamp_projection_keeps_values(tmp_path):
    folder = write_projection(tmp_path)
    version = case_handoff.stamp_projection(tmp_path, "m", dt.date(2026, 7, 27))
    assert version == "m-cut2026-07-27"
    table = pd.read_parquet(folder / f"{version}.parquet")
    assert list(table.value_per_pa) == [0.01, -0.02]
    assert set(table.model_version) == {version}
    meta = json.loads((folder / f"{version}.meta.json").read_text(encoding="utf-8"))
    assert meta["train_cutoff_date"] == "2026-07-27"
    assert meta["train_seasons"] == [2023, 2024, 2025]
    assert meta["source_model_version"] == "m"
    assert meta["source_train_cutoff_date"] == "2026-01-01"
    assert meta["in_season_data_used"] is False


@pytest.mark.parametrize(
    "override",
    [
        {"in_season_data_used": True},
        {"train_seasons": [2025, 2026]},
        {"train_cutoff_date": "2026-06-01"},
        {
            "train_seasons": [2025, 2026],
            "in_season_data_used": True,
            "train_cutoff_date": "2026-06-01",
        },
    ],
)
def test_stamp_projection_rejects_in_season_source(tmp_path, override):
    folder = write_projection(tmp_path)
    meta = json.loads((folder / "m.meta.json").read_text(encoding="utf-8"))
    meta.update(override)
    (folder / "m.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(ValueError, match="不是季前版本"):
        case_handoff.stamp_projection(tmp_path, "m", dt.date(2026, 7, 1))
    assert not list(folder.glob("*-cut*"))


@pytest.mark.parametrize("day", [dt.date(2025, 12, 31), dt.date(2027, 4, 1)])
def test_stamp_projection_rejects_other_seasons(tmp_path, day):
    write_projection(tmp_path)
    with pytest.raises(ValueError):
        case_handoff.stamp_projection(tmp_path, "m", day)


@pytest.mark.parametrize(
    ("override", "reason"),
    [
        ({"in_season_data_used": True}, "不是季前版本"),
        ({"method": "bayes-marcel"}, "不是固定 Marcel"),
        ({"n_draws": 200}, "不是固定 Marcel"),
        ({"n_draws": 1.0}, "不是固定 Marcel"),
        ({"model_version": "other"}, "不是固定 Marcel"),
        ({"rename": "m+local"}, "只能用英數"),
    ],
)
def test_cli_rejects_bad_source_before_writing(tmp_path, monkeypatch, capsys, override, reason):
    """Codex 審查（#56）：來源被拒時不能已經覆寫名單、fielding、players 或案例索引。

    守備信任度（defense_trust.read_source）會拒絕的來源，也要在寫檔前就擋下。
    """
    folder = write_projection(tmp_path)
    override = dict(override)
    name = override.pop("rename", "m")  # 其他條件都合法、只有名稱不合規則的來源
    meta = json.loads((folder / "m.meta.json").read_text(encoding="utf-8"))
    meta.update(override)
    if name != "m":
        meta["model_version"] = name
    (folder / "m.meta.json").unlink()
    (folder / f"{name}.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    (folder / "m.parquet").rename(folder / f"{name}.parquet")
    actual = {pos: f"x{i}" for i, pos in enumerate(case_handoff.backtest.POSITIONS)}
    ok = case_handoff.backtest.Case("ok", "HOME", "2026-07-01", ("H1",), actual)
    monkeypatch.setattr(case_handoff.backtest, "load_cases", lambda _: [ok])
    loaded = []
    monkeypatch.setattr(case_handoff, "load_games", lambda _: loaded.append(1) or [])
    roster = tmp_path / "data/manual/roster_HOME_2026-07-01.csv"
    roster.parent.mkdir(parents=True)
    roster.write_text("原本的名單\n", encoding="utf-8")

    code = case_handoff.main(["--root", str(tmp_path), "--case", "ok", "--model-version", name])

    assert code == 2
    assert reason in capsys.readouterr().out
    assert not loaded
    assert roster.read_text(encoding="utf-8") == "原本的名單\n"
    assert not (tmp_path / "data/processed/players.parquet").exists()
    assert not (tmp_path / "data/processed/fielding").exists()
    assert not (tmp_path / case_handoff.CASE_INDEX).exists()
    assert not list(folder.glob("*-cut*"))


def run_cli(tmp_path, monkeypatch, games, *extra):
    """用 write_projection 的合法來源 m 跑一案（HOME，缺陣日 2026-07-01）。"""
    actual = {pos: f"x{i}" for i, pos in enumerate(case_handoff.backtest.POSITIONS)}
    case = case_handoff.backtest.Case("ok", "HOME", "2026-07-01", ("h1",), actual)
    monkeypatch.setattr(case_handoff.backtest, "load_cases", lambda _: [case])
    monkeypatch.setattr(case_handoff, "load_games", lambda _: games)
    args = ["--root", str(tmp_path), "--case", "ok", "--model-version", "m", *extra]
    return case_handoff.main(args)


def nothing_written(tmp_path):
    return (
        not (tmp_path / "data/processed/players.parquet").exists()
        and not (tmp_path / "data/processed/fielding").exists()
        and not (tmp_path / "data/manual").exists()
        and not (tmp_path / case_handoff.CASE_INDEX).exists()
        and not list((tmp_path / "artifacts/projections").glob("*-cut*"))
    )


@pytest.mark.parametrize(
    ("games", "reason"),
    [
        # 沒有訓練球季（2023–2025）的比賽：算不出 a
        ([game("2026-04-01")], "沒有 [2023, 2024, 2025] 的比賽"),
        # 有訓練球季比賽，但缺陣日前沒有當季以前的守備陣容：fielding 是空的
        ([game("2025-04-01", away_fielders=["Q"], home_fielders=["P"])], "算不出守備信任度"),
    ],
)
def test_cli_rejects_bad_games_before_writing(tmp_path, monkeypatch, capsys, games, reason):
    """Codex 審查（#56）：a 或守備信任度算不出來時，也要在寫任何檔案前停下。"""
    write_projection(tmp_path)
    assert run_cli(tmp_path, monkeypatch, games) == 2
    out = capsys.readouterr().out
    assert reason in out and "沒有寫出任何檔案" in out
    assert nothing_written(tmp_path)


def test_cli_writes_full_handoff_set(tmp_path, monkeypatch):
    write_projection(tmp_path)
    games = [game("2025-04-01", "G1"), game("2026-04-01", "G2")]
    assert run_cli(tmp_path, monkeypatch, games) == 0
    index = json.loads((tmp_path / case_handoff.CASE_INDEX).read_text(encoding="utf-8"))
    (entry,) = index
    assert entry["model_version"] == "m-cut2026-07-01"
    assert entry["a"] == pytest.approx(4.0)
    assert (tmp_path / "data/processed/fielding/2026-07-01.parquet").exists()
    roster = pd.read_csv(tmp_path / "data/manual/roster_HOME_2026-07-01.csv", dtype=str)
    assert set(roster.player_id) == {"h1", "h2"}  # 只有有預測的人
    defense = tmp_path / f"artifacts/defense/{entry['defense_version']}.parquet"
    assert defense.exists()


def test_candidates_are_players_first_seen_on_or_after_absence():
    late = {"playerId": "new1", "playerName": "新人", "PA": 3}
    dh_only = {"playerId": "dh1", "playerName": "代打", "PA": 1}
    unprojected = {"playerId": "new2", "playerName": "沒預測", "PA": 2}
    fielders = ["P", "新人", *HOME[1:6], "沒預測", HOME[7]]  # 新人守 C、沒預測守 CF
    games = [
        game("2026-04-01", "G1"),
        game("2026-05-01", "G2", home_fielders=fielders, extra_home=[late, dh_only, unprojected]),
        game("2025-09-01", "OLD", extra_home=[{"playerId": "old", "playerName": "舊", "PA": 3}]),
    ]
    season = case_handoff.season_fielding(games, 2026)
    projected = {f"h{i}" for i in range(1, 10)} | {"new1", "dh1"}
    draft = case_handoff.candidates_table(games, "HOME", dt.date(2026, 4, 15), projected, season)
    table = draft.table
    assert list(table.candidate_id) == ["new1"]  # 缺陣日前出賽過的 h1–h9 已在名單上
    row = table.iloc[0]
    assert (row["name"], row.positions, row.positions_source) == ("新人", "C", "assumed")
    assert pd.isna(row.value_per_pa) and "05/01 起一軍出賽 1 場" in row.note
    assert draft.no_projection == (("new2", "沒預測", 2),)
    assert draft.no_position == (("dh1", "代打"),)


@pytest.mark.parametrize("candidates_only", [False, True])
def test_rerun_keeps_manual_roster_and_candidates(tmp_path, monkeypatch, capsys, candidates_only):
    """Codex 審查（#58）：重跑不覆蓋已人工確認的名單與候選人檔，要加旗標才重產。"""
    write_projection(tmp_path)
    games = [game("2025-04-01", "G1"), game("2026-04-01", "G2")]
    only = ("--candidates-only",) if candidates_only else ()
    assert run_cli(tmp_path, monkeypatch, games) == 0
    manual = tmp_path / "data/manual"
    roster = manual / "roster_HOME_2026-07-01.csv"
    candidates = manual / "candidates_HOME_2026-07-01.csv"
    assert roster.exists() and candidates.exists()
    roster.write_text("player_id\n人工名單\n", encoding="utf-8")
    candidates.write_text("人工預選\n", encoding="utf-8")
    capsys.readouterr()

    assert run_cli(tmp_path, monkeypatch, games, *only) == 0
    assert candidates.read_text(encoding="utf-8") == "人工預選\n"
    assert roster.read_text(encoding="utf-8") == "player_id\n人工名單\n"
    assert "--overwrite-candidates" in capsys.readouterr().out

    flags = (
        ("--overwrite-candidates",)
        if candidates_only
        else (
            "--overwrite-candidates",
            "--overwrite-rosters",
        )
    )
    assert run_cli(tmp_path, monkeypatch, games, *only, *flags) == 0
    assert candidates.read_text(encoding="utf-8").startswith("candidate_id,")  # 重產
    if candidates_only:
        assert roster.read_text(encoding="utf-8") == "player_id\n人工名單\n"  # 只寫候選人
    else:
        assert "h1" in roster.read_text(encoding="utf-8")


@pytest.mark.parametrize("listed_id", ["new2", " new2 "])  # 交接載入會去頭尾空白
def test_candidates_skip_players_on_kept_manual_roster(tmp_path, monkeypatch, capsys, listed_id):
    """Codex 審查（#58 第 2 輪）：人工名單加了缺陣日後才上場的人，重產候選人時不再列他。"""
    write_projection(tmp_path)
    late = {"playerId": "new2", "playerName": "後來", "PA": 3}  # 缺陣日後才上場、守 C
    games = [
        game("2025-04-01", "G1"),
        game("2026-04-01", "G2"),
        game("2026-07-05", "G3", home_fielders=["P", "後來", *HOME[1:8]], extra_home=[late]),
    ]
    folder = tmp_path / "artifacts/projections"
    proj = pd.read_parquet(folder / "m.parquet")
    extra = proj.iloc[[0]].assign(player_id="new2")
    pd.concat([proj, extra]).to_parquet(folder / "m.parquet", index=False)
    manual = tmp_path / "data/manual"
    manual.mkdir(parents=True)
    roster = manual / "roster_HOME_2026-07-01.csv"
    roster.write_text(f"player_id,status\nh1,available\n{listed_id},available\n", encoding="utf-8")

    assert run_cli(tmp_path, monkeypatch, games, "--candidates-only") == 0
    table = pd.read_csv(manual / "candidates_HOME_2026-07-01.csv", dtype=str)
    assert "new2" not in set(table["candidate_id"])
    assert "已在名單上、未列入候選人：後來" in capsys.readouterr().out
