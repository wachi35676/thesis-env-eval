// Screenshot helper for the Arena UFA adapter.
//
//   node render_view.mjs --work <work src> --view <view.json> --out <png> --port <p>
//
// Bundles render_entry.js (which imports the game's OWN client renderer modules from
// the working copy) with the game's own esbuild, serves it with the game's shipped
// models and textures on 127.0.0.1:<port>, and asks headless Edge (its own throwaway
// profile, no window) to render one 1280x720 frame to <out>. Never touches the desktop.
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, v, i, a) => {
  if (v.startsWith('--')) acc.push([v.slice(2), a[i + 1]]);
  return acc;
}, []));
const WORK = path.resolve(args.work);
const OUT = path.resolve(args.out);
const PORT = Number(args.port);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const EDGE = process.env.UFA_EDGE
  ?? 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'ufa-arena-render-'));
const req = createRequire(path.join(WORK, 'package.json'));
const esbuild = req('esbuild');

await esbuild.build({
  stdin: {
    contents: fs.readFileSync(path.join(HERE, 'render_entry.js'), 'utf8'),
    resolveDir: path.join(WORK, 'client', 'src'),
    sourcefile: 'render_entry.js',
    loader: 'js',
  },
  bundle: true, format: 'esm', target: 'es2022', outfile: path.join(tmp, 'bundle.js'),
  alias: { '@shared': path.join(WORK, 'shared') },
  nodePaths: [path.join(WORK, 'node_modules')],
  logLevel: 'error',
});
fs.copyFileSync(path.resolve(args.view), path.join(tmp, 'view.json'));
fs.writeFileSync(path.join(tmp, 'index.html'),
  '<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;height:100%;'
  + 'overflow:hidden;background:#000}canvas{display:block;width:100vw;height:100vh}</style>'
  + '</head><body><canvas id="c"></canvas><script type="module" src="bundle.js"></script>'
  + '</body></html>');

const PUBLIC = path.join(WORK, 'client', 'public');
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.glb': 'model/gltf-binary', '.gltf': 'model/gltf+json',
  '.obj': 'text/plain', '.mtl': 'text/plain', '.bin': 'application/octet-stream' };
const server = http.createServer((rq, rs) => {
  const rel = decodeURIComponent(rq.url.split('?')[0]).replace(/^\/+/, '') || 'index.html';
  const cands = [path.join(tmp, rel), path.join(PUBLIC, rel)];
  for (const f of cands) {
    if (!f.startsWith(tmp) && !f.startsWith(PUBLIC)) continue;
    if (fs.existsSync(f) && fs.statSync(f).isFile()) {
      rs.writeHead(200, { 'content-type': TYPES[path.extname(f).toLowerCase()] ?? 'application/octet-stream' });
      fs.createReadStream(f).pipe(rs);
      return;
    }
  }
  rs.writeHead(404); rs.end();
});
await new Promise((r) => server.listen(PORT, '127.0.0.1', r));

const profile = path.join(tmp, 'edge-profile');
const edge = spawn(EDGE, [
  '--headless=new', '--no-first-run', '--no-default-browser-check', '--disable-extensions',
  `--user-data-dir=${profile}`, '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
  '--hide-scrollbars', '--force-device-scale-factor=1', '--window-size=1280,720', '--virtual-time-budget=20000',
  `--screenshot=${OUT}`, `http://127.0.0.1:${PORT}/index.html`,
], { stdio: 'ignore', windowsHide: true });
const timer = setTimeout(() => { try { edge.kill(); } catch {} }, 120000);
const code = await new Promise((r) => edge.on('exit', r));
clearTimeout(timer);
server.close();
try { fs.rmSync(tmp, { recursive: true, force: true }); } catch {}
const ok = fs.existsSync(OUT) && fs.statSync(OUT).size > 1000;
console.log(`edge exit ${code}, png ${ok ? 'ok' : 'missing'}`);
process.exit(ok ? 0 : 1);
