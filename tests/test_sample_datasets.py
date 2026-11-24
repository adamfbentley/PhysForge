"""Check that each bundled sample dataset actually satisfies its generating PDE.

Derivatives are estimated with second-order finite differences on the
published grid, independent of the PINN pipeline. The tolerance reflects that
estimator's own truncation error (largest for KdV's third derivative), not
error in the data.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

APP_DIR = Path(__file__).resolve().parents[1] / "app_simplified"

SAMPLES = {
    "sample_heat_equation.csv": {"u_xx": 0.01},
    "sample_burgers_equation.csv": {"u_xx": 0.1, "u*u_x": -1.0},
    "sample_kdv_equation.csv": {"u*u_x": -6.0, "u_xxx": -1.0},
}


def load_grid(path):
    df = pd.read_csv(path).sort_values(["t", "x"])
    xs, ts = np.unique(df["x"]), np.unique(df["t"])
    assert len(xs) * len(ts) == len(df), "sample data must be a full grid"
    return xs, ts, df["u"].to_numpy().reshape(len(ts), len(xs))


@pytest.mark.parametrize("filename,truth", SAMPLES.items())
def test_sample_satisfies_generating_pde(filename, truth):
    xs, ts, u = load_grid(APP_DIR / filename)
    dx, dt = xs[1] - xs[0], ts[1] - ts[0]
    u_x = np.gradient(u, dx, axis=1)
    u_xx = np.gradient(u_x, dx, axis=1)
    library = {
        "u_xx": u_xx,
        "u_xxx": np.gradient(u_xx, dx, axis=1),
        "u*u_x": u * u_x,
    }
    u_t = np.gradient(u, dt, axis=0)
    rhs = sum(coeff * library[term] for term, coeff in truth.items())

    interior = (slice(2, -2), slice(3, -3))
    residual = np.linalg.norm((u_t - rhs)[interior]) / np.linalg.norm(u_t[interior])

    assert residual < 0.15
