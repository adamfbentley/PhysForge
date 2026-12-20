import { MLP } from '../src/mlp.js';
const m = new MLP([2, 8, 8, 1], 1);
const x = [0.1, -0.5, 0.7, 0.2], t = [0.0, 0.3, 0.9, 0.5], u = [0.2, -0.1, 0.5, 0.0];
m.setNormalization([-1, 1], [0, 1], u);
const idx = [0, 1, 2, 3], g = new Float64Array(m.nParams);
m.lossAndGrad(x, t, u, idx, g);
let maxe = 0;
for (let i = 0; i < m.nParams; i += 7) { const p0 = m.params[i], h = 1e-6;
  m.params[i] = p0 + h; const a = m.lossAndGrad(x, t, u, idx); m.params[i] = p0 - h; const b = m.lossAndGrad(x, t, u, idx); m.params[i] = p0;
  maxe = Math.max(maxe, Math.abs((a - b) / (2 * h) - g[i])); }
console.log('grad max abs err', maxe);
// jets vs finite differences of the forward pass
const h = 1e-2, x0 = 0.3, t0 = 0.4;
const f = (xx, tt) => m.derivatives([xx], [tt], [0]).u[0];
const d = m.derivatives([x0], [t0], [0]);
const fd1 = (f(x0 + h, t0) - f(x0 - h, t0)) / (2 * h);
const fd2 = (f(x0 + h, t0) - 2 * f(x0, t0) + f(x0 - h, t0)) / h ** 2;
const fd3 = (f(x0 + 2 * h, t0) - 2 * f(x0 + h, t0) + 2 * f(x0 - h, t0) - f(x0 - 2 * h, t0)) / (2 * h ** 3);
const fdt = (f(x0, t0 + h) - f(x0, t0 - h)) / (2 * h);
console.log({ u_x: [d.u_x[0], fd1], u_xx: [d.u_xx[0], fd2], u_xxx: [d.u_xxx[0], fd3], u_t: [d.u_t[0], fdt] });
