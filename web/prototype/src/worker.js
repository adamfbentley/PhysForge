// Training runs here so the page stays responsive (measured: main-thread
// frame gaps while training are reported back as part of the demo).
import { trainAndDiscover } from './pipeline.js';
import { discover, interiorIndices } from './discovery.js';

self.onmessage = async (ev) => {
  const { data, opts, slice } = ev.data;
  const nx = data.nx, sliceIdx = Array.from({ length: nx }, (_, i) => slice * nx + i);
  const all = Array.from({ length: data.x.length }, (_, i) => i), interior = interiorIndices(data.x, data.t);
  const t0 = performance.now();
  let lastDisc = -Infinity, coefficients = {};
  for (const r of trainAndDiscover(data, { ...opts, chunk: 25 })) {
    if (r.stage === 'done') {
      self.postMessage({ type: 'done', errs: r.errs, coefficients: r.discovery.coefficients, timing: r.timing, wallMs: performance.now() - t0 });
      break;
    }
    const d = r.model.derivatives(data.x, data.t, sliceIdx);
    // re-run discovery about every 0.75 s of wall time (costs ~0.15 s on a laptop)
    if (performance.now() - lastDisc > 750) {
      const full = r.model.derivatives(data.x, data.t, all);
      coefficients = discover(full, interior).coefficients;
      lastDisc = performance.now();
    }
    self.postMessage({ type: 'frame', stage: r.stage, step: r.step, loss: r.loss, d, coefficients, wallMs: performance.now() - t0 });
  }
};
