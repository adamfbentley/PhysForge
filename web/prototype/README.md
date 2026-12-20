# Browser prototype (feasibility only)

Answers one question: can PhysForge's discovery pipeline (neural surrogate →
derivatives → STLSQ with cross-validation) and the growth sandbox run
client-side in a browser, including on a phone? Measurements and conclusions
are in [RESULTS.md](RESULTS.md). Nothing here touches `app_simplified/` or the
Render deployment.

| File | What it is |
|---|---|
| `index.html`, `src/demo.js`, `src/worker.js` | Demo: trains on KdV in a Web Worker, plots u…u_xxx against the reference at one time slice, shows the terms sparse regression picks as training goes, with a replay slider. Below: live ballistic deposition with coarse-graining and a tilt test. |
| `bench.html`, `src/bench.js` | Speed benchmark for the current device (hand-written engine, TF.js cpu/wasm/webgl, STLSQ+CV, growth). `?full=1` also runs the whole KdV discovery. Has a Copy results button. |
| `src/mlp.js` | Plain-JS tanh MLP: backprop, Adam, L-BFGS, forward-mode Taylor derivatives. |
| `src/tfjs_mlp.js` | Same network in TF.js, including the nested-`tf.grad` version that fails. |
| `src/discovery.js` | Library, STLSQ, CV support selection (port of `app.py`). |
| `src/pipeline.js` | End-to-end run with training traces, shared by browser and node. |
| `src/growth.js` | Ballistic deposition, coarse-grain fit, tilt test. |
| `data/*.json` | KdV and Burgers samples plus reference derivatives (`tools/prepare_data.py`). |
| `tools/` | Data prep, Python reference, node accuracy runs, headless benchmark and demo runners, static server, TF.js vendoring. |
| `results/` | Raw outputs behind RESULTS.md. |

Run locally (Node 18+):

```sh
cd web/prototype
./tools/vendor.sh            # optional: local TF.js copy; otherwise loaded from jsDelivr
node tools/serve.mjs 8000    # then open http://localhost:8000/ and /bench.html
node tools/bench_node.mjs kdv '{"adamSteps":2000,"lbfgsIters":1000,"subsample":2000}'
python web/prototype/tools/python_reference.py kdv   # from the repo root, needs torch
```
