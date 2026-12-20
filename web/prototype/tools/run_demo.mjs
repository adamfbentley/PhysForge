// Drive index.html headlessly: node tools/run_demo.mjs [cpuThrottle] [standard|short] [phone]
// Note: DevTools CPU throttling does not slow the training Web Worker, so only
// the main-thread frame gaps are meaningful under throttling.
import { createRequire } from 'node:module'; import { spawn } from 'node:child_process';
const require = createRequire(import.meta.url); const pw = require(require('node:child_process').execSync('npm root -g').toString().trim() + '/playwright');
const throttle = +(process.argv[2] || 1), budget = process.argv[3] || 'quick', vp = process.argv[4] === 'phone';
const srv = spawn('node', [new URL('./serve.mjs', import.meta.url).pathname, '8091'], { stdio: 'ignore' }); await new Promise(r => setTimeout(r, 400));
const b = await pw.chromium.launch(); const ctx = await b.newContext(vp ? { ...pw.devices['Pixel 7'] } : { viewport: { width: 1100, height: 1400 }, deviceScaleFactor: 1 });
const p = await ctx.newPage(); p.on('pageerror', e => console.log('ERR', e.message)); p.on('console', m => m.type() === 'error' && console.log('console', m.text()));
const cdp = await ctx.newCDPSession(p); if (throttle > 1) await cdp.send('Emulation.setCPUThrottlingRate', { rate: throttle });
await p.goto('http://localhost:8091/index.html'); await p.waitForTimeout(1500);
await p.selectOption('#budget', budget); await p.click('#go');
const t0 = Date.now(); while (!(await p.evaluate(() => window.__demo.done)) && Date.now() - t0 < 1800e3) await p.waitForTimeout(2000);
const r = await p.evaluate(() => ({ done: window.__demo.done, frames: window.__demo.frames.length, maxFrameGapMs: window.__demo.maxFrameGapMs }));
console.log(JSON.stringify({ throttle, budget, phoneViewport: vp, ...r, done: { ...r.done, coefficients: r.done.coefficients } }));
await p.click('#tilt'); await p.waitForTimeout(500);
await p.screenshot({ path: `/tmp/demo_${budget}_${vp ? 'phone' : 'desk'}.png`, fullPage: true });
await b.close(); srv.kill();
