// Arena (fully-ai-arena-fps) UFA T1 hook.
//
//   node arena_hook.mjs --work <working copy src dir> --port <p> [--idle-timeout 60]
//
// Runs the game's OWN authoritative server Room (server/room.js) and the game's OWN
// client-side player simulation (client/src/localPlayer.js) in one Node process,
// with no game file edited:
//   * the Room's setInterval timer is cleared and room.tick() is called on a
//     virtual 50 ms grid (lockstep);
//   * Date.now and Math.random are replaced, in THIS process only, by a virtual
//     clock and a seeded PRNG, so a seed reproduces an episode;
//   * the agent is a normal human player slot; its body is simulated by the
//     shipped localPlayer.js at the shipped 60 Hz PHYSICS_DT, its shots are traced
//     with the shipped raycastPlayers/raycastBoxes exactly as client/src/main.js
//     does, and it talks to the Room through the Room's own handlers
//     (handleState, handleShoot, handleSwitch), which apply the shipped validation;
//   * events are read from the Room's own methods (applyDamage, killPlayer, spawn,
//     endRound, broadcast of pickups) by wrapping them on the room INSTANCE.
// Protocol: newline-delimited JSON over TCP on 127.0.0.1:<port> (the hook listens).
import net from 'node:net';
import path from 'node:path';
import { register } from 'node:module';
import { pathToFileURL } from 'node:url';

// ------------------------------------------------------------------ args
const args = Object.fromEntries(process.argv.slice(2).reduce((acc, v, i, a) => {
  if (v.startsWith('--')) acc.push([v.slice(2), a[i + 1]]);
  return acc;
}, []));
const WORK = path.resolve(args.work);
const PORT = Number(args.port);
const IDLE_S = Number(args['idle-timeout'] ?? 60);
// Rollout 2026-11-08 (bug injection): `--bugs-obs 1` adds observation-only fields for the
// bug oracles (hit detail hp_before and hp_after, pickup detail item_id, extra.ufa_x).
// Without the flag every reply is exactly as before.
const BUGS_OBS = args['bugs-obs'] === '1';

register(new URL('./loader.mjs', import.meta.url), { data: { work: WORK } });

