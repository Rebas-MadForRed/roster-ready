"""真實缺陣案例轉回測案例檔（#12 → #24）。比賽紀錄是測試裡造的，不用真實資料。"""

import json
from pathlib import Path

import pytest

from roster_ready import backtest, real_cases

ROOT = Path(__file__).resolve().parents[1]

HOME = "主隊"
AWAY = "客隊"
# 主隊先發：打序 → (player_id, 姓名, 守位)；P 不打擊
HOME_NINE = [
    ("H01", "一號", "CF"),
    ("H02", "二號", "SS"),
    ("H03", "三號", "1B"),
    ("H04", "四號", "DH"),
    ("H05", "五號", "LF"),
    ("H06", "六號", "3B"),
    ("H07", "七號", "RF"),
    ("H08", "八號", "C"),
    ("H09", "九號", "2B"),
]
FIELD = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")


def box(nine, subs=()):
    rows = [
        {"order": i + 1, "playerId": pid, "playerName": name}
        for i, (pid, name, _) in enumerate(nine)
    ]
    rows += [{"order": o, "playerId": pid, "playerName": name} for o, pid, name in subs]
    return rows


def fielders(nine, pitcher="投手"):
    by_pos = {pos: name for _, name, pos in nine}
    return [pitcher, *(by_pos[p] for p in FIELD)]


OTHER_NINE = [(f"A0{i}", f"客{i}", pos) for i, (_, _, pos) in enumerate(HOME_NINE, 1)]


def game(
    seq,
    date,
    nine,
    *,
    home=HOME,
    away=AWAY,
    away_nine=OTHER_NINE,
    with_fielders=True,
    played=True,
    subs=(),
):
    """主隊先發 `nine`、客隊先發 `away_nine`。對手第一個打席的 fielderNames 是該隊守備。"""
    pa_home_def = {"fielderNames": fielders(nine)} if with_fielders else {}
    pa_away_def = {"fielderNames": fielders(away_nine)} if with_fielders else {}
    return {
        "seq": seq,
        "date": f"{date} 18:35",
        "homeTeam": home,
        "homeTeamId": "HID",
        "awayTeam": away,
        "awayTeamId": "AID",
        "homeBatterBox": box(nine, subs),
        "awayBatterBox": box(away_nine),
        "awayPAList": [pa_home_def] if played else [],
        "homePAList": [pa_away_def] if played else [],
    }


def write_games(root, games):
    folder = root / "CPBL-2025-OpenData"
    folder.mkdir(parents=True)
    for g in games:
        (folder / f"CPBL-2025-G{g['seq']}.json").write_text(json.dumps(g), encoding="utf-8")
    (folder / "CPBL-2025-OpenData.json").write_text("[]", encoding="utf-8")  # 季合計檔
    return real_cases.load_games(root)


def listed(**changes):
    base = {
        "case_id": "t1",
        "season": 2025,
        "team": HOME,
        "absent_name": "缺陣",
        "positions": ("SS",),
        "absence_start": real_cases.dt.date(2025, 5, 10),
        "absence_end": None,
        "purpose": "backtest",
        "note": "測試",
    }
    return real_cases.ListedCase(**(base | changes))


def replace(nine, position, pid, name):
    return [(pid, name, pos) if pos == position else (p, n, pos) for p, n, pos in nine]


def with_absent(nine):
    """缺陣前：缺陣球員守 SS，二號坐板凳。"""
    return replace(nine, "SS", "X99", "缺陣")


def nine_ids(nine):
    return {pos: pid for pid, _, pos in nine}


SS_SUB = replace(HOME_NINE, "SS", "H10", "十號")


