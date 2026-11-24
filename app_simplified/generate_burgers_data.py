"""
Generate sample data from the viscous Burgers equation.

    u_t = nu * u_xx - u * u_x,    x in [0, 1) periodic

The solution is computed with a pseudo-spectral ETDRK4 solver on a fine grid
(see pde_solvers.py) and subsampled to the output grid. nu = 0.1 keeps the
steepening front resolvable at 64 output points; smaller viscosities form
fronts narrower than the output grid spacing, and the sampled data then no
longer satisfies the PDE to any useful accuracy.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from pde_solvers import solve_periodic

NU = 0.1
TRUE_COEFFICIENTS = {"u_xx": NU, "u*u_x": -1.0}


def generate_burgers_data(nx=64, nt=51, nu=NU, t_max=1.0, n_fine=256):
    """Return a DataFrame with columns x, t, u (time-major ordering)."""
    if n_fine % nx:
        raise ValueError("n_fine must be a multiple of nx")
    t = np.linspace(0.0, t_max, nt)
    x_fine, u_fine = solve_periodic(
        0.0, 1.0, n_fine,
        # Two Fourier modes. A single mode is ill-posed for discovery: with
        # u = sin(2*pi*x) decaying, u_xx = -4*pi^2 * u exactly, so nu*u_xx
        # and a linear damping term -c*u fit the data equally well.
        u0_fn=lambda x: np.sin(2 * np.pi * x) + 0.5 * np.sin(4 * np.pi * x),
        t_eval=t,
        linear_symbol=lambda k: -nu * k**2,
        nonlinear_rhs=lambda u, u_x: -u * u_x,
    )
    stride = n_fine // nx
    x, u = x_fine[::stride], u_fine[:, ::stride]
    X, T = np.meshgrid(x, t)
    return pd.DataFrame({"x": X.ravel(), "t": T.ravel(), "u": u.ravel()})


if __name__ == "__main__":
    output = Path(__file__).resolve().parent / "sample_burgers_equation.csv"
    df = generate_burgers_data()
    df.to_csv(output, index=False)
    print(f"Wrote {len(df)} points to {output.name}")
    print(f"Generating equation: u_t = {NU}*u_xx - 1.0*u*u_x")
