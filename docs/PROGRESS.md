# Work in progress: noise robustness

Last updated 2026-12-14. This file records where the noise-robustness work
stands so it can be picked up later.

## Current state

The pipeline has two noise-robustness measures:

1. **Early stopping** (`train_pinn_on_data`). 10% of points are held out, and
   the weights with the lowest validation loss are kept across the Adam stage
   and a chunked L-BFGS stage (50-iteration chunks, stopping after 3 chunks
   without improvement).
2. **Cross-validated term selection** (`select_support`, `interior_mask`,
   used by `discover_equation` when `threshold` is None, the default):
   - points in the outer 5% of the x and t ranges are dropped;
   - STLSQ runs at 40 thresholds from 0.005 to 0.9, giving candidate term sets;
   - each set is scored by 5-fold cross-validated relative residual; and
   - the sparsest set within 0.02 of the best is kept.

   Passing `threshold=` restores the old fixed-threshold behaviour.

`tests/test_simplified_app.py::test_discover_equation_rejects_collinear_spurious_pair`
covers the case that motivated the change: a fixed threshold keeps a nearly
collinear `u`/`u²` pair, and cross-validation rejects it.

## Benchmark (`benchmarks/results.json`, 3 seeds per cell)

Exact term-set recoveries:

| Noise | Heat | Burgers | KdV |
|---|---|---|---|
| 0% | 3/3 | 3/3 | 3/3 |
| 1% | 3/3 | 3/3 | 3/3 |
| 5% | 3/3 | 3/3 | 3/3 |
| 10% | 3/3 | 0/3 | 0/3 |

Total: 30/36. Before cross-validated selection (commit 39d78d7, fixed
threshold, no early stopping), it was 9/36, and 0/9 at 5% noise.

Median coefficient errors on clean data are 0.6%, 0.5% and 0.9%. Commit
39d78d7 gave 0.4%, 2.4% and 1.4%.

## Remaining problem: 10% noise on Burgers and KdV

All true terms are found, but the highest-derivative coefficient is biased
toward zero (Burgers u_xx 0.04–0.07 vs 0.1; KdV u_xxx −0.4 to −0.6 vs −1).
One compensating term is then added (`u` for Burgers, `u_x` for KdV). That
term genuinely improves the fit given the biased derivatives, so
cross-validation correctly keeps it. The problem is in derivative accuracy,
not in selection.

Evidence for a lead: in offline tests (saved surrogate libraries, same
selection rule), early stopping with Adam only, without L-BFGS, recovered
Burgers 3/3 and KdV 2/3 at 10% noise. That suggests L-BFGS still overfits at
this noise level even with chunked early stopping. Validation loss measures
the field fit, which can still improve while the derivatives get worse.

## Next steps

1. Investigate the 10% gap. Options:
   - check validation more often during L-BFGS, or skip L-BFGS when the
     validation loss is well above the training loss (a sign of noise);
   - estimate the noise level from the train/validation gap, and use it to
     decide how far to train; and
   - use the PDE-residual (DeepMoD-style) penalty. It improved heat u_xx in
     early tests but took 65–167 s per fit.
2. Other open issues:
   - the derivative "stability" check in `discover_equation` compares the
     network with itself, so it nearly always passes;
   - `create_visualization` crashes on data that is not on a regular grid;
   - two uploaded CSVs and their result images are committed in
     `app_simplified/uploads/` and `app_simplified/results/`; and
   - uploads are validated only in the background job, not at upload time.