def test_build_takes_most_common_starter_per_position(tmp_path):
    games = write_games(
        tmp_path,
        [
            game(1, "2025-05-08", with_absent(HOME_NINE)),  # 傷停前
            game(2, "2025-05-10", HOME_NINE, played=False),  # 延賽
            game(3, "2025-05-11", SS_SUB),
            game(4, "2025-05-12", HOME_NINE, subs=[(4, "H11", "代打")]),
            game(5, "2025-05-13", with_absent(HOME_NINE)),  # 缺陣球員出賽：排除
            game(6, "2025-05-14", HOME_NINE),
        ],
    )
    built = real_cases.build(listed(), games)
    assert [g.game_id for g in built.games] == ["CPBL-2025-G3", "CPBL-2025-G4", "CPBL-2025-G6"]
    assert [g.game_id for g in built.excluded] == ["CPBL-2025-G5"]
    case = built.case
    assert case.team_id == "HID"
    assert case.absence_date == "2025-05-10"  # 傷停開始日，不是第一場日期
    assert case.absent == ("X99",)
    assert dict(case.actual) == nine_ids(HOME_NINE)  # SS：二號 2 場，十號 1 場
    assert built.counts["SS"] == 2
    assert built.counts["C"] == 3
    assert built.ties == ()
    assert case.kind == "real"
    assert "傷停期間 3 場" in case.source
    assert "不是單一場的陣容" in case.source
    assert "有出賽的 1 場已排除" in case.source
    assert case.note.startswith("缺陣守位 SS；")
    assert built.names["X99"] == "缺陣"
    text = real_cases.report_text([built])
    assert "SS  二號 2/3 ←" in text


@pytest.mark.parametrize(
    ("order", "expected"), [((HOME_NINE, SS_SUB), "H02"), ((SS_SUB, HOME_NINE), "H10")]
)
def test_tie_goes_to_earliest_starter(tmp_path, order, expected):
    first, second = order
    games = write_games(
        tmp_path,
        [
            game(1, "2025-05-08", with_absent(HOME_NINE)),
            game(2, "2025-05-11", first),
            game(3, "2025-05-12", second),
        ],
    )
    built = real_cases.build(listed(), games)
    assert built.case.actual["SS"] == expected
    assert built.ties == ("SS",)
    assert "並列取最早先發" in real_cases.report_text([built])


def test_same_player_leading_two_positions_is_an_error(tmp_path):
    def moved(ss_pid, ss_name, second_base):
        nine = replace(HOME_NINE, "SS", ss_pid, ss_name)
        return replace(nine, "2B", *second_base)

    games = write_games(
        tmp_path,
        [
            game(1, "2025-05-08", with_absent(HOME_NINE)),
            game(2, "2025-05-11", HOME_NINE),  # SS 二號、2B 九號
            game(3, "2025-05-12", moved("H11", "十一號", ("H02", "二號"))),
            game(4, "2025-05-13", moved("H02", "二號", ("H12", "十二號"))),
            game(5, "2025-05-14", moved("H13", "十三號", ("H02", "二號"))),
        ],
    )
    with pytest.raises(real_cases.CaseError, match="同一人被選進多個守位"):
        real_cases.build(listed(), games)


def test_build_works_for_away_team(tmp_path):
    games = write_games(
        tmp_path,
        [
            game(
                1,
                "2025-05-01",
                OTHER_NINE,
                home="別隊",
                away=HOME,
                away_nine=with_absent(HOME_NINE),
            ),
            game(2, "2025-05-11", OTHER_NINE, home="別隊", away=HOME, away_nine=HOME_NINE),
        ],
    )
    # 這支隊伍在這裡是客隊：先發取 awayBatterBox，守備取 homePAList
    built = real_cases.build(listed(), games)
    assert built.case.team_id == "AID"
    assert dict(built.case.actual) == nine_ids(HOME_NINE)


def test_skips_when_season_has_no_fielders(tmp_path):
    games = write_games(
        tmp_path,
        [
            game(1, "2025-05-08", with_absent(HOME_NINE), with_fielders=False),
            game(2, "2025-05-11", HOME_NINE, with_fielders=False),
        ],
    )
    built = real_cases.build(listed(), games)
    assert built.case is None
    assert "沒有 fielderNames" in built.skipped


def test_skips_when_no_game_inside_absence(tmp_path):
    games = write_games(
        tmp_path,
        [game(1, "2025-05-08", with_absent(HOME_NINE)), game(2, "2025-05-20", HOME_NINE)],
    )
    built = real_cases.build(listed(absence_end=real_cases.dt.date(2025, 5, 15)), games)
    assert built.case is None
    assert "傷停期間" in built.skipped


