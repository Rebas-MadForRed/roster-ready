"""Offline residual-KNN research scaffold. Never enables production rankings.

CSV or JSON rows require player_id, as_of, feature_through, era, feature_pa,
baseline_runs600, and FEATURES below. Rate levels and current-minus-reference deltas
use fractions, not percentages; levels are [0,1], deltas [-1,1]. `damage_rate`
must have one consistent definition across all rows (e.g. barrels / batted balls).
Provide positive feature_opportunities_chase/contact/damage to define each rate;
the delta's reference denominator must also be positive in
reference_opportunities_chase/contact/damage. Bat speed uses Statcast average bat
speed for competitive swings in mph, and its current-minus-reference change in mph.
Supply tracked swing counts in feature_opportunities_bat_speed and
reference_opportunities_bat_speed. Missing features fall back to fixed.

For horizon d in 7,14,90, label_end_d_exclusive must equal as_of + d days;
target_runs600_d and target_pa_d describe the subsequent calendar window.
Targets use the SAME league centering/event values as baseline_runs600.
Era should distinguish pre_abs from abs_2026; neighborhoods never cross eras.
2026 ABS can change chase/contact comparability, so matching era is necessary
but does not establish comparable measurement or causal skill changes.
"""

import argparse
import csv
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np

RATE_FEATURES = (
    "chase_rate",
    "contact_rate",
    "damage_rate",
    "chase_delta",
    "contact_delta",
    "damage_delta",
)
BAT_SPEED_FEATURES = ("bat_speed_mph", "bat_speed_delta_mph")
FEATURES = RATE_FEATURES + BAT_SPEED_FEATURES
EXPOSURES = tuple(
    f"{prefix}_opportunities_{skill}"
    for prefix in ("feature", "reference")
    for skill in ("chase", "contact", "damage", "bat_speed")
)
HORIZONS = (7, 14, 90)
EXPERIMENTAL_RESIDUAL_WEIGHT = 0.25


def number(value):
    if value is None or value == "":
        return None
    value = float(value)
    if not np.isfinite(value):
        raise ValueError("All supplied numeric values must be finite")
    return value


def validate(rows):
    validated, seen = [], set()
    for raw in rows:
        row = dict(raw)
        if not row.get("player_id") or not row.get("era"):
            raise ValueError("player_id and era are required")
        start = date.fromisoformat(row["as_of"])
        row["as_of"] = start.isoformat()
        if date.fromisoformat(row["feature_through"]) >= start:
            raise ValueError("Features must precede their own as_of")
        key = (row["player_id"], row["as_of"])
        if key in seen:
            raise ValueError("Duplicate player/as_of observation")
        seen.add(key)
        for name in ("baseline_runs600", "feature_pa", *FEATURES, *EXPOSURES):
            row[name] = number(row.get(name))
        if row["baseline_runs600"] is None:
            raise ValueError("Fixed baseline prediction is required")
        for name in ("feature_pa", *EXPOSURES):
            if row[name] is not None and (row[name] < 0 or row[name] != int(row[name])):
                raise ValueError("Exposures require nonnegative integer opportunities")
        for name in RATE_FEATURES:
            lower = -1 if name.endswith("delta") else 0
            if row[name] is not None and not lower <= row[name] <= 1:
                raise ValueError("Feature levels/deltas must use fractions in [0,1]/[-1,1]")
        speed, change = (row[key] for key in BAT_SPEED_FEATURES)
        if speed is not None and (speed <= 0 or (change is not None and speed - change <= 0)):
            raise ValueError("Current and implied reference bat speeds must be positive mph")
        for days in HORIZONS:
            end = row.get(f"label_end_{days}_exclusive")
            target, pa = f"target_runs600_{days}", f"target_pa_{days}"
            row[target], row[pa] = number(row.get(target)), number(row.get(pa))
            if row[pa] is not None and (row[pa] < 0 or row[pa] != int(row[pa])):
                raise ValueError("Label PA must be a nonnegative integer")
            if end is not None and end != "":
                if date.fromisoformat(end) != start + timedelta(days=days):
                    raise ValueError("Label end must equal as_of plus its full calendar horizon")
                row[f"label_end_{days}_exclusive"] = date.fromisoformat(end).isoformat()
            elif row[pa] is not None or row[target] is not None:
                raise ValueError("Supplied labels require their exclusive end date")
            if row[pa] and row[target] is None:
                raise ValueError("Positive label PA requires a realized rate")
        validated.append(row)
    return validated


def usable(row, min_feature_pa, min_tracked_swings=50):
    return (
        row["feature_pa"] is not None
        and row["feature_pa"] >= min_feature_pa
        and all(row[key] is not None for key in FEATURES)
        and all(row[key] is not None and row[key] > 0 for key in EXPOSURES)
        and all(
            row[f"{prefix}_opportunities_bat_speed"] >= min_tracked_swings
            for prefix in ("feature", "reference")
        )
    )


