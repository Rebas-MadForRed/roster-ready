"""Environment smoke checks: the pinned scientific stack imports and its I/O backends work."""

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment


def test_assignment_solver_available():
    rows, cols = linear_sum_assignment(-np.eye(3))
    assert cols.tolist() == [0, 1, 2]


def test_parquet_roundtrip(tmp_path):
    path = tmp_path / "x.parquet"
    pd.DataFrame({"a": [1, 2]}).to_parquet(path)
    assert pd.read_parquet(path)["a"].tolist() == [1, 2]


def test_streamlit_importable():
    import streamlit

    assert streamlit.__version__
