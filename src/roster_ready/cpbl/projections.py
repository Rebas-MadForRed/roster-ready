"""Fit and evaluate a frozen preseason CPBL fixed-Marcel projection (default target 2026).

`--target-season 2025` trains on 2023–2024 for the 2025 real cases (#24). Rebas data starts in
2023, so earlier targets get fewer seasons; missing seasons are not zero-filled, the newest-first
weights are truncated to the seasons available.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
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

FIRST_SEASON = 2023  # Rebas Open Data 的第一季
TARGET_SEASON = 2026
PRIOR_PA = 200


def train_seasons(target):
    """Up to three seasons before the target, never before the first Rebas season."""
    seasons = tuple(range(max(FIRST_SEASON, target - len(DEFAULT_WEIGHTS)), target))
    if not seasons:
        raise ValueError(f"No Rebas training season before {target}")
    return seasons


def model_version(target):
    return f"cpbl-{target}-marcel-200pa-re24-runner-credit-v5"


TRAIN_SEASONS = train_seasons(TARGET_SEASON)
CUTOFF = date(TARGET_SEASON, 1, 1)
MODEL_VERSION = model_version(TARGET_SEASON)
EVENTS = ("other", "BB_HBP", "1B", "2B", "3B", "HR")
RUNNER_ACTIONS = {"SB", "CS", "PO"}
SHARED_ACTIONS = RUNNER_ACTIONS | {"CS_E"}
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
    shared: bool = False
    runner_split: RunnerTransition | None = None


@dataclass(frozen=True)
class RunnerTransition:
    game_id: str
    inning: int
    side: str
    row_index: int
    phase: str
    before: tuple[int, int] | None
    after: tuple[int, int]
    runs: int | None
    player_id: str | None
    runner_name: str
    status: str
    terminal_before: tuple[int, int] | None = None
    batter_id: str | None = None


def runner_transition(key, phase, before, after, runs, events, lookup):
    # The source has endpoint states, but no per-runner origin or destination bases.
    runners = [r for event in events for r in event.get("runners", ()) if r["type"] != "PA"]
    name = ", ".join(dict.fromkeys(r["runnerName"] for r in runners))
    player_id, status = None, "unallocated"
    if (
        before is not None
        and phase != "shared_terminal"
        and len(runners) == 1
        and runners[0]["type"] in RUNNER_ACTIONS
    ):
        runner = runners[0]
        same_runs = int(runner["scored"]) == runs
        same_outs = int(runner["isOut"]) == after[0] - before[0]
        if same_runs and same_outs:
            player_id = lookup.get(name)
            if player_id is not None:
                status = runner["type"]
    return RunnerTransition(*key, phase, before, after, runs, player_id, name, status)


def shared_terminal(key, result, batter_id, before, after, runs, runners, lookup):
    others = [runner for runner in runners if runner["type"] != "PA"]
    names = ", ".join(dict.fromkeys(runner["runnerName"] for runner in others))
    transition = RunnerTransition(
        *key,
        "shared_terminal",
        before,
        after,
        runs,
        None,
        names,
        "unallocated",
        terminal_before=before,
        batter_id=batter_id,
    )
    if result in {"uBB", "IBB"} and any(runner["type"] == "SB" for runner in others):
        return replace(transition, status="batter_only")
    if result != "SO" or len(others) != 1:
        return transition
    runner = others[0]
    player_id = lookup.get(runner["runnerName"])
    if player_id is None:
        return transition
    outs_added = after[0] - before[0]
    kind = runner["type"]
    if (kind in {"CS", "PO"} and outs_added == 2 and runs == 0) or (
        kind == "SB" and outs_added == 1
    ):
        intermediate = (before[0] + 1, before[1])
        return replace(transition, before=intermediate, player_id=player_id, status=kind)
    return transition


def extract(games):
    plays, names = [], {}
    counts = defaultdict(lambda: np.zeros(len(EVENTS), dtype=np.int64))
    audit = Counter()
    runner_plays = []
    for game in games:
        game_id = f"{game_day(game).year}-G{game['seq']}"
        audit["games"] += 1
        for side in SIDES:
            box = game[f"{side}BatterBox"]
            lookup = identities(box)
            for row in box:
                pid = row["playerId"]
                counts[pid] += batting_counts(row)
                names[pid] = row["playerName"]
            score, end_score = f"{side}Scores", f"end{side.title()}Scores"
            for inning, half in groupby(game[f"{side}PAList"], key=lambda row: row["inning"]):
                rows = list(half)
                final = rows[-1][end_score]
                complete = rows[-1]["endOuts"] == 3
                audit["complete_halves" if complete else "truncated_halves"] += 1
                previous = None
                for index, row in enumerate(rows, start=1):
                    audit["raw_rows"] += 1
                    result = row["result"]
                    player_id = None
                    event = None
                    if result in NO_RESULT:
                        audit["no_batting_result"] += 1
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
                    if player_id is None and before == after and runs == 0:
                        audit["no_change_placeholders"] += 1
                        continue
                    key = game_id, inning, side, index
                    events = row.get("events", ())
                    earlier_runner_event = any(event.get("runners") for event in events[:-1])
                    if previous is None and earlier_runner_event:
                        runner_plays.append(
                            runner_transition(
                                key, "unanchored", None, before, None, events[:-1], lookup
                            )
                        )
                    elif previous is not None and earlier_runner_event:
                        prior_state, prior_score = previous
                        pre_runs = row[score] - prior_score
                        if (
                            prior_state[0] <= before[0]
                            and pre_runs >= 0
                            and (prior_state != before or pre_runs)
                        ):
                            runner_plays.append(
                                runner_transition(
                                    key,
                                    "before_terminal",
                                    prior_state,
                                    before,
                                    pre_runs,
                                    events[:-1],
                                    lookup,
                                )
                            )
                    previous = after, row[end_score]
                    shared = False
                    runner_split = None
                    if player_id is None:
                        audit["expectancy_only_observations"] += int(complete)
                        runner_plays.append(
                            runner_transition(
                                key,
                                "runner_only_terminal",
                                before,
                                after,
                                runs,
                                events[-1:],
                                lookup,
                            )
                        )
                    elif events and any(
                        r["type"] in SHARED_ACTIONS for r in events[-1].get("runners", ())
                    ):
                        audit["shared_terminal_pa"] += 1
                        split = shared_terminal(
                            key,
                            result,
                            player_id,
                            before,
                            after,
                            runs,
                            events[-1]["runners"],
                            lookup,
                        )
                        shared = split.status == "unallocated"
                        audit["unallocated_shared_terminal_pa"] += int(shared)
                        if split.player_id is not None:
                            runner_split = split
                        runner_plays.append(split)
                    plays.append(
                        Play(
                            player_id,
                            event,
                            before,
                            after,
                            runs,
                            remaining,
                            complete,
                            shared,
                            runner_split,
                        )
                    )
    audit["box_pa"] = sum(int(row.sum()) for row in counts.values())
    audit.update(Counter(f"runner_transition_{play.status}" for play in runner_plays))
    return plays, counts, names, dict(audit), runner_plays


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
    before = 0.0 if play.before[0] == 3 else table[play.before]
    return after - before + play.runs


def batting_re24(play, table):
    value = re24(play, table)
    return value if play.runner_split is None else value - re24(play.runner_split, table)


def event_values(plays, table):
    totals = np.zeros(len(EVENTS))
    samples = np.zeros(len(EVENTS), dtype=int)
    for play in plays:
        if play.event is not None and not play.shared:
            totals[play.event] += batting_re24(play, table)
            samples[play.event] += 1
    if not samples.all():
        raise ValueError("Training data must cover all batting events")
    return totals / samples, samples


def fit(seasons, train=TRAIN_SEASONS):
    weights = DEFAULT_WEIGHTS[: len(train)]  # newest first; missing seasons are not zero-filled
    plays = [play for year in train for play in seasons[year][0]]
    table, state_samples = expectancy(plays)
    values, event_samples = event_values(plays, table)
    annual = [seasons[year][1] for year in reversed(train)]
    league_counts = np.array([np.sum(list(counts.values()), axis=0) for counts in annual])
    league = np.asarray(weights) @ league_counts
    league /= league.sum()
    baseline = float(league @ values)
    estimates = {}
    zero = np.zeros(len(EVENTS), dtype=int)
    for pid in sorted(set().union(*annual)):
        history = np.array([counts.get(pid, zero) for counts in annual])
        if history.sum():
            rate = fixed_preseason(history, league, PRIOR_PA, weights) @ values - baseline
            estimates[pid] = (float(rate), int(history.sum()))
    return estimates, table, state_samples, values, event_samples, league, baseline


def evaluate(holdout, estimates, table, values, baseline):
    plays, counts, names, audit, _ = holdout
    totals, samples, attributed = Counter(), Counter(), Counter()
    for play in plays:
        if play.player_id is None:
            continue
        samples[play.player_id] += 1
        if not play.shared:
            totals[play.player_id] += batting_re24(play, table)
            attributed[play.player_id] += 1
    if any(int(row.sum()) != samples[pid] for pid, row in counts.items()):
        raise ValueError("Holdout play counts do not reconcile to player box-score PA")
    results = []
    for pid, n in sorted(samples.items()):
        prediction, history_pa = estimates.get(pid, (None, 0))
        bat_pa = attributed[pid]
        actual = totals[pid] / bat_pa - baseline if bat_pa else None
        event_mix = float(counts[pid] @ values / n - baseline)
        results.append(
            dict(
                player_id=pid,
                player_name=names[pid],
                training_pa=history_pa,
                actual_pa=n,
                actual_attributed_pa=bat_pa,
                projected_runs_per_600=None if prediction is None else prediction * 600,
                actual_re24_runs_per_600=None if actual is None else actual * 600,
                projected_minus_actual_runs_per_600=None
                if prediction is None or actual is None
                else (prediction - actual) * 600,
                actual_event_mix_runs_per_600=event_mix * 600,
                projected_minus_event_mix_runs_per_600=None
                if prediction is None
                else (prediction - event_mix) * 600,
            )
        )
    return results, audit


def metrics(results):
    matched = [row for row in results if row["training_pa"] and row["actual_attributed_pa"]]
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


def run(manifest, archives, output, download=False, target=TARGET_SEASON):
    train = train_seasons(target)
    version = model_version(target)
    cutoff = date(target, 1, 1)
    games, sources = load_games(manifest, archives, target, download)
    by_year = {year: list(group) for year, group in groupby(games, key=lambda g: game_day(g).year)}
    if set(by_year) != {*train, target}:
        raise ValueError(f"Expected {train[0]}–{target} regular-season data")
    seasons = {year: extract(by_year[year]) for year in train}
    estimates, table, states, values, events, league, baseline = fit(seasons, train)
    weights = DEFAULT_WEIGHTS[: len(train)]
    holdout = extract(by_year[target])
    results, audit = evaluate(holdout, estimates, table, values, baseline)
    paths = {
        "projections": output / "projections" / f"{version}.parquet",
        "metadata": output / "projections" / f"{version}.meta.json",
        "report": output / "evaluations" / f"{version}.json",
        "players": output / "evaluations" / f"{version}.csv",
        "runner_transitions": output / "evaluations" / f"{version}.runner-transitions.csv",
    }
    if any(path.exists() for path in paths.values()):
        raise FileExistsError("This model version already exists in the output directory")
    commit = subprocess.check_output(
        ("git", "rev-parse", "HEAD"), cwd=Path(__file__).resolve().parents[3], text=True
    ).strip()
    metadata = dict(
        model_version=version,
        method="marcel",
        train_seasons=list(train),
        train_cutoff_date=cutoff.isoformat(),
        target_season=target,
        n_draws=1,
        seed=None,
        git_commit=commit,
        data_manifest=dict(
            path=manifest.as_posix(),
            sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
            assets=[source for source in sources if source["season"] in train],
        ),
        diagnostics={},
        created_at=datetime.now(UTC).isoformat(),
        model_settings=dict(
            league_prior_pa=PRIOR_PA,
            season_weights_newest_first=list(weights),
            league_event_rates=dict(zip(EVENTS, league.tolist(), strict=True)),
            event_runs=dict(zip(EVENTS, values.tolist(), strict=True)),
            league_runs_per_pa=baseline,
            re24_formula="RE_after - RE_before + runs_on_play",
            re24_expectancy_observations="completed PA and state-changing runner-only rows",
            shared_terminal_policy="walk/steal to batter; "
            "strikeout with steal, caught stealing or pickoff split at batter out; "
            "other combinations unallocated",
        ),
    )
    records = [
        dict(
            model_version=version,
            player_id=pid,
            target_season=target,
            draw=0,
            value_per_pa=rate,
        )
        for pid, (rate, _) in estimates.items()
    ]
    report = dict(
        model_version=version,
        published_2026_rmse_reference=18.0 if target == 2026 else None,
        reference_note="Original cohort and calculation are not reproduced. Compare descriptively.",
        projections=len(records),
        holdout_only_players=sum(not row["training_pa"] for row in results),
        training_audit={year: seasons[year][3] for year in train},
        holdout_audit=audit,
        holdout_sources=[source for source in sources if source["season"] == target],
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
    runner_rows = []
    for play in holdout[4]:
        before_outs, before_bases = play.before if play.before is not None else (None, None)
        value = re24(play, table) if play.before is not None else None
        team_value = (
            re24(replace(play, before=play.terminal_before), table)
            if play.terminal_before is not None
            else value
        )
        runner_value = value if play.player_id is not None else None
        batter_value = None
        if play.status == "batter_only":
            runner_value, batter_value = 0.0, team_value
        elif play.batter_id is not None and runner_value is not None:
            batter_value = team_value - runner_value
        runner_rows.append(
            dict(
                game_id=play.game_id,
                inning=play.inning,
                side=play.side,
                row_index=play.row_index,
                phase=play.phase,
                status=play.status,
                player_id=play.player_id,
                runner_name=play.runner_name,
                before_outs=before_outs,
                before_bases=before_bases,
                after_outs=play.after[0],
                after_bases=play.after[1],
                runs=play.runs,
                team_re24=team_value,
                runner_re24=runner_value,
                batter_id=play.batter_id,
                batter_re24=batter_value,
            )
        )
    with paths["runner_transitions"].open("w", encoding="utf-8-sig", newline="") as file:
        if runner_rows:
            writer = csv.DictWriter(file, fieldnames=list(runner_rows[0]))
            writer.writeheader()
            writer.writerows(runner_rows)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=Path("data/manifests/rebas-open-data.json")
    )
    parser.add_argument("--archives", type=Path, default=Path("data/raw/rebas/zips"))
    parser.add_argument("--output", type=Path, default=Path("artifacts"))
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--target-season", type=int, default=TARGET_SEASON)
    args = parser.parse_args()
    paths = run(args.manifest, args.archives, args.output, args.download, args.target_season)
    for label, path in paths.items():
        print(f"{label}: {path}")


if __name__ == "__main__":
    main()
