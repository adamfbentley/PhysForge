// Static server for the prototype. node tools/serve.mjs [port] [--isolate]
// --isolate sends COOP/COEP headers (needed for multi-threaded WASM; GitHub
// Pages cannot send them).
import { createServer } from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join, normalize } from 'node:path';
const root = new URL('..', import.meta.url).pathname;
const port = +(process.argv[2] || 8000), isolate = process.argv.includes('--isolate');
const types = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json', '.wasm': 'application/wasm', '.css': 'text/css', '.md': 'text/plain' };
createServer(async (req, res) => {
  const path = normalize(decodeURIComponent(new URL(req.url, 'http://x').pathname)).replace(/^(\.\.[/\\])+/, '');
  try {
    const body = await readFile(join(root, path.endsWith('/') ? path + 'index.html' : path));
    const h = { 'Content-Type': types[extname(path)] || 'application/octet-stream', 'Cache-Control': 'no-store' };
    if (isolate) Object.assign(h, { 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' });
    res.writeHead(200, h); res.end(body);
  } catch { res.writeHead(404); res.end('not found'); }
}).listen(port, () => console.log(`http://localhost:${port}/ ${isolate ? '(cross-origin isolated)' : ''}`));
