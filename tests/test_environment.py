"""Environment smoke checks: the pinned scientific stack imports and its I/O backends work."""

import numpy as np
import pandas as pd
import pytest
from scipy.optimize import linear_sum_assignment


def test_assignment_solver_available():
    rows, cols = linear_sum_assignment(-np.eye(3))
    assert cols.tolist() == [0, 1, 2]


def test_parquet_roundtrip(tmp_path):
    path = tmp_path / "x.parquet"
    pd.DataFrame({"a": [1, 2]}).to_parquet(path)
    assert pd.read_parquet(path)["a"].tolist() == [1, 2]


@pytest.mark.slow
def test_pymc_sample_and_netcdf(tmp_path):
    import pymc as pm

    with pm.Model():
        p = pm.Dirichlet("p", a=np.ones(3))
        pm.Multinomial("y", n=100, p=p, observed=[20, 30, 50])
        idata = pm.sample(100, tune=100, chains=2, random_seed=2026, progressbar=False)
    path = tmp_path / "posterior.nc"
    idata.to_netcdf(path)
    assert path.stat().st_size > 0


def test_streamlit_importable():
    import streamlit

    assert streamlit.__version__
