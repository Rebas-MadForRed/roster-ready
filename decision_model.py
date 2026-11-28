"""Pregame position-player planning with paired uncertainty and exact constraints.

Scores are approximate batting + fielding runs, not calibrated win probabilities.
"""
import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix
from scipy.special import gammaln, logsumexp

from marcel import VALUES, fit


def snapshot_fingerprint(snapshot):
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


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


def _mixture_update(preseason, current, strength, rng, draws=None):
    """Exact mixture weighting, followed by conditional Dirichlet sampling.

    Each preseason sample defines Dirichlet(strength * sample). The new counts
    update BOTH mixture weights and component posteriors. Reusing the complete
    cumulative count vector always starts from preseason, avoiding double counts.
    """
    preseason, current = np.asarray(preseason), np.asarray(current)
    if (preseason.ndim not in (2, 3) or current.shape != preseason.shape[1:]
            or not len(preseason) or not np.isfinite(preseason).all()
            or (preseason <= 0).any() or not np.allclose(preseason.sum(axis=-1), 1)):
        raise ValueError("Invalid joint preseason mixture")
    counts(current, preseason.shape[1:])
    strength = finite(strength, 1e-10)
    alpha = np.maximum(strength * preseason, 1e-10)
    evidence = ((gammaln(alpha + current) - gammaln(alpha)).sum(axis=-1)
                + gammaln(alpha.sum(axis=-1))
                - gammaln(alpha.sum(axis=-1) + current.sum(axis=-1)))
    # One component is a JOINT population/season-weight draw. Conditioning each
    # player with an independent component index would erase shared uncertainty.
    if evidence.ndim == 2:
        evidence = evidence.sum(axis=1)
    weights = np.exp(evidence - logsumexp(evidence))
    indices = rng.choice(len(alpha), len(alpha) if draws is None else draws, p=weights)
    sampled = rng.gamma(alpha[indices] + current)
    conditional = (alpha + current) / (alpha.sum(axis=-1, keepdims=True) + current.sum(axis=-1, keepdims=True))
    mean = np.einsum("s,s...->...", weights, conditional)
    return sampled / sampled.sum(axis=-1, keepdims=True), float(1 / (weights @ weights)), mean


def update_mixture(preseason, current, strength, rng):
    """Update a player or joint player ensemble without breaking paired draws."""
    post, ess, _ = _mixture_update(preseason, current, strength, rng)
    return post, ess


