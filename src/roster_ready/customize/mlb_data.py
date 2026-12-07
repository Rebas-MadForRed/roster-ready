"""Public MLB inputs, with a dated cutoff and auditable on-disk response cache."""

import argparse
import csv
import hashlib
import io
import json
from datetime import UTC, date, datetime, timedelta
from math import isclose
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np

from roster_ready.customize.settings import eligible_positions, load_settings, resolve_settings

MLB = "https://statsapi.mlb.com/api/v1/"
POSITIONS = {"C": 2, "1B": 3, "2B": 4, "3B": 5, "SS": 6, "LF": 7, "CF": 8, "RF": 9}
FRV_COMPONENTS = {
    "range_runs": "Range",
    "arm_runs": "Throwing",
    "dp_runs": "Double Plays",
    "fielding_runs_prevented_on_rec1b": "First Base Receiving",
    "framing_runs": "Framing",
    "throwing_runs": "Catcher Throwing",
    "blocking_runs": "Blocking",
    "abs_runs": "ABS Challenges",
}


class PublicData:
    def __init__(self, cache, offline=False):
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.offline = offline
        self.sources = {}

    def get(self, url):
        key = hashlib.sha256(url.encode()).hexdigest()
        path = self.cache / (key + ".json")
        if path.exists():
            record = json.loads(path.read_text(encoding="utf-8"))
        else:
            if self.offline:
                raise ValueError(f"Missing offline response: {url}")
            request = Request(url, headers={"User-Agent": "RosterReadyResearch/0.2"})
            with urlopen(request, timeout=45) as response:
                body = response.read().decode("utf-8-sig")
            record = dict(
                url=url,
                retrieved_at=datetime.now(UTC).isoformat(),
                sha256=hashlib.sha256(body.encode()).hexdigest(),
                body=body,
            )
            path.write_text(json.dumps(record, ensure_ascii=True), encoding="utf-8")
        if (
            record["url"] != url
            or hashlib.sha256(record["body"].encode()).hexdigest() != record["sha256"]
        ):
            raise ValueError("Cached response failed integrity check")
        self.sources[key] = {k: v for k, v in record.items() if k != "body"}
        return record["body"]

    def mlb(self, path, **params):
        return json.loads(self.get(MLB + path + "?" + urlencode(params)))


def events(stat):
    """Six exhaustive PA categories; 'other' includes outs, sacrifices and ROE."""
    pa = int(stat.get("plateAppearances", 0))
    hits = int(stat.get("hits", 0))
    extra = [int(stat.get(k, 0)) for k in ("doubles", "triples", "homeRuns")]
    walk = int(stat.get("baseOnBalls", 0)) + int(stat.get("hitByPitch", 0))
    result = [pa - hits - walk, walk, hits - sum(extra), *extra]
    if min(result) < 0 or sum(result) != pa:
        raise ValueError("Invalid MLB event counts")
    return result


def innings(value):
    whole, _, outs = str(value).partition(".")
    if outs not in ("", "0", "1", "2") or int(whole) < 0:
        raise ValueError(f"Invalid baseball innings: {value}")
    return int(whole) + int(outs or 0) / 3


def season(client, year):
    groups = client.mlb(
        "stats",
        stats="season",
        group="hitting",
        season=year,
        sportIds=1,
        gameType="R",
        playerPool="ALL",
        limit=5000,
    )["stats"]
    group = groups[0]
    if len(group["splits"]) != group["totalSplits"]:
        raise ValueError(f"Truncated MLB season {year}")
    rows = {}
    for row in group["splits"]:
        pid = str(row["player"]["id"])
        if pid in rows:
            raise ValueError(f"Duplicate season total: {pid}, {year}")
        rows[pid] = events(row["stat"])
    return rows