def training_rows(rows, test, min_feature_pa=50, min_tracked_swings=50):
    """Select fully observed past labels; retain one latest exemplar per player.

    One exemplar is stricter than removing only overlapping 90d intervals and
    prevents repeated monthly versions of one hitter dominating a neighborhood.
    """
    chosen = {}
    for row in rows:
        if (
            row["as_of"] >= test["as_of"]
            or row["era"] != test["era"]
            or not row.get("label_end_90_exclusive")
            or row["label_end_90_exclusive"] > test["as_of"]
            or not row["target_pa_90"]
            or not usable(row, min_feature_pa, min_tracked_swings)
        ):
            continue
        pid = row["player_id"]
        if pid not in chosen or row["as_of"] > chosen[pid]["as_of"]:
            chosen[pid] = row
    return sorted(chosen.values(), key=lambda r: (r["as_of"], r["player_id"]))


def predict(
    rows,
    test,
    k=5,
    min_feature_pa=50,
    *,
    min_tracked_swings=50,
    residual_weight=EXPERIMENTAL_RESIDUAL_WEIGHT,
    use_bat_speed=True,
):
    if not 0 <= residual_weight <= 1:
        raise ValueError("Residual weight must be in [0,1]")
    result = dict(
        prediction_runs600=test["baseline_runs600"],
        correction_runs600=0.0,
        raw_knn_residual_runs600=None,
        applied_residual_weight=0.0,
        fallback=True,
        neighbors=[],
        independent_player_support=0,
    )
    if not usable(test, min_feature_pa, min_tracked_swings):
        return dict(result, reason="missing_features_or_insufficient_opportunities")
    train = training_rows(rows, test, min_feature_pa, min_tracked_swings)
    if len(train) < k:
        return dict(result, reason="insufficient_independent_training_players")
    # Ablation keeps the same eligible players and only changes the distance.
    features = FEATURES if use_bat_speed else RATE_FEATURES
    matrix = np.array([[r[key] for key in features] for r in train])
    center, scale = matrix.mean(axis=0), matrix.std(axis=0)
    scale[scale < 1e-12] = 1.0
    vector = np.array([test[key] for key in features])
    distance = np.linalg.norm((matrix - vector) / scale, axis=1)
    nearest = np.argsort(distance, kind="stable")[:k]
    weight = 1 / np.maximum(distance[nearest], 1e-6)
    weight /= weight.sum()
    residuals = np.array([r["target_runs600_90"] - r["baseline_runs600"] for r in train])
    raw_residual = float(weight @ residuals[nearest])
    correction = residual_weight * raw_residual
    return dict(
        prediction_runs600=test["baseline_runs600"] + correction,
        correction_runs600=correction,
        fallback=False,
        reason="experimental_residual_knn",
        raw_knn_residual_runs600=raw_residual,
        applied_residual_weight=residual_weight,
        independent_player_support=k,
        training_feature_center=center.tolist(),
        training_feature_scale=scale.tolist(),
        neighbors=[
            dict(
                player_id=train[i]["player_id"],
                as_of=train[i]["as_of"],
                label_end_90_exclusive=train[i]["label_end_90_exclusive"],
                distance=float(distance[i]),
            )
            for i in nearest
        ],
    )


