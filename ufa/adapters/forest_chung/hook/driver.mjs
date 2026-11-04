// UFA driver for forest_chung: serves the working copy of the game, opens it in HEADLESS
// Microsoft Edge through playwright-core, freezes the page clock before the game boots (so the
// seeded world is the same on every launch), waits for the game's own init, injects ufa_hook.js
// and answers newline-delimited JSON commands on a local TCP port.
//
//   node driver.mjs --port P --http-port H --site DIR --playwright PATH [--channel msedge]
//
// Commands: {cmd:"info"} {cmd:"reset",seed} {cmd:"step",action} {cmd:"screenshot",path} {cmd:"close"}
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
const SITE = path.resolve(args.site);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const HOOK = fs.readFileSync(path.join(HERE, 'ufa_hook.js'), 'utf8');
const T0 = 1700000000000;
const log = (...m) => console.log(new Date().toISOString(), ...m);

const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.png': 'image/png',
  '.jpg': 'image/jpeg', '.ico': 'image/x-icon' };
const server = http.createServer((req, res) => {
  let p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
  if (p === '/') p = '/forest_chung.html';
  const f = path.join(SITE, path.normalize(p));
  if (!f.startsWith(SITE) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) {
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
    '--ignore-gpu-blocklist', '--disable-frame-rate-limit', '--mute-audio',
    '--autoplay-policy=no-user-gesture-required'],
};
if (args.channel && args.channel !== 'bundled') launchOpts.channel = args.channel;
const browser = await chromium.launch(launchOpts);
const page = await browser.newPage({ viewport: { width: 700, height: 560 }, deviceScaleFactor: 1 });
page.on('dialog', (d) => { log('dialog', d.type(), d.message().slice(0, 80)); d.dismiss().catch(() => {}); });
page.on('console', (m) => { if (process.env.UFA_DBG) log('console', m.text().slice(0, 200)); });
page.on('pageerror', (e) => log('pageerror', String(e).slice(0, 200)));
// The page loads two third party scripts and one weather call from the internet. They are
// not part of the game logic, so the run is offline and identical everywhere.
await page.route(/google\.com|responsivevoice|openweathermap/, (r) => r.abort());
await page.addInitScript((t0) => {
  // The game seeds its world with the wall clock (var seedrand = Date). A setter defined before the
  // game script runs pins that one value, so the world is the same on every launch while the page
  // clock itself keeps running until the hook takes it over.
  let v = t0;
  Object.defineProperty(window, 'seedrand', { configurable: true, get() { return v; }, set(n) { /* pinned */ } });
}, T0);
await page.goto(`http://127.0.0.1:${HTTP_PORT}/forest_chung.html`);
await page.waitForFunction(() => typeof tinit !== 'undefined' && tinit === 1 && typeof tick === 'function'
  && typeof skeletonvie !== 'undefined' && itime > 3, null, { timeout: 180000, polling: 500 });
// let the game's own start-up timers finish (they run on the frozen clock, so wait in real time)
await new Promise((r) => setTimeout(r, 2500));
await page.evaluate(HOOK);
await page.evaluate(() => { window.__frozen = false; });
// flush any frame callback already queued before the hook replaced requestAnimFrame
await page.evaluate(() => window.__ufa.info());
if (process.env.UFA_DBG) await page.evaluate(() => { window.__dbg = true; });
const info = await page.evaluate(() => window.__ufa.init());
log('hook ready', JSON.stringify(info));

async function handle(msg) {
  switch (msg.cmd) {
    case 'info': return await page.evaluate(() => window.__ufa.info());
    case 'reset': return await page.evaluate(([s, o]) => window.__ufa.reset(s, o), [msg.seed ?? 1, { force_war: !!msg.force_war }]);
    case 'step': return await page.evaluate((a) => window.__ufa.step(a), msg.action);
    case 'screenshot': {
      await page.locator('#canvas').screenshot({ path: msg.path });
      return { ok: true, path: msg.path };
    }
    case 'dump': return await page.evaluate(() => window.__ufa.dump());
    case 'eval': return { value: await page.evaluate(msg.code) };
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
setTimeout(() => { if (tcp.connections === 0) { log('no client, exiting'); shutdown(3); } }, 180000).unref?.();
