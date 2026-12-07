"""Pregame position-player planning with paired uncertainty and exact constraints.

Scores are approximate batting + fielding runs, not calibrated win probabilities.
"""

import argparse
import hashlib
import json
from datetime import date
from math import isclose
from pathlib import Path

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from roster_ready.marcel import DEFAULT_WEIGHTS, VALUES, fixed_preseason, fixed_update


def snapshot_fingerprint(snapshot):
    return hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def finite(value, minimum=None):
    value = float(value)
    if not np.isfinite(value) or (minimum is not None and value < minimum):
        raise ValueError("Invalid numeric scenario setting")
    return value


def counts(value, shape):
    a = np.asarray(value)
    if a.shape != shape or not np.issubdtype(a.dtype, np.integer) or (a < 0).any():
        raise ValueError(f"Expected nonnegative integer event counts of shape {shape}")
    return a


def project(snapshot, draws=1200, seed=17, *, explain=False):
    if type(draws) is not int or draws < 20:
        raise ValueError("At least 20 uncertainty draws are required")
    cutoff = date.fromisoformat(snapshot["as_of"])
    players = snapshot["players"]
    ids = [p["id"] for p in players]
    if (
        len(ids) != len(set(ids))
        or not ids
        or any(not isinstance(pid, str) or not pid for pid in ids)
    ):
        raise ValueError("Player IDs must be unique and nonempty")
    for p in players:
        if date.fromisoformat(p["through"]) >= cutoff:
            raise ValueError("Player data leaks beyond decision cutoff")
    history = counts([p["history"] for p in players], (len(players), 3, 6))
    current = counts([p["current"] for p in players], (len(players), 6))
    for i, p in enumerate(players):
        if "current_game_logs" in p:
            logs = p["current_game_logs"]
            if any(date.fromisoformat(row["date"]) >= cutoff for row in logs) or len(
                {row["game_pk"] for row in logs}
            ) != len(logs):
                raise ValueError("Current game logs leak beyond cutoff or duplicate a game")
            total = np.zeros(6, dtype=int)
            for row in logs:
                total += counts(row["counts"], (6,))
            if not np.array_equal(total, current[i]):
                raise ValueError("Current counts do not reconcile to pre-cutoff game logs")
    league = np.asarray(snapshot["league"], dtype=float)
    if (
        league.shape != (6,)
        or not np.isfinite(league).all()
        or (league <= 0).any()
        or not np.isclose(league.sum(), 1)
    ):
        raise ValueError("Invalid league probabilities")
    rng = np.random.default_rng(seed)
    settings = snapshot.get("model_settings", {})
    strength = finite(settings.get("update_prior_pa", 240), 1e-10)
    league_prior = finite(settings.get("league_prior_pa", 240), 1e-10)
    defense_prior = finite(settings.get("defense_prior_innings", 400), 1e-10)
    defense_scale = finite(settings.get("defense_sd_runs_per_1000", 10), 0) / 1000
    weights = np.asarray(settings.get("season_weights", DEFAULT_WEIGHTS), dtype=float)
    values = np.asarray(settings.get("event_values", VALUES), dtype=float)
    if (
        weights.shape != (3,)
        or not np.isfinite(weights).all()
        or (weights < 0).any()
        or not weights.any()
        or values.shape != (6,)
        or not np.isfinite(values).all()
    ):
        raise ValueError("Invalid season weights or event values")
    fixed = fixed_preseason(history, league, league_prior, weights)
    alpha, mean = fixed_update(fixed, current, strength)
    post = rng.gamma(alpha, size=(draws, *alpha.shape))
    post /= post.sum(axis=-1, keepdims=True)
    diagnostics = dict(
        method="fixed",
        current_update_prior_pa=strength,
        league_prior_pa=league_prior,
        calibrated=False,
        knn_enabled=False,
        snapshot_sha256=snapshot_fingerprint(snapshot),
        posterior_draws=draws,
        defense_prior_innings=defense_prior,
        defense_sd_runs_per_1000=defense_scale * 1000,
        season_weights=weights.tolist(),
        event_values=values.tolist(),
    )
    batting, fielding, evidence = {}, {}, {}
    for i, p in enumerate(players):
        batting[p["id"]] = (post[:, i] - league) @ values
        evidence[p["id"]] = dict(
            name=p["name"],
            history_pa=int(history[i].sum()),
            current_pa=int(current[i].sum()),
            current_data_weight=float(current[i].sum() / (strength + current[i].sum())),
            batting_runs_per_600=float((mean[i] - league) @ values * 600),
            batting_interval90_per_600=(np.quantile(batting[p["id"]], [0.05, 0.95]) * 600).tolist(),
            defense={},
        )
        if explain:
            evidence[p["id"]]["batting_event_runs_per_pa"] = ((mean[i] - league) * values).tolist()
        for pos in snapshot["positions"]:
            if pos not in p["eligible"]:
                continue
            total, exposure, raw_exposure = 0.0, 0.0, 0.0
            components = None
            for row in p["fielding"].get(pos, []):
                through = date.fromisoformat(row["through"])
                if through >= cutoff or row.get("metric") != "FRV":
                    raise ValueError("Defense must be pre-cutoff FRV, never mixed with OAA/DRS")
                inn, run = finite(row["innings"], 0), finite(row["runs"])
                if inn == 0 and run != 0:
                    raise ValueError("Defensive runs require exposure")
                weight = max(0.0, 1 - 0.2 * max(0, cutoff.year - through.year - 1))
                total += weight * run
                exposure += weight * inn
                raw_exposure += inn
                if explain and pos != "DH" and weight and inn:
                    supplied = {}
                    if "components" in row:
                        supplied = row["components"]
                        if not isinstance(supplied, dict) or any(
                            not isinstance(name, str) or not name.strip() for name in supplied
                        ):
                            raise ValueError("Fielding components require nonempty stat names")
                        supplied = {name: finite(value) for name, value in supplied.items()}
                        if not isclose(sum(supplied.values()), run, rel_tol=0, abs_tol=1e-6):
                            raise ValueError(
                                f"Fielding components must sum to FRV: {p['id']} at {pos}"
                            )
                    if components is None:
                        components = {name: weight * value for name, value in supplied.items()}
                    else:
                        # A missing measurement must never count as a zero-run observation.
                        components = {
                            name: value + weight * supplied[name]
                            for name, value in components.items()
                            if name in supplied
                        }
            # Normal rate prior: SD=10 runs/1000 innings, prior exposure=400.
            # Both are sensitivity assumptions pending position-specific calibration.
            mean_def = total / (defense_prior + exposure) if pos != "DH" else 0.0
            sd_def = (
                defense_scale * np.sqrt(defense_prior / (defense_prior + exposure))
                if pos != "DH"
                else 0.0
            )
            fielding[p["id"], pos] = rng.normal(mean_def, sd_def, draws)
            evidence[p["id"]]["defense"][pos] = dict(
                mean_per_1000=mean_def * 1000,
                sd_per_1000=sd_def * 1000,
                observed_innings=raw_exposure,
                status="not_applicable"
                if pos == "DH"
                else "observed_FRV"
                if exposure
                else "prior_only",
            )
            if components:
                evidence[p["id"]]["defense"][pos]["component_runs_per_inning"] = {
                    name: value / (defense_prior + exposure) for name, value in components.items()
                }
    return dict(batting=batting, fielding=fielding, evidence=evidence, diagnostics=diagnostics)