def walk_forward(
    raw_rows,
    k=5,
    min_feature_pa=50,
    *,
    min_tracked_swings=50,
    residual_weight=EXPERIMENTAL_RESIDUAL_WEIGHT,
):
    if any(type(x) is not int or x < 1 for x in (k, min_feature_pa, min_tracked_swings)):
        raise ValueError("k and minimum opportunities must be positive integers")
    if not 0 <= residual_weight <= 1:
        raise ValueError("Residual weight must be in [0,1]")
    rows = validate(raw_rows)
    predictions = []
    for r in rows:
        options = dict(min_tracked_swings=min_tracked_swings, residual_weight=residual_weight)
        prediction = predict(rows, r, k, min_feature_pa, **options)
        ablation = predict(rows, r, k, min_feature_pa, use_bat_speed=False, **options)
        predictions.append(
            dict(
                player_id=r["player_id"],
                as_of=r["as_of"],
                era=r["era"],
                fixed_runs600=r["baseline_runs600"],
                knn_without_bat_speed_runs600=ablation["prediction_runs600"],
                **prediction,
            )
        )
    # One scored row per player within nonoverlapping 90d test windows avoids
    # counting the same future opportunities in repeated monthly evaluations.
    scored, last_end = [], {}
    for i in sorted(range(len(rows)), key=lambda j: (rows[j]["as_of"], rows[j]["player_id"])):
        row = rows[i]
        if not row.get("label_end_90_exclusive") or row["as_of"] < last_end.get(
            row["player_id"], ""
        ):
            continue
        scored.append(i)
        last_end[row["player_id"]] = row["label_end_90_exclusive"]
    metrics = {}
    for days in HORIZONS:
        eligible = [i for i in scored if rows[i][f"target_pa_{days}"]]
        pa = sum(rows[i][f"target_pa_{days}"] for i in eligible)
        fixed = sum(
            rows[i][f"target_pa_{days}"]
            * abs(rows[i]["baseline_runs600"] - rows[i][f"target_runs600_{days}"])
            for i in eligible
        )
        knn = sum(
            rows[i][f"target_pa_{days}"]
            * abs(predictions[i]["prediction_runs600"] - rows[i][f"target_runs600_{days}"])
            for i in eligible
        )
        ablation = sum(
            rows[i][f"target_pa_{days}"]
            * abs(
                predictions[i]["knn_without_bat_speed_runs600"] - rows[i][f"target_runs600_{days}"]
            )
            for i in eligible
        )
        metrics[str(days)] = dict(
            total_pa=pa,
            evaluated_rows=len(eligible),
            cutoff_folds=len({rows[i]["as_of"] for i in eligible}),
            fixed_mae_runs600=fixed / pa if pa else None,
            knn_mae_runs600=knn / pa if pa else None,
            knn_without_bat_speed_mae_runs600=ablation / pa if pa else None,
            fallback_share=sum(predictions[i]["fallback"] for i in eligible) / len(eligible)
            if eligible
            else None,
        )
    # Explicit demonstration thresholds, not statistically calibrated acceptance.
    support = [p["independent_player_support"] for p in predictions if not p["fallback"]]
    candidate = (
        all(
            m["evaluated_rows"] >= 30
            and m["cutoff_folds"] >= 3
            and m["knn_mae_runs600"] < m["fixed_mae_runs600"]
            and m["fallback_share"] < 0.5
            for m in metrics.values()
        )
        and bool(support)
        and min(support) >= 5
    )
    return dict(
        status="no_data" if not rows else "experimental_only",
        deployment_enabled=False,
        candidate_for_further_validation=bool(candidate),
        metrics=metrics,
        predictions=predictions,
        scored_nonoverlapping_rows=len(scored),
        minimum_neighborhood_independent_support=min(support) if support else 0,
        assumptions=dict(
            k=k,
            minimum_feature_pa=min_feature_pa,
            minimum_tracked_swings_per_window=min_tracked_swings,
            experimental_residual_weight=residual_weight,
            gate_min_rows_each_horizon=30,
            gate_min_cutoff_folds=3,
            gate_max_fallback_share=0.5,
            gate_min_independent_neighborhood_players=5,
        ),
        limitations=[
            "No real KNN fit or accepted benefit is supplied with this scaffold.",
            "Gate thresholds are experimental assumptions; passing does not enable deployment.",
            "Training-only z scores put rate fractions and bat-speed mph on comparable scales.",
            "Bat-speed ablation uses identical rows, candidate pools and residual weight.",
            (
                "The default residual weight and swing minimum are experimental, "
                "pending tuning on earlier folds and confirmation on later data."
            ),
            (
                "One latest exemplar per player, completed 90d labels, matching eras, "
                "and nonoverlapping test windows reduce leakage/dependence."
            ),
            (
                "90d residual correction must improve PA-weighted held-out error on "
                "7, 14 AND 90 days; no hyperparameter search is performed."
            ),
            (
                "User must audit consistent chase/contact/damage definitions, "
                "reference windows, league centering, source timestamps and 2026 ABS "
                "comparability."
            ),
            (
                "Observational batting prediction does not validate substitution "
                "regret, defense, opportunity bias or causal skill changes."
            ),
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument(
        "--output", type=Path, default=Path("data/customize/generated/residual_knn_evaluation.json")
    )
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--min-feature-pa", type=int, default=50)
    parser.add_argument("--min-tracked-swings", type=int, default=50)
    parser.add_argument("--residual-weight", type=float, default=EXPERIMENTAL_RESIDUAL_WEIGHT)
    args = parser.parse_args()
    text = args.input.read_text(encoding="utf-8-sig")
    rows = (
        json.loads(text)
        if args.input.suffix.lower() == ".json"
        else list(csv.DictReader(text.splitlines()))
    )
    report = walk_forward(
        rows,
        args.k,
        args.min_feature_pa,
        min_tracked_swings=args.min_tracked_swings,
        residual_weight=args.residual_weight,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "status",
                    "deployment_enabled",
                    "candidate_for_further_validation",
                    "metrics",
                )
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