def frv_rows(body, pos, *, include_components=False):
    """Read position-filtered Savant FRV; outs are exposure, never OAA.

    Current CSVs use id and outs_<position>. Missing FRV remains missing, while
    usable players in the same response are retained. A filtered total must
    describe exactly the requested position before its runs can be used.
    """
    rows = list(csv.DictReader(io.StringIO(body.lstrip("\ufeff"))))
    exposure_key = f"outs_{POSITIONS[pos]}"
    required = {"id", "total_runs", "outs_total", exposure_key}
    if not rows or not required <= set(rows[0]):
        raise ValueError("Unrecognized FRV schema; requires id, total_runs and position outs")
    indexed, seen, skipped = {}, set(), []
    for row in rows:
        pid = row["id"].strip()
        if not pid or pid in seen:
            raise ValueError("Missing or duplicate FRV player/position/year")
        seen.add(pid)
        if not row["total_runs"].strip():
            skipped.append(f"{pid}: missing FRV")
            continue
        try:
            total, position = float(row["outs_total"]), float(row[exposure_key])
            runs = float(row["total_runs"])
            if (
                not np.isfinite([total, position, runs]).all()
                or total < 0
                or position < 0
                or total != int(total)
                or position != int(position)
                or total != position
                or (position == 0 and runs != 0)
            ):
                raise ValueError("invalid or mixed-position exposure")
        except ValueError as exc:
            skipped.append(f"{pid}: {exc}")
            continue
        indexed[pid] = dict(runs=runs, innings=position / 3)
        if include_components and position:
            try:
                components = {
                    name: float(row[column])
                    for column, name in FRV_COMPONENTS.items()
                    if row.get(column)
                }
                if not isclose(sum(components.values()), runs, rel_tol=0, abs_tol=1e-6):
                    raise ValueError("components do not sum to FRV")
            except ValueError as exc:
                skipped.append(f"{pid}: stat names unavailable ({exc})")
            else:
                if components:
                    indexed[pid]["components"] = components
    return indexed, skipped


