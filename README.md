# PhysForge

PhysForge is a prototype application for exploring partial-differential-equation
(PDE) discovery from spatiotemporal data. It combines a PyTorch neural surrogate,
automatic differentiation, thresholded least-squares regression, and a FastAPI
interface.

The project is an engineering and learning prototype, not a validated scientific
instrument. Results from noisy, sparse, or experimental data should not be
treated as reliable equation identification without an external benchmark and
uncertainty analysis.

## Method

Given a CSV containing `x`, `t`, and `u`, the application:

1. fits a neural surrogate for `u(x,t)`;
2. evaluates spatial and temporal derivatives with automatic differentiation;
3. constructs a candidate library such as `u`, `u_x`, `u_xx`, and `u*u_x`;
4. uses iterative thresholded least squares to select active terms; and
5. reports coefficients, residual diagnostics, and term-stability estimates.

The implementation is in `app_simplified/app.py`.

## Run locally

```bash
cd app_simplified
python -m pip install -r requirements.txt
python app.py
```

The service starts at `http://localhost:8000`; its health endpoint is
`http://localhost:8000/health`.

## Sample data

The repository includes generated datasets for the heat, Burgers, and KdV
equations. These datasets provide controlled demonstrations with known
generating equations. Their presence does not by itself validate recovery of
the correct terms or coefficients.

`tests/test_sample_datasets.py` checks that each sample CSV satisfies its
generating PDE (by finite differences on the published grid), independently of
the discovery pipeline.

## Benchmark

```bash
python benchmarks/run_benchmark.py --noise 0 0.01 0.05 0.1 --out benchmarks/results.json
```

The surrogate is trained on a random 80% of points per seed. Noise is Gaussian,
with standard deviation equal to the given fraction of std(u), and is added
before training; field error is measured against the clean field. Results over
seeds 0–2 (`benchmarks/results.json`):

| Dataset | True equation | Noise | Exact term set | Median coef. error | Median held-out field error |
|---|---|---|---|---|---|
| Heat | u_t = 0.01·u_xx | 0% | 3/3 | 0.6% | 0.1% |
| | | 1% | 3/3 | 0.8% | 0.2% |
| | | 5% | 3/3 | 1.2% | 0.9% |
| | | 10% | 3/3 | 4.6% | 1.7% |
| Burgers | u_t = 0.1·u_xx − u·u_x | 0% | 3/3 | 0.5% | 0.2% |
| | | 1% | 3/3 | 0.5% | 0.4% |
| | | 5% | 3/3 | 2.0% | 1.2% |
| | | 10% | 0/3 | 40% | 2.3% |
| KdV | u_t = −6·u·u_x − u_xxx | 0% | 3/3 | 0.9% | 0.4% |
| | | 1% | 3/3 | 2.6% | 0.5% |
| | | 5% | 3/3 | 8.2% | 0.9% |
| | | 10% | 0/3 | 46% | 1.6% |

"Exact term set" means the active terms equal the true terms, with no missing
or spurious terms, from the six-term library (`u`, `u_x`, `u_xx`, `u_xxx`,
`u*u_x`, `u²`). "Coefficient error" is the largest relative error over the
true terms.

At 10% noise, Burgers and KdV still find every true term, but the coefficient
of the highest derivative is biased toward zero (Burgers u_xx ≈ 0.04–0.07,
KdV u_xxx ≈ −0.4 to −0.6), and one compensating term (`u` or `u_x`) is
added. This is a limit of the surrogate's derivative accuracy at that noise
level, not of term selection.

These are synthetic data on dense, regular grids. The benchmark does not yet
measure:

- sparse or irregular sampling;
- non-Gaussian or correlated noise; or
- larger candidate libraries.

Treat the results as evidence that the pipeline works on clean and moderately
noisy synthetic data, not as validation for experimental data.

## Tests

```bash
python -m pytest -q
```

The test suite covers input validation, selected API and persistence behavior,
controlled sparse-regression fixtures, a short real-pipeline run, and the
sample datasets' PDE residuals. The full benchmark above is not run in CI.

## Repository layout

```text
app_simplified/        FastAPI application, discovery pipeline, and sample data
tests/                 Unit and controlled-fixture tests
benchmarks/            End-to-end recovery benchmark and recorded results
docs/api.md            API notes
docs/PROGRESS.md       Status of in-progress work and next steps
demo_minimal_pinn.py   Standalone heat-equation PINN demonstration
```

## References

- Raissi, Perdikaris, and Karniadakis (2019), Physics-informed neural networks.
- Brunton, Proctor, and Kutz (2016), Sparse identification of nonlinear dynamics.

## License

MIT. See `LICENSE`.
