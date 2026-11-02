// UFA driver for BALLPOINT BREACH: static HTTP server for the built game, a CDP
// client (Node 22 built-in WebSocket, no npm packages) attached to a headless Edge
// that the Python adapter started, and a JSON-lines TCP control port for the adapter.
//
//   node driver.mjs --dist <dir> --http <port> --cdp <port> --ctl <port> --hook <dir>
//
// Control requests: {"cmd":"reset","seed":n} | {"cmd":"step","action":{...},"turn":rad,
// "pitch":rad} | {"cmd":"state"} | {"cmd":"screenshot","path":"..."} | {"cmd":"close"}.
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import path from 'node:path';

const args = Object.fromEntries(process.argv.slice(2).reduce((a, v, i, arr) => {
  if (v.startsWith('--')) a.push([v.slice(2), arr[i + 1]]);
  return a;
}, []));
const DIST = path.resolve(args.dist);
const HOOK = path.resolve(args.hook);
const log = (...m) => console.log(new Date().toISOString(), ...m);

// ---------------------------------------------------------------- static server
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.woff2': 'font/woff2',
  '.woff': 'font/woff', '.png': 'image/png', '.json': 'application/json', '.svg': 'image/svg+xml' };
const server = http.createServer((req, res) => {
  const u = new URL(req.url, 'http://x');
  let p = path.normalize(path.join(DIST, decodeURIComponent(u.pathname)));
  if (!p.startsWith(DIST)) { res.writeHead(403); res.end(); return; }
  if (fs.existsSync(p) && fs.statSync(p).isDirectory()) p = path.join(p, 'index.html');
  fs.readFile(p, (err, data) => {
    if (err) { res.writeHead(404); res.end(); return; }
    res.writeHead(200, { 'content-type': MIME[path.extname(p)] || 'application/octet-stream' });
    res.end(data);
  });
});
await new Promise((r) => server.listen(Number(args.http), '127.0.0.1', r));
log('http on', args.http);

// ---------------------------------------------------------------- CDP
async function getTarget() {
  const deadline = Date.now() + 40000;
  while (Date.now() < deadline) {
    try {
      const r = await fetch(`http://127.0.0.1:${args.cdp}/json/list`);
      const list = await r.json();
      const page = list.find((t) => t.type === 'page');
      if (page) return page.webSocketDebuggerUrl;
    } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error('no CDP page target');
}
const ws = new WebSocket(await getTarget());
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
let nextId = 1;
const pending = new Map();
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.id && pending.has(msg.id)) {
    const { res, rej } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) rej(new Error(JSON.stringify(msg.error))); else res(msg.result);
  } else if (msg.method === 'Runtime.exceptionThrown') {
    log('page exception', JSON.stringify(msg.params.exceptionDetails).slice(0, 400));
  }
};
ws.onclose = () => { log('cdp closed'); process.exit(3); };
const cdp = (method, params = {}) => new Promise((res, rej) => {
  const id = nextId++;
  pending.set(id, { res, rej });
  ws.send(JSON.stringify({ id, method, params }));
});
async function evaluate(expr) {
  const r = await cdp('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
}

await cdp('Page.enable');
await cdp('Runtime.enable');
await cdp('Emulation.setDeviceMetricsOverride', { width: 960, height: 540, deviceScaleFactor: 1, mobile: false });
await cdp('Page.addScriptToEvaluateOnNewDocument', { source: fs.readFileSync(path.join(HOOK, 'init.js'), 'utf8') });
await cdp('Page.navigate', { url: `http://127.0.0.1:${args.http}/?ufa=1` });
{
  const deadline = Date.now() + 60000;
  let ok = false;
  while (Date.now() < deadline) {
    try { ok = await evaluate('!!window.__UFA_GAME__'); } catch { ok = false; }
    if (ok) break;
    await new Promise((r) => setTimeout(r, 200));
  }
  if (!ok) throw new Error('game never exposed window.__UFA_GAME__');
}
await evaluate(fs.readFileSync(path.join(HOOK, 'hook.js'), 'utf8'));
const SENS = await evaluate('window.__UFA__.sens()');
log('game ready, sensitivity', SENS);

// ---------------------------------------------------------------- control port
async function handle(req) {
  switch (req.cmd) {
    case 'hello': return { ok: true, sens: SENS };
    case 'ping': return { ok: await evaluate('1') };
    case 'reset': return await evaluate(`window.__UFA__.reset(${Number(req.seed) >>> 0})`);
    case 'step': return await evaluate(`window.__UFA__.step(${JSON.stringify(req.action)}, ${Number(req.turn)}, ${Number(req.pitch)}, ${SENS})`);
    case 'state': return await evaluate('window.__UFA__.state()');
    case 'screenshot': {
      await evaluate('window.__UFA__.render()');
      const r = await cdp('Page.captureScreenshot', { format: 'png' });
      fs.writeFileSync(req.path, Buffer.from(r.data, 'base64'));
      return { ok: true, path: req.path };
    }
    case 'close': setTimeout(() => process.exit(0), 50); return { ok: true };
    default: return { error: `unknown cmd ${req.cmd}` };
  }
}
const ctl = net.createServer((sock) => {
  sock.setNoDelay(true);
  let buf = '';
  let chain = Promise.resolve();
  sock.on('data', (d) => {
    buf += d.toString('utf8');
    let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      chain = chain.then(async () => {
        let out;
        try { out = await handle(JSON.parse(line)); } catch (e) { out = { error: String(e && e.stack || e) }; }
        sock.write(JSON.stringify(out) + '\n');
      });
    }
  });
  sock.on('close', () => { log('adapter disconnected'); setTimeout(() => process.exit(0), 50); });
});
ctl.listen(Number(args.ctl), '127.0.0.1', () => log('ctl on', args.ctl));
