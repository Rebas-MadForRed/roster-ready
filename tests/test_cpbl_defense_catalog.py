import hashlib
import json

import pytest

from roster_ready.cpbl import defense_catalog, defense_v2


def test_catalog_combines_only_complete_catchers_and_enforces_cutoffs(tmp_path):
    catcher = tmp_path / "raw" / "2025"
    catcher.mkdir(parents=True)
    for kind, field in defense_catalog.COMPONENTS.items():
        rows = [
            dict(id=pid, team="Demo", seasonId="CPBL-2025-JO", innings=innings, **{field: value})
            for pid, innings, value in (("one", 30.1, 1), ("two", 90.2, 2), ("missing", 100, 0))
            if kind != "throwing" or pid != "missing"
        ]
        (catcher / f"{kind}.json").write_text(
            json.dumps(
                dict(
                    seasonId="CPBL-2025-JO",
                    date="2026-10-20",
                    updatedAt="2026-10-20T17:00:00Z",
                    baselineUpdatedAt="2026-10-20T00:00:00Z",
                    data=rows,
                )
            ),
            encoding="utf-8",
        )
    uzr = tmp_path / "uzr"
    uzr.mkdir()
    source = uzr / "2025.csv"
    source.write_text(
        "cutoff_date,player_id,position,uzr,defensive_outs\n"
        "2026-09-24,one,1B,-5,900\n2026-09-24,two,1B,5,900\n",
        encoding="utf-8",
    )
    (uzr / "manifest.json").write_text(
        json.dumps(
            {
                "seasons": [
                    dict(
                        season=2025,
                        season_id="CPBL-2025-JO",
                        csv_file=source.name,
                        csv_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                        cutoff_date="2026-09-24",
                    )
                ]
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "catalog"
    defense_catalog.build(tmp_path / "raw", uzr, output)
    catalog = output / "catalog.json"
    with pytest.raises(ValueError, match="No unique combined"):
        defense_catalog.resolve_snapshot(catalog, "2026-10-21", 2025, "combined")
    uzr_file, _ = defense_catalog.resolve_snapshot(catalog, "2026-10-21", 2025, "uzr")
    assert defense_v2.read_snapshot(uzr_file.read_bytes(), "2026-10-21")[1] == "2026-09-24"
    path, label = defense_catalog.resolve_snapshot(catalog, "2026-10-22", 2025, "combined")
    ratings, cutoff = defense_v2.read_snapshot(path.read_bytes(), "2026-10-22")
    assert "catcher FRV" in label and cutoff == "2026-10-22"
    assert set(zip(ratings.player_id, ratings.position, strict=True)) == {
        ("one", "1B"),
        ("two", "1B"),
        ("one", "C"),
        ("two", "C"),
    }
    measured = ratings.set_index(["player_id", "position"])
    assert measured.at[("one", "C"), "uzr"] == 3
    assert measured.at[("one", "C"), "defensive_outs"] == 91
    path.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="file hash mismatch"):
        defense_catalog.resolve_snapshot(catalog, "2026-10-22", 2025, "combined")
