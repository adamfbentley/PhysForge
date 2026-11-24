# Work in progress: noise robustness

Paused 2026-11-24. This file records where the noise-robustness work stands so
it can be picked up later.

## Done in this commit

- `benchmarks/run_benchmark.py --noise 0.01 0.05 0.1` adds Gaussian noise
  (std = level × std(u)) to the observations before training. The field error
  is still measured against the clean field.
- `train_pinn_on_data` holds out 10% of points (`val_fraction`) and keeps the
  weights with the lowest validation loss across both the Adam stage and the
  L-BFGS stage. L-BFGS now runs in 50-iteration chunks and stops after 3 chunks
  without a validation improvement. `model.validation_loss` records the best
  value.
- All 12 tests pass.

**Not yet re-benchmarked.** The README benchmark table and
`benchmarks/results.json` come from commit 39d78d7, before early stopping
was added. Re-run `python benchmarks/run_benchmark.py --out benchmarks/results.json`
and check that clean-data accuracy has not regressed.

## Baseline at commit 39d78d7 (before this work)

3 seeds per cell; coefficient error is the median of the max relative error
over the true terms.

| Dataset | Noise | Exact term set | Coef. error |
|---|---|---|---|
| heat | 1% | 3/3 | 0.005 |
| heat | 5% | 0/3 | 0.27 |
| heat | 10% | 0/3 | 0.72 |
| burgers | 1% | 3/3 | 0.031 |
| burgers | 5% | 0/3 | 0.10 |
| burgers | 10% | 0/3 | 0.55 |
| kdv | 1% | 3/3 | 0.012 |
| kdv | 5% | 0/3 | 0.48 |
| kdv | 10% | 0/3 | 0.93 |

The failure mode: the true terms are always found (recall 1.0), but the
coefficient of the highest derivative shrinks toward zero (heat u_xx
0.01 → 0.003 at 10%; KdV u_xxx −1 → −0.07), and spurious low-order terms
(`u`, `u²`, `u_x`) compensate. The surrogate field error stays at 1–3%, but
the surrogate fits the noise, and its second and third derivatives are
wiggly.

## Experiments run (offline, not yet in the app)

Surrogate variants, tested on heat at 5% noise:

| Variant | u_xx (true 0.01) | Time per fit |
|---|---|---|
| Adam + full L-BFGS (current main) | 0.0076–0.0085 | ~7 s |
| Early stopping, Adam only | 0.0089–0.0092 | ~5 s |
| Early stopping + weight decay 1e-4 | 0.0076–0.0078 | 6–13 s |
| PDE-residual penalty (DeepMoD-style) | 0.0093–0.0095 | 65–167 s |

Every variant still kept spurious `u` and `u²` under the fixed 5% threshold,
so the remaining problem was term selection. For heat, `u` and `u²` are nearly
collinear (u ∈ [0, 1]); they take large opposite-sign coefficients that barely
improve the fit.

Term-selection rules were compared offline on saved surrogate libraries:
3 datasets × noise 0/1/5/10% × 3 seeds, for two surrogates. The best rule:

1. trim the outer 5% of the x and t ranges, where surrogate derivatives are
   least reliable;
2. run STLSQ over 40 thresholds, log-spaced from 0.005 to 0.9, and collect
   the distinct supports;
3. score each support by its 5-fold cross-validated relative residual; and
4. keep the sparsest support whose CV residual is within 0.02 (absolute) of
   the best.

Results, as exact term-set recoveries out of 12 per dataset (0–10% noise
combined):

| Surrogate | Selection rule | Heat | Burgers | KdV |
|---|---|---|---|---|
| Adam + full L-BFGS | fixed 0.05 threshold | 6/12 | 7/12 | 6/12 |
| Adam + full L-BFGS | trim + CV path, tol 0.02 | 8/12 | 8/12 | 7/12 |
| Early stopping, Adam only | fixed 0.05 threshold | 0/12 | 0/12 | 0/12 |
| Early stopping, Adam only | trim + CV path, tol 0.02 | 12/12 | 12/12 | 11/12 |

With early stopping and no L-BFGS, coefficient errors were heat ~5–7%,
Burgers ~12–15% and KdV ~4–8%. That is worse on clean data than full L-BFGS
(0.4%, 2.4% and 1.4%), which is why this commit adds early stopping to the
L-BFGS stage instead of dropping L-BFGS.

## Next steps

1. Implement the trim + CV-path selection rule in `discover_equation`
   (`app_simplified/app.py`). Use the threshold that produced the chosen
   support for the bootstrap stability runs, and keep the `threshold` argument
   for compatibility or document its removal.
2. Re-run the benchmark at noise 0, 0.01, 0.05 and 0.1. Check that clean
   accuracy matches commit 39d78d7 and that the noisy results approach the
   offline numbers above.
3. Add a unit test for the selection rule using a collinear fixture (true
   term plus a `u`/`u²` pair).
4. Update the README benchmark section with the noise results, and refresh
   `benchmarks/results.json`.
