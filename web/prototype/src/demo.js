import { BallisticDeposition, coarseGrainFit, tiltLambda } from './growth.js';
import { TERMS } from './discovery.js';

const $ = (id) => document.getElementById(id);
const TRUE = { 'u*u_x': -6, u_xxx: -1 };
const CH = ['u', 'u_x', 'u_xx', 'u_xxx'];
// standard: smallest budget that recovered KdV in every test run (RESULTS.md).
// short: half of it; in testing it ends on a wrong mixture that includes u_x.
const BUDGET = { standard: { adamSteps: 2000, lbfgsIters: 1000, subsample: 2000 }, short: { adamSteps: 1000, lbfgsIters: 600, subsample: 2000 } };
const SLICE = 30; // time index shown (after the solitons have interacted)
const demo = (window.__demo = { frames: [], maxFrameGapMs: 0, done: null });
let data;

function plot(cv, xs, ref, net, label) {
  const ctx = cv.getContext('2d'), W = cv.width, H = cv.height;
  ctx.clearRect(0, 0, W, H);
  let lo = Infinity, hi = -Infinity; for (const v of ref) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
  const pad = 0.15 * (hi - lo || 1); lo -= pad; hi += pad;
  const X = (i) => (i / (xs.length - 1)) * W, Y = (v) => H - ((Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * H;
  const line = (arr, col, w) => { ctx.strokeStyle = col; ctx.lineWidth = w; ctx.beginPath(); arr.forEach((v, i) => (i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)))); ctx.stroke(); };
  line(ref, '#bbb', 4); if (net) line(net, '#3a7bd5', 1.5);
  ctx.fillStyle = '#222'; ctx.font = '13px system-ui'; ctx.fillText(label, 6, 15);
  if (net) { let e = 0, n = 0; ref.forEach((v, i) => { e += (net[i] - v) ** 2; n += v * v; }); ctx.fillText(`rel. error ${(100 * Math.sqrt(e / n)).toFixed(1)}%`, W - 120, 15); }
}

function refSlice(key) {
  const nx = data.nx, o = SLICE * nx;
  return (key === 'u' ? data.u : data.exact[key]).slice(o, o + nx);
}

function show(frame) {
  CH.forEach((k, j) => plot($('c' + j), refSlice('u'), refSlice(k), frame?.d[k], k));
  const coefs = frame?.coefficients || {};
  const max = Math.max(6, ...Object.values(coefs).map(Math.abs));
  $('terms').innerHTML = TERMS.map((t) => {
    const c = coefs[t]; const w = c ? (100 * Math.abs(c)) / max : 0;
    return `<div><span style="width:4.5rem">${t}</span><span class="bar ${t in TRUE ? 'true' : ''}" style="width:${Math.max(w, 0.5)}%;opacity:${c ? 1 : 0.15}"></span><span>${c ? c.toFixed(3) : ''}</span></div>`;
  }).join('');
  if (frame) $('frameinfo').textContent = `${frame.stage} step ${frame.step}, ${(frame.wallMs / 1000).toFixed(1)} s`;
}

async function train() {
  data ??= await (await fetch('data/kdv.json')).json();
  demo.frames = []; demo.done = null; demo.maxFrameGapMs = 0;
  const opts = { ...BUDGET[$('budget').value], noise: +$('noise').value };
  const w = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
  $('go').disabled = true; $('status').textContent = 'training…';
  let last = performance.now(), running = true;
  const raf = () => { const n = performance.now(); demo.maxFrameGapMs = Math.max(demo.maxFrameGapMs, n - last); last = n; if (running) requestAnimationFrame(raf); };
  requestAnimationFrame(raf);
  w.onmessage = (ev) => {
    const m = ev.data;
    if (m.type === 'frame') {
      demo.frames.push(m);
      const s = $('scrub'); s.max = demo.frames.length - 1; s.value = s.max; s.disabled = false;
      show(m); $('status').textContent = `${m.stage} ${m.step}  loss ${m.loss.toExponential(2)}`;
    } else {
      running = false; demo.done = m; w.terminate(); $('go').disabled = false;
      $('status').textContent = `done in ${(m.wallMs / 1000).toFixed(1)} s. Derivative errors: ` + Object.entries(m.errs).map(([k, v]) => `${k} ${(100 * v).toFixed(1)}%`).join(', ');
      show({ ...demo.frames.at(-1), coefficients: m.coefficients });
    }
  };
  w.postMessage({ data, opts, slice: SLICE });
}
$('go').onclick = train;
$('scrub').oninput = (e) => show(demo.frames[+e.target.value]);

// growth sandbox
const bd = new BallisticDeposition(1024, 1);
const snaps = []; let paused = false;
const g = $('g'), gctx = g.getContext('2d');
function growthFrame() {
  if (!paused) {
    bd.deposit(1024 * 2);
    snaps.push(Float64Array.from(bd.h)); if (snaps.length > 150) snaps.shift();
    const l = 2 ** +$('gl').value; $('glv').textContent = `l = ${l}`;
    const h = bd.h, m = bd.meanHeight(), W = g.width, H = g.height;
    gctx.clearRect(0, 0, W, H);
    gctx.strokeStyle = '#999'; gctx.beginPath(); for (let i = 0; i < h.length; i++) gctx.lineTo((i / h.length) * W, H / 2 - (h[i] - m) * 3); gctx.stroke();
    gctx.strokeStyle = '#d53a3a'; gctx.lineWidth = 2; gctx.beginPath();
    for (let b = 0; b < h.length / l; b++) { let s = 0; for (let j = 0; j < l; j++) s += h[b * l + j]; gctx.lineTo(((b + 0.5) * l / h.length) * W, H / 2 - (s / l - m) * 3); }
    gctx.stroke(); gctx.lineWidth = 1;
    if (snaps.length > 20 && bd.deposited % (1024 * 20) === 0) {
      const f = coarseGrainFit(snaps, 2, l, 1);
      $('gfit').textContent = `t = ${bd.time.toFixed(0)}, width W = ${bd.width().toFixed(2)}; naive fit at l=${l}: dh/dt ≈ ${f.nu.toFixed(2)}·∇²h + ${(f.lambda / 2).toFixed(2)}·(∇h)² + ${f.v0.toFixed(2)}`;
    }
  }
  requestAnimationFrame(growthFrame);
}
requestAnimationFrame(growthFrame);
$('gpause').onclick = () => { paused = !paused; $('gpause').textContent = paused ? 'Resume' : 'Pause'; };
$('tilt').onclick = () => { const r = tiltLambda(); $('gtilt').textContent = `tilt test: v(m) at m = ${r.tilts.join(', ')} → ${r.velocities.map((v) => v.toFixed(3)).join(', ')}; λ ≈ ${r.lambda.toFixed(2)} (one short run, noisy)`; };

fetch('data/kdv.json').then((r) => r.json()).then((d) => { data = d; show(null); });
