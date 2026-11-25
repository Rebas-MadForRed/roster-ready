"""Generate an offline, self-contained interactive lineup dashboard."""

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from lineup import rank_lineups
from marcel import VALUES, fit, synthetic

ROOT = Path(__file__).resolve().parent


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def scenario(title, snapshot, description, samples=None, players=None, weights=None):
    start = date.fromisoformat(snapshot["as_of"])
    horizon = (date.fromisoformat(snapshot["end"]) - start).days + 1
    means = None if samples is None else dict(zip(players, samples.mean(axis=0)))
    windows = []
    for day in range(horizon):
        window = dict(snapshot, end=(start + timedelta(days=day)).isoformat())
        result = rank_lineups(window, batting_rates=means)
        if samples is not None:
            reference = set(result["baseline"]["lineup"].values())
            for plan in result["ranked"]:
                assigned = set(plan["lineup"].values())
                changes = np.array([int(p in assigned) - int(p in reference) for p in players])
                delta = ((samples @ changes) * result["games"] * snapshot["pa_per_start"]
                         + plan["change_from_baseline"]["fielding_runs"])
                plan["interval"] = np.quantile(delta, [.05, .95]).tolist()
                plan["probability"] = float(np.mean(delta > 0))
        windows.append(result)
    return dict(title=title, description=description, windows=windows, weights=weights,
                start=start.isoformat(), absent=snapshot["unavailable"])


def build(seed=42):
    original = read("example.json")
    demo = read("example.json")
    names = ["Eli Reed", "Noah Lin", "Miles Chen", "Leo Park"]
    rename = dict(zip([p["id"] for p in demo["players"]], names))
    for p in demo["players"]:
        p["id"] = rename[p["id"]]
    demo["baseline"] = {k: rename[v] for k, v in demo["baseline"].items()}
    demo["unavailable"] = names[:1]
    start = date(2026, 4, 1)
    demo.update(as_of=start.isoformat(), end=(start + timedelta(days=13)).isoformat(),
                game_dates=[(start + timedelta(days=d)).isoformat() for d in range(14)
                            if d not in (4, 11)])
    for p in demo["players"]:
        for history in p["fielding"].values():
            for row in history:
                row["through"] = "2025-10-01"
    x, target, future = synthetic(seed, [[480, 410, 390], [170, 60, 40], [65, 15, 0]])
    chains = [fit(x, target, future, seed+i) for i in (1, 2, 3, 4)]
    rates, league, weights = [np.concatenate(v) for v in zip(*chains)]
    samples = (rates - league[:, None]) @ VALUES
    model = scenario("Infield reshuffle", demo, "Synthetic roster · Bayesian Marcel",
                     samples, names[1:], weights.mean(axis=0).tolist())
    model["players"] = [dict(name=name, pa=counts.sum(axis=1).tolist(),
                             runs=float(draws.mean()*600),
                             interval=(600*np.quantile(draws, [.05,.95])).tolist())
                        for name, counts, draws in zip(names[1:], future, samples.T)]
    return [model, scenario("Turner paternity leave", read("phillies_20230905.json"),
                            "Philadelphia · Historical baseline using 2022 statistics"),
            scenario("Original lineup test", original, "Synthetic roster · Original baseline")]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=ROOT / "lineup_dashboard.html")
    args = parser.parse_args()
    payload = json.dumps(build(args.seed), allow_nan=False).replace("<", "\\u003c")
    page = (ROOT / "dashboard_template.html").read_text(encoding="utf-8")
    args.output.write_text(page.replace("__SCENARIOS__", payload), encoding="utf-8")
