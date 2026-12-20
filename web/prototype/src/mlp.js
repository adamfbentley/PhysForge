// Tiny tanh MLP u(x, t) in plain JavaScript, with:
//  - full-batch Adam on the data misfit (hand-written backprop),
//  - optional L-BFGS polish,
//  - exact derivatives u_x, u_xx, u_xxx, u_t by forward-mode Taylor
//    propagation (Faa di Bruno through each tanh layer).
//
// It mirrors app_simplified/app.py: inputs scaled to [-1, 1], output
// de-standardised inside the model, so derivatives are in data units.

export function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// out[o*N + n] = bias[o] + sum_i C[o*so + i*si] * src[i*N + n]   (unrolled by 4 over i)
// Unrolling matters: it is ~3.5x faster than the plain loop in V8.
function affine(out, src, C, so, si, nOut, nIn, N, bias) {
  for (let o = 0; o < nOut; o++) {
    const base = o * N, bo = bias ? bias[o] : 0;
    for (let n = 0; n < N; n++) out[base + n] = bo;
    let i = 0;
    for (; i + 3 < nIn; i += 4) {
      const c0 = C[o * so + i * si], c1 = C[o * so + (i + 1) * si], c2 = C[o * so + (i + 2) * si], c3 = C[o * so + (i + 3) * si];
      const q0 = i * N;
      for (let n = 0; n < N; n++) {
        const q = q0 + n;
        out[base + n] += c0 * src[q] + c1 * src[q + N] + c2 * src[q + 2 * N] + c3 * src[q + 3 * N];
      }
    }
    for (; i < nIn; i++) {
      const c = C[o * so + i * si], q0 = i * N;
      for (let n = 0; n < N; n++) out[base + n] += c * src[q0 + n];
    }
  }
}

// g[j*fin + k] = sum_n dz[j*N + n] * a[k*N + n]   (unrolled by 4 over k)
function outerSum(g, off, dz, a, fout, fin, N) {
  for (let j = 0; j < fout; j++) {
    const o = j * N;
    let k = 0;
    for (; k + 3 < fin; k += 4) {
      let s0 = 0, s1 = 0, s2 = 0, s3 = 0;
      const q0 = k * N;
      for (let n = 0; n < N; n++) {
        const d = dz[o + n], q = q0 + n;
        s0 += d * a[q]; s1 += d * a[q + N]; s2 += d * a[q + 2 * N]; s3 += d * a[q + 3 * N];
      }
      g[off + j * fin + k] = s0; g[off + j * fin + k + 1] = s1; g[off + j * fin + k + 2] = s2; g[off + j * fin + k + 3] = s3;
    }
    for (; k < fin; k++) {
      let s = 0; const q0 = k * N;
      for (let n = 0; n < N; n++) s += dz[o + n] * a[q0 + n];
      g[off + j * fin + k] = s;
    }
  }
}

export class MLP {
  constructor(sizes = [2, 32, 32, 32, 1], seed = 0) {
    this.sizes = sizes;
    const rnd = mulberry32(seed);
    this.W = [];
    this.b = [];
    let n = 0;
    for (let l = 0; l < sizes.length - 1; l++) n += sizes[l] * sizes[l + 1] + sizes[l + 1];
    this.nParams = n;
    this.params = new Float64Array(n); // flat storage, views below
    let off = 0;
    for (let l = 0; l < sizes.length - 1; l++) {
      const fin = sizes[l], fout = sizes[l + 1];
      const W = this.params.subarray(off, off + fin * fout); off += fin * fout;
      const b = this.params.subarray(off, off + fout); off += fout;
      // PyTorch nn.Linear default init: U(-1/sqrt(fin), 1/sqrt(fin))
      const bound = 1 / Math.sqrt(fin);
      for (let i = 0; i < W.length; i++) W[i] = (2 * rnd() - 1) * bound;
      for (let i = 0; i < b.length; i++) b[i] = (2 * rnd() - 1) * bound;
      this.W.push(W); // row-major [fout][fin]
      this.b.push(b);
    }
    this.inCenter = [0, 0]; this.inHalf = [1, 1]; this.outMean = 0; this.outStd = 1;
  }

