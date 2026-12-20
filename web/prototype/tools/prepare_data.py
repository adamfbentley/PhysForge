"""Export the bundled KdV and Burgers sample data, plus exact derivatives,
as JSON for the browser prototype.

Both datasets come from a periodic pseudo-spectral solver (see
app_simplified/pde_solvers.py). The reference derivatives are computed by
re-running that solver and differentiating spectrally on its fine grid, then
subsampling. Differentiating the published coarse grid is NOT accurate for
KdV: the coarse samples contain energy near the coarse Nyquist wavenumber, and
u_xxx (k^3) amplifies it, giving ~20% error in the "exact" u_t. The exact u_t
is the PDE right-hand side evaluated with the fine-grid derivatives.

The KdV solve also has a broadband numerical noise floor (|u_hat| ~ 5e-4 out
to the fine Nyquist), which u_xxx amplifies by up to k^3 ~ 6e4. The KdV
reference is therefore low-pass filtered to Fourier modes |m| <= KDV_CUT
(|k| <= 2*pi*KDV_CUT/40). The cut is chosen to minimise the mismatch between
the reference u_t and a 4th-order time difference of the data; the script
prints that check for each dataset.

Usage (from the repository root): python web/prototype/tools/prepare_data.py
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "app_simplified"))
from pde_solvers import solve_periodic  # noqa: E402
from generate_kdv_data import soliton  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parents[1] / "data"

KDV_CUT = 24

# name: (csv, x_min, length, n_fine, u0, linear symbol, nonlinear rhs, steps_per_output, t_max, rhs)
SETS = {
    "kdv": ("sample_kdv_equation.csv", -20.0, 40.0, 512,
            lambda x: soliton(x, 1.0, -12.0) + soliton(x, 0.25, -4.0),
            lambda k: 1j * k**3, lambda u, u_x: -6 * u * u_x, 80, 20.0,
            lambda u, ux, uxx, uxxx: -6 * u * ux - uxxx),
    "burgers": ("sample_burgers_equation.csv", 0.0, 1.0, 256,
                lambda x: np.sin(2 * np.pi * x) + 0.5 * np.sin(4 * np.pi * x),
                lambda k: -0.1 * k**2, lambda u, u_x: -u * u_x, 200, 1.0,
                lambda u, ux, uxx, uxxx: 0.1 * uxx - u * ux),
}


def spectral(u_grid, length, cut=None):
    n = u_grid.shape[1]
    k = 2 * np.pi * np.fft.fftfreq(n, d=length / n)
    v = np.fft.fft(u_grid, axis=1)
    if cut is not None:
        v = v * (np.abs(np.fft.fftfreq(n, d=1 / n)) <= cut)
    d = lambda p: np.real(np.fft.ifft((1j * k) ** p * v, axis=1))
    return d(1), d(2), d(3)


for name, (fname, x_min, length, n_fine, u0, lin, nl, spo, t_max, rhs) in SETS.items():
    df = pd.read_csv(ROOT / "app_simplified" / fname)
    xs, ts = np.unique(df.x), np.unique(df.t)
    u = df.u.values.reshape(len(ts), len(xs))
    _, uf = solve_periodic(x_min, x_min + length, n_fine, u0, ts, lin, nl, steps_per_output=spo)
    stride = n_fine // len(xs)
    assert np.allclose(uf[:, ::stride], u, atol=1e-8), "re-run does not match the CSV"
    cut = int(sys.argv[1]) if name == "kdv" and len(sys.argv) > 1 else (KDV_CUT if name == "kdv" else None)
    ux, uxx, uxxx = (a[:, ::stride] for a in spectral(uf, length, cut))
    ut = rhs(u, ux, uxx, uxxx)
    fd4 = (-u[4:] + 8 * u[3:-1] - 8 * u[1:-3] + u[:-4]) / (12 * (ts[1] - ts[0]))
    print(name, "check: 4th-order time FD of data vs exact u_t, rel err",
          round(float(np.linalg.norm(fd4 - ut[2:-2]) / np.linalg.norm(ut[2:-2])), 4))
    payload = {
        "name": name, "nx": len(xs), "nt": len(ts),
        "x": df.x.round(10).tolist(), "t": df.t.round(10).tolist(), "u": df.u.tolist(),
        "exact": {k: v.ravel().tolist() for k, v in
                  dict(u_x=ux, u_xx=uxx, u_xxx=uxxx, u_t=ut).items()},
    }
    (OUT / f"{name}.json").write_text(json.dumps(payload))
    print(name, len(df), "points")
