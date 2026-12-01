"""Replay each MLB regular-season starting lineup using a day-before cutoff."""

import argparse
import csv
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

import numpy as np

from roster_ready.customize.mlb_data import POSITIONS, PublicData, events, frv_rows, innings, season
from roster_ready.customize.settings import eligible_positions, load_settings, resolve_settings
from roster_ready.decision_model import InfeasiblePlan, compare, optimize, score_assignments
from roster_ready.lineup_oracle import exact_lineup
from roster_ready.marcel import fixed_preseason, fixed_update

SLOTS = (*POSITIONS, "DH")


def fetch_season(client, team, year):
    dates = client.mlb(
        "schedule",
        sportId=1,
        teamId=team,
        startDate=f"{year}-01-01",
        endDate=f"{year}-12-31",
        gameType="R",
    )["dates"]
    games = [
        dict(
            id=str(g["gamePk"]),
            date=g["officialDate"],
            runs=next(
                side.get("score") for side in g["teams"].values() if side["team"]["id"] == team
            ),
        )
        for day in dates
        for g in day["games"]
        if g["status"]["abstractGameState"] == "Final" and g["status"]["codedGameState"] == "F"
    ]
    games.sort(key=lambda g: g["date"])
    if not games or len({g["id"] for g in games}) != len(games):
        raise ValueError("Expected a schedule of unique, completed regular-season games")

    def roster(day):
        entries = client.mlb(f"teams/{team}/roster", rosterType="active", date=day)["roster"]
        return {
            str(p["person"]["id"]): (p["person"]["fullName"], p["position"]["abbreviation"])
            for p in entries
            if p["position"]["type"] != "Pitcher"
        }

    def box(game):
        teams = client.mlb(f"game/{game['id']}/boxscore")["teams"]
        return next(side for side in teams.values() if side["team"]["id"] == team)

    def history(pid):
        return client.mlb(f"people/{pid}/stats", stats="yearByYear", group="fielding", gameType="R")

    def logs(pid):
        return client.mlb(
            f"people/{pid}/stats",
            stats="gameLog",
            group="hitting,fielding",
            season=year,
            gameType="R",
        )

    def defense(key):
        pos, y = key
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
        return frv_rows(client.get(url), pos)[0]

    with ThreadPoolExecutor(max_workers=8) as pool:
        days = sorted({g["date"] for g in games})
        roster_records = pool.map(roster, days)
        box_records = pool.map(box, games)
        years = list(range(year - 3, year))
        past = dict(zip(years, pool.map(lambda y: season(client, y), years), strict=True))
        rosters = dict(zip(days, roster_records, strict=True))
        pids = sorted(set().union(*(set(r) for r in rosters.values())))
        history_records = pool.map(history, pids)
        log_records = pool.map(logs, pids)
        keys = [(pos, y) for pos in POSITIONS for y in range(year - 3, year)]
        frv = dict(zip(keys, pool.map(defense, keys), strict=True))
        histories = dict(zip(pids, history_records, strict=True))
        current = dict(zip(pids, log_records, strict=True))
        boxes = dict(zip((g["id"] for g in games), box_records, strict=True))
    return games, rosters, past, histories, current, frv, boxes


def split_position(row):
    return row.get("position", row["stat"].get("position", {})).get("abbreviation")


def player_inputs(pid, year, past, historical, logs, frv):
    batting, fielding = [], []
    experience = Counter()
    seen = set()
    for group in historical.get("stats", []):
        for row in group.get("splits", []):
            pos, y = split_position(row), int(row["season"])
            if pos in POSITIONS and year - 3 <= y < year and row.get("sport", {}).get("id", 1) == 1:
                experience[pos] += innings(row["stat"].get("innings", "0"))
    for group in logs.get("stats", []):
        for row in group.get("splits", []):
            if str(row["player"]["id"]) != pid:
                raise ValueError(f"Game-log player ID disagrees with request: {pid}")
            if group["group"]["displayName"] == "hitting":
                key = row["game"]["gamePk"]
                if key in seen:
                    raise ValueError(f"Duplicate batting game for {pid}: {key}")
                seen.add(key)
                batting.append((row["date"], np.array(events(row["stat"]))))
            elif (pos := split_position(row)) in POSITIONS:
                fielding.append((row["date"], pos, innings(row["stat"].get("innings", "0"))))
    return dict(
        history=[past[y].get(pid, [0] * 6) for y in range(year - 1, year - 4, -1)],
        batting=batting,
        fielding=fielding,
        experience=experience,
        frv={
            pos: [(y, rows[pid]) for (p, y), rows in frv.items() if p == pos and pid in rows]
            for pos in POSITIONS
        },
    )