  setNormalization(x, t, u) {
    const mm = (a) => { let lo = Infinity, hi = -Infinity; for (const v of a) { if (v < lo) lo = v; if (v > hi) hi = v; } return [lo, hi]; };
    const [xl, xh] = mm(x), [tl, th] = mm(t);
    this.inCenter = [(xh + xl) / 2, (th + tl) / 2];
    this.inHalf = [xh > xl ? (xh - xl) / 2 : 1, th > tl ? (th - tl) / 2 : 1];
    let m = 0; for (const v of u) m += v; m /= u.length;
    let s = 0; for (const v of u) s += (v - m) ** 2; s = Math.sqrt(s / u.length);
    this.outMean = m; this.outStd = s > 0 ? s : 1;
  }

  // Loss (standardised MSE) and gradient wrt all params, for points idx.
  // Activations are stored feature-major: A[l][j*N + n].
  lossAndGrad(x, t, u, idx, grad) {
    const N = idx.length, S = this.sizes, L = S.length - 1;
    if (!this._buf || this._buf.N !== N) {
      this._buf = { N, A: S.map((s) => new Float64Array(s * N)), D: S.map((s) => new Float64Array(s * N)) };
    }
    const { A, D } = this._buf;
    const a0 = A[0];
    for (let n = 0; n < N; n++) {
      const i = idx[n];
      a0[n] = (x[i] - this.inCenter[0]) / this.inHalf[0];
      a0[N + n] = (t[i] - this.inCenter[1]) / this.inHalf[1];
    }
    for (let l = 0; l < L; l++) {
      const aout = A[l + 1];
      affine(aout, A[l], this.W[l], S[l], 1, S[l + 1], S[l], N, this.b[l]);
      if (l < L - 1) for (let i = 0; i < aout.length; i++) aout[i] = Math.tanh(aout[i]);
    }
    // loss in standardised units: mean((z - (u-mean)/std)^2)
    const out = A[L], dOut = D[L];
    let loss = 0;
    for (let n = 0; n < N; n++) {
      const r = out[n] - (u[idx[n]] - this.outMean) / this.outStd;
      loss += r * r;
      dOut[n] = (2 * r) / N;
    }
    loss /= N;
    if (!grad) return loss;
    grad.fill(0);
    let off = this.nParams;
    for (let l = L - 1; l >= 0; l--) {
      const fin = S[l], fout = S[l + 1], W = this.W[l], ain = A[l];
      const dz = D[l + 1];
      off -= fin * fout + fout;
      const gb = off + fin * fout;
      for (let j = 0; j < fout; j++) {
        const o = j * N;
        let sb = 0; for (let n = 0; n < N; n++) sb += dz[o + n];
        grad[gb + j] = sb;
      }
      outerSum(grad, off, dz, ain, fout, fin, N);
      if (l > 0) {
        const din = D[l];
        affine(din, dz, W, 1, fin, fin, fout, N, null); // W^T dz
        for (let i = 0; i < din.length; i++) { const a = ain[i]; din[i] *= 1 - a * a; } // tanh'
      }
    }
    return loss;
  }

  // Forward-mode jets: returns {u, u_x, u_xx, u_xxx, u_t} (Float64Array) at points idx.
  derivatives(x, t, idx) {
    const N = idx.length, S = this.sizes, L = S.length - 1;
    // per layer: h, h1 (d/dx), h2, h3, ht (d/dt)
    let h = new Float64Array(2 * N), h1 = new Float64Array(2 * N), h2 = new Float64Array(2 * N),
      h3 = new Float64Array(2 * N), ht = new Float64Array(2 * N);
    const sx = 1 / this.inHalf[0], st = 1 / this.inHalf[1];
    for (let n = 0; n < N; n++) {
      const i = idx[n];
      h[n] = (x[i] - this.inCenter[0]) * sx; h[N + n] = (t[i] - this.inCenter[1]) * st;
      h1[n] = sx; ht[N + n] = st;
    }
    for (let l = 0; l < L; l++) {
      const fin = S[l], fout = S[l + 1], W = this.W[l], b = this.b[l], last = l === L - 1;
      const z = new Float64Array(fout * N), z1 = new Float64Array(fout * N), z2 = new Float64Array(fout * N),
        z3 = new Float64Array(fout * N), zt = new Float64Array(fout * N);
      affine(z, h, W, fin, 1, fout, fin, N, b);
      affine(z1, h1, W, fin, 1, fout, fin, N, null);
      affine(z2, h2, W, fin, 1, fout, fin, N, null);
      affine(z3, h3, W, fin, 1, fout, fin, N, null);
      affine(zt, ht, W, fin, 1, fout, fin, N, null);
      if (!last) {
        for (let i = 0; i < z.length; i++) {
          const y = Math.tanh(z[i]), d1 = 1 - y * y, d2 = -2 * y * d1, d3 = -2 * (d1 * d1 + y * d2);
          const a = z1[i], bb = z2[i];
          z1[i] = d1 * a;
          z2[i] = d2 * a * a + d1 * bb;
          z3[i] = d3 * a * a * a + 3 * d2 * a * bb + d1 * z3[i];
          zt[i] = d1 * zt[i];
          z[i] = y;
        }
      }
      h = z; h1 = z1; h2 = z2; h3 = z3; ht = zt;
    }
    const s = this.outStd;
    return {
      u: h.map((v) => v * s + this.outMean), u_x: h1.map((v) => v * s), u_xx: h2.map((v) => v * s),
      u_xxx: h3.map((v) => v * s), u_t: ht.map((v) => v * s),
    };
  }

