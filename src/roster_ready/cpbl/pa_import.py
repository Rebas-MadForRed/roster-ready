"""Convert the pinned Rebas regular-season games to a raw PA Parquet and audit."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from roster_ready.cpbl.rebas import NO_RESULT, game_day, identities, load_games

EXPECTED = {2023: (300, 23071), 2024: (360, 27600), 2025: (360, 27285), 2026: (360, 27268)}
SCHEMA = pa.schema(
    [
        ("season", pa.int32()),
        ("game_id", pa.string()),
        ("game_seq", pa.int32()),
        ("game_date", pa.date32()),
        ("inning", pa.int32()),
        ("half", pa.string()),
        ("pa_index", pa.int32()),
        ("batting_team_id", pa.string()),
        ("fielding_team_id", pa.string()),
        ("batter_id", pa.string()),
        ("pitcher_id", pa.string()),
        ("batter_name", pa.string()),
        ("pitcher_name", pa.string()),
        ("raw_result", pa.string()),
        ("has_batting_result", pa.bool_()),
        ("events_json", pa.string()),
        ("fielder_names", pa.list_(pa.field("element", pa.string()))),
        ("outs_before", pa.int32()),
        ("bases_before", pa.int32()),
        ("outs_after", pa.int32()),
        ("bases_after", pa.int32()),
        ("runs_scored", pa.int32()),
    ]
).with_metadata({b"source": b"Rebas Open Data", b"license": b"ODC-By-1.0", b"schema_version": b"1"})


def game_rows(game):
    day = game_day(game)
    seq = game["seq"]
    rows = []
    for side, opponent, half in (("away", "home", "top"), ("home", "away", "bottom")):
        batters = identities(game[f"{side}BatterBox"])
        pitchers = identities(game[f"{opponent}PitcherBox"])
        for index, raw in enumerate(game[f"{side}PAList"], start=1):
            result = raw["result"]
            runs = raw[f"end{side.title()}Scores"] - raw[f"{side}Scores"]
            rows.append(
                dict(
                    season=day.year,
                    game_id=f"{day.year}-G{seq}",
                    game_seq=seq,
                    game_date=day,
                    inning=raw["inning"],
                    half=half,
                    pa_index=index,
                    batting_team_id=game[f"{side}TeamId"],
                    fielding_team_id=game[f"{opponent}TeamId"],
                    batter_id=batters.get(raw["batterName"]),
                    pitcher_id=pitchers.get(raw["pitcherName"]),
                    batter_name=raw["batterName"],
                    pitcher_name=raw["pitcherName"],
                    raw_result=result,
                    has_batting_result=result not in NO_RESULT,
                    events_json=json.dumps(
                        raw["events"], ensure_ascii=False, separators=(",", ":")
                    ),
                    fielder_names=raw.get("fielderNames"),
                    outs_before=raw["outs"],
                    bases_before=raw["bases"],
                    outs_after=raw["endOuts"],
                    bases_after=raw["endBases"],
                    runs_scored=runs,
                )
            )
    return rows


def summarize(games, table):
    stats = defaultdict(Counter)
    box_by_player, result_by_player = Counter(), Counter()
    unmatched = []
    for game in games:
        year = game_day(game).year
        gid = f"{year}-G{game['seq']}"
        stats[year]["games"] += 1
        for side, half in (("away", "top"), ("home", "bottom")):
            for row in game[f"{side}BatterBox"]:
                stats[year]["box_pa"] += row["PA"]
                box_by_player[gid, half, row["playerId"]] += row["PA"]
    audit_fields = (
        "season",
        "game_id",
        "half",
        "pa_index",
        "batter_id",
        "pitcher_id",
        "has_batting_result",
        "batter_name",
        "pitcher_name",
    )
    for row in table.select(audit_fields).to_pylist():
        totals = stats[row["season"]]
        totals["raw_rows"] += 1
        totals["with_result"] += row["has_batting_result"]
        if row["has_batting_result"] and row["batter_id"] is not None:
            result_by_player[row["game_id"], row["half"], row["batter_id"]] += 1
        for person in ("batter", "pitcher"):
            if row[f"{person}_id"] is None:
                totals[f"unresolved_{person}_rows"] += 1
                unmatched.append(
                    dict(
                        game_id=row["game_id"],
                        half=row["half"],
                        pa_index=row["pa_index"],
                        role=person,
                        name=row[f"{person}_name"],
                    )
                )
    seasons = {}
    for year, (expected_games, expected_rows) in EXPECTED.items():
        counts = stats[year]
        seasons[year] = dict(
            games=counts["games"],
            expected_games=expected_games,
            game_difference=counts["games"] - expected_games,
            raw_rows=counts["raw_rows"],
            expected_raw_rows=expected_rows,
            raw_row_difference=counts["raw_rows"] - expected_rows,
            rows_without_batting_result=counts["raw_rows"] - counts["with_result"],
            rows_with_batting_result=counts["with_result"],
            box_pa=counts["box_pa"],
            result_rows_minus_box_pa=counts["with_result"] - counts["box_pa"],
            unresolved_batter_rows=counts["unresolved_batter_rows"],
            unresolved_pitcher_rows=counts["unresolved_pitcher_rows"],
        )
    disagreements = [
        dict(game_id=key[0], half=key[1], batter_id=key[2], result_rows=actual, box_pa=official)
        for key in sorted(box_by_player.keys() | result_by_player.keys())
        if (actual := result_by_player[key]) != (official := box_by_player[key])
    ]
    return dict(seasons=seasons, unresolved_names=unmatched, box_pa_disagreements=disagreements)


def run(manifest, archives, output, *, extracted=None, download=False):
    games, sources = load_games(manifest, archives, max(EXPECTED), download, extracted=extracted)
    batches = [pa.RecordBatch.from_pylist(game_rows(game), schema=SCHEMA) for game in games]
    table = pa.Table.from_batches(batches, schema=SCHEMA)
    audit = summarize(games, table)
    audit.update(
        source="Rebas Open Data",
        license="ODC-By-1.0",
        manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
        input_mode="verified_archives" if extracted is None else "extracted_game_files",
        assets=sources,
        games=len(games),
        raw_rows=table.num_rows,
    )
    output.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, output / "plate_appearances.parquet")
    (output / "plate_appearances.audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=Path("data/manifests/rebas-open-data.json")
    )
    parser.add_argument("--archives", type=Path, default=Path("data/raw/rebas/zips"))
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--extracted", type=Path)
    inputs.add_argument("--download", action="store_true")
    parser.add_argument("--output", type=Path, default=Path("data/processed"))
    args = parser.parse_args()
    extracted = args.extracted
    if extracted is None and not args.download and not args.archives.exists():
        default = Path("data/raw/rebas/extracted")
        if default.exists():
            extracted = default
    audit = run(
        args.manifest, args.archives, args.output, extracted=extracted, download=args.download
    )
    for year, counts in audit["seasons"].items():
        print(f"{year}: {counts['games']:,} games, {counts['raw_rows']:,} source PA rows")
    if any(c["game_difference"] or c["raw_row_difference"] for c in audit["seasons"].values()):
        parser.exit(1, "Counts differ from proposal Table 1. See plate_appearances.audit.json.\n")


if __name__ == "__main__":
    main()
