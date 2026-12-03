"""Evaluate saved frozen forecasts; held-out cached outcomes never enter fitting."""

import argparse
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from roster_ready.customize.mlb_data import PublicData, events
from roster_ready.decision_model import counts, snapshot_fingerprint
from roster_ready.marcel import DEFAULT_WEIGHTS, VALUES, fixed_preseason


def collect_outcomes(client, snapshot, calendar_days=90):
    start = date.fromisoformat(snapshot["as_of"])
    end = start + timedelta(days=calendar_days)
    outcomes = {}
    for p in snapshot["players"]:
        logs, seen = [], set()
        for year in range(start.year, (end - timedelta(days=1)).year + 1):
            response = client.mlb(
                f"people/{p['id']}/stats",
                stats="gameLog",
                group="hitting,fielding",
                season=year,
                gameType="R",
            )
            for group in response.get("stats", []):
                if group["group"]["displayName"] != "hitting":
                    continue
                for row in group.get("splits", []):
                    day = date.fromisoformat(row["date"])
                    if not start <= day < end:
                        continue
                    game_id = row["game"]["gamePk"]
                    if game_id in seen:
                        raise ValueError("Duplicate held-out batting game")
                    seen.add(game_id)
                    logs.append(dict(date=row["date"], game_pk=game_id, counts=events(row["stat"])))
        outcomes[p["id"]] = logs
    return outcomes


def evaluate(snapshot, reports, outcomes, windows=(7, 14, 90)):
    """Pure scoring of frozen forecast evidence, with every roster member retained."""
    ids = {p["id"] for p in snapshot["players"]}
    if len(ids) != len(snapshot["players"]) or set(outcomes) != ids:
        raise ValueError("Outcome cohort must exactly match snapshot players")
    fingerprint = snapshot_fingerprint(snapshot)
    for method, report in reports.items():
        if (
            report["as_of"] != snapshot["as_of"]
            or set(report["player_evidence"]) != ids
            or report["method"] != method
            or report.get("diagnostics", {}).get("snapshot_sha256") != fingerprint
        ):
            raise ValueError("Saved report does not match frozen snapshot, method or player cohort")
    league = np.asarray(snapshot["league"])
    settings = snapshot.get("model_settings", {})
    strength = settings.get("league_prior_pa", 240.0)
    values = np.asarray(settings.get("event_values", VALUES))
    weights = settings.get("season_weights", DEFAULT_WEIGHTS)
    forecast = {}
    for p in snapshot["players"]:
        fixed = fixed_preseason(p["history"], league, strength, weights)
        preseason = float((fixed - league) @ values * 600)
        forecast[p["id"]] = {
            method: float(r["player_evidence"][p["id"]]["batting_runs_per_600"])
            for method, r in reports.items()
        }
        forecast[p["id"]].update(preseason_fixed=preseason, league=0.0)
        if not all(np.isfinite(v) for v in forecast[p["id"]].values()):
            raise ValueError("Saved forecast contains nonfinite batting rates")
    start = date.fromisoformat(snapshot["as_of"])
    # Outcomes are quarantined here: no calls to project(), fit() or optimize().
    results = []
    for days in windows:
        if type(days) is not int or days < 1:
            raise ValueError("Evaluation windows require positive integer days")
        end = start + timedelta(days=days)
        rows = []
        for p in snapshot["players"]:
            total, seen = np.zeros(6, dtype=int), set()
            for row in outcomes[p["id"]]:
                day = date.fromisoformat(row["date"])
                if day < start:
                    raise ValueError("Outcome collection contains pre-cutoff data")
                if day >= end:
                    continue
                if row["game_pk"] in seen:
                    raise ValueError("Duplicate held-out game")
                seen.add(row["game_pk"])
                total += counts(row["counts"], (6,))
            pa = int(total.sum())
            actual = float((total / pa - league) @ values * 600) if pa else None
            rows.append(
                dict(
                    player=p["id"],
                    name=p["name"],
                    pa=pa,
                    actual_runs_per_600=actual,
                    forecasts=forecast[p["id"]],
                    absolute_error_runs_per_600={
                        m: abs(v - actual) if pa else None for m, v in forecast[p["id"]].items()
                    },
                )
            )
        total_pa = sum(r["pa"] for r in rows)
        metrics = {
            method: dict(
                pa_weighted_mae_runs_per_600=(
                    sum(r["pa"] * r["absolute_error_runs_per_600"][method] for r in rows if r["pa"])
                    / total_pa
                    if total_pa
                    else None
                ),
                total_pa=total_pa,
                players_evaluated=sum(r["pa"] > 0 for r in rows),
            )
            for method in next(iter(forecast.values()))
        }
        results.append(
            dict(
                calendar_days=days,
                start_inclusive=start.isoformat(),
                end_exclusive=end.isoformat(),
                metrics=metrics,
                players=rows,
            )
        )
    return dict(
        as_of=snapshot["as_of"],
        snapshot_sha256=fingerprint,
        cohort_size=len(ids),
        windows=results,
        forecast_diagnostics={m: r.get("diagnostics", {}) for m, r in reports.items()},
        caveats=[
            (
                "Single retrospective roster/cutoff evaluation; not independent "
                "multiseason model selection."
            ),
            (
                "PA-weighted absolute error of a simplified linear batting proxy; not "
                "wOBA, wins or lineup regret."
            ),
            (
                "Realized exposure is only used for scoring. Zero-PA roster members "
                "stay in the cohort with null actual rates."
            ),
            (
                "All clubs' regular-season outcomes in each calendar window are "
                "scored; future lineup choices are not controlled."
            ),
            (
                "Held-out outcomes are read only after loading saved reports; no "
                "fitting or tuning occurs in this evaluator."
            ),
            (
                "Defense, opportunity selection, uncertainty coverage and "
                "short-absence decisions remain unvalidated."
            ),
        ],
        comparator_parameters=dict(
            preseason_fixed_weights=list(weights),
            preseason_fixed_league_prior_pa=strength,
            league_runs_per_600=0.0,
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--fixed-report", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path("data/customize/cache"))
    parser.add_argument(
        "--output", type=Path, default=Path("data/customize/generated/replay_evaluation.json")
    )
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    reports = {
        method: json.loads(path.read_text(encoding="utf-8"))
        for method, path in (("fixed", args.fixed_report),)
    }
    client = PublicData(args.cache, offline=True)
    outcomes = collect_outcomes(client, snapshot)
    report = evaluate(snapshot, reports, outcomes)
    report["outcome_sources"] = list(client.sources.values())
    report["saved_forecast_files"] = {
        method: dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        for method, path in (("fixed", args.fixed_report),)
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(
        json.dumps(
            [
                dict(calendar_days=w["calendar_days"], metrics=w["metrics"])
                for w in report["windows"]
            ],
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
