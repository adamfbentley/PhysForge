// Run bench.html in headless Chromium and save the results.
// node tools/run_bench.mjs <outfile.json> [--throttle 4] [--query "full=1"] [--isolate]
// --throttle N uses Chrome DevTools CPU throttling (N times slower) as a rough
// stand-in for a phone. It is an emulation, not a phone measurement.
import { spawn } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
let pw; try { pw = require('playwright'); } catch { pw = require(require('node:child_process').execSync('npm root -g').toString().trim() + '/playwright'); }
const args = process.argv.slice(2), outFile = args[0];
const opt = (k, d) => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : d; };
const throttle = +opt('--throttle', 1), query = opt('--query', ''), isolate = args.includes('--isolate');
const port = 8100 + Math.floor(Math.random() * 800);
const server = spawn('node', [new URL('./serve.mjs', import.meta.url).pathname, String(port), ...(isolate ? ['--isolate'] : [])], { stdio: 'ignore' });
await new Promise((r) => setTimeout(r, 500));
const browser = await pw.chromium.launch({ args: ['--enable-unsafe-swiftshader', '--use-angle=swiftshader'] });
const page = await browser.newPage();
const cdp = await page.context().newCDPSession(page);
if (throttle > 1) await cdp.send('Emulation.setCPUThrottlingRate', { rate: throttle });
page.on('console', (m) => process.stderr.write('[page] ' + m.text() + '\n'));
await page.goto(`http://localhost:${port}/bench.html?${query}`);
const t0 = Date.now();
let last = '';
while (true) {
  await new Promise((r) => setTimeout(r, 2000));
  const txt = await page.$eval('#out', (e) => e.textContent);
  if (txt !== last) { process.stderr.write(txt.slice(last.length)); last = txt; }
  const done = await page.evaluate(() => window.__results?.done);
  if (done || Date.now() - t0 > 3600e3) break;
}
const res = await page.evaluate(() => window.__results);
res.cpuThrottle = throttle;
res.host = 'headless Chromium (Playwright) in the cloud container';
writeFileSync(outFile, JSON.stringify(res, null, 1));
await browser.close(); server.kill();
