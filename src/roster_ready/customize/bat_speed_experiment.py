"""Real MLB walk-forward experiment for the fixed Marcel residual adjustment."""

import argparse
import csv
import gzip
import hashlib
import io
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np

from roster_ready.customize.mlb_data import PublicData, season
from roster_ready.customize.residual_knn import HORIZONS, predict, usable, validate
from roster_ready.marcel import VALUES

SAVANT = "https://baseballsavant.mlb.com/statcast_search/csv?"
COLUMNS = (
    "game_date",
    "game_pk",
    "at_bat_number",
    "pitch_number",
    "game_type",
    "batter",
    "events",
    "description",
    "zone",
    "launch_speed",
    "launch_speed_angle",
    "bat_speed",
)
SWINGS = {"swinging_strike", "swinging_strike_blocked", "foul", "foul_tip", "hit_into_play"}
CONTACT = {"foul", "foul_tip", "hit_into_play"}
EVENTS = {
    e: 0
    for e in (
        "catcher_interf",
        "double_play",
        "field_error",
        "field_out",
        "fielders_choice",
        "fielders_choice_out",
        "force_out",
        "grounded_into_double_play",
        "sac_bunt",
        "sac_bunt_double_play",
        "sac_fly",
        "sac_fly_double_play",
        "strikeout",
        "strikeout_double_play",
        "triple_play",
        "other_out",
    )
}
EVENTS.update(walk=1, intent_walk=1, hit_by_pitch=1, single=2, double=3, triple=4, home_run=5)
NON_PA = {
    "",
    "truncated_pa",
    "pickoff_1b",
    "pickoff_2b",
    "pickoff_3b",
    "wild_pitch",
    "passed_ball",
    "balk",
    "defensive_indiff",
    "runner_double_play",
}
NON_BIP = {
    "catcher_interf",
    "sac_bunt",
    "sac_bunt_double_play",
    "strikeout",
    "strikeout_double_play",
    "home_run",
    "hit_by_pitch",
    "walk",
    "intent_walk",
}
WEIGHTS = (0, 0.10, 0.25, 0.50, 0.75, 1.0)
WINDOW = 21


def chunks(start, end):
    while start <= end:
        last = min(start + timedelta(days=5), end)
        yield start, last
        start = last + timedelta(days=1)


