# Browser feasibility: measurements (2026-12-20)

Short answer: **yes, client-side is feasible**, with one change of method and
one honest cost.

- A small tanh MLP trains on the KdV sample in the browser and recovers
  `u_t = -6 u u_x - u_xxx` in about **33 s** on a desktop-class CPU
  (coefficients −0.970 and −5.92, i.e. 3.0% and 1.3% off). The Python
  pipeline is still more accurate (0.6% and 0.3%) and, with 4 threads, faster.
- Derivatives must be computed by **forward-mode Taylor propagation**, not by
  nested autodiff: TensorFlow.js cannot take a second derivative through
  `tanh` (it throws) and, through an `exp`-based tanh, returns wrong numbers
  without an error.
- STLSQ with cross-validation takes **~50 ms**. Growth simulation is
  essentially free (**~40 million particles/s**).
- A phone was **not** measured. The "phone" rows below are desktop CPU
  throttling, which is only a rough proxy. Real numbers need the page opened
  on a phone (`bench.html`, which has a Copy results button).

## Devices

| Label | What it is |
|---|---|
| **container** | Cloud container: Intel Xeon @ 2.30 GHz, 4 vCPU, Linux. Headless Chromium 158 via Playwright. No GPU: WebGL runs on SwiftShader (software), so the WebGL numbers say nothing about a real GPU. Node 22 for the accuracy runs. |
| **container ×4 / ×6** | Same, with Chrome DevTools CPU throttling 4× / 6×. A proxy for a mid-range / low-end phone, not a measurement of one. DevTools throttling does **not** apply to Web Workers, so only main-thread numbers are throttled. |
| **Python** | `app_simplified/app.py` pipeline (PyTorch 2.16 CPU, float32) on the same container. |

Not measured: a real laptop GPU, a real phone, Safari. Adam's MacBook Air
could not be driven from here (the artifact copy needs a signed-in browser).

## 1. Training speed (one full-batch Adam step, KdV, 5,875 points)

Milliseconds per step; lower is better.

| Engine | 2-16-16-16-1 | 2-32-32-32-1 | 2-64-64-64-1 |
|---|---|---|---|
| Hand-written JS (float64), container | 11–22 | 38–51 | 131–133 |
| TF.js 4.22 **wasm** (SIMD), container | | 33–35 | |
| TF.js wasm, multi-threaded (COOP/COEP on) | | 34 | |
| TF.js **webgl** (SwiftShader, no GPU) | | 57–59 | |
| TF.js **cpu** (pure JS) | | 165–185 | |
| Hand-written JS, container ×4 | 100 | 195 | 596 |
| TF.js wasm, container ×4 | | 147 | |
| Hand-written JS, container ×6 | 83 | 268 | 890 |
| TF.js wasm, container ×6 | | 237 | |

Minibatch of 1,024 points with the 2-32-32-32-1 net: 5.6–6.1 ms (hand-written).
Ranges are repeated runs; the container is shared, so expect ±30%.

Takeaways:
- Hand-written JS and TF.js-wasm are within ~20% of each other. Multi-threaded
  wasm gains almost nothing at this size, which matters because GitHub Pages
  cannot send the COOP/COEP headers that threading needs.
- TF.js-cpu is 4–5× slower. Do not use it.
- WebGL could not be judged here. On a real GPU it may win for larger batches,
  but upload/readback overheads dominate at 6k points × 32 units.
- The TF.js `webgpu` backend was not bundled (separate package) and the
  headless browser has no WebGPU, so it is untested.
- ONNX Runtime Web 1.31.1 ships no training build (only inference bundles in
  `dist/`), so it is not an option for training in the page.

## 2. Derivatives (u_x, u_xx, u_xxx, u_t)

**Nested autodiff in TF.js fails.** Tested on all three backends:

| Expression | 1st | 2nd | 3rd |
|---|---|---|---|
| `tf.tanh` | ok | throws | throws |
| `tf.exp`, `tf.sigmoid` | ok | throws | throws |
| tanh written as `(e^{2x}−1)/(e^{2x}+1)` | ok | **wrong** (−2.36 vs −0.533) | **wrong** (9.16 vs −1.36) |
| `tf.sin`, `x·x·x`, `tf.sqrt`, `1/x` | ok | ok | ok |

TF.js writes the gradients of tanh/exp/sigmoid in terms of their saved
outputs, which the second tape does not track. The silent wrong answer is the
dangerous case.

