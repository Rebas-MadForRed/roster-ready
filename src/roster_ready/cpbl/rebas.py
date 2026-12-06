"""Verified regular-season Rebas Open Data archives and cutoff-safe record extraction."""

import hashlib
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile

import numpy as np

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


def load_games(manifest, folder, max_year, download=False):
    """Read per-game JSON directly, ignoring bundled season aggregate files."""
    catalog = json.loads(manifest.read_text(encoding="utf-8"))
    games, sources, seen = [], [], set()
    for asset in catalog["assets"]:
        year = asset["season"]
        if year > max_year:
            continue
        path = archive(asset, folder, download)
        with ZipFile(path, metadata_encoding="cp950" if year == 2023 else None) as saved:
            names = [n for n in saved.namelist() if re.search(r"-G\d+\.json$", n)]
            if len(names) != asset["game_files"]:
                raise ValueError(f"Unexpected game-file count: {path.name}")
            for member in names:
                game = json.loads(saved.read(member))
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
