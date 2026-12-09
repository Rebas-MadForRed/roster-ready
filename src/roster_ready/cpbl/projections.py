"""Fit and evaluate a frozen 2026 CPBL fixed-Marcel projection."""

import argparse
import csv
import hashlib
import json
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from itertools import groupby
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from roster_ready.cpbl.rebas import (
    HITS_AND_WALKS,
    NO_RESULT,
    OTHER,
    SIDES,
    batting_counts,
    game_day,
    identities,
    load_games,
)
from roster_ready.marcel import DEFAULT_WEIGHTS, fixed_preseason

TRAIN_SEASONS = (2023, 2024, 2025)
CUTOFF = date(2026, 1, 1)
PRIOR_PA = 200
MODEL_VERSION = "cpbl-2026-marcel-200pa-re24-runner-states-v3"
EVENTS = ("other", "BB_HBP", "1B", "2B", "3B", "HR")
SCHEMA = pa.schema(
    [
        ("model_version", pa.string()),
        ("player_id", pa.string()),
        ("target_season", pa.int32()),
        ("draw", pa.int32()),
        ("value_per_pa", pa.float64()),
    ]
)


@dataclass(frozen=True)
class Play:
    player_id: str | None  # None for state observations without a completed PA.
    event: int | None
    before: tuple[int, int]
    after: tuple[int, int]
    runs: int
    runs_remaining: int
    complete_half: bool


def extract(games):
    plays, names = [], {}
    counts = defaultdict(lambda: np.zeros(len(EVENTS), dtype=np.int64))
    audit = Counter()
    for game in games:
        audit["games"] += 1
        for side in SIDES:
            box = game[f"{side}BatterBox"]
            lookup = identities(box)
            for row in box:
                pid = row["playerId"]
                counts[pid] += batting_counts(row)
                names[pid] = row["playerName"]
            score, end_score = f"{side}Scores", f"end{side.title()}Scores"
            for _, half in groupby(game[f"{side}PAList"], key=lambda row: row["inning"]):
                rows = list(half)
                final = rows[-1][end_score]
                complete = rows[-1]["endOuts"] == 3
                audit["complete_halves" if complete else "truncated_halves"] += 1
                for row in rows:
                    audit["raw_rows"] += 1
                    result = row["result"]
                    player_id = None
                    event = None
                    if result in NO_RESULT:
                        audit["no_batting_result"] += 1
                        audit["expectancy_only_observations"] += int(complete)
                    else:
                        player_id = lookup[row["batterName"]]
                        event = 0 if result in OTHER else HITS_AND_WALKS.get(result)
                        audit["scored_plays"] += 1
                        if event is None:
                            audit[f"unclassified_{result}"] += 1
                    before, after = (row["outs"], row["bases"]), (row["endOuts"], row["endBases"])
                    runs = row[end_score] - row[score]
                    remaining = final - row[score]
                    if not (
                        0 <= before[0] <= 2
                        and before[0] <= after[0] <= 3
                        and 0 <= before[1] <= 7
                        and 0 <= after[1] <= 7
                        and 0 <= runs <= min(4, remaining)
                    ):
                        raise ValueError(
                            f"Invalid base-out or score transition in game {game['seq']}"
                        )
                    plays.append(
                        Play(
                            player_id,
                            event,
                            before,
                            after,
                            runs,
                            remaining,
                            complete,
                        )
                    )
    audit["box_pa"] = sum(int(row.sum()) for row in counts.values())
    return plays, counts, names, dict(audit)


def expectancy(plays):
    totals, samples = Counter(), Counter()
    for play in plays:
        if play.complete_half:
            totals[play.before] += play.runs_remaining
            samples[play.before] += 1
    states = [(outs, bases) for outs in range(3) for bases in range(8)]
    if any(not samples[state] for state in states):
        raise ValueError("Training data must cover all 24 base-out states")
    return {state: totals[state] / samples[state] for state in states}, samples