def test_does_not_cross_into_next_season(tmp_path):
    games = write_games(
        tmp_path,
        [game(1, "2025-05-08", with_absent(HOME_NINE)), game(2, "2026-03-29", HOME_NINE)],
    )
    built = real_cases.build(listed(), games)
    assert built.case is None
    assert "2025-05-10–季末" in built.skipped


def test_skips_when_absent_player_played_every_game(tmp_path):
    games = write_games(
        tmp_path,
        [
            game(1, "2025-05-08", with_absent(HOME_NINE)),
            game(2, "2025-05-11", with_absent(HOME_NINE)),
        ],
    )
    built = real_cases.build(listed(), games)
    assert built.case is None
    assert "都有出賽，請確認日期" in built.skipped


def test_absent_name_must_match_one_player_before_start(tmp_path):
    games = write_games(
        tmp_path,
        [game(1, "2025-05-08", HOME_NINE), game(2, "2025-05-11", HOME_NINE)],
    )
    with pytest.raises(real_cases.CaseError, match="找不到"):
        real_cases.build(listed(), games)

    twin = replace(HOME_NINE, "SS", "X98", "缺陣")
    games = write_games(
        tmp_path / "b",
        [
            game(1, "2025-05-07", with_absent(HOME_NINE)),
            game(2, "2025-05-08", twin),
            game(3, "2025-05-11", HOME_NINE),
        ],
    )
    with pytest.raises(real_cases.CaseError, match="多位"):
        real_cases.build(listed(), games)


def test_lineup_without_dh_is_an_error(tmp_path):
    # 投手打擊：九位先發裡沒有不在守備陣容的人
    pitcher_bats = replace(HOME_NINE, "DH", "P01", "投手")
    games = write_games(
        tmp_path,
        [game(1, "2025-05-08", with_absent(HOME_NINE)), game(2, "2025-05-11", pitcher_bats)],
    )
    with pytest.raises(real_cases.CaseError, match="指定打擊"):
        real_cases.build(listed(), games)


def test_frame_round_trips_through_backtest_loader(tmp_path):
    games = write_games(
        tmp_path,
        [game(1, "2025-05-08", with_absent(HOME_NINE)), game(2, "2025-05-11", HOME_NINE)],
    )
    case = real_cases.build(listed(), games).case
    path = tmp_path / "cases.csv"
    real_cases.to_frame([case]).to_csv(path, index=False)
    assert backtest.load_cases(path) == [case]


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ({"positions": "SP"}, "守位只能是"),
        ({"absence_start": "2025/5/10"}, "YYYY-MM-DD"),
        ({"absence_end": "2025-05-01"}, "早於"),
        ({"season": "2024"}, "不在 2024 球季"),
    ],
)
def test_load_list_validation(tmp_path, row, message):
    base = {
        "case_id": "t1",
        "season": "2025",
        "team": HOME,
        "absent_name": "缺陣",
        "positions": "SS",
        "absence_start": "2025-05-10",
        "absence_end": "",
        "purpose": "backtest",
        "note": "",
    }
    path = tmp_path / "list.csv"
    real_cases.pd.DataFrame([base | row]).to_csv(path, index=False)
    with pytest.raises(real_cases.CaseError, match=message):
        real_cases.load_list(path)


def test_repo_case_list_loads():
    cases = real_cases.load_list(ROOT / "data/manual/outage_cases.csv")
    assert len(cases) == 8
    assert {c.season for c in cases} == {2024, 2025, 2026}
    assert all(c.purpose in backtest.PURPOSES for c in cases)


def test_two_players_swapping_positions_are_ties_not_an_error(tmp_path):
    swapped = replace(replace(HOME_NINE, "SS", "H09", "九號"), "2B", "H02", "二號")
    games = write_games(
        tmp_path,
        [
            game(1, "2025-05-08", with_absent(HOME_NINE)),
            game(2, "2025-05-11", HOME_NINE),  # SS 二號、2B 九號
            game(3, "2025-05-12", swapped),  # 互換
        ],
    )
    built = real_cases.build(listed(), games)
    assert built.case.actual["SS"] == "H02"
    assert built.case.actual["2B"] == "H09"
    assert built.ties == ("2B", "SS")  # POSITIONS 順序