def coach_lineup(box):
    lineup, actual = {}, {}
    for player in box["players"].values():
        order = player.get("battingOrder")
        if not order or int(order) % 100:
            continue
        pid = str(player["person"]["id"])
        positions = player.get("allPositions") or [player["position"]]
        pos = positions[0]["abbreviation"]
        if pos not in SLOTS or pos in lineup or pid in actual:
            raise ValueError(f"Cannot identify nine distinct starting positions: {pid} at {pos}")
        lineup[pos] = pid
        actual[pid] = events(player.get("stats", {}).get("batting", {}))
    if set(lineup) != set(SLOTS):
        raise ValueError("Box score does not identify all nine starters")
    return lineup, actual


def daily_projection(roster, inputs, priors, cutoff, league, draws=1200, settings=None):
    """Use fixed preseason rates and completed earlier-date PA only."""
    settings = resolve_settings(settings)
    model = settings["model_settings"]
    values = np.asarray(model["event_values"])
    defense_prior = model["defense_prior_innings"]
    defense_scale = model["defense_sd_runs_per_1000"] / 1000
    rng = np.random.default_rng(int(cutoff.replace("-", "")))
    evidence, batting, fielding, players, counts_by_player = {}, {}, {}, [], {}
    for pid, (name, primary) in sorted(roster.items()):
        info = inputs[pid]
        current = sum((v for day, v in info["batting"] if day < cutoff), np.zeros(6, dtype=int))
        counts_by_player[pid] = int(current.sum())
        alpha, mean = fixed_update(priors[pid], current, model["update_prior_pa"])
        sampled = rng.gamma(alpha, size=(draws, len(alpha)))
        sampled /= sampled.sum(axis=-1, keepdims=True)
        batting[pid] = (sampled - league) @ values
        experience = info["experience"].copy()
        for day, pos, value in info["fielding"]:
            if day < cutoff:
                experience[pos] += value
        eligible = eligible_positions(experience, primary, settings["eligibility"])
        players.append(dict(id=pid, name=name, eligible=eligible))
        e = dict(
            batting_runs_per_600=float((mean - league) @ values * 600),
            defense={},
            event_probabilities=mean,
        )
        for pos in SLOTS:
            weighted = [
                (1 - 0.2 * (int(cutoff[:4]) - y - 1), row) for y, row in info["frv"].get(pos, [])
            ]
            exposure = sum(w * row["innings"] for w, row in weighted)
            rate = sum(w * row["runs"] for w, row in weighted) / (defense_prior + exposure)
            sd = (
                defense_scale * np.sqrt(defense_prior / (defense_prior + exposure))
                if pos != "DH"
                else 0
            )
            fielding[pid, pos] = rng.normal(rate, sd, draws)
            e["defense"][pos] = dict(mean_per_1000=rate * 1000, observed=bool(exposure))
        evidence[pid] = e
    return players, dict(batting=batting, fielding=fielding, evidence=evidence), counts_by_player