def re24(play, table):
    after = 0.0 if play.after[0] == 3 else table[play.after]
    return after - table[play.before] + play.runs


def event_values(plays, table):
    totals = np.zeros(len(EVENTS))
    samples = np.zeros(len(EVENTS), dtype=int)
    for play in plays:
        if play.event is not None:
            totals[play.event] += re24(play, table)
            samples[play.event] += 1
    if not samples.all():
        raise ValueError("Training data must cover all batting events")
    return totals / samples, samples


def fit(seasons):
    plays = [play for year in TRAIN_SEASONS for play in seasons[year][0]]
    table, state_samples = expectancy(plays)
    values, event_samples = event_values(plays, table)
    annual = [seasons[year][1] for year in reversed(TRAIN_SEASONS)]
    league_counts = np.array([np.sum(list(counts.values()), axis=0) for counts in annual])
    league = np.asarray(DEFAULT_WEIGHTS) @ league_counts
    league /= league.sum()
    baseline = float(league @ values)
    estimates = {}
    zero = np.zeros(len(EVENTS), dtype=int)
    for pid in sorted(set().union(*annual)):
        history = np.array([counts.get(pid, zero) for counts in annual])
        if history.sum():
            rate = fixed_preseason(history, league, PRIOR_PA) @ values - baseline
            estimates[pid] = (float(rate), int(history.sum()))
    return estimates, table, state_samples, values, event_samples, league, baseline


def evaluate(holdout, estimates, table, values, baseline):
    plays, counts, names, audit = holdout
    totals, samples = Counter(), Counter()
    for play in plays:
        if play.player_id is None:
            continue
        totals[play.player_id] += re24(play, table)
        samples[play.player_id] += 1
    if any(int(row.sum()) != samples[pid] for pid, row in counts.items()):
        raise ValueError("Holdout play counts do not reconcile to player box-score PA")
    results = []
    for pid, n in sorted(samples.items()):
        prediction, history_pa = estimates.get(pid, (None, 0))
        actual = totals[pid] / n - baseline
        event_mix = float(counts[pid] @ values / n - baseline)
        results.append(
            dict(
                player_id=pid,
                player_name=names[pid],
                training_pa=history_pa,
                actual_pa=n,
                projected_runs_per_600=None if prediction is None else prediction * 600,
                actual_re24_runs_per_600=actual * 600,
                projected_minus_actual_runs_per_600=None
                if prediction is None
                else (prediction - actual) * 600,
                actual_event_mix_runs_per_600=event_mix * 600,
                projected_minus_event_mix_runs_per_600=None
                if prediction is None
                else (prediction - event_mix) * 600,
            )
        )
    return results, audit


def metrics(results):
    matched = [row for row in results if row["training_pa"]]
    cohorts = {
        "all_matched": matched,
        "actual_pa_ge_100": [row for row in matched if row["actual_pa"] >= 100],
        "actual_pa_ge_200": [row for row in matched if row["actual_pa"] >= 200],
        "training_pa_lt_200": [row for row in matched if row["training_pa"] < 200],
    }
    summaries = {}
    for label, rows in cohorts.items():
        errors = np.array([row["projected_minus_actual_runs_per_600"] for row in rows])
        event_errors = np.array([row["projected_minus_event_mix_runs_per_600"] for row in rows])
        weights = np.array([row["actual_pa"] for row in rows])
        summaries[label] = dict(
            players=len(rows),
            actual_pa=int(weights.sum()),
            rmse=float(np.sqrt(np.mean(errors**2))) if rows else None,
            pa_weighted_rmse=float(np.sqrt(np.average(errors**2, weights=weights)))
            if rows
            else None,
            mae=float(np.mean(np.abs(errors))) if rows else None,
            mean_error=float(np.mean(errors)) if rows else None,
            event_mix_rmse=float(np.sqrt(np.mean(event_errors**2))) if rows else None,
        )
    return summaries


