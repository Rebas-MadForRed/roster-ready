"""Three-season hierarchical batting projection for the synthetic lineup demo."""

import numpy as np
from scipy.special import gammaln


EVENTS = ("Out", "BB/HBP", "1B", "2B", "3B", "HR")
LEAGUE = np.array([.68, .09, .145, .05, .005, .03])
# Illustrative linear event values for a simplified synthetic plate appearance.
VALUES = np.array([0., .55, .72, 1.01, 1.28, 1.65])


def synthetic(seed, forecast_exposures):
    rng = np.random.default_rng(seed)
    # Separate historical training cohort (2022–24 -> 2025) and forecast
    # cohort (2023–25 -> 2026). Season arrays run newest to oldest.
    def histories(exposures):
        talents = rng.dirichlet(LEAGUE * 100, len(exposures))
        probs = np.array([[rng.dirichlet(100 * t + LEAGUE * 5) for _ in ns]
                          for ns, t in zip(exposures, talents)])
        counts = np.array([[rng.multinomial(n, p) for n, p in zip(ns, ps)]
                           for ns, ps in zip(exposures, probs)])
        return counts, probs

    x, probs = histories(rng.integers(80, 520, size=(36, 3)))
    targets = np.array([rng.multinomial(270, np.average(p, axis=0, weights=[6, 3, 1]))
                        for p in probs])
    future, _ = histories(forecast_exposures)
    return x, targets, future


def fit(x, targets, future, seed=17, warmup=500, draws=600, population_center=None):
    """Blocked Gibbs plus log-scale MH for population Dirichlet parameters.

    x and future contain disjoint players' three pre-cutoff season count vectors.
    targets supplies the subsequent observed season for training players only.
    Returns paired samples of event rates, league mean and season weights.
    """
    x, targets, future = map(np.asarray, (x, targets, future))
    if (x.ndim != 3 or x.shape[1:] != (3, len(EVENTS)) or future.ndim != 3
            or future.shape[1:] != x.shape[1:] or targets.shape != x[:, 0].shape):
        raise ValueError("Expected three seasons of event counts and matching training targets")
    for counts in (x, targets, future):
        if not np.issubdtype(counts.dtype, np.integer) or (counts < 0).any():
            raise ValueError("Event counts must be nonnegative integers")
    rng = np.random.default_rng(seed)
    league = LEAGUE if population_center is None else np.asarray(population_center, dtype=float)
    if league.shape != (len(EVENTS),) or not np.isfinite(league).all() or (league <= 0).any():
        raise ValueError("Population center must contain six positive probabilities")
    league = league / league.sum()
    center = np.log(league * 80)
    log_alpha = center.copy()
    weights = np.array([5., 4., 3.]) / 12
    pooled = np.concatenate((x, future))
    samples, centers, weight_trace = [], [], []

    def normalize(arr):
        return arr / arr.sum(axis=-1, keepdims=True)

    for step in range(warmup + draws):
        alpha = np.exp(log_alpha)
        if step == 0:
            rates = normalize(rng.gamma(x + alpha))
        def weight_density(w):
            mixture = np.einsum("k,ike->ie", w, rates)
            # The log-ratio coordinate Jacobian contributes one power of each w.
            return (targets * np.log(mixture)).sum() + np.dot([5, 4, 3], np.log(w))

        logits = np.log(weights / weights[-1])
        logits[:2] += rng.normal(0, .12, 2)
        candidate = normalize(np.exp(logits))
        if np.log(rng.random()) < weight_density(candidate) - weight_density(weights):
            weights = candidate
        responsibility = rates * weights[None, :, None]
        responsibility /= responsibility.sum(axis=1, keepdims=True)
        first = rng.binomial(targets, np.clip(responsibility[:, 0], 0, 1))
        tail = responsibility[:, 1:].sum(axis=1)
        second = rng.binomial(targets - first, np.divide(
            responsibility[:, 1], tail, out=np.zeros_like(tail), where=tail > 0).clip(0, 1))
        assigned = np.stack((first, second, targets - first - second), axis=1)
        pooled[:len(x)] = x + assigned

        def log_density(log_a):
            a = np.exp(log_a)
            n = pooled.sum(axis=-1)
            evidence = ((gammaln(pooled + a) - gammaln(a)).sum(axis=-1)
                        + gammaln(a.sum()) - gammaln(n + a.sum()))
            return evidence.sum() - .5 * np.square((log_a - center) / .8).sum()

        proposal = log_alpha + rng.normal(0, .07, size=len(alpha))
        if np.log(rng.random()) < log_density(proposal) - log_density(log_alpha):
            log_alpha = proposal
        alpha = np.exp(log_alpha)
        rates = normalize(rng.gamma(x + assigned + alpha))
        if step >= warmup:
            new_rates = normalize(rng.gamma(future + alpha))
            samples.append(np.einsum("k,ike->ie", weights, new_rates))
            centers.append(alpha / alpha.sum())
            weight_trace.append(weights.copy())
    return np.array(samples), np.array(centers), np.array(weight_trace)