// ------------------------------------------------------------------ virtual clock + PRNG
const EPOCH = 1_700_000_000_000;
let clockMs = EPOCH;
Date.now = () => clockMs;
let rngState = 1;
function mulberry32() {
  rngState = (rngState + 0x6D2B79F5) | 0;
  let t = rngState;
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
Math.random = mulberry32;

const imp = (rel) => import(pathToFileURL(path.join(WORK, rel)).href);
const C = await imp('shared/constants.js');
const P = await imp('shared/protocol.js');
const COL = await imp('shared/collision.js');
const MAPS = await imp('shared/maps/index.js');
const W = await imp('shared/weapons.js');
const MODES = await imp('server/modes.js');
const { Room } = await imp('server/room.js');
const LP = await imp('client/src/localPlayer.js');
const { ctl, input } = await import(new URL('./input_stub.mjs', import.meta.url).href);

const PHYS_DT = C.PHYSICS_DT;                  // 1/60 s, shipped fixed step
const SUBSTEPS = 8;                            // 8 x 16.67 ms = 133.3 ms per control step
const ROOM_TICK_MS = 1000 / C.SERVER_TICK_HZ;  // 50 ms
const DEG = Math.PI / 180;
const TURN_DEG = { 0: 0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5 };
const PITCH_DEG = { 0: 0, 1: 9.2, 2: -9.2 };
const AGENT_ID = 'agent';

// ------------------------------------------------------------------ episode state
let room = null, agent = null, lp = null, solids = null;
let tick = 0, nextRoomTickAt = 0, events = [], pending = { fd: 0, void: false };
let roundOver = false, lastSlot = 0, wasAlive = true, cfg = {};

function ev(type, extra = {}) {
  events.push({ type, tick, source: extra.source ?? null, target: extra.target ?? null,
    amount: extra.amount ?? null, detail: extra.detail ?? null });
}
const actorId = (p) => (p ? (p.id === AGENT_ID ? 'self' : p.name) : null);

function instrument(r) {
  const proto = Room.prototype;
  r.applyDamage = function (victim, attacker, amount, weaponId, headshot = false) {
    const before = victim.alive ? victim.health : null;
    proto.applyDamage.call(this, victim, attacker, amount, weaponId, headshot);
    if (before === null) return;
    const dealt = Math.min(before, amount);
    if (attacker && attacker.id === AGENT_ID && victim.id !== AGENT_ID) {
      if (BUGS_OBS) ev('hit', { source: 'self', target: actorId(victim), amount, detail: { weapon: weaponId, headshot, hp_before: before, hp_after: victim.health } });
      else
      ev('hit', { source: 'self', target: actorId(victim), amount, detail: { weapon: weaponId, headshot } });
      ev('damage_dealt', { source: 'self', target: actorId(victim), amount: dealt, detail: { weapon: weaponId, headshot } });
    }
    if (victim.id === AGENT_ID) {
      ev('damage_taken', { source: actorId(attacker), target: 'self', amount: dealt,
        detail: { weapon: weaponId, headshot, self: attacker === victim, hazard: !attacker } });
    }
  };
  r.killPlayer = function (victim, attacker, weaponId, headshot = false) {
    if (attacker && attacker.id === AGENT_ID && victim.id !== AGENT_ID) {
      ev('kill', { source: 'self', target: actorId(victim), detail: { weapon: weaponId, headshot } });
    }
    if (victim.id === AGENT_ID) {
      ev('death', { source: actorId(attacker), target: 'self',
        detail: { weapon: weaponId, headshot, self: attacker === victim, hazard: !attacker } });
    }
    proto.killPlayer.call(this, victim, attacker, weaponId, headshot);
  };
  r.spawn = function (player) {
    proto.spawn.call(this, player);
    if (player.id === AGENT_ID && lp) {
      // What client/src/main.js does on S2C.RESPAWN.
      LP.setLoadout(lp, player.inventory);
      LP.spawnAt(lp, player.pos, this.map.solids, player.yaw ?? 0);
      lp.parachuting = !!player.parachuting;
      lp.health = player.health;
      lastSlot = 0;
      if (!wasAlive) ev('respawn', { target: 'self', detail: { pos: canonPos(player.pos) } });
      wasAlive = true;
    }
  };
  r.endRound = function (result) {
    proto.endRound.call(this, result);
    roundOver = true;
    ev('round_end', { detail: { result: result ?? null } });
  };
  r.broadcast = function (type, payload, except = null) {
    if (type === P.S2C.PICKUP && payload?.taken && payload.by === AGENT_ID) {
      if (BUGS_OBS) ev('pickup', { source: 'self', target: 'self', amount: C.HEALTH_PACK_HEAL, detail: { kind: 'health_pack', index: payload.index, item_id: payload.index } });
      else
      ev('pickup', { target: 'self', amount: C.HEALTH_PACK_HEAL, detail: { kind: 'health_pack', index: payload.index } });
    }
    return proto.broadcast.call(this, type, payload, except);
  };
}

// ------------------------------------------------------------------ coordinates
// Game frame: three.js, y up, yaw 0 faces -z, yaw increases turning left.
// Canonical: z up, x = game x, y = -game z, yaw CCW from +x = game yaw + 90 deg.
function canonPos(p) { return [p[0], -p[2], p[1]]; }
function wrapDeg(a) { a = ((a % 360) + 360) % 360; return a > 180 ? a - 360 : a; }

function reset(msg) {
  prevFire = false;
  cfg = { mode: 'ffa', bots: 5, difficulty: 'normal', map: null, primary: 'rifle', ...(msg.config ?? {}) };
  rngState = (Number(msg.seed) | 0) ^ 0x5bd1e995;
  clockMs = EPOCH;
  tick = 0; events = []; pending = { fd: 0, void: false }; roundOver = false;
  if (room) { clearInterval(room.timer); room.closed = true; }
  room = new Room('UFA1', cfg.mode);
  clearInterval(room.timer);
  if (cfg.map) {
    room.mapId = cfg.map; room.map = MAPS.getMap(cfg.map);
    room.resetBarrels(); room.resetPickups();
  }
  solids = room.map.solids;
  room.botDifficulty = cfg.difficulty;
  instrument(room);
  lp = LP.createLocalPlayer();
  wasAlive = true;
  agent = room.addPlayer({ id: AGENT_ID, name: 'Agent', ws: null, primaryId: cfg.primary });
  if (!MODES.isSurvival(cfg.mode)) room.handleSetBots(agent, { n: cfg.bots });
  room.beginRound();          // skips the lobby and the 5 s countdown; spawns everyone
  nextRoomTickAt = clockMs + ROOM_TICK_MS;
  events = [];
  ev('round_start', { detail: { map: room.mapId, mode: room.mode, bots: room.players.size - 1 } });
  return observe();
}

function setControls(a, sub) {
  ctl.ax = a.move === 3 ? -1 : a.move === 4 ? 1 : 0;
  ctl.az = a.move === 1 ? 1 : a.move === 2 ? -1 : 0;
  if (Array.isArray(a.look) && a.look.length === 2) {
    // Contract 1.1 look: a RATE, dyaw/dpitch spread evenly over the 8 physics substeps
    // (never a one-tick assignment, ruling R10). +dyaw turns left and +dpitch looks up,
    // both of which match the shipped convention (yaw increases left, pitch up); the
    // shipped localPlayer clampPitch applies the engine's own pitch limits.
    // turn and pitch are 0 while look is set.
    ctl.lookDx = -(Number(a.look[0]) * DEG) / SUBSTEPS;   // localPlayer: yaw -= dx
    ctl.lookDy = -(Number(a.look[1]) * DEG) / SUBSTEPS;   // pitch -= dy
  } else {
    ctl.lookDx = -(TURN_DEG[a.turn] * DEG) / SUBSTEPS;
    ctl.lookDy = -(PITCH_DEG[a.pitch] * DEG) / SUBSTEPS;
  }
  ctl.crouch = !!a.crouch;
  ctl.firing = !!a.fire;
  ctl.jump = !!a.jump;
  ctl.sprint = false;
  if (sub === 0) {
    if (a.reload) ctl.pressed.add('reload');
    if (a.next_weapon) input.weaponCycle = 1;
  }
}

function fire(firePressed) {
  const now = Date.now();
  const shot = LP.tryFire(lp, now, firePressed);
  if (!shot) return;
  const weapon = shot.weapon;
  ev('weapon_fired', { source: 'self', detail: { weapon: weapon.id, pellets: shot.dirs.length } });
  // Hitboxes exactly as client/src/remotePlayers.js hitboxesFrom builds them, but
  // from the Room's current authoritative state (no 100 ms interpolation delay).
  const hitboxes = [];
  for (const p of room.players.values()) {
    if (p.id === AGENT_ID || !p.alive) continue;
    const standing = p.crouching ? C.PLAYER_CROUCH_HEIGHT : C.PLAYER_HEIGHT;
    hitboxes.push({ id: p.id, pos: p.pos, height: standing + C.HITBOX_HEAD_PAD, radius: C.HITBOX_RADIUS });
  }
  const hits = [], barrels = [];
  for (const dir of shot.dirs) {
    const wallHit = COL.raycastBoxes(shot.origin, dir, solids, weapon.range);
    const playerHit = hitboxes.length ? COL.raycastPlayers(shot.origin, dir, hitboxes, weapon.range, AGENT_ID) : null;
    if (playerHit && (!wallHit || playerHit.t < wallHit.t)) hits.push({ id: playerHit.player.id, z: playerHit.zone });
    else if (wallHit?.box?.tag?.startsWith('barrel:')) barrels.push(wallHit.box.index);
  }
  const r2 = (v) => Math.round(v * 100) / 100, r3 = (v) => Math.round(v * 1000) / 1000;
  const msg = { w: weapon.id, o: shot.origin.map(r2), d: shot.dirs[0].map(r3), h: hits };
  if (barrels.length) msg.b = barrels;
  room.handleShoot(agent, msg);
}

function flags() {
  let f = 0;
  if (lp.crouching) f |= P.FLAG.CROUCH;
  if (!lp.onGround) f |= P.FLAG.AIRBORNE;
  if (ctl.firing) f |= P.FLAG.FIRING;
  if (!lp.alive) f |= P.FLAG.DEAD;
  if (lp.parachuting) f |= P.FLAG.PARACHUTE;
  return f;
}

let prevFire = false;   // fire state of the previous step, to find the 0 to 1 press edge

function step(a) {
  events = [];
  // Shipped input: a semi-automatic weapon fires on the mouse-down EDGE only (tryFire's
  // firePressedThisFrame), an automatic one while the button is held (firingHeld).
  // The press is therefore given only when fire goes 0 to 1, on the step's first substep.
  const firePress = !!a.fire && !prevFire;
  prevFire = !!a.fire;
  for (let sub = 0; sub < SUBSTEPS; sub++) {
    if (roundOver) break;
    setControls(a, sub);
    const now = Date.now();
    lp.alive = !!agent.alive;
    if (!agent.alive && wasAlive) wasAlive = false;
    LP.handleWeaponInput(lp, now);
    if (lp.slotIndex !== lastSlot) {
      lastSlot = lp.slotIndex;
      room.handleSwitch(agent, { w: lp.inventory[lp.slotIndex] });
    }
    const live = room.phase === P.PHASE.LIVE;
    if (live && agent.alive) fire(sub === 0 && firePress);
    const res = LP.updateLocalPlayer(lp, PHYS_DT, solids, {
      frozen: !live, lethalFallY: room.map.lethalFallY ?? null,
    });
    if (res.fallDamage > 0) pending.fd += res.fallDamage;
    if (res.died) pending.void = true;
    if (sub % 2 === 1) {   // the client sends state at 30 Hz
      const r2 = (v) => Math.round(v * 100) / 100, r3 = (v) => Math.round(v * 1000) / 1000;
      const m = { p: lp.pos.map(r2), y: r3(lp.yaw), t: r3(lp.pitch), f: flags() };
      if (pending.fd > 0) m.fd = pending.fd;
      if (pending.void) m.void = 1;
      room.handleState(agent, m);
      pending = { fd: 0, void: false };
    }
    clockMs += PHYS_DT * 1000;
    tick += 1;
    while (clockMs >= nextRoomTickAt) {
      room.tick();
      nextRoomTickAt += ROOM_TICK_MS;
    }
    // input.js-style edge flags are consumed by the frame that saw them
    ctl.pressed.clear(); input.weaponCycle = 0;
  }
  lp.health = agent.health;
  return observe();
}

function eyeOfPlayer(p) {
  const h = p.crouching ? C.PLAYER_CROUCH_HEIGHT : C.PLAYER_HEIGHT;
  return [p.pos[0], p.pos[1] + h - C.EYE_OFFSET, p.pos[2]];
}

function observe() {
  const eye = LP.eyePosition(lp);
  const weapon = LP.currentWeapon(lp);
  const mag = weapon.mag === Infinity ? null : LP.ammoInMag(lp);
  const actors = [];
  for (const p of room.players.values()) {
    if (p.id === AGENT_ID) continue;
    const h = p.crouching ? C.PLAYER_CROUCH_HEIGHT : C.PLAYER_HEIGHT;
    const chest = [p.pos[0], p.pos[1] + h * 0.55, p.pos[2]];
    actors.push({
      id: p.name, kind: 'bot', team: p.team ?? null, pos: canonPos(p.pos),
      hp: Math.max(0, p.health), alive: !!p.alive,
      hostile: MODES.canDamage(room, agent, p),
      los: p.alive ? COL.hasLineOfSight(eye, chest, solids) : false,
    });
  }
  const s = agent;
  const done = roundOver || room.phase === P.PHASE.SCOREBOARD;
  const out = {
    tick, game_time_s: (clockMs - EPOCH) / 1000,   // the hook's virtual Date.now, which every shipped timer reads
    self: {
      pos: canonPos(lp.alive ? lp.pos : s.pos),
      yaw_deg: wrapDeg(lp.yaw / DEG + 90),
      pitch_deg: lp.pitch / DEG,
      vel: [lp.vel[0], -lp.vel[2], lp.vel[1]],
      hp: Math.max(0, s.health), hp_max: C.MAX_HEALTH, armor: null,
      weapon: weapon.id, ammo_mag: mag, ammo_reserve: null,
      alive: !!s.alive, crouched: !!lp.crouching,
      fov_deg: C.DEFAULT_FOV / (1 + (weapon.adsZoom - 1) * lp.adsProgress),
    },
    actors,
    events,
    episode: { done, reason: done ? 'round_end' : null },
    extra: {
      map: room.mapId, mode: room.mode, phase: room.phase,
      score: s.score, kills: s.kills, deaths: s.deaths,
      round_ms_left: Math.max(0, room.phaseEndsAt - clockMs),
      on_ground: !!lp.onGround, reloading: LP.isReloading(lp, clockMs),
      spawn_protected: s.spawnProtectedUntil > clockMs,
      recoil_deg: [lp.recoilYaw / DEG, lp.recoilPitch / DEG],
      eye_height_m: eye[1] - lp.pos[1],
      eye_height_now: eye[1] - lp.pos[1],
      fire_needs_release: !weapon.auto,
      server_pos_canon: canonPos(s.pos),
      room_tick: room.tickCount,
      room_clock_s: room.tickCount * ROOM_TICK_MS / 1000,
    },
  };
  if (BUGS_OBS) {
    out.extra.ufa_x = {
      items: room.map.healthPacks.map((pk) => ({
        id: pk.index, kind: 'health_pack', pos: canonPos(pk.pos),
        available: (room.pickups?.get(pk.index)?.takenUntil ?? 0) === 0,
        respawn_s: C.HEALTH_PACK_RESPAWN_MS / 1000,
      })),
      overlap: lp.alive ? COL.playerOverlapsAny(lp.pos, lp.height, lp.radius, solids) : null,
      spawn_protected_until: s.spawnProtectedUntil,
      clock_ms: clockMs - EPOCH,
    };
  }
  return out;
}

// Raw game-frame state for a renderer (screenshot only).
function view() {
  const eye = LP.eyePosition(lp);
  return {
    map: room.mapId, eye, yaw: lp.yaw + lp.recoilYaw, pitch: lp.pitch + lp.recoilPitch,
    fov: C.DEFAULT_FOV, weapon: LP.currentWeapon(lp).id,
    players: [...room.players.values()].filter((p) => p.id !== AGENT_ID).map((p) => ({
      id: p.id, name: p.name, pos: p.pos, yaw: p.yaw, pitch: p.pitch, team: p.team,
      alive: p.alive, crouching: p.crouching, weapon: p.weapon, flags: p.flags,
    })),
    hp: agent.health,
  };
}

// ------------------------------------------------------------------ server
let idleTimer = setTimeout(() => process.exit(3), IDLE_S * 1000);
const server = net.createServer((sock) => {
  clearTimeout(idleTimer);
  sock.setNoDelay(true);
  let buf = '';
  sock.on('data', (chunk) => {
    buf += chunk.toString('utf8');
    let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      let reply;
      try {
        const msg = JSON.parse(line);
        if (msg.cmd === 'reset') reply = reset(msg);
        else if (msg.cmd === 'step') reply = step(msg.action ?? {});
        else if (msg.cmd === 'view') reply = view();
        else if (msg.cmd === 'ping') reply = { ok: true };
        else if (msg.cmd === 'close') { sock.end(); server.close(); process.exit(0); }
        else reply = { error: `unknown cmd ${msg.cmd}` };
      } catch (err) {
        reply = { error: String(err?.stack ?? err) };
      }
      sock.write(JSON.stringify(reply) + '\n');
    }
  });
  sock.on('close', () => { server.close(); process.exit(0); });
  sock.on('error', () => process.exit(0));
});
server.listen(PORT, '127.0.0.1', () => { console.log(`arena hook listening on ${PORT}`); });
