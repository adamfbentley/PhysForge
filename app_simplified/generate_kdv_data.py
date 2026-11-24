"""
Generate sample data from the Korteweg-de Vries (KdV) equation.

    u_t = -6 * u * u_x - u_xxx,    x in [-20, 20) periodic

The initial condition is two well-separated solitons,
u = (c/2) sech^2(sqrt(c)/2 * (x - x0)), with speeds c = 1 and c = 0.25. The
faster soliton overtakes the slower one during the recorded window.

Two solitons are used on purpose. A single soliton is a travelling wave and
satisfies u_t = -c * u_x exactly, so from single-soliton data the true KdV
terms cannot be distinguished from pure advection. The collision breaks that
degeneracy.
"""

from pathlib import Path

import numpy as np
import pandas as pd

from pde_solvers import solve_periodic

TRUE_COEFFICIENTS = {"u*u_x": -6.0, "u_xxx": -1.0}


def soliton(x, c, x0):
    return (c / 2) / np.cosh(np.sqrt(c) / 2 * (x - x0)) ** 2


def generate_kdv_data(nx=128, nt=51, t_max=20.0, n_fine=512):
    """Return a DataFrame with columns x, t, u (time-major ordering)."""
    if n_fine % nx:
        raise ValueError("n_fine must be a multiple of nx")
    t = np.linspace(0.0, t_max, nt)
    x_fine, u_fine = solve_periodic(
        -20.0, 20.0, n_fine,
        u0_fn=lambda x: soliton(x, 1.0, -12.0) + soliton(x, 0.25, -4.0),
        t_eval=t,
        linear_symbol=lambda k: 1j * k**3,
        nonlinear_rhs=lambda u, u_x: -6 * u * u_x,
        steps_per_output=80,
    )
    stride = n_fine // nx
    x, u = x_fine[::stride], u_fine[:, ::stride]
    X, T = np.meshgrid(x, t)
    return pd.DataFrame({"x": X.ravel(), "t": T.ravel(), "u": u.ravel()})


if __name__ == "__main__":
    output = Path(__file__).resolve().parent / "sample_kdv_equation.csv"
    df = generate_kdv_data()
    df.to_csv(output, index=False)
    print(f"Wrote {len(df)} points to {output.name}")
    print("Generating equation: u_t = -6.0*u*u_x - 1.0*u_xxx")