def build_snapshot(client, team, as_of, end, positions, settings=None, *, include_components=False):
    settings = resolve_settings(settings)
    cutoff, finish = date.fromisoformat(as_of), date.fromisoformat(end)
    if finish < cutoff or cutoff > date.today():
        raise ValueError("Use a historical or current decision date and a nonempty horizon")
    if not positions or not set(positions) <= set(POSITIONS) | {"DH"}:
        raise ValueError("Invalid positions")
    year = cutoff.year
    # Full-season inputs stop before the target season.
    past = {y: season(client, y) for y in range(year - 3, year)}
    roster = client.mlb(f"teams/{team}/roster", rosterType="active", date=as_of)["roster"]
    hitters = [r for r in roster if r["position"]["type"] != "Pitcher"]
    zero = [0] * 6
    players = []
    for row in hitters:
        pid = str(row["person"]["id"])
        historical = client.mlb(
            f"people/{pid}/stats", stats="yearByYear", group="fielding", gameType="R"
        )
        logs = client.mlb(
            f"people/{pid}/stats",
            stats="gameLog",
            group="hitting,fielding",
            season=year,
            gameType="R",
        )
        experience, current, game_logs = {}, np.zeros(6, dtype=int), []
        for group in historical.get("stats", []):
            for split in group.get("splits", []):
                if (
                    not year - 3 <= int(split["season"]) < year
                    or split.get("sport", {}).get("id", 1) != 1
                ):
                    continue
                pos = split.get("position", split["stat"].get("position", {})).get("abbreviation")
                if pos in POSITIONS:
                    experience[pos] = experience.get(pos, 0) + innings(
                        split["stat"].get("innings", "0.0")
                    )
        for group in logs.get("stats", []):
            seen = set()
            for split in group.get("splits", []):
                if date.fromisoformat(split["date"]) >= cutoff:
                    continue
                if group["group"]["displayName"] == "hitting":
                    key = split["game"]["gamePk"]
                    if key in seen:
                        raise ValueError("Duplicate batting game log")
                    seen.add(key)
                    counts = events(split["stat"])
                    current += counts
                    game_logs.append(dict(date=split["date"], game_pk=key, counts=counts))
                else:
                    pos = split.get("position", split["stat"].get("position", {})).get(
                        "abbreviation"
                    )
                    if pos in POSITIONS:
                        experience[pos] = experience.get(pos, 0) + innings(
                            split["stat"].get("innings", "0.0")
                        )
        # Experience is an explicit screening heuristic, never a legal position rule.
        eligible = eligible_positions(
            experience, row["position"]["abbreviation"], settings["eligibility"]
        )
        players.append(
            dict(
                id=pid,
                name=row["person"]["fullName"],
                eligible=eligible,
                history=[past[y].get(pid, zero) for y in range(year - 1, year - 4, -1)],
                current=current.tolist(),
                current_game_logs=game_logs,
                experience_innings=experience,
                fielding={},
                through=(cutoff - timedelta(days=1)).isoformat(),
            )
        )
    warnings = []
    # Savant full-season FRV is intentionally limited to completed prior years.
    # A failed download is exposed as missing defense, not zero observed runs.
    for pos in positions:
        if pos == "DH":
            continue
        for y in range(year - 3, year):
            url = "https://baseballsavant.mlb.com/leaderboard/fielding-run-value?" + urlencode(
                dict(
                    gameType="Regular",
                    seasonStart=y,
                    seasonEnd=y,
                    type="fielder",
                    position=POSITIONS[pos],
                    minInnings=0,
                    minResults=1,
                    csv="true",
                )
            )
            try:
                indexed, skipped = frv_rows(
                    client.get(url), pos, include_components=include_components
                )
                if skipped:
                    warnings.append(
                        f"{pos} {y} FRV skipped {len(skipped)} unusable rows: " + "; ".join(skipped)
                    )
                for p in players:
                    if p["id"] in indexed:
                        p["fielding"].setdefault(pos, []).append(
                            dict(through=f"{y}-12-31", metric="FRV", **indexed[p["id"]])
                        )
            except (OSError, ValueError) as exc:
                warnings.append(f"{pos} {y} FRV unavailable: {exc}")
    schedule = client.mlb(
        "schedule", sportId=1, teamId=team, startDate=as_of, endDate=end, gameType="R"
    )
    games = [
        dict(
            id=str(g["gamePk"]),
            date=d["date"],
            opponent=next(
                t["team"]["name"] for t in g["teams"].values() if t["team"]["id"] != team
            ),
        )
        for d in schedule.get("dates", [])
        for g in d["games"]
    ]
    if not games:
        raise ValueError("No games in requested horizon")
    league_counts = np.sum(list(past[year - 1].values()), axis=0)
    return dict(
        schema_version=2,
        as_of=as_of,
        end=end,
        team=team,
        player_id_namespace="MLBAM",
        model_settings=settings["model_settings"],
        eligibility_settings=settings["eligibility"],
        positions=positions,
        games=games,
        players=players,
        league=(league_counts / league_counts.sum()).tolist(),
        warnings=warnings
        + [
            (
                "Historical roster and schedule retrieved retrospectively; not an "
                "archived pregame publication."
            ),
            "Projected opponent handedness is unknown; future realized starters are not used.",
            (
                "Eligibility uses the recorded user-selected MLB screening settings; "
                "coach must verify physical readiness. This is not CPBL min_starts."
            ),
        ],
        sources=list(client.sources.values()),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", type=int, default=147)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--positions", nargs="+", default=list(POSITIONS) + ["DH"])
    parser.add_argument("--cache", default="data/customize/cache")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--settings", type=Path, help="User-edited customize TOML settings")
    parser.add_argument("--include-components", action="store_true")
    parser.add_argument("--output", default="data/customize/generated/mlb_snapshot.json")
    args = parser.parse_args()
    result = build_snapshot(
        PublicData(args.cache, args.offline),
        args.team,
        args.as_of,
        args.end,
        args.positions,
        load_settings(args.settings),
        include_components=args.include_components,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(
        json.dumps(
            dict(
                output=str(output),
                players=len(result["players"]),
                games=len(result["games"]),
                warnings=result["warnings"],
            ),
            indent=2,
        )
    )