**What works:** forward-mode Taylor ("jet") propagation through each layer,
using tanh′ = 1−y², tanh″ = −2y·tanh′, tanh‴ = −2(tanh′² + y·tanh″) and Faà
di Bruno for the chain rule. It needs no autodiff, gives u_x…u_xxx and u_t in
one forward pass, and is implemented twice: plain JS (`src/mlp.js`) and TF.js
ops (`src/tfjs_mlp.js`). Checks:
- JS jets vs central finite differences: agree to 4–5 digits.
- TF.js jets (cpu, wasm, webgl) vs JS jets, same weights: relative
  difference 1e-7 to 9e-7 (float32 vs float64).
- Backprop gradient vs finite differences: max abs error 1.8e-10.

Cost of all derivatives at all 6,528 points (2-32-32-32-1): JS 69–72 ms,
TF.js-wasm 30–40 ms; ×4 throttled: 309 ms / 144 ms. Fine for refreshing a
replay frame several times per second on the slice shown, and once per
second on the whole field.

## 3. Accuracy against the Python pipeline, same data

### Reference derivatives (a finding in its own right)

Spectral differentiation of `sample_kdv_equation.csv` does **not** give exact
derivatives. The solver output has a broadband numerical noise floor
(|û| ≈ 5e-4 out to the Nyquist wavenumber; the peak mode is 38), which u_xxx
amplifies by up to k³. With the unfiltered fine grid, the "exact" u_t
disagrees with a 4th-order time difference of the data by **99%**; with the
coarse grid, by 21%. The reference used here re-runs the solver and keeps
Fourier modes |m| ≤ 24 (|k| ≤ 3.8). That cut minimises the mismatch with the
time difference, to **1.9%**, so derivative errors below ~2% (u_t) and ~5%
(u_xxx) are within the reference's own uncertainty. Burgers needs no filter
(0.5% mismatch). See `tools/prepare_data.py`.

Implication for the app: "the network's u_xxx is X% off" needs this caveat,
and the earlier review's per-derivative errors on KdV should be re-checked
against a filtered reference.

### Results (relative L2 error on interior points; KdV true coefficients −1, −6)

| Run | Fit points | Time | u | u_x | u_xx | u_xxx | u_t | u_xxx coef | u·u_x coef |
|---|---|---|---|---|---|---|---|---|---|
| **Python** 64³, 5000 Adam + ≤1000 L-BFGS, 1 thread | 5,835 | 45.7 s | 0.28% | 0.80% | 1.8% | 4.6% | 1.8% | −0.994 | −5.983 |
| Python, same, 4 threads | 5,835 | 38.6 s | 0.28% | 0.82% | 1.9% | 5.0% | 1.8% | −0.996 | −5.986 |
| Python 32³, 2000 Adam + ≤1000 L-BFGS, 4 threads | 5,835 | **7.1 s** | 0.30% | 0.85% | 1.9% | 4.9% | 1.8% | −0.991 | −5.976 |
| **Browser** 32³, 2000 Adam + 1000 L-BFGS, 2,000-point subsample, container | 1,768 | **33.4 s** | 0.55% | 1.8% | 4.3% | 9.6% | 2.3% | −0.970 | −5.92 |
| Browser, same, container ×4 (main thread) | 1,768 | 153 s | same | | | | | | |
| JS (node), same subsample, seed 1 | 1,746 | | 0.52% | 1.7% | 4.6% | 12% | 2.1% | −0.940 | −5.84 |
| JS, same subsample, **5% noise** | 1,768 | | 1.2% | 3.6% | 8.3% | 17% | 3.6% | −0.940 | −5.81 |
| JS, 1,000-point subsample | 899 | | 0.78% | 2.8% | 7.0% | 16% | 3.1% | −0.908 | −5.76 |
| JS, all points (seed 0 / seed 1) | ~5,870 | ~2 min | 0.56% | 1.9% | 5.3% | 14% | 2.3% | −0.926 / −0.952 | −5.80 / −5.87 |
| JS, 16³, all points, 3000+1500 | 5,848 | | 0.56% | 1.9% | 5.2% | 15% | 2.3% | −0.912 | −5.76 |
| JS, half budget (1000 + 600), subsample | 1,768 | ~16 s | 1.8% | 5.6% | 12% | 25% | 5.1% | **wrong**: +u_x −0.47 | |
| JS, minibatch-1024 Adam ×6000 + 1000 L-BFGS | 5,848 | | 0.78% | 2.7% | 8.0% | 23% | 2.9% | **wrong**: +u_x −0.48 | |

Burgers (true 0.1·u_xx − u·u_x): Python 26 s, coefficients 0.0997 / −0.9975;
JS all points 0.099 / −0.977; JS 1,000-point subsample 0.100 / −0.991.