class InfeasiblePlan(ValueError):
    """The requested assignments have no feasible solution."""


class SolverFailure(RuntimeError):
    """The solver failed to prove an optimum (not proof of infeasibility)."""


def validate_scenario(snapshot, scenario, force_first=None, *, require_baseline=True):
    """Validate all references, including rules outside a shortened horizon."""
    all_games, positions = snapshot["games"], snapshot["positions"]
    limit = scenario.get("game_limit", len(all_games))
    if type(limit) is not int or not 1 <= limit <= len(all_games):
        raise ValueError("game_limit must be an integer within the scheduled horizon")
    if (
        not positions
        or len(set(positions)) != len(positions)
        or not set(positions) <= set("C 1B 2B 3B SS LF CF RF DH".split())
    ):
        raise ValueError("Invalid modeled positions")
    days = [date.fromisoformat(g["date"]) for g in all_games]
    cutoff = date.fromisoformat(snapshot["as_of"])
    game_ids = [g["id"] for g in all_games]
    if (
        days != sorted(days)
        or days[0] < cutoff
        or len(set(game_ids)) != len(game_ids)
        or any(not isinstance(gid, str) or not gid for gid in game_ids)
    ):
        raise ValueError("Games must be ordered, dated on/after cutoff, and uniquely identified")
    players = {p["id"]: p for p in snapshot["players"]}
    if len(players) != len(snapshot["players"]):
        raise ValueError("Player IDs must be unique")
    referenced = set()
    for key in ("unavailable", "fixed_elsewhere"):
        referenced.update(scenario.get(key, []))
    for key in ("max_starts", "available_from", "prior_starts"):
        referenced.update(scenario.get(key, {}))
    for key, mapping in (
        ("baseline", scenario.get("baseline", {})),
        ("locked", scenario.get("locked", {})),
        ("force_first", force_first or {}),
    ):
        if set(mapping) - set(positions):
            raise ValueError(f"Unknown positions in {key}")
        referenced.update(mapping.values())
        if len(set(mapping.values())) != len(mapping):
            raise ValueError(f"A player cannot occupy multiple {key} positions")
        for pos, pid in mapping.items():
            if pid in players and pos not in players[pid]["eligible"]:
                raise ValueError(f"Ineligible {key} assignment: {pid} at {pos}")
    if (require_baseline or "baseline" in scenario) and set(scenario.get("baseline", {})) != set(
        positions
    ):
        raise ValueError("Supply one distinct baseline player for every modeled position")
    by_game = scenario.get("unavailable_by_game", {})
    if set(by_game) - set(game_ids):
        raise ValueError("Unknown game IDs in unavailable_by_game")
    for unavailable in by_game.values():
        referenced.update(unavailable)
    if referenced - set(players):
        raise ValueError(f"Unknown scenario players: {referenced - set(players)}")
    for value in scenario.get("available_from", {}).values():
        date.fromisoformat(value)
    for recent in scenario.get("prior_starts", {}).values():
        if any(date.fromisoformat(value) >= cutoff for value in recent):
            raise ValueError("Prior starts must precede decision date")
    for rule in scenario.get("max_starts", {}).values():
        window, maximum = rule.get("days"), rule.get("starts")
        if type(window) is not int or window < 1 or type(maximum) is not int or maximum < 0:
            raise ValueError("Rest budgets require integer days >=1 and starts >=0")
    finite(scenario.get("pa_per_start", 4), 0)
    finite(scenario.get("innings_per_start", 9), 0)
    return all_games[:limit]


