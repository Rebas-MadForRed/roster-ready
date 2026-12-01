"""Backtest one source-to-target position pair from historical player snapshots."""

import argparse
import csv
import math


def evaluate(rows, first_test_year, ridge=1.0):
    """Each row forecasts one later target-position season for one player."""
    train, test = [], []
    seen = set()
    for row in rows:
        year = int(row["target_year"])
        key = row["player_id"], year
        if key in seen or int(row["history_through_year"]) >= year:
            raise ValueError("Rows require unique player-years and earlier history")
        seen.add(key)
        x, baseline, runs, innings = (
            float(row[k])
            for k in (
                "source_runs_per_1000",
                "baseline_runs_per_1000",
                "target_runs",
                "target_innings",
            )
        )
        if not all(map(math.isfinite, (x, baseline, runs, innings))) or innings <= 0:
            raise ValueError("Expected finite observations with positive target innings")
        observation = x, baseline, 1000 * runs / innings, innings / 1000
        (train if year < first_test_year else test).append(observation)
    if not train or not test or ridge <= 0:
        raise ValueError("Provide training and test observations and positive shrinkage")
    # Fit the incremental contribution of source-position performance.
    coefficient = sum(w * x * (y - b) for x, b, y, w in train) / (
        ridge + sum(w * x * x for x, b, y, w in train)
    )

    def rmse(slope):
        return math.sqrt(
            sum(w * (b + slope * x - y) ** 2 for x, b, y, w in test) / sum(r[3] for r in test)
        )

    return dict(
        training_rows=len(train),
        test_rows=len(test),
        coefficient=coefficient,
        baseline_rmse=rmse(0),
        transfer_rmse=rmse(coefficient),
    )


if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file", type=argparse.FileType("r", encoding="utf-8-sig"))
    parser.add_argument("--first-test-year", required=True, type=int)
    args = parser.parse_args()
    print(json.dumps(evaluate(csv.DictReader(args.csv_file), args.first_test_year), indent=2))