def replay(client, team, year, output, draws, certify=False, settings=None):
    settings = resolve_settings(settings)
    model = settings["model_settings"]
    games, rosters, past, histories, current, frv, boxes = fetch_season(client, team, year)
    league = np.sum(list(past[year - 1].values()), axis=0, dtype=float)
    league /= league.sum()
    inputs = {
        pid: player_inputs(pid, year, past, histories[pid], current[pid], frv) for pid in histories
    }
    priors = {
        pid: fixed_preseason(
            p["history"], league, model["league_prior_pa"], model["season_weights"]
        )
        for pid, p in inputs.items()
    }
    rows, daily = [], {}
    log_loss = Counter()
    for game in games:
        cutoff = game["date"]
        if cutoff not in daily:
            daily.clear()
            daily[cutoff] = daily_projection(
                rosters[cutoff], inputs, priors, cutoff, league, draws, settings
            )
        players, projection, pa = daily[cutoff]
        entry = dict(**game, status="compared", prior_pa=pa)
        rows.append(entry)
        snapshot = dict(as_of=cutoff, games=[game], positions=SLOTS, players=players)
        # Compute the recommendation before reading the observed lineup.
        try:
            predicted = optimize(snapshot, {}, projection)
        except InfeasiblePlan as exc:
            entry.update(status="model_infeasible", reason=str(exc))
            predicted = None
        if predicted:
            entry["model"] = predicted["schedule"][0]["lineup"]
            if certify:
                entry["optimality"] = exact_lineup(
                    SLOTS, players, projection["evidence"], entry["model"]
                )
        try:
            actual, outcomes = coach_lineup(boxes[game["id"]])
        except ValueError as exc:
            entry.update(status="unreadable_benchmark", reason=str(exc))
            continue
        entry["coach"] = actual
        if missing := set(actual.values()) - set(pa):
            entry.update(status="roster_mismatch", missing_players=sorted(missing))
            continue
        allowed = {p["id"]: p["eligible"] for p in players}
        entry["coach_outside_eligibility"] = [
            pos for pos, pid in actual.items() if pos not in allowed[pid]
        ]
        if predicted is None:
            continue
        coach = score_assignments(
            [(0, pos, pid) for pos, pid in actual.items()], [game], projection, 4, 9
        )
        proposed = predicted["schedule"][0]["lineup"]
        entry.update(
            difference=compare(predicted, coach),
            model_expected_runs=predicted["expected_runs"],
            coach_expected_runs=coach["expected_runs"],
            coach_prior_only_fielding=[
                pos
                for pos, pid in actual.items()
                if pos != "DH" and not projection["evidence"][pid]["defense"][pos]["observed"]
            ],
            positions_matched=sum(proposed[pos] == actual[pos] for pos in SLOTS),
            same_starters=set(proposed.values()) == set(actual.values()),
            names={p["id"]: p["name"] for p in players},
            actual_starter_batting=outcomes,
        )
        for pid, outcome in outcomes.items():
            log_loss["pa"] += sum(outcome)
            log_loss["daily"] -= float(
                np.dot(outcome, np.log(projection["evidence"][pid]["event_probabilities"]))
            )
            initial = priors[pid]
            log_loss["preseason"] -= float(np.dot(outcome, np.log(initial)))
    compared = [r for r in rows if r["status"] == "compared"]
    n = len(compared)
    same_rules = [r for r in compared if not r["coach_outside_eligibility"]]
    summary = dict(
        team=team,
        season=year,
        completed_games=len(rows),
        statuses=dict(Counter(r["status"] for r in rows)),
        same_nine=sum(r["same_starters"] for r in compared),
        same_nine_positions=sum(r["positions_matched"] == len(SLOTS) for r in compared),
        coach_outside_eligibility=sum(bool(r["coach_outside_eligibility"]) for r in compared),
        mean_positions_matched=sum(r["positions_matched"] for r in compared) / n if n else None,
        mean_modeled_run_gap=float(np.mean([r["difference"]["expected_runs"] for r in compared]))
        if n
        else None,
        mean_modeled_run_gap_same_eligibility=float(
            np.mean([r["difference"]["expected_runs"] for r in same_rules])
        )
        if same_rules
        else None,
        observed_starter_pa=log_loss["pa"],
        observed_starter_log_loss_per_pa={
            m: log_loss[m] / log_loss["pa"] for m in ("daily", "preseason")
        }
        if log_loss["pa"]
        else {},
        method="fixed",
        settings=settings,
        uncertainty_draws=draws,
        methodology=(
            "Fixed Marcel using cumulative prior-day MLB PA. Same-date games share "
            "a forecast. Retrospective dated active rosters. As-played starters are "
            "evaluation only; run gaps are model estimates."
        ),
    )
    if certify:
        checks = [r["optimality"] for r in rows if "optimality" in r]
        summary["optimality"] = dict(
            checked=len(checks),
            certified=sum(x["certified"] for x in checks),
            tolerance_runs=1e-9,
            max_gap_runs=max((x["optimality_gap"] for x in checks), default=None),
            total_feasible_assignments=sum(x["feasible_assignments"] for x in checks),
            tied_optima=sum(x["tied_optimum"] for x in checks),
            median_gap_to_runner_up=float(
                np.median(
                    [
                        x["canonical_gap_to_next"]
                        for x in checks
                        if x["canonical_gap_to_next"] is not None
                    ]
                )
            )
            if any(x["canonical_gap_to_next"] is not None for x in checks)
            else None,
        )
    output.mkdir(parents=True, exist_ok=True)
    (output / "season_report.json").write_text(
        json.dumps(dict(summary=summary, games=rows), indent=2, allow_nan=False), encoding="utf-8"
    )
    (output / "sources.json").write_text(
        json.dumps(list(client.sources.values()), indent=2), encoding="utf-8"
    )
    with (output / "games.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(
            [
                "date",
                "game_id",
                "status",
                "matching_positions",
                "same_nine",
                "modeled_run_gap",
                "actual_team_runs",
            ]
        )
        writer.writerows(
            (
                r["date"],
                r["id"],
                r["status"],
                r.get("positions_matched"),
                r.get("same_starters"),
                r.get("difference", {}).get("expected_runs"),
                r["runs"],
            )
            for r in rows
        )
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", type=int, default=147)
    parser.add_argument("--year", type=int, default=2026)
    parser.add_argument("--cache", type=Path, default=Path("data/customize/cache"))
    parser.add_argument(
        "--output", type=Path, default=Path("data/customize/generated/season_backtest")
    )
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--settings", type=Path, help="User-edited customize TOML settings")
    parser.add_argument(
        "--certify",
        action="store_true",
        help="Check each decision against an independent exact assignment oracle",
    )
    parser.add_argument(
        "--draws", type=int, default=1200, help="Draws for paired uncertainty intervals"
    )
    args = parser.parse_args()
    if args.draws < 20:
        parser.error("Need at least 20 uncertainty draws")
    replay(
        PublicData(args.cache, args.offline),
        args.team,
        args.year,
        args.output,
        args.draws,
        args.certify,
        load_settings(args.settings),
    )
