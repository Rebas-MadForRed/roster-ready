"""Build and solve a CPBL lineup snapshot from pinned Rebas Open Data releases."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from roster_ready.cpbl.rebas import POSITIONS, SIDES, collect, game_day, load_games, opening_lineup
from roster_ready.decision_model import InfeasiblePlan, optimize, project, snapshot_fingerprint
from roster_ready.lineup_oracle import exact_lineup

ATTRIBUTION = (
    "Rebas Open Data (野球革命), ODC-By 1.0, https://github.com/rebas-tw/rebas.tw-open-data"
)
SLOTS = (*POSITIONS, "DH")


def roster_from_csv(path, team, cutoff):
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    roster, unavailable, locked = {}, set(), {}
    for row in rows:
        pid = row.get("player_id")
        if (
            not pid
            or pid in roster
            or row.get("team_id") != team
            or row.get("as_of_date") != cutoff.isoformat()
            or row.get("status") not in {"available", "unavailable"}
        ):
            raise ValueError(
                "Roster requires unique player_id, matching team/date, and valid status"
            )
        roster[pid] = row.get("player_name") or None
        if row["status"] == "unavailable":
            unavailable.add(pid)
        if pos := row.get("fixed_position"):
            if pos in locked or pos not in SLOTS or pid in unavailable:
                raise ValueError(f"Invalid or duplicate fixed starter: {pos}")
            locked[pos] = pid
    if not roster:
        raise ValueError("Coach roster is empty")
    return roster, unavailable, locked


def recent_roster(games, team, cutoff, window):
    latest = {}
    for game in games:
        day = game_day(game)
        if not cutoff - timedelta(days=window) <= day < cutoff:
            continue
        for side in SIDES:
            for row in game[side + "BatterBox"]:
                latest[row["playerId"]] = (game[side + "TeamId"], row["playerName"])
    return {pid: name for pid, (club, name) in latest.items() if club == team}, set(), {}


def prior_lineup(games, team, cutoff):
    for game in reversed(games):
        if game_day(game) >= cutoff:
            continue
        for side in SIDES:
            if game[side + "TeamId"] == team and (lineup := opening_lineup(game, side)):
                return lineup, f"{game_day(game).year}-G{game['seq']}", game_day(game).isoformat()
    raise ValueError("No prior complete Rebas lineup; provide --baseline with a nine-position JSON")


def build_snapshot(games, sources, args):
    cutoff, end = args.as_of, args.end or args.as_of
    if end < cutoff or (args.min_games < 1 or args.catcher_min_games < 1):
        raise ValueError("Use a valid date window and positive experience thresholds")
    counts, league_counts, experience, names, aliases, teams, audit = collect(games, cutoff)
    if args.team not in teams:
        raise ValueError(f"Unknown team before cutoff; available IDs: {teams}")
    scheduled = []
    for game in games:
        day = game_day(game)
        if cutoff <= day <= end and args.team in (game["homeTeamId"], game["awayTeamId"]):
            opponent = "away" if game["homeTeamId"] == args.team else "home"
            scheduled.append(
                dict(
                    id=f"{day.year}-G{game['seq']}",
                    date=day.isoformat(),
                    opponent_id=game[opponent + "TeamId"],
                )
            )
    if not scheduled:
        raise ValueError("No games for this team in the selected Rebas archive window")

    if args.roster:
        roster, unavailable, locked = roster_from_csv(args.roster, args.team, cutoff)
        roster_source = "coach_supplied_dated_csv"
    else:
        roster, unavailable, locked = recent_roster(
            games, args.team, cutoff, args.recent_roster_days
        )
        roster_source = f"unverified_last_{args.recent_roster_days}_days_batting_box_appearances"
    if not roster or set(args.unavailable) - set(roster):
        raise ValueError(
            "Roster is empty or --unavailable contains IDs outside the selected roster"
        )
    unavailable.update(args.unavailable)
    if args.baseline:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        reference_game = reference_date = None
    else:
        baseline, reference_game, reference_date = prior_lineup(games, args.team, cutoff)
    if set(baseline) != set(SLOTS) or len(set(baseline.values())) != len(SLOTS):
        raise ValueError("The baseline must give nine positions to nine distinct players")
    # A missing baseline player remains the historical reference and cannot
    # be selected for a replacement lineup.
    for pid in set(baseline.values()) - set(roster):
        if pid not in names:
            raise ValueError(f"Unknown Rebas baseline player ID: {pid}")
        roster[pid] = names[pid]
        unavailable.add(pid)

    thresholds = dict.fromkeys(POSITIONS, args.min_games)
    thresholds["C"] = args.catcher_min_games
    experience_by_player = defaultdict(lambda: defaultdict(Counter))
    fielding_rows = []
    for (pid, team, year, pos), exposure in sorted(experience.items()):
        experience_by_player[pid][pos].update(exposure)
        fielding_rows.append(
            dict(
                player_id=pid,
                team_id=team,
                season=year,
                position=pos,
                cutoff_date=cutoff.isoformat(),
                **{key: exposure[key] for key in ("games", "starts", "pa_fielded")},
            )
        )
    players = []
    # Historical baseline assignments are recognizable as references even when
    # they fail today's threshold. They do not grant solver eligibility.
    for pid, label in sorted(roster.items()):
        if pid not in names and not label:
            raise ValueError(
                f"Roster ID {pid} has no prior Rebas record; add player_name to the CSV"
            )
        by_pos = experience_by_player[pid]
        eligible = [p for p in POSITIONS if by_pos[p]["games"] >= thresholds[p]] + ["DH"]
        players.append(
            dict(
                id=pid,
                name=label or names[pid],
                eligible=eligible,
                fielding={},
                position_experience={p: dict(by_pos[p]) for p in POSITIONS if by_pos[p]},
                history=[
                    counts[pid, y].tolist() for y in range(cutoff.year - 1, cutoff.year - 4, -1)
                ],
                current=counts[pid, cutoff.year].tolist(),
                through=(cutoff - timedelta(days=1)).isoformat(),
            )
        )
    prior_year = cutoff.year - 1
    league = league_counts[prior_year]
    if not (league > 0).all():
        raise ValueError("A completed previous CPBL season with all six event classes is required")
    settings = dict(defense_sd_runs_per_1000=0.0)
    if args.event_values is not None:
        settings["event_values"] = args.event_values
    snapshot = dict(
        schema_version=2,
        team=teams[args.team],
        team_id=args.team,
        player_id_namespace="Rebas",
        as_of=cutoff.isoformat(),
        end=end.isoformat(),
        positions=SLOTS,
        games=scheduled,
        league=(league / league.sum()).tolist(),
        players=players,
        model_settings=settings,
        sources=sources,
        attribution=ATTRIBUTION,
        roster_source=roster_source,
        warnings=[
            "Offense-only objective; Rebas provides position experience, not defensive runs.",
            "Historical game dates are retrospective. Availability must be confirmed by the coach.",
        ],
    )
    scenario = dict(
        name=f"CPBL {teams[args.team]} {cutoff}",
        baseline=baseline,
        unavailable=sorted(unavailable),
        locked=locked,
        pa_per_start=float(league.sum() / (18 * audit[prior_year]["games"])),
    )
    metadata = dict(
        reference_game=reference_game,
        reference_date=reference_date,
        position_threshold_games=thresholds,
        roster_source=roster_source,
        pa_by_season={
            y: dict(v, box_minus_completed_pa=v["box_pa"] - v["completed_pa_rows"])
            for y, v in sorted(audit.items())
        },
        value_scale="relative offensive index; event weights have not been calibrated to CPBL RE24",
        missing_history_seasons=[y for y in range(cutoff.year - 3, cutoff.year) if y not in audit],
        attribution=ATTRIBUTION,
    )
    people = [
        dict(player_id=pid, player_name=name, name_aliases=sorted(aliases[pid]))
        for pid, name in sorted(names.items())
    ]
    return snapshot, scenario, metadata, fielding_rows, people


def solve(snapshot, scenario):
    """Reuse the exact solver. CPBL reports point estimates and no glove contribution."""
    projection = project(snapshot, draws=20)
    baseline = scenario["baseline"]
    players = {p["id"]: p for p in snapshot["players"]}
    evidence = {}
    for pid, value in projection["evidence"].items():
        evidence[pid] = {
            key: value[key] for key in ("name", "history_pa", "current_pa", "batting_runs_per_600")
        }
        evidence[pid]["position_experience"] = players[pid]["position_experience"]
    baseline_ineligible = [
        pos for pos, pid in baseline.items() if pos not in players[pid]["eligible"]
    ]
    # optimize() does not need a reference to maximize the objective. Its
    # baseline path requires valid eligibility, so report a failed baseline
    # instead of relaxing the threshold or assigning a penalty score.
    free = {key: value for key, value in scenario.items() if key != "baseline"}
    available = [p for p in snapshot["players"] if p["id"] not in scenario["unavailable"]]
    try:
        plan = optimize(snapshot, free, projection)
    except InfeasiblePlan as exc:
        return dict(
            status="infeasible",
            reason=str(exc),
            uncovered_positions=[
                pos for pos in SLOTS if not any(pos in p["eligible"] for p in available)
            ],
            player_evidence=evidence,
            report_context="CPBL offense-only point estimate",
        )
    reference = (
        None if baseline_ineligible else optimize(snapshot, scenario, projection, baseline=True)
    )
    if len(snapshot["games"]) == 1:
        locked = scenario["locked"]
        eligible = [
            dict(p, eligible=[pos for pos in p["eligible"] if locked.get(pos, p["id"]) == p["id"]])
            for p in available
        ]
        exact = exact_lineup(
            SLOTS,
            eligible,
            projection["evidence"],
            plan["schedule"][0]["lineup"],
            pa=scenario["pa_per_start"],
        )
    else:
        exact = None
    return dict(
        status="solved",
        report_context="CPBL offense-only point estimate",
        optimized=plan["schedule"],
        projected_offensive_index=plan["batting_runs"],
        baseline=reference["schedule"] if reference else None,
        baseline_ineligible_positions=baseline_ineligible,
        difference_from_feasible_baseline=plan["batting_runs"] - reference["batting_runs"]
        if reference
        else None,
        optimality=exact,
        player_evidence=evidence,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=Path("data/manifests/rebas-open-data.json")
    )
    parser.add_argument("--archives", type=Path, default=Path("data/raw/rebas/zips"))
    parser.add_argument(
        "--download", action="store_true", help="Fetch missing checksum-pinned releases"
    )
    parser.add_argument("--team", required=True, help="Rebas team ID, e.g. HCHks (CTBC Brothers)")
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat)
    roster = parser.add_mutually_exclusive_group(required=True)
    roster.add_argument("--roster", type=Path, help="Coach's dated availability CSV")
    roster.add_argument(
        "--recent-roster-days", type=int, help="Unverified appearances proxy for a demo"
    )
    parser.add_argument("--unavailable", nargs="*", default=[], help="Rebas player IDs")
    parser.add_argument(
        "--baseline", type=Path, help="Optional JSON map from nine positions to Rebas IDs"
    )
    parser.add_argument(
        "--min-games", type=int, default=5, help="Provisional position experience threshold"
    )
    parser.add_argument(
        "--catcher-min-games", type=int, default=5, help="Provisional catcher threshold"
    )
    parser.add_argument(
        "--event-values", type=float, nargs=6, help="Explicit offensive scoring weights"
    )
    parser.add_argument("--output", type=Path, default=Path("data/cpbl/processed/latest"))
    args = parser.parse_args()
    if args.recent_roster_days is not None and args.recent_roster_days < 1:
        parser.error("--recent-roster-days must be positive")
    games, sources = load_games(
        args.manifest, args.archives, (args.end or args.as_of).year, args.download
    )
    snapshot, scenario, metadata, fielding, players = build_snapshot(games, sources, args)
    report = solve(snapshot, scenario)
    version = f"marcel-{args.as_of.year}-rebas-{snapshot_fingerprint(snapshot)[:12]}"
    metadata.update(
        model_version=version,
        method="marcel",
        target_season=args.as_of.year,
        train_cutoff_date=args.as_of.isoformat(),
        n_draws=1,
        sources=sources,
    )
    report.update(
        metadata=metadata,
        team=snapshot["team"],
        as_of=snapshot["as_of"],
        warnings=snapshot["warnings"],
    )
    args.output.mkdir(parents=True, exist_ok=True)
    for name, payload in (("snapshot", snapshot), ("scenario", scenario), ("report", report)):
        (args.output / f"{name}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
    pq.write_table(pa.Table.from_pylist(players), args.output / "players.parquet")
    fielding_schema = pa.schema(
        [(key, pa.string()) for key in ("player_id", "team_id", "position", "cutoff_date")]
        + [(key, pa.int32()) for key in ("season", "games", "starts", "pa_fielded")]
    )
    pq.write_table(
        pa.Table.from_pylist(fielding, schema=fielding_schema), args.output / "fielding.parquet"
    )
    projections = [
        dict(
            player_id=pid,
            target_season=args.as_of.year,
            model_version=version,
            draw=0,
            value_per_pa=row["batting_runs_per_600"] / 600,
        )
        for pid, row in report["player_evidence"].items()
    ]
    pq.write_table(pa.Table.from_pylist(projections), args.output / "projections.parquet")
    (args.output / "projections.meta.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                k: report.get(k)
                for k in (
                    "status",
                    "team",
                    "as_of",
                    "projected_offensive_index",
                    "difference_from_feasible_baseline",
                    "optimality",
                    "reason",
                )
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["status"] == "solved" else 2


if __name__ == "__main__":
    raise SystemExit(main())