def download(pair, cache, offline):
    start, end = pair
    path = cache / f"{start}_{end}.csv.gz"
    metadata = cache / f"{start}_{end}.json"
    if path.is_file() and metadata.is_file():
        info = json.loads(metadata.read_text(encoding="utf-8"))
        if hashlib.sha256(path.read_bytes()).hexdigest() != info["sha256"]:
            raise ValueError(f"Cache integrity check failed for {path}")
        return path, info
    if offline:
        raise ValueError(f"Missing offline Statcast data for {start}–{end}")
    url = SAVANT + urlencode(
        dict(
            all="true",
            hfGT="R|",
            player_type="batter",
            game_date_gt=start,
            game_date_lt=end,
            min_pitches=0,
            min_results=0,
            group_by="name",
            sort_col="pitches",
            sort_order="desc",
            type="details",
        )
    )
    request = Request(
        url, headers={"User-Agent": "RosterReadyResearch/0.2", "Accept-Encoding": "gzip"}
    )
    with urlopen(request, timeout=90) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if not set(COLUMNS) <= set(reader.fieldnames or ()):
        raise ValueError(f"Statcast CSV schema is incomplete for {start}–{end}")
    games = set()
    count = 0
    with gzip.open(path, "wt", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in reader:
            if row["game_type"] == "R":
                games.add(row["game_pk"])
                writer.writerow(row)
                count += 1
    info = dict(
        url=url,
        rows=count,
        games=sorted(games),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    metadata.write_text(json.dumps(info), encoding="utf-8")
    return path, info


def download_complete(pair, cache, offline):
    """Split a response at Savant's visible 25,000-row ceiling."""
    start, end = pair
    midpoint = start + (end - start) // 2
    tomorrow = midpoint + timedelta(days=1)
    parts_cached = start < end and all(
        (cache / f"{a}_{b}.json").is_file() for a, b in ((start, midpoint), (tomorrow, end))
    )
    if not parts_cached:
        path, meta = download(pair, cache, offline)
        if meta["rows"] < 25000:
            return [(path, meta)]
    if start == end:
        raise ValueError(f"Statcast daily result reached row ceiling: {start}")
    return download_complete((start, midpoint), cache, offline) + download_complete(
        (tomorrow, end), cache, offline
    )


def read_pitches(paths):
    """Compact player/day evidence. Preserve eligible swings to trim per window."""
    days = defaultdict(dict)
    seen = set()
    ignored = Counter()
    for path in paths:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file):
                pid, day = row["batter"], date.fromisoformat(row["game_date"])
                if pid not in days[day]:
                    days[day][pid] = (
                        np.zeros(6, dtype=int),
                        np.zeros(6, dtype=int),
                        [],
                        np.zeros(1, dtype=int),
                    )
                pa, skill, speeds, bip = days[day][pid]
                event, description = row["events"], row["description"]
                if event in EVENTS:
                    key = row["game_pk"], row["at_bat_number"]
                    if key in seen:
                        raise ValueError(f"Duplicate terminal PA: {key}")
                    seen.add(key)
                    pa[EVENTS[event]] += 1
                    bip[0] += event not in NON_BIP
                elif event not in NON_PA and not event.startswith(
                    ("caught_stealing", "stolen_base", "pickoff")
                ):
                    ignored[event] += 1
                swing = description in SWINGS
                if (
                    row["zone"] in {"11", "12", "13", "14"}
                    and description.startswith(("automatic_", "intent_")) is False
                ):
                    skill[0] += swing
                    skill[1] += 1
                if swing and row["zone"] in set("123456789"):
                    skill[2] += description in CONTACT
                    skill[3] += 1
                if description == "hit_into_play" and row["launch_speed_angle"]:
                    skill[4] += row["launch_speed_angle"] == "6"
                    skill[5] += 1
                if swing and row["bat_speed"]:
                    mph = float(row["bat_speed"])
                    ev = float(row["launch_speed"] or 0)
                    if mph > 0:
                        speeds.append((mph, ev))
    if ignored:
        raise ValueError(f"Unclassified Statcast events: {ignored}")
    return days


def counts_between(days, start, end, include_bip=False):
    result = defaultdict(lambda: np.zeros(7 if include_bip else 6, dtype=int))
    for day, players in days.items():
        if start <= day < end:
            for pid, (counts, _, _, bip) in players.items():
                result[pid] += np.append(counts, bip) if include_bip else counts
    return result


def window_features(days, start, end):
    records = defaultdict(lambda: [np.zeros(6, dtype=int), 0, []])
    for day, players in days.items():
        if start <= day < end:
            for pid, (pa, skills, swings, _) in players.items():
                record = records[pid]
                record[0] += skills
                record[1] += int(pa.sum())
                record[2].extend(swings)
    features = {}
    for pid, (skills, pa, swings) in records.items():
        totals = skills[1::2].tolist()
        rates = [float(a / b) if b else None for a, b in zip(skills[::2], totals, strict=True)]
        ranked = sorted(swings, reverse=True)
        keep = len(ranked) - len(ranked) // 10
        qualified = [v for i, (v, ev) in enumerate(ranked) if i < keep or (v >= 60 and ev >= 90)]
        features[pid] = (
            rates + [sum(qualified) / len(qualified) if qualified else None],
            totals + [len(swings)],
            pa,
        )
    return features


def adjusted_run_total(counts, bip, league_babip):
    """Neutralize excess non-HR hits at the single value; retain extra-base value."""
    return float(counts @ VALUES - (counts[2:5].sum() - league_babip * bip) * VALUES[2])


def build_rows(days, y, past, babip=None):
    league = np.sum(list(past[y - 1].values()), axis=0, dtype=float)
    league /= league.sum()
    skill = ("chase", "contact", "damage", "bat_speed")
    level_names = ("chase_rate", "contact_rate", "damage_rate", "bat_speed_mph")
    delta_names = ("chase_delta", "contact_delta", "damage_delta", "bat_speed_delta_mph")
    league_value = float(league @ VALUES)
    if babip is not None:
        league_babip, historical_bip = babip
    result = []
    for month, day in ((5, 15), (6, 1), (6, 15), (7, 1), (7, 15), (8, 1), (8, 15), (9, 1)):
        cutoff = date(y, month, day)
        recent = window_features(days, cutoff - timedelta(days=WINDOW), cutoff)
        ref = window_features(
            days, cutoff - timedelta(days=2 * WINDOW), cutoff - timedelta(days=WINDOW)
        )
        current = counts_between(days, date(y, 1, 1), cutoff, babip is not None)
        targets = {
            h: counts_between(days, cutoff, cutoff + timedelta(days=h), babip is not None)
            for h in HORIZONS
        }
        for pid, (features, exposure, pa) in recent.items():
            history = np.array([past[k].get(pid, [0] * 6) for k in range(y - 1, y - 4, -1)])
            prior = np.array([1.0, 0.8, 0.6]) @ history + 240 * league
            fixed_preseason = prior / prior.sum()
            baseline_value = float(fixed_preseason @ VALUES)
            if babip is not None:
                weighted_runs = sum(
                    w * adjusted_run_total(counts, historical_bip[k].get(pid, 0), league_babip)
                    for w, counts, k in zip(
                        (1.0, 0.8, 0.6), history, range(y - 1, y - 4, -1), strict=True
                    )
                )
                baseline_value = (weighted_runs + 240 * league_value) / prior.sum()
            current_counts = current[pid]
            current_pa = int(current_counts[:6].sum())
            current_runs = (
                adjusted_run_total(current_counts[:6], current_counts[6], league_babip)
                if babip is not None
                else float(current_counts @ VALUES)
            )
            daily_value = (240 * baseline_value + current_runs) / (240 + current_pa)
            row = dict(
                player_id=pid,
                as_of=str(cutoff),
                feature_through=str(cutoff - timedelta(days=1)),
                era="pre_abs",
                feature_pa=pa,
                historical_pa=int(history.sum()),
                current_pa=current_pa,
                baseline_runs600=float((baseline_value - league_value) * 600),
                fixed_daily_runs600=float((daily_value - league_value) * 600),
            )
            reference, ref_n, _ = ref.get(pid, ([None] * 4, [0] * 4, 0))
            for i, name in enumerate(skill):
                row[level_names[i]] = features[i]
                row[delta_names[i]] = (
                    features[i] - reference[i]
                    if features[i] is not None and reference[i] is not None
                    else None
                )
                row[f"feature_opportunities_{name}"] = exposure[i]
                row[f"reference_opportunities_{name}"] = ref_n[i]
            for h, outcomes in targets.items():
                observed = outcomes.get(pid)
                if observed is None:
                    observed = np.zeros(7 if babip is not None else 6, dtype=int)
                n = int(observed[:6].sum())
                value = (
                    adjusted_run_total(observed[:6], observed[6], league_babip)
                    if babip is not None
                    else float(observed @ VALUES)
                )
                row[f"label_end_{h}_exclusive"] = str(cutoff + timedelta(days=h))
                row[f"target_pa_{h}"] = n
                row[f"target_runs600_{h}"] = (value / n - league_value) * 600 if n else None
                if babip is not None:
                    row[f"actual_bip_{h}"] = int(observed[6])
                    row[f"actual_non_hr_hits_{h}"] = int(observed[2:5].sum())
                    row[f"actual_unadjusted_runs600_{h}"] = (
                        (float(observed[:6] @ VALUES) / n - league_value) * 600 if n else None
                    )
            result.append(row)
    return result


def losses(records, horizon, weight, variant):
    weighted_ae, weighted_se, pa, covered = 0.0, 0.0, 0, 0
    for row, predictions in records:
        n = row[f"target_pa_{horizon}"]
        if n == 0:
            continue
        raw = predictions[variant]["raw_knn_residual_runs600"]
        estimate = row["baseline_runs600"] + weight * (raw or 0.0)
        error = estimate - row[f"target_runs600_{horizon}"]
        weighted_ae += n * abs(error)
        weighted_se += n * error**2
        covered += n if raw is not None else 0
        pa += n
    return dict(
        pa=pa,
        tracked_prediction_pa=covered,
        mae=weighted_ae / pa if pa else None,
        rmse=float(np.sqrt(weighted_se / pa)) if pa else None,
    )


def season_details(client, year):
    data = client.mlb(
        "stats",
        stats="season",
        group="hitting",
        season=year,
        sportIds=1,
        gameType="R",
        playerPool="ALL",
        limit=5000,
    )["stats"][0]
    bip, names = {}, {}
    for row in data["splits"]:
        pid = str(row["player"]["id"])
        s = row["stat"]
        bip[pid] = s["atBats"] - s["strikeOuts"] - s["homeRuns"] + s["sacFlies"]
        names[pid] = row["player"]["fullName"]
    return bip, names


def sampled_experiment(days, past, client, output, reconciliation, sources):
    history = {y: season_details(client, y)[0] for y in (2021, 2022, 2023)}
    _, names = season_details(client, 2024)
    league_babip = sum(int(sum(c[2:5])) for c in past[2023].values()) / sum(history[2023].values())
    rows = validate(build_rows(days, 2024, past, (league_babip, history)))
    # Select on known career exposure and input quality, plus enough observed PA
    # to evaluate. The latter conditions the result on receiving playing time.
    pool = sorted(
        (
            r
            for r in rows
            if r["as_of"] == "2024-08-15"
            and r["historical_pa"] < 300
            and r["target_pa_90"] >= 40
            and usable(r, 50, 50)
        ),
        key=lambda r: r["player_id"],
    )
    if len(pool) < 20:
        raise ValueError(f"Only {len(pool)} hitters met the predeclared sample criteria; need 20")
    rng = np.random.default_rng(2024)
    sample = [pool[i] for i in rng.choice(len(pool), 20, replace=False)]
    excluded = {r["player_id"] for r in sample}
    training = [r for r in rows if r["player_id"] not in excluded]
    records = [(r, [predict(training, r, use_bat_speed=v) for v in (False, True)]) for r in sample]
    metrics = {
        str(h): {
            "fixed": losses(records, h, 0, 0),
            "knn_25pct": losses(records, h, 0.25, 0),
            "knn_with_speed_25pct": losses(records, h, 0.25, 1),
        }
        for h in HORIZONS
    }
    players = [
        dict(
            player_id=r["player_id"],
            player=names.get(r["player_id"], r["player_id"]),
            historical_pa=r["historical_pa"],
            pre_cutoff_2024_pa=r["current_pa"],
            tracked_swings=r["feature_opportunities_bat_speed"],
            reference_tracked_swings=r["reference_opportunities_bat_speed"],
            bat_speed_mph=r["bat_speed_mph"],
            bat_speed_delta_mph=r["bat_speed_delta_mph"],
            future_pa=r["target_pa_90"],
            balls_in_play=r["actual_bip_90"],
            observed_babip=r["actual_non_hr_hits_90"] / r["actual_bip_90"]
            if r["actual_bip_90"]
            else None,
            actual_unadjusted_runs600=r["actual_unadjusted_runs600_90"],
            actual_adjusted_runs600=r["target_runs600_90"],
            fixed_runs600=r["baseline_runs600"],
            knn_25pct_runs600=p[0]["prediction_runs600"],
            knn_with_speed_25pct_runs600=p[1]["prediction_runs600"],
            neighbors=p[1]["neighbors"],
        )
        for r, p in records
    ]

    def difference(sample):
        return (
            losses(sample, 90, 0.25, 1)["rmse"] - losses(sample, 90, 0, 0)["rmse"],
            losses(sample, 90, 0.25, 1)["rmse"] - losses(sample, 90, 0.25, 0)["rmse"],
        )

    bootstrap = np.array(
        [
            difference([records[i] for i in rng.integers(0, len(records), len(records))])
            for _ in range(3000)
        ]
    )
    result = dict(
        cutoff="2024-08-15",
        sample_seed=2024,
        pool_size=len(pool),
        sample_size=len(records),
        league_babip_2023=league_babip,
        evaluation="BABIP-neutral runs per 600 PA",
        selection=(
            "<300 MLB PA in 2021–23; >=50 recent PA; >=50 tracked swings in each "
            "21-day window; >=40 observed subsequent PA; sample 20 without "
            "replacement and exclude them from neighbors."
        ),
        metrics=metrics,
        rmse_delta_95pct_player_bootstrap={
            "speed_knn_minus_fixed": np.quantile(bootstrap[:, 0], [0.025, 0.975]).tolist(),
            "speed_knn_minus_knn": np.quantile(bootstrap[:, 1], [0.025, 0.975]).tolist(),
        },
        players=players,
        reconciliation=reconciliation,
        sources=sources + list(client.sources.values()),
        scope=(
            "Exploratory fixed 25% residual adjustment; November target end "
            "includes regular-season PA only. Required future PA conditions on "
            "hitters who played. Player bootstrap conditional on one cutoff and "
            "fitted neighbors. BABIP neutralization removes realized non-HR hit "
            "surplus at the single value, including potential true contact skill."
        ),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    with output.with_suffix(".csv").open("w", encoding="utf-8-sig", newline="") as file:
        fields = [key for key in players[0] if key != "neighbors"]
        writer = csv.DictWriter(file, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(players)
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "pool_size",
                    "sample_size",
                    "league_babip_2023",
                    "metrics",
                    "rmse_delta_95pct_player_bootstrap",
                )
            },
            indent=2,
        )
    )