def run(manifest, archives, output, download=False):
    games, sources = load_games(manifest, archives, CUTOFF.year, download)
    by_year = {year: list(group) for year, group in groupby(games, key=lambda g: game_day(g).year)}
    if set(by_year) != {*TRAIN_SEASONS, CUTOFF.year}:
        raise ValueError("Expected 2023–2026 regular-season data")
    seasons = {year: extract(by_year[year]) for year in TRAIN_SEASONS}
    estimates, table, states, values, events, league, baseline = fit(seasons)
    results, audit = evaluate(extract(by_year[CUTOFF.year]), estimates, table, values, baseline)
    paths = {
        "projections": output / "projections" / f"{MODEL_VERSION}.parquet",
        "metadata": output / "projections" / f"{MODEL_VERSION}.meta.json",
        "report": output / "evaluations" / f"{MODEL_VERSION}.json",
        "players": output / "evaluations" / f"{MODEL_VERSION}.csv",
    }
    if any(path.exists() for path in paths.values()):
        raise FileExistsError("This model version already exists in the output directory")
    commit = subprocess.check_output(
        ("git", "rev-parse", "HEAD"), cwd=Path(__file__).resolve().parents[3], text=True
    ).strip()
    metadata = dict(
        model_version=MODEL_VERSION,
        method="marcel",
        train_seasons=list(TRAIN_SEASONS),
        train_cutoff_date=CUTOFF.isoformat(),
        target_season=CUTOFF.year,
        n_draws=1,
        seed=None,
        git_commit=commit,
        data_manifest=dict(
            path=manifest.as_posix(),
            sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
            assets=[source for source in sources if source["season"] in TRAIN_SEASONS],
        ),
        diagnostics={},
        created_at=datetime.now(UTC).isoformat(),
        model_settings=dict(
            league_prior_pa=PRIOR_PA,
            season_weights_newest_first=list(DEFAULT_WEIGHTS),
            league_event_rates=dict(zip(EVENTS, league.tolist(), strict=True)),
            event_runs=dict(zip(EVENTS, values.tolist(), strict=True)),
            league_runs_per_pa=baseline,
            re24_formula="RE_after - RE_before + runs_on_play",
            re24_expectancy_observations="all recorded states in complete halves",
        ),
    )
    records = [
        dict(
            model_version=MODEL_VERSION,
            player_id=pid,
            target_season=2026,
            draw=0,
            value_per_pa=rate,
        )
        for pid, (rate, _) in estimates.items()
    ]
    report = dict(
        model_version=MODEL_VERSION,
        published_2026_rmse_reference=18.0,
        reference_note="Original cohort and calculation are not reproduced. Compare descriptively.",
        projections=len(records),
        holdout_only_players=sum(not row["training_pa"] for row in results),
        training_audit={year: seasons[year][3] for year in TRAIN_SEASONS},
        holdout_audit=audit,
        holdout_sources=[source for source in sources if source["season"] == CUTOFF.year],
        re24_states=[
            dict(outs=outs, bases=bases, expected_runs=rate, samples=states[outs, bases])
            for (outs, bases), rate in table.items()
        ],
        event_samples=dict(zip(EVENTS, events.tolist(), strict=True)),
        metrics_runs_per_600_pa=metrics(results),
    )
    for path in paths.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(records, schema=SCHEMA), paths["projections"])
    for key, contents in (("metadata", metadata), ("report", report)):
        paths[key].write_text(
            json.dumps(contents, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    with paths["players"].open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=Path("data/manifests/rebas-open-data.json")
    )
    parser.add_argument("--archives", type=Path, default=Path("data/raw/rebas/zips"))
    parser.add_argument("--output", type=Path, default=Path("artifacts"))
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    for label, path in run(args.manifest, args.archives, args.output, args.download).items():
        print(f"{label}: {path}")


if __name__ == "__main__":
    main()