def optimize(snapshot, scenario, projection, baseline=False, force_first=None):
    """Exact integer assignment, with rolling calendar rest budgets across games."""
    games = validate_scenario(snapshot, scenario, force_first, require_baseline=baseline)
    players = {p["id"]: p for p in snapshot["players"]}
    positions = snapshot["positions"]
    days = [date.fromisoformat(g["date"]) for g in games]
    pa, inn = (
        finite(scenario.get("pa_per_start", 4), 0),
        finite(scenario.get("innings_per_start", 9), 0),
    )
    unavailable = set(scenario.get("unavailable", [])) | set(scenario.get("fixed_elsewhere", []))
    variables, scores = [], []
    for g, game in enumerate(games):
        blocked = unavailable | set(scenario.get("unavailable_by_game", {}).get(game["id"], []))
        for pos in positions:
            for pid, p in players.items():
                if pid in blocked or pos not in p["eligible"]:
                    continue
                if days[g] < date.fromisoformat(
                    scenario.get("available_from", {}).get(pid, snapshot["as_of"])
                ):
                    continue
                if force_first and g == 0 and pos in force_first and pid != force_first[pos]:
                    continue
                if pos in scenario.get("locked", {}) and pid != scenario["locked"][pos]:
                    continue
                e = projection["evidence"][pid]
                score = (
                    e["batting_runs_per_600"] / 600 * pa
                    + e["defense"][pos]["mean_per_1000"] / 1000 * inn
                )
                variables.append((g, pos, pid))
                scores.append(score)
    if not variables:
        raise InfeasiblePlan("No feasible assignments")
    constraints = []
    for g in range(len(games)):
        for pos in positions:
            constraints.append(([i for i, v in enumerate(variables) if v[:2] == (g, pos)], 1, 1))
        for pid in players:
            constraints.append(
                ([i for i, v in enumerate(variables) if v[0] == g and v[2] == pid], 0, 1)
            )
    for pid, rule in scenario.get("max_starts", {}).items():
        window, maximum = rule["days"], rule["starts"]
        for day in sorted(set(days)):
            indices = [
                i
                for i, (g, _, p) in enumerate(variables)
                if p == pid and 0 <= (day - days[g]).days < window
            ]
            # Optional starts before the cutoff consume the initial rest budget.
            recent = scenario.get("prior_starts", {}).get(pid, [])
            used = sum(0 <= (day - date.fromisoformat(d)).days < window for d in recent)
            # Prior usage above a new coach budget precludes new starts until
            # those starts age out, without making the past itself infeasible.
            constraints.append((indices, 0, max(0, maximum - used)))
    matrix = lil_matrix((len(constraints), len(variables)))
    for row, (indices, _, _) in enumerate(constraints):
        matrix[row, indices] = 1
    scores = np.asarray(scores)
    costs = -scores.copy()
    if baseline:
        penalty = 2 * np.abs(scores).sum() + 1
        costs += [penalty * (scenario["baseline"][pos] != pid) for _, pos, pid in variables]
    result = milp(
        costs,
        integrality=np.ones(len(variables)),
        bounds=Bounds(0, 1),
        constraints=LinearConstraint(
            matrix.tocsr(), [c[1] for c in constraints], [c[2] for c in constraints]
        ),
        options={"time_limit": 30, "mip_rel_gap": 0.0},
    )
    if not result.success:
        if result.status == 2:
            raise InfeasiblePlan(f"No feasible plan: {result.message}")
        raise SolverFailure(f"No proven optimal plan: {result.message}")
    chosen = [v for v, x in zip(variables, result.x, strict=True) if x > 0.5]
    return score_assignments(chosen, games, projection, pa, inn)


