"""Build league-wide Rebas catcher FRV and defense v2 inputs, or list eligible snapshots."""

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

COMPONENTS = {"framing": "framingRuns", "throwing": "CSR", "blocking": "blockingRuns"}
FIELDS = ["cutoff_date", "player_id", "position", "uzr", "defensive_outs"]
TAIPEI = ZoneInfo("Asia/Taipei")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def verified_stints(archives, year, pid, teams):
    dates = defaultdict(list)
    if archives is None:
        return False
    archive = archives / f"CPBL-{year}-OpenData.zip"
    if not archive.is_file():
        return False
    with ZipFile(archive) as z:
        for name in z.namelist():
            if not name.endswith(".json"):
                continue
            game = json.loads(z.read(name))
            if not isinstance(game, dict):
                continue
            for side in ("home", "away"):
                if any(p["playerId"] == pid for p in game.get(side + "BatterBox", [])):
                    dates[game[side + "Team"]].append(game["date"][:10])
    if set(dates) != teams:
        return False
    windows = sorted((min(days), max(days)) for days in dates.values())
    return all(left[1] < right[0] for left, right in zip(windows, windows[1:], strict=False))


def catcher_rows(catcher_dir, archives, year, season_id):
    sources, metadata = {}, {}
    for name in COMPONENTS:
        raw = (catcher_dir / str(year) / f"{name}.json").read_bytes()
        payload = json.loads(raw, parse_float=Decimal)
        rows = payload["data"]
        if payload["seasonId"] != season_id or any(r["seasonId"] != season_id for r in rows):
            raise ValueError(f"Mismatched season in {year} {name}")
        sources[name] = {(r["id"], r["team"]): r for r in rows}
        if len(sources[name]) != len(rows):
            raise ValueError(f"Duplicate player-team keys in {year} {name}")
        metadata[name] = {
            **{k: payload[k] for k in ("date", "updatedAt", "baselineUpdatedAt")},
            "url": f"https://www.rebas.tw/api/catcher_{name}?season_id={season_id}",
            "rows": len(rows),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
    for key in ("date", "baselineUpdatedAt"):
        if len({m[key] for m in metadata.values()}) != 1:
            raise ValueError(f"Catcher component windows differ in {year}")
    days = [date.fromisoformat(m["date"]) for m in metadata.values()]
    days.extend(
        datetime.fromisoformat(m[k]).astimezone(TAIPEI).date()
        for m in metadata.values()
        for k in ("updatedAt", "baselineUpdatedAt")
    )
    cutoff = (max(days) + timedelta(days=1)).isoformat()
    players = defaultdict(list)
    omitted = defaultdict(list)
    for pid, team in sorted(set.union(*(set(source) for source in sources.values()))):
        rows = {name: source.get((pid, team)) for name, source in sources.items()}
        missing = [
            name
            for name, field in COMPONENTS.items()
            if rows[name] is None or rows[name].get(field) is None
        ]
        if missing:
            omitted[pid].append({"team": team, "missing_components": missing})
            continue
        all_innings = {Decimal(row["innings"]) for row in rows.values()}
        if len(all_innings) != 1:
            omitted[pid].append({"team": team, "reason": "different innings between components"})
            continue
        (innings,) = all_innings
        whole = int(innings)
        fraction = 10 * (innings - whole)
        if innings <= 0 or fraction not in (0, 1, 2):
            omitted[pid].append({"team": team, "reason": "invalid or zero innings"})
            continue
        runs = {f"{name}_runs": Decimal(rows[name][field]) for name, field in COMPONENTS.items()}
        if not all(value.is_finite() for value in runs.values()):
            raise ValueError(f"Non-finite component for {year} {pid} {team}")
        players[pid].append((team, 3 * whole + int(fraction), runs))
    exports = []
    for pid, stints in sorted(players.items()):
        if pid in omitted:
            continue
        teams = {team for team, _, _ in stints}
        if len(stints) > 1 and not verified_stints(archives, year, pid, teams):
            omitted[pid].append({"teams": sorted(teams), "reason": "unverified team stints"})
            continue
        runs = {field: sum(stint[field] for _, _, stint in stints) for field in stints[0][2]}
        exports.append(
            dict(
                cutoff_date=cutoff,
                player_id=pid,
                position="C",
                uzr=sum(runs.values()),
                defensive_outs=sum(outs for _, outs, _ in stints),
                **runs,
            )
        )
    return exports, cutoff, metadata, omitted


def build(catcher_dir, uzr_dir, output, archives=None):
    output.mkdir(parents=True, exist_ok=True)
    previous = json.loads((uzr_dir / "manifest.json").read_text(encoding="utf-8"))
    catalog = []
    master = []
    for source in previous["seasons"]:
        year, season_id = source["season"], source["season_id"]
        uzr_file = uzr_dir / source["csv_file"]
        if hashlib.sha256(uzr_file.read_bytes()).hexdigest() != source["csv_sha256"]:
            raise ValueError(f"UZR input hash mismatch for {year}")
        uzr = read_csv(uzr_file)
        catcher, frv_cutoff, metadata, omissions = catcher_rows(
            catcher_dir, archives, year, season_id
        )
        cutoff = max(source["cutoff_date"], frv_cutoff)
        combined = [dict(row, cutoff_date=cutoff) for row in [*uzr, *catcher]]
        if len(combined) != len({(row["player_id"], row["position"]) for row in combined}):
            raise ValueError(f"Duplicate combined player-position keys in {year}")
        labels = {
            "uzr": f"rebas-uzr-{year}.csv",
            "catcher": f"rebas-catcher-frv-{year}.csv",
            "combined": f"rebas-defense-{year}.csv",
        }
        write_csv(output / labels["uzr"], FIELDS, uzr)
        write_csv(
            output / labels["catcher"], [*FIELDS, *(f"{name}_runs" for name in COMPONENTS)], catcher
        )
        write_csv(output / labels["combined"], FIELDS, combined)
        master.extend(dict(season=year, **row) for row in combined)
        catalog.append(
            dict(
                season=year,
                season_id=season_id,
                files=labels,
                cutoffs={"uzr": source["cutoff_date"], "catcher": frv_cutoff, "combined": cutoff},
                counts={"uzr": len(uzr), "catcher": len(catcher), "combined": len(combined)},
                catcher_sources=metadata,
                catcher_omissions=omissions,
                file_sha256={
                    k: hashlib.sha256((output / v).read_bytes()).hexdigest()
                    for k, v in labels.items()
                },
            )
        )
        print(year, cutoff, len(uzr), len(catcher), len(combined))
    write_csv(output / "rebas-defense-all-seasons.csv", ["season", *FIELDS], master)
    (output / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def eligible_snapshots(catalog_path, cutoff, kind):
    if date.fromisoformat(cutoff).isoformat() != cutoff:
        raise ValueError("Cutoff must use YYYY-MM-DD")
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    return [row for row in catalog if row["cutoffs"][kind] <= cutoff]


def resolve_snapshot(catalog_path, cutoff, season, kind):
    rows = eligible_snapshots(catalog_path, cutoff, kind)
    matching = [row for row in rows if row["season"] == season]
    if len(matching) != 1:
        raise ValueError(f"No unique {kind} Rebas defense snapshot for {season} at cutoff {cutoff}")
    entry = matching[0]
    name = entry["files"][kind]
    if Path(name).name != name:
        raise ValueError("Defense catalog entries must be filenames")
    path = catalog_path.parent / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != entry["file_sha256"][kind]:
        raise ValueError(f"Defense catalog file hash mismatch: {path.name}")
    metric = "UZR and catcher FRV" if kind == "combined" else "UZR"
    return path, f"Rebas CPBL {season} regular season {metric}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build", help="Build the catalog from downloaded Rebas sources")
    builder.add_argument("--catcher-dir", required=True, type=Path)
    builder.add_argument("--uzr-dir", required=True, type=Path)
    builder.add_argument("--output", required=True, type=Path)
    builder.add_argument(
        "--archives", type=Path, help="Optional regular-season ZIPs to verify team stints"
    )
    listing = commands.add_parser("list", help="List snapshot files available at a case cutoff")
    listing.add_argument("--catalog", required=True, type=Path)
    listing.add_argument("--cutoff", required=True)
    listing.add_argument("--kind", choices=("combined", "uzr", "catcher"), default="combined")
    args = parser.parse_args()
    try:
        if args.command == "build":
            build(args.catcher_dir, args.uzr_dir, args.output, args.archives)
        else:
            rows = eligible_snapshots(args.catalog, args.cutoff, args.kind)
            print(
                json.dumps(
                    [
                        {
                            "season": row["season"],
                            "cutoff": row["cutoffs"][args.kind],
                            "quality_csv": str(args.catalog.parent / row["files"][args.kind]),
                            "rows": row["counts"][args.kind],
                        }
                        for row in rows
                    ],
                    indent=2,
                )
            )
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