def prediction_records(queries, neighbors):
    records = []
    for cutoff in sorted({r["as_of"] for r in queries}):
        mature = [r for r in neighbors if r.get("label_end_90_exclusive", "9999") <= cutoff]
        for row in queries:
            if row["as_of"] != cutoff:
                continue
            other_players = [r for r in mature if r["player_id"] != row["player_id"]]
            residuals = tuple(
                predict(other_players, row, use_bat_speed=speed)["raw_knn_residual_runs600"]
                for speed in (False, True)
            )
            records.append((row, residuals))
    return records


def usable_records(records, horizon):
    """Keep each player/PA window at most once within a horizon."""
    last_end = {}
    for row, residuals in sorted(
        records, key=lambda item: (item[0]["as_of"], item[0]["player_id"])
    ):
        pid = row["player_id"]
        if row[f"target_pa_{horizon}"] and row["as_of"] >= last_end.get(pid, ""):
            last_end[pid] = row[f"label_end_{horizon}_exclusive"]
            yield row, residuals


def errors(records, horizon, predictors):
    """Return paired loss sums and PA, with one row per independent player cluster."""
    clusters = defaultdict(lambda: np.zeros((len(predictors) * 2 + 1,)))
    for row, residuals in records:
        n = row[f"target_pa_{horizon}"]
        y = row[f"target_runs600_{horizon}"]
        difference = np.array([p(row, residuals) - y for p in predictors])
        clusters[row["player_id"]] += np.r_[n * difference**2, n * abs(difference), n]
    return np.array(list(clusters.values()))


