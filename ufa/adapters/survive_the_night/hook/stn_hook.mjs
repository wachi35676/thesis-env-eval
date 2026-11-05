// UFA hook for Survive The Night (webdevcody/survive-the-night-fps).
// Runs the game's OWN authoritative `server/game.js` Game in this Node process, joins one survivor through the
// shipped binary protocol (C2S.JOIN / C2S.INPUT / C2S.ACTION) and steps the game in lockstep. No game file is edited.
// Process-level virtualisation only: Date.now / performance.now are replaced by a clock that advances with the game
// tick, and Math.random by a seeded mulberry32 (the shipped game seeds everything else itself).
//
//   node stn_hook.mjs --work <dir with server/ shared/> --port <P> [--idle-timeout S]
//
// Protocol: newline-delimited JSON. {cmd:"reset",seed,config} / {cmd:"step",action} -> canonical obs,
// {cmd:"view"} -> raw state for the screenshot renderer, {cmd:"close"}.
import net from 'node:net';
import { pathToFileURL } from 'node:url';
import { resolve, join } from 'node:path';

const args = {};
for (let i = 2; i < process.argv.length; i++) {
  const x = process.argv[i];
  if (x.startsWith('--')) args[x.slice(2)] = process.argv[i + 1] && !process.argv[i + 1].startsWith('--') ? process.argv[++i] : '1';
}
const WORK = resolve(args.work);
const PORT = +args.port;
const IDLE = +(args['idle-timeout'] || 60) * 1000;

// ---- Node 22 shim: the server reads process.threadCpuUsage (Node >= 23.9) in a stats path
if (typeof process.threadCpuUsage !== 'function') process.threadCpuUsage = (prev) => process.cpuUsage(prev);

