"""Fit fixed Marcel once, then compare the three Yankees absence scenarios."""

import argparse
import json
from pathlib import Path

from roster_ready.decision_model import project, simulate


def run(draws=1200):
    directory = Path("data/customize/generated")
    snapshot = json.loads((directory / "yankees_20250701.json").read_text(encoding="utf-8"))
    projection = project(snapshot, draws=draws)
    for name in ("short", "long", "return"):
        saved = directory / f"{name}_scenario.json"
        template = Path("data/customize/scenarios") / saved.name
        scenario = json.loads((saved if saved.exists() else template).read_text(encoding="utf-8"))
        report = simulate(snapshot, scenario, projection=projection)
        (directory / f"{name}_fixed_report.json").write_text(
            json.dumps(report, indent=2, allow_nan=False), encoding="utf-8"
        )
        print(
            json.dumps(
                dict(
                    scenario=name,
                    verdict=report["verdict"],
                    delta=report["difference_from_baseline"],
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draws", type=int, default=1200)
    run(parser.parse_args().draws)
