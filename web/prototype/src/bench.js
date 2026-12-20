// Browser feasibility benchmark. Open bench.html; results appear on the page
// and in window.__results (read by tools/run_bench.mjs).
//   bench.html?full=1        also run the end-to-end KdV pipeline (minutes)
//   bench.html?backends=cpu,wasm,webgl   choose TF.js backends

import { MLP } from './mlp.js';
import { discover, interiorIndices } from './discovery.js';
import { runToEnd, relErr, now } from './pipeline.js';
import { BallisticDeposition, coarseGrainFit, tiltLambda } from './growth.js';
import { makeTfModel, tfTrainStep, tfDerivatives, tfDerivativesNested } from './tfjs_mlp.js';

const params = new URLSearchParams(location.search);
const out = document.getElementById('out');
const results = { userAgent: navigator.userAgent, hardwareConcurrency: navigator.hardwareConcurrency, crossOriginIsolated: self.crossOriginIsolated, started: new Date().toISOString() };
window.__results = results;
const log = (s) => { out.textContent += s + '\n'; };
const pause = () => new Promise((r) => setTimeout(r, 0));
const r3 = (v) => +(+v).toPrecision(3);

function timeIt(fn, minMs = 400, minReps = 3) {
  fn(); // warm-up
  let reps = 0; const t0 = now();
  while (reps < minReps || now() - t0 < minMs) { fn(); reps++; }
  return (now() - t0) / reps;
}

function loadScript(src) {
  return new Promise((res, rej) => { const s = document.createElement('script'); s.src = src; s.onload = res; s.onerror = rej; document.head.appendChild(s); });
}

async function loadTf() {
  const CDN = 'https://cdn.jsdelivr.net/npm/@tensorflow/';
  try { await loadScript('vendor/tf.min.js'); await loadScript('vendor/tf-backend-wasm.min.js'); results.tfjsSource = 'vendor'; return 'vendor/'; }
  catch { await loadScript(CDN + 'tfjs@4.22.0/dist/tf.min.js'); await loadScript(CDN + 'tfjs-backend-wasm@4.22.0/dist/tf-backend-wasm.min.js'); results.tfjsSource = 'cdn'; return CDN + 'tfjs-backend-wasm@4.22.0/dist/'; }
}

