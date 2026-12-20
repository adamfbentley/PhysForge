// Lattice surface growth for the growth-sandbox feasibility test.
//  - Ballistic deposition (BD) on a ring of L columns, optional tilt
//    (helical boundary: h[-1] = h[L-1] - m*L, h[L] = h[0] + m*L).
//  - Coarse-graining: block average over l columns, then regress
//    dh/dt on [laplacian, (grad h)^2, 1] (as in analysis-2026-12-20/ew_coarse_grain_check.py).
//  - Tilt test: growth velocity v(m) = v0 + (lambda/2) m^2 gives lambda independently.
// The regression here is the naive one the review warned about (coarse
// Laplacian on block averages biases nu); it is only a speed test.

import { mulberry32 } from './mlp.js';
import { lstsq } from './discovery.js';

export class BallisticDeposition {
  constructor(L = 512, seed = 1, tilt = 0) {
    this.L = L; this.h = new Int32Array(L); this.rnd = mulberry32(seed); this.tilt = tilt; this.deposited = 0;
  }
  // Deposit n particles; one monolayer = L particles = unit time.
  deposit(n) {
    const { h, L, rnd } = this, shift = Math.round(this.tilt * L);
    for (let p = 0; p < n; p++) {
      const i = (rnd() * L) | 0;
      const left = i > 0 ? h[i - 1] : h[L - 1] - shift;
      const right = i < L - 1 ? h[i + 1] : h[0] + shift;
      let v = h[i] + 1;
      if (left > v) v = left;
      if (right > v) v = right;
      h[i] = v;
    }
    this.deposited += n;
  }
  get time() { return this.deposited / this.L; }
  meanHeight() { let s = 0; for (const v of this.h) s += v; return s / this.L; }
  width() { const m = this.meanHeight(); let s = 0; for (const v of this.h) s += (v - m) ** 2; return Math.sqrt(s / this.L); }
}

export function blockAverage(h, l) {
  const n = Math.floor(h.length / l), out = new Float64Array(n);
  for (let b = 0; b < n; b++) { let s = 0; for (let j = 0; j < l; j++) s += h[b * l + j]; out[b] = s / l; }
  return out;
}

// snaps: array of Float64Array/Int32Array heights at times separated by dt (monolayers)
export function coarseGrainFit(snaps, dt, l, lag = 1) {
  const C = snaps.map((h) => blockAverage(h, l));
  const n = C[0].length, rows = (C.length - lag) * n;
  const lap = new Float64Array(rows), g2 = new Float64Array(rows), one = new Float64Array(rows).fill(1), y = new Float64Array(rows);
  let r = 0;
  for (let s = 0; s + lag < C.length; s++) {
    const a = C[s], b = C[s + lag];
    for (let i = 0; i < n; i++) {
      const im = (i - 1 + n) % n, ip = (i + 1) % n;
      y[r] = (b[i] - a[i]) / (lag * dt);
      lap[r] = (a[ip] - 2 * a[i] + a[im]) / (l * l);
      const gx = (a[ip] - a[im]) / (2 * l);
      g2[r] = gx * gx;
      r++;
    }
  }
  const [nu, half_lambda, v0] = lstsq([lap, g2, one], y);
  return { nu, lambda: 2 * half_lambda, v0, rows };
}

// Tilt test: velocity at several small tilts (slope m, shift rounded to whole sites), then fit v = v0 + (lambda/2) m^2.
export function tiltLambda({ L = 256, tilts = [0, 0.1, 0.2, 0.3], warm = 200, measure = 400, seed = 3 } = {}) {
  const v = tilts.map((m, q) => {
    const bd = new BallisticDeposition(L, seed + q, m);
    bd.deposit(warm * L);
    const h0 = bd.meanHeight(), t0 = bd.time;
    bd.deposit(measure * L);
    return (bd.meanHeight() - h0) / (bd.time - t0);
  });
  const m2 = Float64Array.from(tilts, (m) => m * m), one = new Float64Array(tilts.length).fill(1);
  const [half, v0] = lstsq([m2, one], Float64Array.from(v));
  return { tilts, velocities: v, lambda: 2 * half, v0 };
}