  snapshot() { return Float64Array.from(this.params); }
  restore(p) { this.params.set(p); }
}

export class Adam {
  constructor(n, lr = 1e-3, b1 = 0.9, b2 = 0.999, eps = 1e-8) {
    Object.assign(this, { lr, b1, b2, eps, t: 0 });
    this.m = new Float64Array(n); this.v = new Float64Array(n);
  }
  step(p, g) {
    this.t++;
    const { b1, b2, eps, m, v } = this;
    const c1 = 1 - b1 ** this.t, c2 = 1 - b2 ** this.t, lr = this.lr;
    for (let i = 0; i < p.length; i++) {
      m[i] = b1 * m[i] + (1 - b1) * g[i];
      v[i] = b2 * v[i] + (1 - b2) * g[i] * g[i];
      p[i] -= (lr * (m[i] / c1)) / (Math.sqrt(v[i] / c2) + eps);
    }
  }
}

// L-BFGS with a backtracking Armijo line search. f(p, g) -> loss, fills g.
export function lbfgs(p, f, iters = 200, m = 20) {
  const n = p.length, g = new Float64Array(n), gNew = new Float64Array(n), d = new Float64Array(n),
    pNew = new Float64Array(n), S = [], Y = [], rho = [];
  let loss = f(p, g);
  const dot = (a, b) => { let s = 0; for (let i = 0; i < n; i++) s += a[i] * b[i]; return s; };
  for (let it = 0; it < iters; it++) {
    // two-loop recursion
    d.set(g);
    const alpha = [];
    for (let k = S.length - 1; k >= 0; k--) {
      const a = rho[k] * dot(S[k], d); alpha[k] = a;
      for (let i = 0; i < n; i++) d[i] -= a * Y[k][i];
    }
    if (S.length) { const k = S.length - 1, gam = dot(S[k], Y[k]) / dot(Y[k], Y[k]); for (let i = 0; i < n; i++) d[i] *= gam; }
    for (let k = 0; k < S.length; k++) {
      const bta = rho[k] * dot(Y[k], d);
      for (let i = 0; i < n; i++) d[i] += S[k][i] * (alpha[k] - bta);
    }
    let gd = dot(g, d);
    if (gd <= 0) { d.set(g); gd = dot(g, d); S.length = Y.length = rho.length = 0; }
    let step = S.length ? 1 : Math.min(1, 1e-3 / Math.sqrt(gd)), newLoss;
    for (let ls = 0; ls < 30; ls++) {
      for (let i = 0; i < n; i++) pNew[i] = p[i] - step * d[i];
      newLoss = f(pNew, gNew);
      if (newLoss <= loss - 1e-4 * step * gd) break;
      step *= 0.5;
    }
    if (!(newLoss < loss)) break;
    const s = new Float64Array(n), y = new Float64Array(n);
    for (let i = 0; i < n; i++) { s[i] = pNew[i] - p[i]; y[i] = gNew[i] - g[i]; }
    const sy = dot(s, y);
    if (sy > 1e-12) { S.push(s); Y.push(y); rho.push(1 / sy); if (S.length > m) { S.shift(); Y.shift(); rho.shift(); } }
    p.set(pNew); g.set(gNew); loss = newLoss;
  }
  return loss;
}
