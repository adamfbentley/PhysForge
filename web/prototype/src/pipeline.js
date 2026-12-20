// End-to-end discovery in the browser: fit surrogate -> derivatives -> STLSQ+CV.
// Shared by the node benchmark (tools/bench_node.mjs) and the browser page.

import { MLP, Adam, lbfgs, mulberry32 } from './mlp.js';
import { discover, interiorIndices } from './discovery.js';

export const now = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

export function addNoise(u, level, seed = 1) {
  if (!level) return Float64Array.from(u);
  const rnd = mulberry32(seed);
  let m = 0; for (const v of u) m += v; m /= u.length;
  let s = 0; for (const v of u) s += (v - m) ** 2; s = Math.sqrt(s / u.length);
  return Float64Array.from(u, (v) => { const g = Math.sqrt(-2 * Math.log(rnd() + 1e-300)) * Math.cos(2 * Math.PI * rnd()); return v + level * s * g; });
}

export function relErr(a, b, idx) {
  let num = 0, den = 0;
  for (const i of idx) { num += (a[i] - b[i]) ** 2; den += b[i] ** 2; }
  return Math.sqrt(num / den);
}

// Generator so the UI can draw between chunks; yields progress records.
export function* trainAndDiscover(data, {
  sizes = [2, 32, 32, 32, 1], adamSteps = 2000, lr0 = 1e-3, lrEnd = 1e-5,
  lbfgsIters = 300, lbfgsChunk = 25, valFraction = 0.1, seed = 0, noise = 0,
  chunk = 50, snapshotEvery = 0, batch = 0, traceEvery = 0, subsample = 0,
} = {}) {
  const { x, t } = data;
  const u = addNoise(data.u, noise, seed + 1);
  const n = x.length, rnd = mulberry32(seed + 7);
  const train = [], val = [];
  for (let i = 0; i < n; i++) {
    if (subsample && rnd() > subsample / n) continue; // fit on a random subset only
    (rnd() < valFraction ? val : train).push(i);
  }
  const all = Array.from({ length: n }, (_, i) => i);
  const interior = interiorIndices(x, t);
  const trace = [];
  // Derivative errors and discovered terms at this moment of training
  const traceNow = (stage, step) => {
    const d = model.derivatives(x, t, all);
    const rec = { stage, step, valLoss: model.lossAndGrad(x, t, u, val) };
    if (data.exact) {
      rec.u = relErr(d.u, data.u, interior);
      for (const k of ['u_x', 'u_xx', 'u_xxx', 'u_t']) rec[k] = relErr(d[k], data.exact[k], interior);
    }
    rec.coefficients = discover(d, interior, { seed }).coefficients;
    trace.push(rec);
  };
  const model = new MLP(sizes, seed);
  model.setNormalization(x, t, u);
  const g = new Float64Array(model.nParams);
  const opt = new Adam(model.nParams, lr0);
  const batchIdx = batch ? new Int32Array(batch) : null;
  const gamma = (lrEnd / lr0) ** (1 / Math.max(1, adamSteps));
  let best = { loss: Infinity, p: null };
  const checkpoint = () => {
    const v = model.lossAndGrad(x, t, u, val);
    if (v < best.loss) { best = { loss: v, p: model.snapshot() }; return true; }
    return false;
  };
  const timing = { adamMs: 0, lbfgsMs: 0, derivMs: 0, discoverMs: 0 };
  const snapshots = [];
  let t0 = now(), loss = NaN;
  for (let step = 0; step < adamSteps; step++) {
    let pts = train;
    if (batch && batch < train.length) {
      pts = batchIdx;
      for (let q = 0; q < batch; q++) pts[q] = train[(rnd() * train.length) | 0];
    }
    loss = model.lossAndGrad(x, t, u, pts, g);
    opt.step(model.params, g);
    opt.lr *= gamma;
    if (step % 50 === 0 || step === adamSteps - 1) checkpoint();
    if (snapshotEvery && step % snapshotEvery === 0) snapshots.push({ step, p: model.snapshot() });
    if (traceEvery && step % traceEvery === 0) { const tt = now(); traceNow('adam', step); t0 += now() - tt; }
    if ((step + 1) % chunk === 0) { timing.adamMs = now() - t0; yield { stage: 'adam', step: step + 1, loss, model }; }
  }
  timing.adamMs = now() - t0;
  model.restore(best.p);
  t0 = now();
  let stale = 0, done = 0;
  const f = (p, gg) => { const keep = model.snapshot(); model.restore(p); const l = model.lossAndGrad(x, t, u, train, gg); model.restore(keep); return l; };
  while (done < lbfgsIters) {
    loss = lbfgs(model.params, f, lbfgsChunk);
    done += lbfgsChunk;
    stale = checkpoint() ? 0 : stale + 1;
    if (traceEvery) { const tt = now(); traceNow('lbfgs', adamSteps + done); t0 += now() - tt; }
    timing.lbfgsMs = now() - t0;
    yield { stage: 'lbfgs', step: done, loss, model };
    if (stale >= 3 || !Number.isFinite(loss)) break;
  }
  model.restore(best.p);
  timing.lbfgsMs = now() - t0;

  t0 = now();
  const d = model.derivatives(x, t, all);
  timing.derivMs = now() - t0;
  t0 = now();
  const disc = discover(d, interior, { seed });
  timing.discoverMs = now() - t0;
  const errs = {};
  if (data.exact) {
    errs.u = relErr(d.u, data.u, interior);
    for (const k of ['u_x', 'u_xx', 'u_xxx', 'u_t']) errs[k] = relErr(d[k], data.exact[k], interior);
  }
  yield { stage: 'done', model, derivs: d, discovery: disc, errs, timing, valLoss: best.loss, snapshots, trace, nTrain: train.length };
}

export function runToEnd(data, opts) {
  let last;
  for (const r of trainAndDiscover(data, opts)) last = r;
  return last;
}
