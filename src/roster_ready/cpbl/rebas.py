"""Verified regular-season Rebas Open Data archives and cutoff-safe record extraction."""

import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile

import numpy as np

POSITIONS = ("C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")
SIDES = ("away", "home")
# The first projection category includes more than outs.
HITS_AND_WALKS = {"uBB": 1, "IBB": 1, "HBP": 1, "1B": 2, "2B": 3, "3B": 4, "HR": 5, "IHR": 5}
OTHER = frozenset("SO GO FO E FC DP GIDP SF SH SH_FC SH_E ID SF_E TP IH IR GIDP_E".split())
NO_RESULT = {None, "", "IGNORE"}


def archive(asset, folder, download=False):
    path = folder / Path(asset["file"]).name
    if not path.exists():
        if not download:
            raise ValueError(
                f"Missing {path}. Run with --download to fetch the pinned Rebas archive."
            )
        request = Request(asset["url"], headers={"User-Agent": "RosterReady-Rebas/1.0"})
        with urlopen(request, timeout=60) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != asset["sha256"]:
            raise ValueError(f"Download checksum mismatch: {path.name}")
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != asset["sha256"]:
        raise ValueError(f"Archive checksum mismatch: {path.name}")
    return path


def game_day(game):
    return date.fromisoformat(game["date"].split()[0])


def archive_games(path, year):
    with ZipFile(path, metadata_encoding="cp950" if year == 2023 else None) as saved:
        names = [name for name in saved.namelist() if re.search(r"-G\d+\.json$", name)]
        return [json.loads(saved.read(name)) for name in names]


def extracted_games(folder):
    files = sorted(
        path for path in folder.rglob("*-G*.json") if re.search(r"-G\d+\.json$", path.name)
    )
    return [json.loads(path.read_bytes()) for path in files]


def load_games(manifest, folder, max_year, download=False, *, extracted=None):
    """Read per-game JSON directly, ignoring bundled season aggregate files."""
    catalog = json.loads(manifest.read_text(encoding="utf-8"))
    games, sources, seen = [], [], set()
    for asset in catalog["assets"]:
        year = asset["season"]
        if year > max_year:
            continue
        asset_path = Path(asset["file"])
        if extracted is None:
            batch = archive_games(archive(asset, folder, download), year)
        else:
            batch = extracted_games(extracted / asset_path.stem)
        if len(batch) != asset["game_files"]:
            raise ValueError(f"Expected {asset['game_files']} game files for {asset_path.name}")
        for game in batch:
            day = game_day(game)
            key = f"{year}-G{game['seq']}"
            if day.year != year or key in seen:
                raise ValueError(f"Duplicate game or wrong season: {key}")
            seen.add(key)
            games.append(game)
        sources.append({k: asset[k] for k in ("file", "season", "url", "sha256", "game_files")})
    return sorted(games, key=lambda g: (game_day(g), g["date"], g["seq"])), sources


def batting_counts(box):
    """Six exhaustive classes on the Rebas box-score PA denominator. BB includes IBB."""
    pa, hit, double, triple, hr, bb, hbp = (
        box[k] for k in ("PA", "H", "2B", "3B", "HR", "BB", "HBP")
    )
    counts = np.array(
        [pa - hit - bb - hbp, bb + hbp, hit - double - triple - hr, double, triple, hr]
    )
    if counts.dtype.kind not in "iu" or (counts < 0).any() or not 0 <= box["IBB"] <= bb:
        raise ValueError(f"Invalid batting box totals for {box['playerId']}")
    return counts


def identities(box):
    names = defaultdict(set)
    for row in box:
        names[row["playerName"]].add(row["playerId"])
    return {name: next(iter(ids)) for name, ids in names.items() if len(ids) == 1}


def fielders(pa, lookup):
    names = pa.get("fielderNames")
    return (
        {
            pos: lookup[name]
            for pos, name in zip(POSITIONS, names[1:], strict=True)
            if name in lookup
        }
        if isinstance(names, list) and len(names) == 9
        else {}
    )


