"""Fixed batting-event projection shared by both data workflows."""

import numpy as np

VALUES = np.array([0.0, 0.55, 0.72, 1.01, 1.28, 1.65])
DEFAULT_WEIGHTS = (1.0, 0.8, 0.6)


def fixed_preseason(history, league, league_prior_pa=240.0, weights=DEFAULT_WEIGHTS):
    weighted = np.asarray(weights) @ np.asarray(history) + league_prior_pa * np.asarray(league)
    return weighted / weighted.sum(axis=-1, keepdims=True)


def fixed_update(preseason, current, update_prior_pa=240.0):
    alpha = update_prior_pa * np.asarray(preseason) + np.asarray(current)
    return alpha, alpha / alpha.sum(axis=-1, keepdims=True)
