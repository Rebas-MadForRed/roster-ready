"""Fit once per model, then compare short, long and return-date scenarios."""
import argparse
import json
from pathlib import Path

from decision_model import project, simulate


def run(draws=1200, warmup=500):
    directory = Path("data")
    snapshot = json.loads((directory / "yankees_20250701.json").read_text(encoding="utf-8"))
    for method in ("fixed", "bayesian"):
        projection = project(snapshot, method=method, draws=draws, warmup=warmup)
        for name in ("short", "long", "return"):
            scenario = json.loads((directory / f"{name}_scenario.json").read_text(encoding="utf-8"))
            report = simulate(snapshot, scenario, method=method, projection=projection)
            (directory / f"{name}_{method}_report.json").write_text(
                json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
            print(json.dumps(dict(scenario=name, method=method, verdict=report["verdict"],
                                  delta=report["difference_from_baseline"],
                                  diagnostics=report["diagnostics"])), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draws", type=int, default=1200)
    parser.add_argument("--warmup", type=int, default=500)
    args = parser.parse_args()
    run(args.draws, args.warmup)