def opening_lineup(game, side):
    """Recover a complete opening lineup only when the batting and fielding records align."""
    opposite = "home" if side == "away" else "away"
    defensive_pas = game[f"{opposite}PAList"]
    box = game[f"{side}BatterBox"]
    starting = {}
    for row in box:
        if 1 <= row["order"] <= 9:
            starting.setdefault(row["order"], row["playerId"])
    if not defensive_pas or len(starting) != 9 or len(set(starting.values())) != 9:
        return None
    lineup = fielders(defensive_pas[0], identities(box))
    other = set(starting.values()) - set(lineup.values())
    if len(lineup) != 8 or len(set(lineup.values())) != 8 or len(other) != 1:
        return None
    return {**lineup, "DH": other.pop()}


def collect(games, cutoff):
    """Collect only games played strictly before cutoff. Never use released RE/RE24 values."""
    player_counts = defaultdict(lambda: np.zeros(6, dtype=int))
    league_counts = defaultdict(lambda: np.zeros(6, dtype=int))
    exposure = defaultdict(Counter)
    people, aliases, teams, checks = {}, defaultdict(set), {}, defaultdict(Counter)
    for game in games:
        day = game_day(game)
        if day >= cutoff:
            continue
        y = day.year
        checks[y]["games"] += 1
        for side, opponent in (("home", "away"), ("away", "home")):
            team = game[f"{side}TeamId"]
            teams[team] = game[side + "Team"]
            box = game[side + "BatterBox"]
            lookup = identities(box)
            box_pa, completed_pa = Counter(), Counter()
            for row in box:
                pid, name = row["playerId"], row["playerName"]
                counts = batting_counts(row)
                people[pid] = name
                aliases[pid].add(name)
                player_counts[pid, y] += counts
                league_counts[y] += counts
                checks[y]["box_pa"] += int(counts.sum())
                box_pa[pid] += int(counts.sum())
            for pa in game[side + "PAList"]:
                result = pa.get("result")
                checks[y]["raw_pa_rows"] += 1
                if pa.get("batterName") not in lookup:
                    checks[y]["unresolved_batter_rows"] += 1
                if result in NO_RESULT:
                    checks[y]["no_result_rows"] += 1
                else:
                    checks[y]["completed_pa_rows"] += 1
                    if pa.get("batterName") in lookup:
                        completed_pa[lookup[pa["batterName"]]] += 1
                    if result not in OTHER and result not in HITS_AND_WALKS:
                        checks[y][f"other_source_code:{result}"] += 1
            for pid in sorted(set(box_pa) | set(completed_pa)):
                if box_pa[pid] != completed_pa[pid]:
                    label = f"{y}-G{game['seq']}/{side}/{pid}"
                    checks[y]["player_game_pa_disagreements"] += 1
                    checks[y][f"pa_disagreement:{label}:box_minus_play"] = (
                        box_pa[pid] - completed_pa[pid]
                    )
            seen = set()
            for pa in game[opponent + "PAList"]:
                names = pa.get("fielderNames")
                if not isinstance(names, list) or len(names) != 9:
                    checks[y]["no_position_lineup_rows"] += 1
                    continue
                if pa.get("result") in NO_RESULT:
                    # The first pre-play record can still establish the opener.
                    continue
                resolved = fielders(pa, lookup)
                checks[y]["blank_position_slots"] += sum(not name for name in names[1:])
                checks[y]["unresolved_nonblank_position_slots"] += sum(
                    bool(name) and name not in lookup for name in names[1:]
                )
                for pos, pid in resolved.items():
                    key = pid, team, y, pos
                    exposure[key]["pa_fielded"] += 1
                    seen.add(key)
            # Starts refer to the first recorded defensive alignment, even
            # when a runner-only action interrupted that first PA.
            defensive_pas = game[opponent + "PAList"]
            starts = fielders(defensive_pas[0], lookup) if defensive_pas else {}
            for key in seen:
                exposure[key]["games"] += 1
                if starts.get(key[-1]) == key[0]:
                    exposure[key]["starts"] += 1
    return player_counts, league_counts, exposure, people, aliases, teams, checks