Takeaways:
- The browser recovers the right terms at the "standard" budget on every run
  tried (2 seeds, 5% noise, two subsample sizes), with coefficients 1–9% off,
  versus <1% for Python.
- **The gap is the optimiser, not float precision or network size.** Python
  with the *same* 32³ net and step counts gets u_xxx to 4.9%; the JS run gets
  9.6–14%. PyTorch's L-BFGS uses a strong-Wolfe line search and history 50;
  `src/mlp.js` uses Armijo backtracking and history 20. Porting a strong-Wolfe
  search is the obvious next step.
- Fitting a 2,000-point subsample is as accurate as fitting all points and
  ~3× cheaper. Derivatives are still evaluated everywhere.
- Too little training does not just give noisier coefficients: it gives a
  **different, wrong equation** (a u_x advection term in a mixture). That is
  the KdV soliton near-degeneracy the earlier review found, and it is exactly
  what a learning replay should show rather than hide.
- Minibatch Adam is cheaper per step but the final fit is worse; not worth it.

### What the replay looks like (one run, standard budget)

Discovered terms during training (`results/node_accuracy_runs.jsonl`, `trace`):

| Step | u_xxx error | Terms picked |
|---|---|---|
| 0–200 | ~100% | junk, 4–5 terms |
| 300–1000 (Adam) | 77% → 48% | **u_t = −1.1·u_x** (pure advection: "solitons move right") |
| 1500–2000 (Adam) | 46% | u_x, u_xxx, u·u_x mixture |
| 2050–2100 (L-BFGS) | 29% → 25% | mixture, u_x shrinking |
| 2200 onward | 18% → 10% | **u_xxx and u·u_x only**, converging to −0.97, −5.92 |

So the replay has a story: first a travelling-wave law, then a wrong mixture,
then KdV. At 742 of 746 checkpoints across all 14 runs (KdV and Burgers), the
errors are ordered u < u_x < u_xx < u_xxx; the 4 exceptions are early
Burgers checkpoints where u_x and u_xx are tied near 76%. That says higher
derivatives are always worse, not yet that they are learned *later*. This is one dataset and two seeds; the derivative-dynamics
thread should confirm it before the app claims it.

## 4. STLSQ + cross-validation in JS

Port of `stlsq`/`select_support` (40 thresholds, 5 folds, 6 terms,
Householder QR least squares). On 5,130 interior KdV rows: **46–47 ms**
(container), 257 ms (×4), 307 ms (×6). On exact derivatives it returns
exactly −1·u_xxx − 6·u·u_x. Interactive.

## 5. Growth sandbox

Ballistic deposition, 1,024 columns: **40–54 million particles/s**
(container), 10 M/s (×4), 7.7 M/s (×6). One animation frame of 20 monolayers
plus drawing: 0.4 ms (2.5–2.9 ms throttled). Coarse-grain fit over 200
snapshots: 4–5 ms (32–37 ms throttled). A 4-tilt velocity test (λ from v(m))
takes 11–12 ms (65–76 ms throttled), so dozens of repeats for error bars are
affordable. The fit itself is the naive one the review showed to be biased;
this only answers the speed question.

## 6. Responsiveness

Training in a Web Worker keeps the page smooth: the longest gap between
animation frames during a full training run was 26 ms (container) and 59 ms
with the main thread throttled ×4 and a Pixel 7 viewport. The layout works at
phone width (screenshot checked).

## Recommended architecture (from these numbers)

- Static site, no backend needed for the core experience.
- Hand-written JS engine (or TF.js-wasm, similar speed) for training, run in a
  Web Worker; Taylor-mode jets for derivatives; STLSQ+CV in JS. No GPU needed.
- Precompute replays: ship recorded training traces (weights or derivative
  slices every N steps) as JSON for the hero experience, so phones play it
  instantly, and offer "train it yourself" (~35 s desktop, likely 2–3 min on a
  phone) as the second step.
- The existing FastAPI app on Render (`physforge.onrender.com`) can stay the
  heavy path for uploads: it already allows CORS from any origin, so a static
  page can `POST /api/upload` and poll `/api/jobs/{id}`. Expect free-tier cold
  starts. Nothing here touches that deployment.

## Not done / open

- Real phone and real laptop-GPU numbers (open `bench.html` on each).
- Strong-Wolfe L-BFGS in JS to close the accuracy gap with Python.
- Validation-loss early stopping is ported but untested at 10% noise.
- The growth canvas clips once the surface roughens; cosmetic.