def bootstrap_rmse(sums, methods, seed=2025, replicates=2000):
    rng = np.random.default_rng(seed)
    totals = sums[rng.integers(len(sums), size=(replicates, len(sums)))].sum(axis=1)
    return np.sqrt(totals[:, :methods] / totals[:, -1:])


def correction(variant, weight):
    return lambda row, residuals: row["baseline_runs600"] + weight * (residuals[variant] or 0.0)


def tune_weight(tuning, variant):
    predictors = [correction(variant, w) for w in WEIGHTS]
    sums = errors(tuning, 14, predictors)
    totals = sums.sum(axis=0)
    rmse = np.sqrt(totals[: len(WEIGHTS)] / totals[-1])
    estimate = bootstrap_rmse(sums, len(WEIGHTS), seed=2024)
    best = int(np.argmin(rmse))
    paired_se = (estimate - estimate[:, [best]]).std(axis=0, ddof=1)
    chosen = next(i for i in range(len(WEIGHTS)) if rmse[i] - rmse[best] <= paired_se[i] + 1e-12)
    return WEIGHTS[chosen], [
        dict(weight=w, rmse=float(v), paired_se_vs_best=float(se))
        for w, v, se in zip(WEIGHTS, rmse, paired_se, strict=True)
    ]


def assess_block(records, horizon, rules):
    pairs = list(usable_records(records, horizon))
    if not pairs:
        return None
    names, predictors = zip(*rules.items(), strict=True)
    sums = errors(pairs, horizon, predictors)
    totals = sums.sum(axis=0)
    n = len(names)
    pa = int(totals[-1])
    scores = np.sqrt(totals[:n] / pa)
    scores_mae = totals[n : 2 * n] / pa
    target = bootstrap_rmse(sums, n)
    comparisons = {}
    for candidate, baseline in (
        ("knn", "fixed"),
        ("knn_speed", "fixed"),
        ("knn_speed", "knn"),
        ("speed_25pct", "no_speed_25pct"),
        ("speed_25pct", "fixed"),
        ("no_speed_25pct", "fixed"),
    ):
        a, b = names.index(candidate), names.index(baseline)
        comparisons[f"{candidate}_minus_{baseline}"] = dict(
            delta=float(scores[a] - scores[b]),
            ci95_player_bootstrap=np.quantile(target[:, a] - target[:, b], [0.025, 0.975]).tolist(),
        )
    return dict(
        pa=pa,
        unique_players=len(sums),
        player_windows=len(pairs),
        correction_available_pa=int(
            sum(row[f"target_pa_{horizon}"] for row, r in pairs if r[0] is not None)
        ),
        metrics={
            name: dict(rmse=float(rmse), mae=float(mae))
            for name, rmse, mae in zip(names, scores, scores_mae, strict=True)
        },
        comparisons=comparisons,
    )


