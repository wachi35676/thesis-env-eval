// First-person screenshot of the adapter's state, drawn by the game's OWN client.
//
// The adapter itself has no renderer (the simulation runs headless in Node). To get a frame this script starts
// the game's real server and built client from the screenshot copy (apply_work.py never touches it: it is a full
// copy of the pristine tree with node_modules and dist), joins one headless browser as a guest, and puts the view
// where the adapter's survivor stands: /tp to its x,z (the same seed gives the same valley), its yaw and pitch, its
// weapon slot. If the adapter's state had a zombie within 25 m inside the view cone, one walker is spawned ahead
// with the game's own /spawn admin command so the frame shows the same kind of moment. The zombies, loot and
// light in the picture are those of this second, live server instance; the map and the pose are the adapter's.
//
// All browser handling goes through the game's own scripts/clip/lib.js launcher (AGENTS.md: never launch a browser
// any other way): fresh empty profile seeded so Chromium never signs in to Windows, the failed-sign-in counter
// guard, stubs for pointer lock and fullscreen, software rendering, off-screen window, watchdog, one browser at a
// time. Set CHROME to the browser's path (Microsoft Edge here: it is Chromium and the launcher drives it).
//
//   node render_shot.mjs --root <shot copy> --view <view.json> --out <png> --port <P>
import { readFileSync, existsSync, mkdirSync } from 'node:fs';
import { spawn } from 'node:child_process';
import { join, resolve, dirname } from 'node:path';
import { pathToFileURL } from 'node:url';

const args = {};
for (let i = 2; i < process.argv.length; i++) if (process.argv[i].startsWith('--')) args[process.argv[i].slice(2)] = process.argv[++i];
const ROOT = resolve(args.root);
const view = JSON.parse(readFileSync(args.view, 'utf8'));
const OUT = resolve(args.out);
const PORT = +args.port;
const lib = await import(pathToFileURL(join(ROOT, 'scripts/clip/lib.js')).href);
const { launchChrome, sleep, LIFE_DEFAULT, CHEAP_SETTINGS } = lib;
const SHIM = 'file:///D:/fps-slr/tools/web/threadcpu.mjs';

let server = null;
async function startServer() {
  server = spawn(process.execPath, ['--import', SHIM, 'server/index.js'], {
    cwd: ROOT,
    env: { ...process.env, PORT: String(PORT), NODE_ENV: 'test', DEV_ADMIN: '1', GODMODE: '1', SEED: String(view.seed), START_DAY: '1', DAY_SECONDS: '3000', DATABASE_URL: '', DEBUG_COMMANDS: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });
  let buf = '';
  await new Promise((res, rej) => {
    const t = setTimeout(() => rej(new Error('game server did not start: ' + buf.slice(-400))), 90000);
    const on = (d) => { buf += d; if (/listening|serving \d+ static/i.test(buf)) { clearTimeout(t); res(); } };
    server.stdout.on('data', on); server.stderr.on('data', on);
    server.on('exit', (c) => { clearTimeout(t); rej(new Error('game server exited ' + c + ': ' + buf.slice(-400))); });
  });
  await sleep(500);
}
function stopServer() {
  if (!server) return;
  try { spawn('taskkill', ['/T', '/F', '/PID', String(server.pid)], { stdio: 'ignore', windowsHide: true }); } catch { /* gone */ }
  server = null;
}

let chrome = null;
try {
  await startServer();
  chrome = await launchChrome({ width: 1280, height: 720, life: LIFE_DEFAULT, storage: { 'stn.settings': CHEAP_SETTINGS } });
  const p = chrome.page;
  await p.goto(`http://localhost:${PORT}`, { waitUntil: 'load', timeout: 60000 });
  await sleep(3500);
  await p.evaluate(() => [...document.querySelectorAll('button')].find((x) => /^\s*(quick )?join/i.test(x.textContent))?.click());
  for (let i = 0; i < 120 && !(await p.evaluate(() => !!(window.__game && window.__game.myId && window.__game.vm))); i++) await sleep(250);
  await sleep(2500);
  await p.evaluate(() => {
    const g = window.__game;
    g.input.locked = true; g.input.enabled = true; g.input.requestLock = () => {}; g.input.handlers.onLockChange = () => {}; g.ui.showPause(false);
  });
  const chat = (t) => p.evaluate((t) => window.__game.conn.chat(t), t);
  const s = view.self;
  // weapon slot: 0 primary, 1 pistol, 2 melee (Digit1..3)
  const key = { 0: 'Digit1', 1: 'Digit2', 2: 'Digit3' }[s.slot];
  if (key) { await p.keyboard.press(key); await sleep(400); }
  await chat(`/tp ${s.x.toFixed(2)} ${s.z.toFixed(2)}`);
  for (let i = 0; i < 40; i++) {
    await sleep(150);
    if ((await p.evaluate((t) => Math.hypot(window.__game.renderer.camera.position.x - t[0], window.__game.renderer.camera.position.z - t[1]), [s.x, s.z])) < 0.3) break;
  }
  await sleep(600);
  const aim = () => p.evaluate((a) => { const g = window.__game; g.input.yaw = a[0]; g.input.pitch = a[1]; }, [s.yaw, s.pitch]);
  await aim();
  // a zombie of the adapter's state inside the view cone within 25 m: one walker is spawned 12 m ahead
  const fx = -Math.sin(s.yaw), fz = -Math.cos(s.yaw);
  const near = (view.zombies || []).some((z) => {
    const dx = z.x - s.x, dz = z.z - s.z, d = Math.hypot(dx, dz);
    return d < 25 && (dx * fx + dz * fz) / (d || 1) > 0.5;
  });
  if (near) { await chat('/spawn walker 1'); await sleep(800); await aim(); }
  await sleep(1200);
  await aim();
  await sleep(500);
  mkdirSync(dirname(OUT), { recursive: true });
  await p.screenshot({ path: OUT });
  process.stdout.write(`screenshot ${OUT} spawned=${near}\n`);
} finally {
  if (chrome) await chrome.close().catch((e) => console.error(e.message));
  stopServer();
}