async function main() {
  const data = await (await fetch('data/kdv.json')).json();
  const { x, t } = data, u = Float64Array.from(data.u), N = x.length;
  const all = Array.from({ length: N }, (_, i) => i);
  log(`KdV data: ${N} points. ${navigator.userAgent}`);

  // 1. Hand-written engine
  results.hand = [];
  for (const sizes of [[2, 16, 16, 16, 1], [2, 32, 32, 32, 1], [2, 64, 64, 64, 1]]) {
    const m = new MLP(sizes, 0); m.setNormalization(x, t, u);
    const g = new Float64Array(m.nParams);
    const full = timeIt(() => m.lossAndGrad(x, t, u, all, g));
    const b1024 = all.slice(0, 1024);
    const mini = timeIt(() => m.lossAndGrad(x, t, u, b1024, g));
    const jets = timeIt(() => m.derivatives(x, t, all));
    const rec = { net: sizes.join('-'), params: m.nParams, stepFullMs: r3(full), stepBatch1024Ms: r3(mini), jetsAllPointsMs: r3(jets) };
    results.hand.push(rec); log('hand ' + JSON.stringify(rec)); await pause();
  }

  // 2. STLSQ + CV on exact derivatives (timing + sanity: should give -6 u*u_x - 1 u_xxx)
  const interior = interiorIndices(x, t);
  const exactD = { u, ...data.exact };
  let disc;
  const discMs = timeIt(() => { disc = discover(exactD, interior); }, 500);
  results.stlsq = { rows: interior.length, terms: 6, thresholds: 40, folds: 5, ms: r3(discMs), coefficientsOnExactDerivatives: Object.fromEntries(Object.entries(disc.coefficients).map(([k, v]) => [k, r3(v)])) };
  log('stlsq+cv ' + JSON.stringify(results.stlsq)); await pause();

  // 3. Growth
  {
    const bd = new BallisticDeposition(1024, 1);
    const n = 1024 * 500; const t0 = now(); bd.deposit(n); const ms = now() - t0;
    const canvas = document.getElementById('cv'), ctx = canvas.getContext('2d');
    const frame = () => {
      bd.deposit(1024 * 20);
      const h = bd.h, m = bd.meanHeight();
      ctx.clearRect(0, 0, canvas.width, canvas.height); ctx.beginPath();
      for (let i = 0; i < h.length; i++) ctx.lineTo((i / h.length) * canvas.width, canvas.height / 2 - (h[i] - m) * 2);
      ctx.stroke();
    };
    const frameMs = timeIt(frame, 400);
    const snaps = []; for (let s = 0; s < 200; s++) { bd.deposit(1024 * 2); snaps.push(Float64Array.from(bd.h)); }
    const cgMs = timeIt(() => coarseGrainFit(snaps, 2, 4, 1));
    let tilt; const tiltMs = timeIt(() => { tilt = tiltLambda(); }, 200, 1);
    results.growth = { particlesPerSec: r3((n / ms) * 1000), frameMs_L1024_20layers_plusDraw: r3(frameMs), coarseGrainFit_200snaps_ms: r3(cgMs), tiltTest_ms: r3(tiltMs), tiltLambda: r3(tilt.lambda) };
    log('growth ' + JSON.stringify(results.growth)); await pause();
  }

  // 4. TF.js backends
  const wasmPath = await loadTf();
  const tf = window.tf;
  tf.wasm?.setWasmPaths?.(wasmPath);
  results.tfjs = { version: tf.version.tfjs, backends: [] };
  const want = (params.get('backends') || 'cpu,wasm,webgl,webgpu').split(',');
  const ref = new MLP([2, 32, 32, 32, 1], 0); ref.setNormalization(x, t, u);
  const refD = ref.derivatives(x, t, all);
  for (const be of want) {
    const rec = { backend: be };
    try {
      if (!(await tf.setBackend(be))) throw new Error('setBackend returned false');
      await tf.ready();
      const X = tf.tensor2d(Float32Array.from(x), [N, 1]), T = tf.tensor2d(Float32Array.from(t), [N, 1]);
      const U = tf.tensor2d(Float32Array.from(u, (v) => (v - ref.outMean) / ref.outStd), [N, 1]);
      const m = makeTfModel(tf, ref);
      const opt = tf.train.adam(1e-3);
      rec.stepFullMs = r3(timeIt(() => { const l = tfTrainStep(tf, m, opt, X, T, U); l.dataSync(); l.dispose(); }, 600));
      let D;
      rec.jetsAllPointsMs = r3(timeIt(() => { if (D) Object.values(D).forEach((v) => v.dispose()); D = tfDerivatives(tf, m, X, T, m.c, m.h); D.u_xxx.dataSync(); }, 400));
      // agreement of tf jets with the float64 engine, same (pre-training) weights
      const fresh = makeTfModel(tf, ref); const D2 = tfDerivatives(tf, fresh, X, T, fresh.c, fresh.h);
      rec.jetsRelDiffVsHand = Object.fromEntries(['u_x', 'u_xx', 'u_xxx', 'u_t'].map((k) => [k, r3(relErr(D2[k].dataSync(), refD[k], all))]));
      try {
        const nested = tfDerivativesNested(tf, fresh, X.slice(0, 200), T.slice(0, 200));
        const idx = all.slice(0, 200);
        rec.nestedGrad = Object.fromEntries(['u_x', 'u_xx', 'u_xxx'].map((k) => [k, r3(relErr(nested[k].dataSync(), refD[k], idx))]));
      } catch (e) { rec.nestedGrad = 'throws: ' + e.message.slice(0, 60); }
      tf.disposeVariables(); [X, T, U].forEach((v) => v.dispose());
    } catch (e) { rec.error = String(e.message || e).slice(0, 120); }
    results.tfjs.backends.push(rec); log('tfjs ' + JSON.stringify(rec)); await pause();
  }

  // 5. Optional end-to-end pipeline in the browser
  if (params.get('full')) {
    const opts = JSON.parse(params.get('opts') || '{"adamSteps":2000,"lbfgsIters":1000}');
    log('running end-to-end KdV pipeline ' + JSON.stringify(opts) + ' ...'); await pause();
    const t0 = now(); const r = runToEnd(data, opts);
    results.full = { opts, totalS: r3((now() - t0) / 1000), timing: Object.fromEntries(Object.entries(r.timing).map(([k, v]) => [k, r3(v)])), errs: Object.fromEntries(Object.entries(r.errs).map(([k, v]) => [k, r3(v)])), coefficients: Object.fromEntries(Object.entries(r.discovery.coefficients).map(([k, v]) => [k, r3(v)])) };
    log('full ' + JSON.stringify(results.full));
  }
  results.done = true; log('done'); document.getElementById('copy').disabled = false;
}
main().catch((e) => { results.error = String(e.stack || e); results.done = true; log('ERROR ' + e.stack); });

document.getElementById('copy').addEventListener('click', async () => {
  const text = JSON.stringify(results);
  try { await navigator.clipboard.writeText(text); document.getElementById('copied').textContent = 'copied'; }
  catch { out.textContent += '\n' + text; document.getElementById('copied').textContent = 'clipboard refused: JSON added below, select and copy it'; }
});
