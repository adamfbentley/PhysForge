"""
End-to-end PDE-discovery benchmark on the bundled sample datasets.

For each dataset and random seed, the PINN surrogate is trained on a random
80% of the points, and discovery is run with the trained surrogate. Reported
metrics:

- field_rel_err: relative L2 error of the surrogate on the held-out 20%,
  measured against the clean (noise-free) field
- precision / recall: of the discovered active terms against the true terms
- coef_rel_err: max relative coefficient error over the true terms
  (a true term that was not found counts as error 1.0)
- exact: True when the active set equals the true set

With --noise, Gaussian noise with standard deviation noise * std(u) is added
to every observation before training (e.g. --noise 0.05 for 5% noise).

Usage (from the repository root):
    python benchmarks/run_benchmark.py                 # all datasets, 3 seeds
    python benchmarks/run_benchmark.py --seeds 0 --datasets heat
    python benchmarks/run_benchmark.py --noise 0 0.01 0.05
    python benchmarks/run_benchmark.py --out benchmarks/results.json
"""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app_simplified import app as physforge  # noqa: E402

DATASETS = {
    "heat": ("sample_heat_equation.csv", {"u_xx": 0.01}),
    "burgers": ("sample_burgers_equation.csv", {"u_xx": 0.1, "u*u_x": -1.0}),
    "kdv": ("sample_kdv_equation.csv", {"u*u_x": -6.0, "u_xxx": -1.0}),
}


def score(found, truth):
    found_terms, true_terms = set(found), set(truth)
    hits = found_terms & true_terms
    precision = len(hits) / len(found_terms) if found_terms else 0.0
    recall = len(hits) / len(true_terms)
    coef_err = max(
        abs(found.get(term, 0.0) - value) / abs(value) for term, value in truth.items()
    )
    return precision, recall, coef_err, found_terms == true_terms


def run_one(name, seed, epochs, noise=0.0):
    filename, truth = DATASETS[name]
    df = physforge.validate_dataset(pd.read_csv(ROOT / "app_simplified" / filename))
    x, t, u = (df[c].to_numpy() for c in ("x", "t", "u"))

    rng = np.random.default_rng(seed)
    test_mask = rng.random(len(x)) < 0.2
    train = ~test_mask
    u_obs = u + noise * u.std() * rng.standard_normal(len(u))

    torch.manual_seed(seed)
    start = time.perf_counter()
    train_kwargs = {"epochs": epochs} if epochs else {}
    model, _ = physforge.train_pinn_on_data(x[train], t[train], u_obs[train], **train_kwargs)
    train_seconds = time.perf_counter() - start

    u_pred = physforge.predict(model, x[test_mask], t[test_mask])
    u_test = u[test_mask]
    field_err = np.linalg.norm(u_pred - u_test) / np.linalg.norm(u_test - u_test.mean())

    equation, coeffs, r2, *_ = physforge.discover_equation(model, x, t)
    precision, recall, coef_err, exact = score(coeffs, truth)
    return {
        "dataset": name,
        "noise": noise,
        "seed": seed,
        "equation": equation,
        "field_rel_err": round(float(field_err), 4),
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "coef_rel_err": round(float(coef_err), 4),
        "exact": exact,
        "r_squared": round(float(r2), 4),
        "train_seconds": round(train_seconds, 1),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--datasets", nargs="+", default=list(DATASETS), choices=list(DATASETS))
    parser.add_argument("--seeds", nargs="+", type=int, default=[0, 1, 2])
    parser.add_argument("--noise", nargs="+", type=float, default=[0.0],
                        help="noise levels as a fraction of std(u)")
    parser.add_argument("--epochs", type=int, default=None, help="override training epochs")
    parser.add_argument("--out", type=Path, help="write per-run results as JSON")
    args = parser.parse_args()

    rows = []
    groups = [(name, noise) for name in args.datasets for noise in args.noise]
    for name, noise in groups:
        for seed in args.seeds:
            row = run_one(name, seed, args.epochs, noise)
            rows.append(row)
            print(json.dumps(row), flush=True)

    print("\n| dataset | noise | exact | precision | recall | coef err (median) | field err (median) |")
    print("|---|---|---|---|---|---|---|")
    for name, noise in groups:
        r = [row for row in rows if row["dataset"] == name and row["noise"] == noise]
        print(
            f"| {name} | {noise:.0%} | {sum(x['exact'] for x in r)}/{len(r)} "
            f"| {np.mean([x['precision'] for x in r]):.2f} "
            f"| {np.mean([x['recall'] for x in r]):.2f} "
            f"| {np.median([x['coef_rel_err'] for x in r]):.3f} "
            f"| {np.median([x['field_rel_err'] for x in r]):.3f} |"
        )

    if args.out:
        args.out.write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    main()
