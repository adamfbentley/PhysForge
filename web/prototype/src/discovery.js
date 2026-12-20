// Sparse regression for PDE discovery, ported from app_simplified/app.py:
// candidate library, STLSQ with unit-RMS column scaling, and support
// selection by K-fold cross-validation over a sweep of thresholds.

import { mulberry32 } from './mlp.js';

export const TERMS = ['u', 'u_x', 'u_xx', 'u_xxx', 'u*u_x', 'u²'];

export function buildLibrary(d, keep) {
  const rows = keep.length;
  const X = TERMS.map(() => new Float64Array(rows));
  const y = new Float64Array(rows);
  for (let r = 0; r < rows; r++) {
    const i = keep[r], u = d.u[i];
    X[0][r] = u; X[1][r] = d.u_x[i]; X[2][r] = d.u_xx[i]; X[3][r] = d.u_xxx[i];
    X[4][r] = u * d.u_x[i]; X[5][r] = u * u; y[r] = d.u_t[i];
  }
  return { X, y }; // X is column-major: X[term][row]
}

// Least squares on the given columns (column-major) and rows, via Householder QR.
export function lstsq(cols, y, rows) {
  const k = cols.length, m = rows ? rows.length : y.length;
  if (k === 0) return [];
  const A = cols.map((c) => { const a = new Float64Array(m); for (let r = 0; r < m; r++) a[r] = c[rows ? rows[r] : r]; return a; });
  const b = new Float64Array(m); for (let r = 0; r < m; r++) b[r] = y[rows ? rows[r] : r];
  for (let j = 0; j < k; j++) {
    const a = A[j];
    let norm = 0; for (let r = j; r < m; r++) norm += a[r] * a[r];
    norm = Math.sqrt(norm);
    if (norm === 0) continue;
    const alpha = a[j] > 0 ? -norm : norm;
    const v0 = a[j] - alpha;
    // v = [v0, a[j+1..]]; H = I - 2 vv^T / v^T v
    let vtv = v0 * v0; for (let r = j + 1; r < m; r++) vtv += a[r] * a[r];
    const apply = (c) => {
      let s = v0 * c[j]; for (let r = j + 1; r < m; r++) s += a[r] * c[r];
      const f = (2 * s) / vtv;
      c[j] -= f * v0; for (let r = j + 1; r < m; r++) c[r] -= f * a[r];
    };
    for (let jj = j + 1; jj < k; jj++) apply(A[jj]);
    apply(b);
    a[j] = alpha; // R diagonal (below-diagonal entries of column j now unused)
  }
  const x = new Array(k).fill(0);
  for (let j = k - 1; j >= 0; j--) {
    let s = b[j]; for (let jj = j + 1; jj < k; jj++) s -= A[jj][j] * x[jj];
    x[j] = Math.abs(A[j][j]) > 1e-300 ? s / A[j][j] : 0;
  }
  return x;
}

export function stlsq(X, y, threshold) {
  const k = X.length, m = y.length;
  const scale = X.map((c) => { let s = 0; for (let r = 0; r < m; r++) s += c[r] * c[r]; s = Math.sqrt(s / m); return s < 1e-10 ? 1 : s; });
  const Xn = X.map((c, j) => c.map((v) => v / scale[j]));
  let active = new Array(k).fill(true), coef = new Array(k).fill(0);
  for (let it = 0; it <= k; it++) {
    coef = new Array(k).fill(0);
    const idx = active.map((a, j) => (a ? j : -1)).filter((j) => j >= 0);
    const sol = lstsq(idx.map((j) => Xn[j]), y);
    idx.forEach((j, q) => { coef[j] = sol[q]; });
    const maxc = Math.max(...coef.map(Math.abs));
    if (maxc === 0) break;
    const next = coef.map((c) => Math.abs(c) >= threshold * maxc);
    if (next.every((a, j) => a === active[j])) break;
    active = next;
  }
  return coef.map((c, j) => c / scale[j]);
}

function cvResidual(X, y, support, folds, nFolds) {
  const m = y.length;
  let yy = 0; for (let r = 0; r < m; r++) yy += y[r] * y[r];
  const cols = X.filter((_, j) => support[j]);
  if (yy === 0 || cols.length === 0) return 1;
  let se = 0;
  for (let f = 0; f < nFolds; f++) {
    const train = [], test = [];
    for (let r = 0; r < m; r++) (folds[r] === f ? test : train).push(r);
    const c = lstsq(cols, y, train);
    for (const r of test) { let p = 0; for (let q = 0; q < cols.length; q++) p += c[q] * cols[q][r]; se += (y[r] - p) ** 2; }
  }
  return Math.sqrt(se / yy);
}

export function geomspace(a, b, n) { return Array.from({ length: n }, (_, i) => a * (b / a) ** (i / (n - 1))); }

export function selectSupport(X, y, { tolerance = 0.02, nFolds = 5, thresholds = geomspace(0.005, 0.9, 40), seed = 0 } = {}) {
  const rnd = mulberry32(seed);
  const folds = Int32Array.from({ length: y.length }, () => Math.floor(rnd() * nFolds));
  const cand = new Map();
  for (const thr of thresholds) {
    const sup = stlsq(X, y, thr).map((c) => c !== 0);
    const key = sup.map(Number).join('');
    if (!cand.has(key)) cand.set(key, { support: sup, thrs: [] });
    cand.get(key).thrs.push(thr);
  }
  const scored = [];
  for (const { support, thrs } of cand.values()) {
    if (support.some(Boolean)) scored.push({ residual: cvResidual(X, y, support, folds, nFolds), n: support.filter(Boolean).length, support, thrs });
  }
  const best = Math.min(...scored.map((s) => s.residual));
  const eligible = scored.filter((s) => s.residual <= best + tolerance).sort((a, b) => a.n - b.n || a.residual - b.residual);
  const pick = eligible[0];
  return { support: pick.support, threshold: Math.sqrt(Math.min(...pick.thrs) * Math.max(...pick.thrs)), residual: pick.residual, candidates: scored };
}

export function interiorIndices(x, t, edge = 0.05) {
  const rng = (a) => { let lo = Infinity, hi = -Infinity; for (const v of a) { lo = Math.min(lo, v); hi = Math.max(hi, v); } return [lo, hi]; };
  const [xl, xh] = rng(x), [tl, th] = rng(t), mx = edge * (xh - xl), mt = edge * (th - tl);
  const keep = [];
  for (let i = 0; i < x.length; i++) if (x[i] > xl + mx && x[i] < xh - mx && t[i] > tl + mt && t[i] < th - mt) keep.push(i);
  return keep;
}

// Full discovery: support by CV, then STLSQ on that support's threshold.
export function discover(d, keep, opts = {}) {
  const { X, y } = buildLibrary(d, keep);
  const sel = selectSupport(X, y, opts);
  const coef = stlsq(X, y, sel.threshold);
  const out = {};
  TERMS.forEach((name, j) => { if (coef[j] !== 0) out[name] = coef[j]; });
  return { coefficients: out, ...sel };
}
