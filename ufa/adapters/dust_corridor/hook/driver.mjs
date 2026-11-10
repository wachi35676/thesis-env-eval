// UFA driver for Dust Corridor: serves the built game from the adapter's working
// copy, opens it in a HEADLESS browser through playwright-core, injects
// ufa_hook.js, and answers newline-delimited JSON commands on a local TCP port.
//
//   node driver.mjs --port P --http-port H --dist DIR --playwright PATH
//                   [--channel msedge] [--width 1280 --height 720]
//
// Commands: {cmd:"info"} {cmd:"reset",seed} {cmd:"step",action} {cmd:"screenshot",path}
//           {cmd:"close"}.  Every reply is one JSON line; errors are {error: "..."}.
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, v, i, a) => {
  if (v.startsWith('--')) acc.push([v.slice(2), a[i + 1]]);
  return acc;
}, []));
const PORT = Number(args.port), HTTP_PORT = Number(args['http-port']);
const DIST = path.resolve(args.dist);
const W = Number(args.width || 1280), H = Number(args.height || 720);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const HOOK = fs.readFileSync(path.join(HERE, 'ufa_hook.js'), 'utf8');
const log = (...m) => console.log(new Date().toISOString(), ...m);

const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css',
  '.png': 'image/png', '.svg': 'image/svg+xml', '.json': 'application/json' };
const server = http.createServer((req, res) => {
  let p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
  if (p === '/') p = '/index.html';
  const f = path.join(DIST, path.normalize(p));
  if (!f.startsWith(DIST) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) {
    res.writeHead(404); res.end(); return;
  }
  res.writeHead(200, { 'content-type': MIME[path.extname(f)] || 'application/octet-stream' });
  fs.createReadStream(f).pipe(res);
});
await new Promise((r) => server.listen(HTTP_PORT, '127.0.0.1', r));
log('http on', HTTP_PORT);

const pw = await import(pathToFileURL(path.join(args.playwright, 'index.mjs')).href);
const chromium = pw.chromium ?? pw.default.chromium;
const launchOpts = {
  headless: true,
  args: ['--use-gl=angle', '--use-angle=gl', '--enable-unsafe-swiftshader',
    '--ignore-gpu-blocklist', '--disable-frame-rate-limit',
    '--autoplay-policy=no-user-gesture-required', '--mute-audio'],
};
if (args.channel && args.channel !== 'bundled') launchOpts.channel = args.channel;
const browser = await chromium.launch(launchOpts);
const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
// Offline guard: abort any request that leaves the local static server.
await page.route('**/*', (route) => {
  const u = route.request().url();
  if (u.startsWith(`http://127.0.0.1:${HTTP_PORT}/`) || u.startsWith('data:') || u.startsWith('blob:')) return route.continue();
  log('blocked external request', u.slice(0, 200));
  return route.abort();
});
// Rollout 2026-11-08 bug injection (absent by default, then nothing below runs).
// --ufa-bugs <id,id> sets window.UFA_BUGS before any game script, the one guard list every
// guarded block reads once at module load. --bug-obs 1 turns on the hook's observation-only
// fields that the armed set's gates and oracles read.
if (args['ufa-bugs']) await page.addInitScript((ids) => { window.UFA_BUGS = ids; }, String(args['ufa-bugs']).split(','));
page.on('console', (m) => { if (m.type() === 'error') log('console.error', m.text().slice(0, 300)); });
page.on('pageerror', (e) => log('pageerror', String(e).slice(0, 300)));
await page.goto(`http://127.0.0.1:${HTTP_PORT}/index.html${args.query ? "?" + args.query : ""}`);
await page.waitForFunction(() => window.__ready === true, null, { timeout: 180000 });
if (args['bug-obs'] === '1') await page.evaluate(() => { window.__UFA_BUG_OBS__ = true; });
await page.evaluate(HOOK);
const info = await page.evaluate(() => window.__ufa.init());
log('hook ready', JSON.stringify(info));

async function handle(msg) {
  switch (msg.cmd) {
    case 'info': return await page.evaluate(() => window.__ufa.info());
    case 'reset': return await page.evaluate((s) => window.__ufa.reset(s), msg.seed ?? 1);
    case 'step': return await page.evaluate((a) => window.__ufa.step(a), msg.action);
    case 'screenshot': {
      await page.evaluate(() => window.__ufa.render());
      await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => r())));
      await page.locator('#scene').screenshot({ path: msg.path });
      return { ok: true, path: msg.path };
    }
    case 'debug': return await page.evaluate(() => window.__ufa.debug());
    case 'close': return { ok: true, closing: true };
    default: return { error: `unknown cmd ${msg.cmd}` };
  }
}

async function shutdown(code = 0) {
  try { await browser.close(); } catch { /* gone */ }
  try { server.close(); } catch { /* gone */ }
  process.exit(code);
}

const tcp = net.createServer((sock) => {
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
        let msg, reply;
        try { msg = JSON.parse(line); reply = await handle(msg); }
        catch (e) { reply = { error: String(e && e.stack || e).slice(0, 2000) }; }
        sock.write(JSON.stringify(reply) + '\n');
        if (msg && msg.cmd === 'close') setTimeout(() => shutdown(0), 50);
      });
    }
  });
  sock.on('close', () => { log('client closed'); shutdown(0); });
  sock.on('error', () => {});
});
tcp.listen(PORT, '127.0.0.1', () => log('ufa tcp on', PORT));

// Idle watchdog: if nobody connects within 120 s, exit.
setTimeout(() => { if (tcp.connections === 0) { log('no client, exiting'); shutdown(3); } }, 120000).unref?.();