def score_assignments(chosen, games, projection, pa, inn):
    """Score assignments already validated by the solver or replay source."""
    assignments = [
        dict(game_id=g["id"], date=g["date"], lineup={pos: pid for j, pos, pid in chosen if j == i})
        for i, g in enumerate(games)
    ]
    bat_draws = np.zeros(len(next(iter(projection["batting"].values()))))
    def_draws = bat_draws.copy()
    bat_mean = def_mean = 0.0
    for _, pos, pid in chosen:
        bat_draws += projection["batting"][pid] * pa
        def_draws += projection["fielding"][pid, pos] * inn
        bat_mean += projection["evidence"][pid]["batting_runs_per_600"] / 600 * pa
        def_mean += projection["evidence"][pid]["defense"][pos]["mean_per_1000"] / 1000 * inn
    # Center paired draws on exact means where available.
    total = bat_draws + def_draws
    total += bat_mean + def_mean - total.mean()
    return dict(
        schedule=assignments,
        batting_runs=bat_mean,
        fielding_runs=def_mean,
        expected_runs=bat_mean + def_mean,
        draws=total,
    )


def compare(plan, reference):
    delta = plan["draws"] - reference["draws"]
    return dict(
        batting_runs=plan["batting_runs"] - reference["batting_runs"],
        fielding_runs=plan["fielding_runs"] - reference["fielding_runs"],
        expected_runs=plan["expected_runs"] - reference["expected_runs"],
        interval90=np.quantile(delta, [0.05, 0.95]).tolist(),
        probability_better=float(np.mean(delta > 1e-12)),
        probability_tied=float(np.mean(np.isclose(delta, 0, atol=1e-12))),
    )


