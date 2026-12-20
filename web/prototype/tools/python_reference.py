"""Run the Python pipeline (app_simplified/app.py) on the prototype's data and
record derivative errors against the exact spectral derivatives, plus timings,
so the browser numbers can be compared like for like.

Usage (repo root): python web/prototype/tools/python_reference.py kdv [--width 64] [--epochs 5000] [--lbfgs 1000]
"""
import argparse, json, sys, time
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from app_simplified import app as pf  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("name"); ap.add_argument("--width", type=int, default=64); ap.add_argument("--depth", type=int, default=3)
ap.add_argument("--epochs", type=int, default=pf.TRAINING_EPOCHS); ap.add_argument("--lbfgs", type=int, default=pf.LBFGS_STEPS)
ap.add_argument("--seed", type=int, default=0); ap.add_argument("--threads", type=int, default=0)
a = ap.parse_args()
if a.threads: torch.set_num_threads(a.threads)

data = json.loads((Path(__file__).resolve().parents[1] / "data" / f"{a.name}.json").read_text())
x, t, u = (np.array(data[k]) for k in ("x", "t", "u"))
layers = (2,) + (a.width,) * a.depth + (1,)
orig = pf.PINN.__init__
pf.PINN.__init__ = lambda self, layers=layers: orig(self, layers)

t0 = time.perf_counter()
model, losses = pf.train_pinn_on_data(x, t, u, epochs=a.epochs, seed=a.seed, lbfgs_steps=a.lbfgs)
train_s = time.perf_counter() - t0
t0 = time.perf_counter()
d = pf.compute_derivatives(model, torch.tensor(x, dtype=torch.float32).reshape(-1, 1), torch.tensor(t, dtype=torch.float32).reshape(-1, 1))
deriv_s = time.perf_counter() - t0
d = {k: v.detach().numpy().ravel() for k, v in d.items()}
keep = pf.interior_mask(x, t)
rel = lambda p, q: float(np.linalg.norm(p[keep] - q[keep]) / np.linalg.norm(q[keep]))
errs = {"u": rel(d["u"], u)}
errs.update({k: rel(d[k], np.array(data["exact"][k])) for k in ("u_x", "u_xx", "u_xxx", "u_t")})
t0 = time.perf_counter()
eq, coefs, r2, *_ = pf.discover_equation(model, x, t)
disc_s = time.perf_counter() - t0
out = dict(name=a.name, layers=layers, epochs=a.epochs, lbfgs=a.lbfgs, threads=torch.get_num_threads(),
           train_s=round(train_s, 1), deriv_s=round(deriv_s, 3), discover_incl_bootstrap_s=round(disc_s, 2),
           errs={k: float(f"{v:.3g}") for k, v in errs.items()}, coefficients={k: round(v, 4) for k, v in coefs.items()})
print(json.dumps(out))
np.savez(Path("/tmp") / f"pyref_{a.name}_{a.width}.npz", **d)
