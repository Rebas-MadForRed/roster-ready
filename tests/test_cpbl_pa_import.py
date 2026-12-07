import hashlib
import json
from datetime import date
from zipfile import ZipFile

import pyarrow.parquet as pq
import pytest

from roster_ready.cpbl.pa_import import SCHEMA, run


@pytest.mark.parametrize("extracted", [False, True])
def test_hand_calculated_game_import(tmp_path, extracted):
    event = {"type": "PITCH", "runners": [{"runnerName": "林", "scored": True}]}
    first = {
        "inning": 1,
        "batterName": "林",
        "pitcherName": "王",
        "result": "HR",
        "events": [event],
        "outs": 0,
        "endOuts": 0,
        "bases": 0,
        "endBases": 0,
        "awayScores": 0,
        "endAwayScores": 1,
        "homeScores": 0,
        "endHomeScores": 0,
    }
    game = {
        "seq": 1,
        "date": "2023-04-01 17:05",
        "awayTeamId": "A",
        "homeTeamId": "B",
        "awayBatterBox": [{"playerName": "林", "playerId": "b-away", "PA": 1}],
        "homeBatterBox": [{"playerName": "李", "playerId": "b-home", "PA": 0}],
        "homePitcherBox": [{"playerName": "王", "playerId": "p-home"}],
        "awayPitcherBox": [{"playerName": "史", "playerId": "p-away"}],
        "awayPAList": [first],
        "homePAList": [
            {
                **first,
                "batterName": "李",
                "pitcherName": "史",
                "result": "IGNORE",
                "awayScores": 1,
                "events": [],
                "outs": 2,
                "endOuts": 3,
            }
        ],
    }
    folder = tmp_path / "extracted" / "test-season"
    folder.mkdir(parents=True)
    member, aggregate = "中職2023年-G1.json", "中職2023年-OpenData.json"
    data = json.dumps(game, ensure_ascii=False).encode()
    (folder / member).write_bytes(data)
    (folder / aggregate).write_text("not a game", encoding="utf-8")
    archive = tmp_path / "test-season.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr(member, data)
        bundle.writestr(aggregate, "not a game")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "assets": [
                    {
                        "file": archive.name,
                        "season": 2023,
                        "url": "",
                        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                        "game_files": 1,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    audit = run(manifest, tmp_path, out, extracted=folder.parent if extracted else None)
    table = pq.read_table(out / "plate_appearances.parquet")
    assert table.schema.equals(SCHEMA, check_metadata=True)
    away, home = table.to_pylist()
    assert (away["game_id"], away["game_date"], away["inning"], away["half"], away["pa_index"]) == (
        "2023-G1",
        date(2023, 4, 1),
        1,
        "top",
        1,
    )
    assert (away["batter_id"], away["pitcher_id"], away["raw_result"], away["runs_scored"]) == (
        "b-away",
        "p-home",
        "HR",
        1,
    )
    assert json.loads(away["events_json"]) == [event]
    assert (home["half"], home["batter_id"], home["pitcher_id"], home["raw_result"]) == (
        "bottom",
        "b-home",
        "p-away",
        "IGNORE",
    )
    assert not home["has_batting_result"] and home["outs_after"] == 3
    assert audit["games"] == 1 and audit["raw_rows"] == 2
    assert (
        audit["seasons"][2023]["box_pa"] == audit["seasons"][2023]["rows_with_batting_result"] == 1
    )
    assert audit["seasons"][2023]["rows_without_batting_result"] == 1
    assert not audit["box_pa_disagreements"] and not audit["unresolved_names"]