def first_game_alternatives(snapshot, scenario, projection, best):
    for pos in snapshot["positions"]:
        for player in snapshot["players"]:
            pid = player["id"]
            if pos not in player["eligible"] or best["schedule"][0]["lineup"][pos] == pid:
                continue
            try:
                plan = optimize(snapshot, scenario, projection, force_first={pos: pid})
            except InfeasiblePlan:
                continue
            yield pos, pid, plan


def simulate(snapshot, scenario, draws=1200, seed=17, projection=None):
    validate_scenario(snapshot, scenario)
    if projection is None:
        projection = project(snapshot, draws, seed)
    elif (
        projection["diagnostics"]["method"] != "fixed"
        or projection["diagnostics"].get("snapshot_sha256") != snapshot_fingerprint(snapshot)
        or set(projection["evidence"]) != {p["id"] for p in snapshot["players"]}
    ):
        raise ValueError("Supplied projection does not match method and player cohort")
    best = optimize(snapshot, scenario, projection)
    reference = optimize(snapshot, scenario, projection, baseline=True)
    difference = compare(best, reference)
    alternatives = [
        dict(first_game_position=pos, player=pid, difference_from_best=compare(plan, best))
        for pos, pid, plan in first_game_alternatives(snapshot, scenario, projection, best)
    ]
    selected = {
        (pid, pos)
        for plan in (best, reference)
        for g in plan["schedule"]
        for pos, pid in g["lineup"].items()
    }
    changed = {
        (pid, pos)
        for g, r in zip(best["schedule"], reference["schedule"], strict=True)
        for pos in snapshot["positions"]
        if g["lineup"][pos] != r["lineup"][pos]
        for pid in (g["lineup"][pos], r["lineup"][pos])
    }
    missing = [
        dict(player=pid, position=pos, affects_comparison=(pid, pos) in changed)
        for pid, pos in sorted(selected)
        if projection["evidence"][pid]["defense"][pos]["status"] == "prior_only"
    ]
    change = any(
        g["lineup"] != r["lineup"]
        for g, r in zip(best["schedule"], reference["schedule"], strict=True)
    )
    verdict = (
        "Same plan as baseline"
        if not change
        else "Tentative model preference; missing defensive measurements"
        if any(m["affects_comparison"] for m in missing)
        else "Close call; interval includes zero"
        if difference["interval90"][0] <= 0
        else "Model preference; calibration still required"
    )
    return dict(
        as_of=snapshot["as_of"],
        scenario=scenario.get("name", "Coach scenario"),
        method="fixed",
        games=len(best["schedule"]),
        verdict=verdict,
        optimized={k: v for k, v in best.items() if k != "draws"},
        baseline={k: v for k, v in reference.items() if k != "draws"},
        difference_from_baseline=difference,
        first_game_alternatives=alternatives,
        player_evidence=projection["evidence"],
        diagnostics=projection["diagnostics"],
        missing_defense=missing,
        warnings=snapshot.get("warnings", [])
        + [
            (
                "Intervals describe uncertain expected contribution, not realized "
                "game outcomes or win probability."
            ),
            (
                "Rest budgets and return dates are scenario assumptions; no medical "
                "readiness is inferred."
            ),
            "Forecasts stay frozen through this plan; rerun with a new as-of snapshot to replan.",
            (
                "No age, park, platoon, baserunning, development, call-up or in-game "
                "tactical effects are fitted."
            ),
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--draws", type=int, default=1200)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--output", type=Path, default=Path("decision_report.json"))
    args = parser.parse_args()
    report = simulate(
        json.loads(args.snapshot.read_text(encoding="utf-8")),
        json.loads(args.scenario.read_text(encoding="utf-8")),
        args.draws,
        args.seed,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(
        json.dumps(
            {
                k: report[k]
                for k in ("scenario", "method", "games", "verdict", "difference_from_baseline")
            },
            indent=2,
        )
    )