def multi_season_experiment(data, source, league_sources, reconciliation, output):
    rows = validate(data)
    dev = [r for r in rows if r["as_of"].startswith("2024")]
    test = [r for r in rows if r["as_of"].startswith("2025")]

    def low(row):
        return row["historical_pa"] < 300

    tuned = prediction_records(
        [r for r in dev if low(r) and r["as_of"] in ("2024-08-15", "2024-09-01")], dev
    )
    tuning = list(usable_records(tuned, 14))
    weights_and_grid = [tune_weight(tuning, v) for v in (0, 1)]
    weights = [x[0] for x in weights_and_grid]
    # The later-year evaluation uses neither 2025 labels for weights nor 2025
    # labels for neighbors. Its 2025 features remain known at their own cutoff.
    evaluation = prediction_records(test, dev)
    rules = dict(
        league=lambda row, _: 0.0,
        fixed=correction(0, 0),
        fixed_daily=lambda row, _: row["fixed_daily_runs600"],
        knn=correction(0, weights[0]),
        knn_speed=correction(1, weights[1]),
        no_speed_25pct=correction(0, 0.25),
        speed_25pct=correction(1, 0.25),
    )
    groups = dict(
        all=evaluation,
        low_pa=[p for p in evaluation if low(p[0])],
        low_pa_with_tracking=[p for p in evaluation if low(p[0]) and p[1][0] is not None],
    )
    metrics = {
        name: {str(h): assess_block(group, h, rules) for h in HORIZONS}
        for name, group in groups.items()
    }
    cutoffs = sorted({r["as_of"] for r, _ in evaluation})
    by_cutoff = {
        cutoff: assess_block([p for p in groups["low_pa"] if p[0]["as_of"] == cutoff], 14, rules)
        for cutoff in cutoffs
    }
    primary = metrics["low_pa"]["14"]
    gates = {}
    for i, method in enumerate(("knn", "knn_speed")):
        comparison = primary["comparisons"][f"{method}_minus_fixed"]
        winning_dates = sum(
            v is not None and v["metrics"][method]["rmse"] < v["metrics"]["fixed"]["rmse"]
            for v in by_cutoff.values()
        )
        gates[method] = dict(
            weight=weights[i],
            win_dates=winning_dates,
            evaluated_dates=len(cutoffs),
            passes=weights[i] > 0
            and comparison["delta"] <= -0.25
            and comparison["ci95_player_bootstrap"][1] < 0
            and winning_dates >= (2 * len(cutoffs) + 2) // 3
            and primary["metrics"][method]["rmse"] < primary["metrics"]["fixed_daily"]["rmse"],
        )
    # Speed must beat the rate-only KNN on the matched fixed-weight ablation,
    # independently of its comparison against the two Marcel baselines.
    increment = primary["comparisons"]["speed_25pct_minus_no_speed_25pct"]
    gates["knn_speed"]["incremental_speed_passes"] = increment["ci95_player_bootstrap"][1] < 0
    retain_speed = gates["knn_speed"]["passes"] and gates["knn_speed"]["incremental_speed_passes"]
    result = dict(
        evaluation="BABIP-neutral runs per 600 PA",
        development_year=2024,
        holdout_year=2025,
        primary="14-day PA-weighted RMSE for hitters under 300 PA in prior three seasons",
        selected_weights=dict(knn=weights[0], knn_speed=weights[1]),
        tuning_grid=dict(knn=weights_and_grid[0][1], knn_speed=weights_and_grid[1][1]),
        holdout_metrics=metrics,
        low_pa_14d_by_cutoff=by_cutoff,
        gates=gates,
        recommendation="retain_speed_knn"
        if retain_speed
        else "retain_rate_knn"
        if gates["knn"]["passes"]
        else "fixed_marcel_only",
        reconciliation=reconciliation,
        pitch_sources=source,
        league_sources=league_sources,
        coverage=(
            "Future PA positive required for scoring, no minimum future PA or "
            "tracking for inclusion. Missing features use fixed. Per-player "
            "windows do not overlap within a horizon."
        ),
        uncertainty=(
            "Paired player bootstrap conditional on one test season; cutoff "
            "results check stability across dates. No inference about players "
            "with no future PA."
        ),
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    print(
        json.dumps(
            {
                k: result[k]
                for k in ("selected_weights", "gates", "recommendation", "reconciliation")
            },
            indent=2,
        )
    )


def run(cache, output, offline, sample_2024=False):
    pitch_cache = cache / "bat_speed_pitches"
    pitch_cache.mkdir(parents=True, exist_ok=True)
    client = PublicData(cache, offline)
    past = {y: season(client, y) for y in range(2021, 2025 if sample_2024 else 2026)}
    data, source, reconciliation = [], [], {}
    for y, start in ((2024, date(2024, 3, 20)), (2025, date(2025, 3, 18))):
        end = date(y, 9, 30)
        ranges = list(chunks(start, end))
        with ThreadPoolExecutor(max_workers=8) as pool:
            files = [
                item
                for group in pool.map(
                    lambda pair: download_complete(pair, pitch_cache, offline), ranges
                )
                for item in group
            ]
        source.extend(meta for _, meta in files)
        days = read_pitches(path for path, _ in files)
        api_pa = sum(sum(count) for count in past[y].values())
        savant_pa = sum(
            sum(c) for c in counts_between(days, start, end + timedelta(days=1)).values()
        )
        coverage = savant_pa / api_pa
        if not 0.995 <= coverage <= 1.005:
            raise ValueError(f"{y} Statcast PA coverage {coverage:.2%} vs MLB annual totals")
        reconciliation[y] = dict(
            savant_pa=int(savant_pa), mlb_pa=int(api_pa), ratio=float(coverage)
        )
        if sample_2024:
            sampled_experiment(days, past, client, output, reconciliation, source)
            return
        history = {k: season_details(client, k)[0] for k in range(y - 3, y)}
        league_babip = sum(int(sum(c[2:5])) for c in past[y - 1].values()) / sum(
            history[y - 1].values()
        )
        reconciliation[y]["prior_season_league_babip"] = league_babip
        data.extend(build_rows(days, y, past, (league_babip, history)))
        print(f"Built {y} rows; Statcast PA coverage {coverage:.2%}", flush=True)
    multi_season_experiment(data, source, list(client.sources.values()), reconciliation, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("data/customize/cache"))
    parser.add_argument(
        "--output", type=Path, default=Path("data/customize/generated/bat_speed_experiment.json")
    )
    parser.add_argument("--offline", action="store_true")
    parser.add_argument(
        "--sample-2024", action="store_true", help="Seeded BABIP-adjusted low-PA hitter case study"
    )
    options = parser.parse_args()
    run(options.cache, options.output, options.offline, options.sample_2024)
