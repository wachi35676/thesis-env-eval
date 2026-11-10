#!/usr/bin/env node
// UFA driver for Claude of Duty. Started by adapter.py through ProcessGroup.
//  * serves the built game (a working copy of dist/) on --http-port
//  * runs headless Chromium (Playwright's own build, no window on the desktop)
//  * listens on --port for newline-delimited JSON from the Python adapter
// Commands: {cmd:"reset", seed}, {cmd:"step", action}, {cmd:"screenshot", path},
//           {cmd:"close"}. Each reply is one JSON line.
import http from 'node:http';
import net from 'node:net';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const args = Object.fromEntries(process.argv.slice(2).map((a) => {
  const m = a.match(/^--([^=]+)=(.*)$/); return m ? [m[1], m[2]] : [a, true];
}));
const PORT = Number(args.port);
const HTTP_PORT = Number(args['http-port']);
const DIST = path.resolve(args.dist);
const PW = args.playwright;
const W = Number(args.w ?? 640), H = Number(args.h ?? 360);
const QUALITY = args.q ?? 'low';
const HOOK = fs.readFileSync(path.join(path.dirname(new URL(import.meta.url).pathname.replace(/^\/(\w:)/, '$1')), 'ufa_hook.js'), 'utf8');

const log = (...a) => process.stderr.write(`[cod-driver] ${a.join(' ')}\n`);

// ---------------------------------------------------------------- static server
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css', '.json': 'application/json',
  '.png': 'image/png', '.wasm': 'application/wasm', '.map': 'application/json' };
const server = http.createServer((req, res) => {
  const u = decodeURIComponent(new URL(req.url, 'http://x').pathname);
  let f = path.join(DIST, u === '/' ? 'index.html' : u);
  if (!f.startsWith(DIST) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { 'Content-Type': MIME[path.extname(f)] ?? 'application/octet-stream' });
  fs.createReadStream(f).pipe(res);
});
await new Promise((r) => server.listen(HTTP_PORT, '127.0.0.1', r));

// ---------------------------------------------------------------- browser
const { chromium } = await import(pathToFileURL(PW).href);
const browser = await chromium.launch({
  headless: true,
  args: ['--ignore-gpu-blocklist', '--mute-audio', '--disable-frame-rate-limit',
    '--force-device-scale-factor=1', '--hide-scrollbars', '--autoplay-policy=no-user-gesture-required'],
});
const context = await browser.newContext({ viewport: { width: W, height: H } });
// Seed Math.random from the URL so every library draw (three uuids, any stray
// Math.random) is a function of the episode seed. Runs before any game script.
await context.addInitScript(() => {
  const p = new URLSearchParams(location.search);
  let s = (Number(p.get('ufa_seed') ?? 1) >>> 0) || 1;
  Math.random = function () {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
});
// Rollout 2026-11-08 bug injection (absent by default, then nothing below runs).
// --ufa-bugs=<id,id> sets window.UFA_BUGS before any game script, the one guard list
// every guarded block reads once at module load. --bug-obs=1 turns on the hook's
// observation-only fields that the armed set's gates and oracles read.
const UFA_BUGS = typeof args['ufa-bugs'] === 'string' && args['ufa-bugs'] ? args['ufa-bugs'].split(',') : null;
const BUG_OBS = args['bug-obs'] === '1';
if (UFA_BUGS) await context.addInitScript((ids) => { window.UFA_BUGS = ids; }, UFA_BUGS);
const page = await context.newPage();
const consoleErrors = [];
page.on('pageerror', (e) => { consoleErrors.push(String(e)); log('pageerror', String(e).slice(0, 300)); });

async function reset(seed) {
  const url = `http://127.0.0.1:${HTTP_PORT}/index.html?capture=1&lockstep=1&q=${QUALITY}&prewarm=0&ufa_seed=${seed >>> 0}`;
  const t0 = Date.now();
  await page.goto(url, { waitUntil: 'load', timeout: 120000 });
  await page.waitForFunction(() => window.__READY__ === true && !!window.__ENGINE__, null, { timeout: 180000 });
  if (BUG_OBS) await page.evaluate(() => { window.__UFA_BUG_OBS__ = true; });
  await page.evaluate(HOOK);
  const r = await page.evaluate((s) => window.__UFA__.resetEpisode(s), seed);
  r.boot_ms = Date.now() - t0;
  return r;
}

async function handle(msg) {
  switch (msg.cmd) {
    case 'reset': return await reset(Number(msg.seed ?? 1));
    case 'step': return { state: await page.evaluate((a) => window.__UFA__.step(a), msg.action) };
    case 'state': return { state: await page.evaluate(() => window.__UFA__.state()) };
    case 'screenshot': {
      await page.evaluate(() => window.__UFA__.render(3));
      await page.screenshot({ path: msg.path });
      return { ok: true };
    }
    case 'ping': return { ok: true };
    case 'close': return { ok: true, bye: true };
    default: return { error: `unknown cmd ${msg.cmd}` };
  }
}

async function shutdown(code = 0) {
  try { await browser.close(); } catch (_) {}
  try { server.close(); } catch (_) {}
  process.exit(code);
}

// ---------------------------------------------------------------- control channel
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
        let msg, reply;
        try { msg = JSON.parse(line); reply = await handle(msg); }
        catch (e) { reply = { error: String(e && e.stack || e).slice(0, 2000) }; }
        sock.write(JSON.stringify(reply) + '\n');
        if (msg && msg.cmd === 'close') { sock.end(); await shutdown(0); }
      });
    }
  });
  sock.on('close', () => { chain.then(() => shutdown(0)); });
  sock.on('error', () => {});
});
ctl.listen(PORT, '127.0.0.1', () => log(`listening ${PORT} http ${HTTP_PORT}`));
process.on('SIGTERM', () => shutdown(0));
process.on('SIGINT', () => shutdown(0));