def project(snapshot, method="fixed", draws=1200, seed=17, warmup=500):
    if (method not in ("fixed", "bayesian") or type(draws) is not int or draws < 20
            or type(warmup) is not int or warmup < 0):
        raise ValueError("Unknown method or too few posterior draws")
    cutoff = date.fromisoformat(snapshot["as_of"])
    players = snapshot["players"]
    ids = [p["id"] for p in players]
    if len(ids) != len(set(ids)) or not ids or any(not isinstance(pid, str) or not pid for pid in ids):
        raise ValueError("Player IDs must be unique and nonempty")
    for p in players:
        if date.fromisoformat(p["through"]) >= cutoff:
            raise ValueError("Player data leaks beyond decision cutoff")
    history = counts([p["history"] for p in players], (len(players), 3, 6))
    current = counts([p["current"] for p in players], (len(players), 6))
    for i, p in enumerate(players):
        if "current_game_logs" in p:
            logs = p["current_game_logs"]
            if (any(date.fromisoformat(row["date"]) >= cutoff for row in logs)
                    or len({row["game_pk"] for row in logs}) != len(logs)):
                raise ValueError("Current game logs leak beyond cutoff or duplicate a game")
            total = np.zeros(6, dtype=int)
            for row in logs:
                total += counts(row["counts"], (6,))
            if not np.array_equal(total, current[i]):
                raise ValueError("Current counts do not reconcile to pre-cutoff game logs")
    league = np.asarray(snapshot["league"], dtype=float)
    if league.shape != (6,) or not np.isfinite(league).all() or (league <= 0).any() or not np.isclose(league.sum(), 1):
        raise ValueError("Invalid league probabilities")
    rng = np.random.default_rng(seed)
    # Auditable assumptions retained from the earlier prototype; not calibrated.
    strength = 240.0
    diagnostics = {"method": method, "current_update_prior_pa": strength,
                   "calibrated": False, "knn_enabled": False,
                   "snapshot_sha256": snapshot_fingerprint(snapshot)}
    weighted = np.einsum("k,ike->ie", [1., .8, .6], history) + strength * league
    fixed = weighted / weighted.sum(axis=-1, keepdims=True)
    if method == "bayesian":
        training = snapshot["training"]
        if date.fromisoformat(training["through"]) >= cutoff:
            raise ValueError("Training labels leak beyond decision cutoff")
        if set(training["ids"]) & set(ids):
            raise ValueError("Training and forecast cohorts overlap")
        if not training["ids"] or len(training["ids"]) != len(set(training["ids"])):
            raise ValueError("Training IDs must be unique and nonempty")
        counts(training["x"], (len(training["ids"]), 3, 6))
        counts(training["targets"], (len(training["ids"]), 6))
        retained = max(20, (draws + 3) // 4)
        chains = [fit(training["x"], training["targets"], history,
                      seed=seed + 100 * c, warmup=warmup, draws=retained,
                      population_center=league) for c in range(4)]
        preseason = np.concatenate([c[0] for c in chains])
        weights = np.stack([c[2] for c in chains])
        # Basic between-chain diagnostic, explicitly not rank-normalized R-hat.
        within = weights.var(axis=1, ddof=1).mean(axis=0)
        between = retained * weights.mean(axis=1).var(axis=0, ddof=1)
        rhat = np.sqrt(np.divide(((retained - 1) / retained * within + between / retained),
                                within, out=np.full(3, np.inf), where=within > 0))
        diagnostics.update(season_weights=weights.mean(axis=(0, 1)).tolist(),
                           basic_weight_rhat=[float(r) if np.isfinite(r) else None for r in rhat],
                           convergence_warning=bool((rhat > 1.05).any()),
                           posterior_note="Experimental hierarchical mixture; basic weight R-hat alone cannot certify convergence.")
    else:
        preseason = np.broadcast_to(fixed, (draws, len(players), 6))
        diagnostics["posterior_note"] = "Fixed Marcel-inspired mean with conditional Dirichlet uncertainty; no fitted age correction."
    post, ess, post_mean = _mixture_update(preseason, current, strength, rng, draws=draws)
    diagnostics.update(posterior_draws=draws, mixture_components=len(preseason),
                       joint_mixture_effective_samples=ess,
                       mixture_degeneracy_warning=bool(method == "bayesian" and ess < max(20, .1 * len(preseason))))
    if diagnostics["mixture_degeneracy_warning"]:
        diagnostics["mixture_warning"] = ("Joint importance update has few effective preseason components; "
            "intervals and ranking may be unstable. More posterior draws or joint refitting are required.")
    batting, fielding, evidence = {}, {}, {}
    for i, p in enumerate(players):
        batting[p["id"]] = (post[:, i] - league) @ VALUES
        # Fixed means are analytic; Monte Carlo uncertainty never decides rankings.
        mean = ((strength * fixed[i] + current[i]) / (strength + current[i].sum()) - league) @ VALUES
        if method == "bayesian":
            mean = (post_mean[i] - league) @ VALUES
        evidence[p["id"]] = dict(name=p["name"], history_pa=int(history[i].sum()),
                                  current_pa=int(current[i].sum()),
                                  current_data_weight=float(current[i].sum() / (strength + current[i].sum())),
                                  batting_runs_per_600=float(mean * 600),
                                  batting_interval90_per_600=(np.quantile(batting[p["id"]], [.05, .95]) * 600).tolist(),
                                  mixture_effective_samples=ess, defense={})
        for pos in snapshot["positions"]:
            if pos not in p["eligible"]:
                continue
            total, exposure, raw_exposure = 0., 0., 0.
            for row in p["fielding"].get(pos, []):
                through = date.fromisoformat(row["through"])
                if through >= cutoff or row.get("metric") != "FRV":
                    raise ValueError("Defense must be pre-cutoff FRV, never mixed with OAA/DRS")
                inn, run = finite(row["innings"], 0), finite(row["runs"])
                if inn == 0 and run != 0:
                    raise ValueError("Defensive runs require exposure")
                weight = max(0., 1 - .2 * max(0, cutoff.year - through.year - 1))
                total += weight * run
                exposure += weight * inn
                raw_exposure += inn
            # Normal rate prior: SD=10 runs/1000 innings, prior exposure=400.
            # Both are sensitivity assumptions pending position-specific calibration.
            mean_def = total / (400 + exposure) if pos != "DH" else 0.
            sd_def = .01 * np.sqrt(400 / (400 + exposure)) if pos != "DH" else 0.
            fielding[p["id"], pos] = rng.normal(mean_def, sd_def, draws)
            evidence[p["id"]]["defense"][pos] = dict(mean_per_1000=mean_def * 1000,
                sd_per_1000=sd_def * 1000, observed_innings=raw_exposure,
                status="not_applicable" if pos == "DH" else "observed_FRV" if exposure else "prior_only")
    return dict(batting=batting, fielding=fielding, evidence=evidence, diagnostics=diagnostics)


class InfeasiblePlan(ValueError):
    """The requested assignments have no feasible solution."""


class SolverFailure(RuntimeError):
    """The solver failed to prove an optimum (not proof of infeasibility)."""


def validate_scenario(snapshot, scenario, force_first=None):
    """Validate all references, including rules outside a shortened horizon."""
    all_games, positions = snapshot["games"], snapshot["positions"]
    limit = scenario.get("game_limit", len(all_games))
    if type(limit) is not int or not 1 <= limit <= len(all_games):
        raise ValueError("game_limit must be an integer within the scheduled horizon")
    if (not positions or len(set(positions)) != len(positions)
            or not set(positions) <= set("C 1B 2B 3B SS LF CF RF DH".split())):
        raise ValueError("Invalid modeled positions")
    days = [date.fromisoformat(g["date"]) for g in all_games]
    cutoff = date.fromisoformat(snapshot["as_of"])
    game_ids = [g["id"] for g in all_games]
    if (days != sorted(days) or days[0] < cutoff or len(set(game_ids)) != len(game_ids)
            or any(not isinstance(gid, str) or not gid for gid in game_ids)):
        raise ValueError("Games must be ordered, dated on/after cutoff, and uniquely identified")
    players = {p["id"]: p for p in snapshot["players"]}
    if len(players) != len(snapshot["players"]):
        raise ValueError("Player IDs must be unique")
    referenced = set()
    for key in ("unavailable", "fixed_elsewhere"):
        referenced.update(scenario.get(key, []))
    for key in ("max_starts", "available_from", "prior_starts"):
        referenced.update(scenario.get(key, {}))
    for key, mapping in (("baseline", scenario.get("baseline", {})),
                         ("locked", scenario.get("locked", {})),
                         ("force_first", force_first or {})):
        if set(mapping) - set(positions):
            raise ValueError(f"Unknown positions in {key}")
        referenced.update(mapping.values())
        if len(set(mapping.values())) != len(mapping):
            raise ValueError(f"A player cannot occupy multiple {key} positions")
        for pos, pid in mapping.items():
            if pid in players and pos not in players[pid]["eligible"]:
                raise ValueError(f"Ineligible {key} assignment: {pid} at {pos}")
    if set(scenario.get("baseline", {})) != set(positions):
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
    games = validate_scenario(snapshot, scenario, force_first)
    players = {p["id"]: p for p in snapshot["players"]}
    positions = snapshot["positions"]
    days = [date.fromisoformat(g["date"]) for g in games]
    pa, inn = finite(scenario.get("pa_per_start", 4), 0), finite(scenario.get("innings_per_start", 9), 0)
    unavailable = set(scenario.get("unavailable", [])) | set(scenario.get("fixed_elsewhere", []))
    variables, scores = [], []
    for g, game in enumerate(games):
        blocked = unavailable | set(scenario.get("unavailable_by_game", {}).get(game["id"], []))
        for pos in positions:
            for pid, p in players.items():
                if pid in blocked or pos not in p["eligible"]:
                    continue
                if days[g] < date.fromisoformat(scenario.get("available_from", {}).get(pid, snapshot["as_of"])):
                    continue
                if force_first and g == 0 and pos in force_first and pid != force_first[pos]:
                    continue
                if pos in scenario.get("locked", {}) and pid != scenario["locked"][pos]:
                    continue
                e = projection["evidence"][pid]
                score = e["batting_runs_per_600"] / 600 * pa + e["defense"][pos]["mean_per_1000"] / 1000 * inn
                variables.append((g, pos, pid))
                scores.append(score)
    if not variables:
        raise InfeasiblePlan("No feasible assignments")
    constraints = []
    for g in range(len(games)):
        for pos in positions:
            constraints.append(([i for i, v in enumerate(variables) if v[:2] == (g, pos)], 1, 1))
        for pid in players:
            constraints.append(([i for i, v in enumerate(variables) if v[0] == g and v[2] == pid], 0, 1))
    for pid, rule in scenario.get("max_starts", {}).items():
        window, maximum = rule["days"], rule["starts"]
        for day in sorted(set(days)):
            indices = [i for i, (g, _, p) in enumerate(variables) if p == pid and 0 <= (day - days[g]).days < window]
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
    result = milp(costs, integrality=np.ones(len(variables)), bounds=Bounds(0, 1),
                  constraints=LinearConstraint(matrix.tocsr(), [c[1] for c in constraints], [c[2] for c in constraints]),
                  options={"time_limit": 30, "mip_rel_gap": 0.})
    if not result.success:
        if result.status == 2:
            raise InfeasiblePlan(f"No feasible plan: {result.message}")
        raise SolverFailure(f"No proven optimal plan: {result.message}")
    chosen = [v for v, x in zip(variables, result.x) if x > .5]
    assignments = [dict(game_id=g["id"], date=g["date"], lineup={pos: pid for j, pos, pid in chosen if j == i}) for i, g in enumerate(games)]
    bat_draws = np.zeros(len(next(iter(projection["batting"].values()))))
    def_draws = bat_draws.copy()
    bat_mean = def_mean = 0.
    for _, pos, pid in chosen:
        bat_draws += projection["batting"][pid] * pa
        def_draws += projection["fielding"][pid, pos] * inn
        bat_mean += projection["evidence"][pid]["batting_runs_per_600"] / 600 * pa
        def_mean += projection["evidence"][pid]["defense"][pos]["mean_per_1000"] / 1000 * inn
    # Center paired draws on exact means where available.
    total = bat_draws + def_draws
    total += bat_mean + def_mean - total.mean()
    return dict(schedule=assignments, batting_runs=bat_mean, fielding_runs=def_mean,
                expected_runs=bat_mean + def_mean, draws=total)


def compare(plan, reference):
    delta = plan["draws"] - reference["draws"]
    return dict(batting_runs=plan["batting_runs"] - reference["batting_runs"],
                fielding_runs=plan["fielding_runs"] - reference["fielding_runs"],
                expected_runs=plan["expected_runs"] - reference["expected_runs"],
                interval90=np.quantile(delta, [.05, .95]).tolist(),
                probability_better=float(np.mean(delta > 1e-12)),
                probability_tied=float(np.mean(np.isclose(delta, 0, atol=1e-12))))


def simulate(snapshot, scenario, method="fixed", draws=1200, seed=17, warmup=500, projection=None):
    validate_scenario(snapshot, scenario)
    if projection is None:
        projection = project(snapshot, method, draws, seed, warmup)
    elif (projection["diagnostics"]["method"] != method
          or projection["diagnostics"].get("snapshot_sha256") != snapshot_fingerprint(snapshot)
          or set(projection["evidence"]) != {p["id"] for p in snapshot["players"]}):
        raise ValueError("Supplied projection does not match method and player cohort")
    best = optimize(snapshot, scenario, projection)
    reference = optimize(snapshot, scenario, projection, baseline=True)
    difference = compare(best, reference)
    alternatives = []
    for pos in snapshot["positions"]:
        for p in snapshot["players"]:
            if pos not in p["eligible"] or best["schedule"][0]["lineup"][pos] == p["id"]:
                continue
            try:
                plan = optimize(snapshot, scenario, projection, force_first={pos: p["id"]})
            except InfeasiblePlan:
                continue
            alternatives.append(dict(first_game_position=pos, player=p["id"],
                                     difference_from_best=compare(plan, best)))
    selected = {(pid, pos) for plan in (best, reference) for g in plan["schedule"] for pos, pid in g["lineup"].items()}
    changed = {(pid, pos) for g, r in zip(best["schedule"], reference["schedule"])
               for pos in snapshot["positions"] if g["lineup"][pos] != r["lineup"][pos]
               for pid in (g["lineup"][pos], r["lineup"][pos])}
    missing = [dict(player=pid, position=pos, affects_comparison=(pid, pos) in changed)
               for pid, pos in sorted(selected)
               if projection["evidence"][pid]["defense"][pos]["status"] == "prior_only"]
    change = any(g["lineup"] != r["lineup"] for g, r in zip(best["schedule"], reference["schedule"]))
    verdict = ("Same plan as baseline" if not change else
               "Unstable experimental preference; joint posterior update has low effective sample size" if projection["diagnostics"]["mixture_degeneracy_warning"] else
               "Tentative model preference; missing defensive measurements" if any(m["affects_comparison"] for m in missing) else
               "Close call; interval includes zero" if difference["interval90"][0] <= 0 else
               "Model preference; calibration still required")
    return dict(as_of=snapshot["as_of"], scenario=scenario.get("name", "Coach scenario"),
                method=method, games=len(best["schedule"]), verdict=verdict,
                optimized={k: v for k, v in best.items() if k != "draws"},
                baseline={k: v for k, v in reference.items() if k != "draws"},
                difference_from_baseline=difference, first_game_alternatives=alternatives,
                player_evidence=projection["evidence"], diagnostics=projection["diagnostics"],
                missing_defense=missing, warnings=snapshot.get("warnings", []) + [
                    "Intervals describe uncertain expected contribution, not realized game outcomes or win probability.",
                    "Rest budgets and return dates are scenario assumptions; no medical readiness is inferred.",
                    "Forecasts stay frozen through this plan; rerun with a new as-of snapshot to replan.",
                    "No age, park, platoon, baserunning, development, call-up or in-game tactical effects are fitted."])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--method", choices=["fixed", "bayesian"], default="fixed")
    parser.add_argument("--draws", type=int, default=1200)
    parser.add_argument("--warmup", type=int, default=500)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--output", type=Path, default=Path("decision_report.json"))
    args = parser.parse_args()
    report = simulate(json.loads(args.snapshot.read_text(encoding="utf-8")),
                      json.loads(args.scenario.read_text(encoding="utf-8")),
                      args.method, args.draws, args.seed, args.warmup)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("scenario", "method", "games", "verdict", "difference_from_baseline")}, indent=2))