// ---- virtual clock + seeded random (this process only)
let vclock = 1.7e12;
Date.now = () => vclock;
try { performance.now = () => vclock - 1.7e12; } catch { /* read-only in some builds */ }
function mulberry32(a) {
  return () => {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
Math.random = mulberry32(1);

const imp = (p) => import(pathToFileURL(join(WORK, p)).href);
const { Game } = await imp('server/game.js');
const proto = await imp('shared/protocol.js');
const K = await imp('shared/constants.js');
const D = await imp('shared/defs.js');
const PS = await imp('shared/playersim.js');
const { slotMag } = await imp('server/inventory.js');
const { C2S, ACT, ENT, CAR_ID, PROTOCOL_VERSION, Writer, writeInput, qangle16, qpitch } = proto;
const { BTN, PHASE, SERVER_TICK_RATE } = K;
const { ITEM_DEFS, WEAPONS, ZOMBIE_DEFS, KILLER, AMMO_ITEMS } = D;

const DEG = 180 / Math.PI;
const RAD = Math.PI / 180;
const SLOW = 9.2, FAST = 27.5, PITCH_STEP = 9.2;
const FOV_DEG = 75;               // client/render/renderer.js: new THREE.PerspectiveCamera(75, ...) (vertical)
const LOS_RANGE = 120;            // metres: line of sight is evaluated only inside this radius
const TICKS_NUM = 8, TICKS_DEN = 3; // 133.3 ms = 2.667 server ticks: a 3,3,2 pattern
const CMDS_PER_TICK = 3;          // 60 Hz commands per 20 Hz tick (CMD_RATE / SERVER_TICK_RATE)
const wrapDeg = (a) => { a = ((a % 360) + 540) % 360 - 180; return a === -180 ? 180 : a; };

let S = null; // the current episode

function newEpisode(seed, cfg) {
  Math.random = mulberry32(seed ^ 0x5eed);
  vclock = 1.7e12;
  const opts = { seed, log: () => {} };
  if (cfg.difficulty) opts.difficulty = cfg.difficulty;
  if (cfg.day_length) opts.dayLength = +cfg.day_length;
  if (cfg.start_day) opts.startDay = +cfg.start_day;
  if (cfg.god_mode) opts.godMode = true;
  if (cfg.themes === false) opts.themes = false;
  const game = new Game(opts);
  const session = game.onOpen({ send() {} });
  const w = new Writer(64);
  w.u8(C2S.JOIN); w.u8(PROTOCOL_VERSION); w.str('agent');
  game.onMessage(session, w.bytes().slice());
  const p = session.player;
  if (!p) throw new Error('join refused');
  const st = {
    game, session, p, seed, cfg, steps: 0, seq: 0, tickBase: game.tick, events: [],
    yaw: p.state.yaw, pitch: p.state.pitch, lastPhase: game.phase, lastSupplies: game.supplies.reduce((a, b) => a + b, 0),
    kills: 0, hits: 0, shots: 0, dmgDealt: 0, dmgTaken: 0, deaths: 0, pickups: 0, ended: false,
  };
  // The survivor spawns with the knife out, as shipped, and that is the default. Only the opt-in diagnostic
  // config.start_weapon === "pistol" draws the pistol (slot 1) through the game's own slot command before episode tick 0.
  if (cfg.start_weapon === 'pistol' && p.state.weapons[1]) {
    for (let t = 0; t < 3; t++) {
      const cmds = [];
      for (let i = 0; i < CMDS_PER_TICK; i++) {
        st.seq = (st.seq + 1) & 0xffff;
        cmds.push({ seq: st.seq, buttons: 0, qyaw: qangle16(st.yaw), qpitch: qpitch(st.pitch), slot: t === 0 && i === 0 ? 1 : 255 });
      }
      sendInput(st, cmds);
      game.update();
      vclock += 1000 / SERVER_TICK_RATE;
    }
    st.tickBase = game.tick;
  }
  st.timeBase = game.time;
  S = st;
  wrapGame(st);
  emit(st, 'round_start', 'game', null, null, { seed, phase: game.phase, day: game.day });
  return st;
}

function emit(st, type, source = null, target = null, amount = null, detail = null) {
  st.events.push({ type, tick: st.game.tick - st.tickBase, source, target, amount, detail });
}

// Wrap methods on the game INSTANCE only (each wrapper calls the shipped method unchanged) to read what happened.
function wrapGame(st) {
  const g = st.game, p = st.p;
  const dmgZ = g.combat.damageZombie.bind(g.combat);
  g.combat.damageZombie = (z, amount, attacker, opts = {}) => {
    const mine = attacker === p;
    const hp0 = z.hp, dead0 = z.dead;
    const r = dmgZ(z, amount, attacker, opts);
    if (mine && !dead0) {
      const dealt = Math.max(0, hp0 - Math.max(0, z.hp));
      const hostile = z.kind === ENT.ZOMBIE;
      const detail = { headshot: !!opts.headshot, leg: !!opts.leg, weapon: opts.weapon || 0, hostile, ztype: z.ztype ?? null, melee: !!opts.melee, fire: !!opts.fire };
      emit(st, 'hit', 'self', z.id, dealt, detail);
      emit(st, 'damage_dealt', 'self', z.id, dealt, detail);
      st.hits++; st.dmgDealt += dealt;
      if (z.dead) { emit(st, 'kill', 'self', z.id, null, detail); st.kills++; }
    }
    return r;
  };
  const fire = g.combat.fire.bind(g.combat);
  g.combat.fire = (pl, ev) => {
    if (pl === p) { emit(st, 'weapon_fired', 'self', null, null, { weapon: ev.weapon, aiming: !!ev.aiming }); st.shots++; }
    return fire(pl, ev);
  };
  const melee = g.combat.melee.bind(g.combat);
  g.combat.melee = (pl, ev) => {
    if (pl === p) { emit(st, 'weapon_fired', 'self', null, null, { weapon: ev.weapon ?? null, melee: true }); st.shots++; }
    return melee(pl, ev);
  };
  const dmgP = g.damagePlayer.bind(g);
  g.damagePlayer = (pl, amount, src) => {
    if (pl !== p) return dmgP(pl, amount, src);
    const hp0 = p.hp, ar0 = p.armor, bleed0 = p.bleed;
    const r = dmgP(pl, amount, src);
    const lost = Math.max(0, hp0 - p.hp) + (p.downed ? Math.max(0, bleed0 - p.bleed) : 0);
    if (lost > 0 || ar0 > p.armor) {
      const world = !!src && src.kind === KILLER.WORLD;
      emit(st, 'damage_taken', world ? 'world' : (src && src.kind === KILLER.ZOMBIE ? 'zombie' : 'other'), 'self', lost,
        { ztype: src?.ztype ?? null, hazard: world, fall: !!src?.fall, fire: !!src?.fire, armor_absorbed: Math.max(0, ar0 - p.armor), self_damage: !!src && src.kind === KILLER.PLAYER });
      st.dmgTaken += lost;
    }
    return r;
  };
  const killP = g.killPlayer.bind(g);
  g.killPlayer = (pl, src, silent) => {
    const was = pl === p && p.alive;
    const r = killP(pl, src, silent);
    if (was) {
      const world = !!src && src.kind === KILLER.WORLD;
      emit(st, 'death', world ? 'world' : (src && src.kind === KILLER.ZOMBIE ? 'zombie' : 'other'), 'self', null,
        { ztype: src?.ztype ?? null, hazard: world, fall: !!src?.fall, drown: !!src?.drown });
      st.deaths++;
    }
    return r;
  };
  const pick = g.pickupEvent.bind(g);
  g.pickupEvent = (pl, item, count) => {
    if (pl === p) { emit(st, 'pickup', 'world', 'self', count, { item: ITEM_DEFS[item]?.name ?? String(item), item_id: item }); st.pickups++; }
    return pick(pl, item, count);
  };
}

// ---- actions
const turnDelta = (t) => (t === 1 ? SLOW : t === 2 ? -SLOW : t === 3 ? FAST : t === 4 ? -FAST : 0); // left = +yaw
const pitchDelta = (t) => (t === 1 ? PITCH_STEP : t === 2 ? -PITCH_STEP : 0);

function sendInput(st, cmds) {
  const g = st.game;
  const w2 = new Writer(96);
  w2.u8(C2S.INPUT);
  w2.u16(g.tick & 0xffff);
  w2.u8(0);
  writeInput(w2, cmds);
  g.onMessage(st.session, w2.bytes().slice());
}
function sendAct(st, act, ...a) {
  const w2 = new Writer(32);
  w2.u8(C2S.ACTION); w2.u8(act);
  if (act === ACT.INTERACT || act === ACT.HOLD_BEGIN) w2.u16(a[0]);
  else if (a.length) w2.u8(a[0]);
  st.game.onMessage(st.session, w2.bytes().slice());
}

// the entity [E] would be offered on: the shipped client picks the entity whose interaction point is nearest the
// view ray inside INTERACT_REACH of the eye and within the pick radius (Entities.pick)
function pickTarget(st) {
  const g = st.game, s = st.p.state;
  const ey = s.y + PS.eyeHeight(s);
  const dx = -Math.sin(s.yaw) * Math.cos(s.pitch), dy = Math.sin(s.pitch), dz = -Math.cos(s.yaw) * Math.cos(s.pitch);
  let best = null, bd = Infinity;
  const consider = (e, radius, py) => {
    const vx = e.x - s.x, vy = py - ey, vz = e.z - s.z;
    const along = vx * dx + vy * dy + vz * dz;
    if (along < 0 || along > K.INTERACT_REACH) return;
    const d = Math.hypot(vx - dx * along, vy - dy * along, vz - dz * along);
    if (d > radius) return;
    if (d < bd) { bd = d; best = e; }
  };
  for (const e of g.items) if (!e.removed) consider(e, K.PICK_RADIUS.ITEM, g.pickY(e));
  for (const e of g.caches) if (!e.removed) consider(e, K.PICK_RADIUS.CACHE, g.pickY(e));
  for (const e of g.crates) if (!e.removed) consider(e, K.PICK_RADIUS.CRATE, g.pickY(e));
  return best;
}

function doUse(st) {
  const g = st.game, p = st.p;
  if (!p.alive || p.zombie) return;
  const e = pickTarget(st);
  if (e) {
    if (e.kind === ENT.CACHE) { if (!p.hold) sendAct(st, ACT.HOLD_BEGIN, e.id); }
    else sendAct(st, ACT.INTERACT, e.id);
    return;
  }
  if (g.nearCar(p)) {
    if (g.allSuppliesIn()) { if (!p.hold) sendAct(st, ACT.HOLD_BEGIN, CAR_ID); }
    else sendAct(st, ACT.INTERACT, CAR_ID);
  }
}

function stepOnce(st, a) {
  const g = st.game, p = st.p, s = p.state;
  const k = st.steps;
  const nTicks = Math.round(((k + 1) * TICKS_NUM) / TICKS_DEN) - Math.round((k * TICKS_NUM) / TICKS_DEN);
  const nCmds = nTicks * CMDS_PER_TICK;

  let btn = 0;
  const mv = a.move | 0;
  if (mv === 1) btn |= BTN.FWD; else if (mv === 2) btn |= BTN.BACK; else if (mv === 3) btn |= BTN.LEFT; else if (mv === 4) btn |= BTN.RIGHT;
  if (a.fire) btn |= BTN.ATTACK;
  if (a.crouch) btn |= BTN.CROUCH;
  const once = (a.jump ? BTN.JUMP : 0) | (a.reload ? BTN.RELOAD : 0); // presses: first command only

  // next_weapon: the next of primary / pistol / melee that is held
  let slot = 255;
  if (a.next_weapon) {
    const order = [0, 1, 2];
    const cur = order.indexOf(s.slot);
    for (let i = 1; i <= order.length; i++) {
      const c = order[(Math.max(cur, -1) + i) % order.length];
      if (s.weapons[c]) { slot = c; break; }
    }
  }
  if (a.use) doUse(st);
  else if (p.hold) sendAct(st, ACT.HOLD_END);

  // contract 1.1 look: (dyaw_deg, dpitch_deg), positive = left / up, which is this game's +yaw / +pitch. It is applied
  // as a RATE: 1/nCmds of it on every one of the step's commands (never assigned in one tick, ruling R10).
  const lk = Array.isArray(a.look) ? a.look : null;
  const dyaw = (lk ? +lk[0] || 0 : turnDelta(a.turn | 0)) * RAD, dpitch = (lk ? +lk[1] || 0 : pitchDelta(a.pitch | 0)) * RAD;
  let ci = 0;
  for (let t = 0; t < nTicks; t++) {
    const cmds = [];
    for (let i = 0; i < CMDS_PER_TICK; i++) {
      st.yaw += dyaw / nCmds;
      st.pitch = Math.max(-1.5, Math.min(1.5, st.pitch + dpitch / nCmds));
      st.seq = (st.seq + 1) & 0xffff;
      // a semi-automatic gun fires on the press, not the hold. The trigger is passed through as commanded: the
      // adapter does NOT declare caps.fire_release: the trigger is held as ATTACK on every command of the step and the game decides when to shoot. extra.fire_needs_release is published each step.
      const b = btn | (ci === 0 ? once : 0);
      cmds.push({ seq: st.seq, buttons: b, qyaw: qangle16(st.yaw), qpitch: qpitch(st.pitch), slot: ci === 0 ? slot : 255 });
      ci++;
    }
    sendInput(st, cmds);
    g.update();
    vclock += 1000 / SERVER_TICK_RATE;
    if (!p.alive || g.phase === PHASE.GAMEOVER || g.phase === PHASE.VICTORY) break;
  }
  st.steps++;
}

// ---- observation
function weaponName(s) {
  const id = PS.currentWeapon(s);
  return id ? (ITEM_DEFS[id]?.name ?? String(id)) : null;
}
function ammoInfo(st) {
  const s = st.p.state;
  const id = PS.currentWeapon(s);
  const def = id ? WEAPONS[id] : null;
  if (!def || def.melee || s.slot > 1) return [null, null];
  let mag = null;
  try { mag = slotMag(s, s.slot); } catch { mag = null; }
  let res = null;
  if (def.ammo !== undefined && def.ammo !== null) {
    const idx = typeof def.ammo === 'number' ? def.ammo : AMMO_ITEMS.indexOf(def.ammo);
    if (idx >= 0 && s.ammo[idx] !== undefined) res = s.ammo[idx] | 0;
  }
  return [mag === null || mag === undefined ? null : mag | 0, res];
}

// semi-automatic (or melee) weapon in hand: one shot per press
function fireNeedsRelease(s) {
  const id = PS.currentWeapon(s);
  const wd = id ? WEAPONS[id] : null;
  return !!(wd && !wd.melee && !wd.nunchaku && !wd.auto);
}

// Aim point above an actor's pos (its feet), read from the game's OWN hit box for its present stance (Combat.hitbox ->
// shared/hitbox.js): the middle of the body cylinder, or the centre of the flyer's body sphere (pos.y + 0.15). A standing
// zombie gives about half its body top, a crawler 0.225, a flyer 0.15, a crawler up a tree about -0.03.
function aimHeight(hb) {
  const h = hb.flying ? 0.15 : ((hb.bottom || 0) + hb.top) / 2;
  return Math.round(h * 1000) / 1000;
}

function observe(st) {
  const g = st.game, p = st.p, s = p.state;
  const ex = s.x, ey = s.y + PS.eyeHeight(s), ez = s.z;
  const [mag, res] = ammoInfo(st);
  const alive = p.alive && !p.zombie;
  const self = {
    pos: [s.x, -s.z, s.y],
    yaw_deg: wrapDeg(s.yaw * DEG + 90),
    pitch_deg: Math.max(-90, Math.min(90, s.pitch * DEG)),
    vel: [s.vx, -s.vz, s.vy],
    hp: Math.max(0, p.hp), hp_max: p.maxHp, armor: p.armor || 0,
    weapon: weaponName(s), ammo_mag: mag, ammo_reserve: res,
    alive, crouched: !!s.crouch, fov_deg: FOV_DEG,
  };
  const actors = [];
  const zm = g.zm;
  let nearest = Infinity, zAlive = 0;
  for (const z of g.zombies) {
    if (z.removed || z.dead) continue;
    zAlive++;
    const def = z.def || ZOMBIE_DEFS[z.ztype] || {};
    const d = Math.hypot(z.x - ex, z.z - ez);
    if (d < nearest) nearest = d;
    let los = null;
    if (d <= LOS_RANGE) {
      const ty = z.y + Math.min(1.2, (def.height || 1.5) * 0.6);
      los = zm.clearLine(ex, ey, ez, z.x, ty, z.z);
    }
    actors.push({ id: z.id, kind: 'enemy_ai', team: 'dead', pos: [z.x, -z.z, z.y], hp: z.hp, alive: true, hostile: true, los,
      aim_height: aimHeight(g.combat.hitbox(z, false)), ztype: z.ztype, name: def.name ?? null });
  }
  for (const e of g.deer || []) {
    if (e.removed || e.dead) continue;
    actors.push({ id: e.id, kind: 'npc', team: 'wildlife', pos: [e.x, -e.z, e.y], hp: e.hp ?? null, alive: true, hostile: false, los: null,
      aim_height: aimHeight(g.combat.hitbox(e, false)), name: 'Deer' });
  }
  if (g.phase !== st.lastPhase) { emit(st, 'objective', 'game', null, null, { phase: g.phase, day: g.day, kind: 'phase' }); st.lastPhase = g.phase; }
  const sup = g.supplies.reduce((a, b) => a + b, 0);
  if (sup !== st.lastSupplies) { emit(st, 'objective', 'self', null, sup - st.lastSupplies, { kind: 'car_supply', total: sup }); st.lastSupplies = sup; }

  let reason = null;
  if (!st.ended) {
    if (!alive) reason = 'death';
    else if (g.phase === PHASE.GAMEOVER) reason = 'gameover';
    else if (g.phase === PHASE.VICTORY) reason = 'victory';
    if (reason) { st.ended = true; emit(st, 'round_end', 'game', null, null, { reason }); }
  } else reason = alive ? 'ended' : 'death';
  const events = st.events; st.events = [];
  const extra = {
    eye_height_now: PS.eyeHeight(s), fire_needs_release: fireNeedsRelease(s), phase: g.phase, day: g.day, time_left_s: Math.round(g.timeLeft * 100) / 100,
    night_wave: g.wave, supplies: g.supplies.slice(), zombies_alive: zAlive,
    nearest_zombie_m: Number.isFinite(nearest) ? Math.round(nearest * 100) / 100 : null,
    on_ground: !!s.onGround, downed: !!p.downed, sprinting: !!s.sprinting, stamina: s.stamina, reloading: s.reloadT > 0, slot: s.slot,
    weapons: s.weapons.slice(), seed: st.seed,
    stats: { shots: st.shots, hits: st.hits, kills: st.kills, damage_dealt: Math.round(st.dmgDealt * 100) / 100, damage_taken: Math.round(st.dmgTaken * 100) / 100, pickups: st.pickups },
    inventory: p.inv.filter(Boolean).map((x) => [ITEM_DEFS[x.item]?.name ?? x.item, x.count]),
  };
  return {
    tick: g.tick - st.tickBase,
    game_time_s: Math.round((g.time - st.timeBase) * 1000) / 1000, // the game's own accumulated clock (Game.time)
    self, actors, events, episode: { done: !!reason, reason }, extra,
  };
}

// ---- view dump for the screenshot renderer
function view(st) {
  const g = st.game, p = st.p, s = p.state;
  return {
    seed: st.seed, tick: g.tick,
    self: { x: s.x, y: s.y, z: s.z, yaw: s.yaw, pitch: s.pitch, slot: s.slot, weapons: s.weapons.slice(), hp: p.hp, crouch: s.crouch },
    zombies: g.zombies.filter((z) => !z.dead).map((z) => ({ id: z.id, ztype: z.ztype, x: z.x, y: z.y, z: z.z, yaw: z.yaw, hp: z.hp })),
    phase: g.phase, day: g.day,
  };
}

// ---- server
function handle(msg) {
  switch (msg.cmd) {
    case 'reset': return observe(newEpisode(+msg.seed | 0, msg.config || {}));
    case 'step':
      if (!S) throw new Error('step before reset');
      if (!S.ended) stepOnce(S, msg.action || {});
      return observe(S);
    case 'view': return view(S);
    case 'close': return { ok: true };
    default: throw new Error('unknown cmd ' + msg.cmd);
  }
}

let idleTimer = setTimeout(() => process.exit(2), IDLE);
const server = net.createServer((sock) => {
  clearTimeout(idleTimer);
  sock.setNoDelay(true);
  let buf = '';
  sock.on('data', (d) => {
    buf += d.toString('utf8');
    let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      let reply, msg;
      try { msg = JSON.parse(line); reply = handle(msg); }
      catch (e) { reply = { error: String((e && e.stack) || e) }; }
      sock.write(JSON.stringify(reply) + '\n');
      if (msg && msg.cmd === 'close') setTimeout(() => process.exit(0), 50);
    }
  });
  sock.on('close', () => process.exit(0));
  sock.on('error', () => process.exit(0));
});
server.listen(PORT, '127.0.0.1', () => process.stdout.write(`stn_hook listening ${PORT}\n`));
