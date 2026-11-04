// UFA T1 hook for Dust Corridor (three.js). Injected into the page after the
// game's own boot has finished (window.__ready). It never edits the game's code
// or build: it stops the requestAnimationFrame loop and drives the game's own
// fixed 120 Hz update (`game._fixedUpdate`) in lockstep, 16 ticks per 133.3 ms
// control step, and reads state straight from the live game objects.
//
// Exposes window.__ufa = { init, reset(seed), step(action), render(), info() }.
(() => {
  if (window.__ufa) return;
  const game = window.__game;
  if (!game) throw new Error('window.__game missing; game did not boot');

  const TICK_HZ = 120;
  const DT = 1 / TICK_HZ;
  const TICKS_PER_STEP = 16;            // 16 / 120 s = 133.3 ms
  const FRAME_TICKS = 2;                // emulate a 60 Hz render: view + endFrame every 2 ticks
  const PITCH_LIMIT = Math.PI * 0.5 - 0.015;
  const TURN = [0, 9.2, -9.2, 27.5, -27.5];      // deg per step, + = left (game yaw +)
  const PITCH = [0, 9.2, -9.2];                  // deg per step, + = up
  const MOVE_KEYS = { 1: 'KeyW', 2: 'KeyS', 3: 'KeyA', 4: 'KeyD' };
  const R2D = 180 / Math.PI, D2R = Math.PI / 180;

  // Seeded replacement for Math.random (only cosmetic paths use it in this
  // game, but seeding it removes every source of run-to-run variation).
  let mr = 1;
  const nativeRandom = Math.random;
  function mulberry() {
    mr = (mr + 0x6D2B79F5) >>> 0;
    let t = mr;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }

  let events = [];
  let tick = 0;
  let wasAlive = true;
  let ended = null;

  function ev(type, source = null, target = null, amount = null, detail = null) {
    events.push({ type, tick, source, target, amount, detail });
  }

  const charId = (c) => (c == null ? null
    : (c === game.playerTarget || c === game.player) ? 'self' : (c.id ?? c.name ?? null));

  function wrap(obj, name, fn) {
    const orig = obj[name];
    obj[name] = function (...args) {
      try { fn(...args); } catch (e) { /* never break the game */ }
      return orig ? orig.apply(this, args) : undefined;
    };
  }


  // Snapshot of the primitive and vector fields of the objects the game does
  // not rebuild on restart (player, its controller, weapon, grenade hand),
  // taken once at init and restored on every reset, so a reset is a function
  // of the seed only and not of the previous episode.
  const SNAP = [];
  function takeSnap(obj) {
    const rec = { obj, prim: {}, vec: {} };
    for (const k of Object.keys(obj)) {
      const v = obj[k];
      if (typeof v === 'number' || typeof v === 'boolean' || typeof v === 'string' || v === null)
        rec.prim[k] = v;
      else if (v && typeof v.clone === 'function' && typeof v.copy === 'function' && !v.isObject3D
        && (v.isVector2 || v.isVector3 || v.isVector4 || v.isQuaternion || v.isEuler))
        rec.vec[k] = v.clone();
    }
    SNAP.push(rec);
  }
  function restoreSnap() {
    for (const { obj, prim, vec } of SNAP) {
      for (const k in prim) { try { obj[k] = prim[k]; } catch (e) { /* getter only */ } }
      for (const k in vec) { try { obj[k].copy(vec[k]); } catch (e) { /* skip */ } }
    }
  }

  function init() {
    game.loop.stop();                                   // no rAF: we own time
    Math.random = mulberry;
    const pl = game.player;
    const subs = Object.keys(pl).map((k) => pl[k]).filter((v) => v && typeof v === 'object'
      && typeof v.update === 'function' && 'value' in v && 'velocity' in v);   // Spring, Spring3
    for (const o of [pl, pl.controller, game.weapon, game.grenades, ...subs])
      if (o && typeof o === 'object') takeSnap(o);
    // Event taps, chained in front of the game's own callbacks.
    wrap(game.weapon, 'onFire', () => ev('weapon_fired', 'self', null, null,
      { weapon: game.weapon.spec.name }));
    wrap(game.combat, 'onHitConfirm', (info) => {
      ev('hit', 'self', null, info?.damage ?? null, { zone: info?.zone ?? null });
      ev('damage_dealt', 'self', null, info?.damage ?? null,
        { zone: info?.zone ?? null, killed: !!info?.killed });
    });
    wrap(game.combat, 'onKill', (owner, victim, zone) => {
      if (owner === game.playerTarget || owner === game.player) {
        ev('kill', 'self', charId(victim), null, { zone: zone ?? null });
      }
    });
    wrap(game.playerTarget, 'onDamaged', (amount, info) => {
      const srcId = charId(info?.source);
      const selfHit = srcId === 'self';
      const src = info?.source;
      const friendly = !selfHit && src && src.team != null && src.team === game.player.team;
      ev('damage_taken', srcId, 'self', amount ?? null,
        { kind: info?.kind ?? null, self_damage: selfHit, friendly_fire: !!friendly,
          hazard: srcId == null });
    });
    wrap(game.player, 'onDeath', (source) => ev('death', charId(source), 'self', null,
      { self_damage: charId(source) === 'self', hazard: charId(source) == null }));
    wrap(game.match, 'onEnd', (winner, reason) => {
      ended = reason || 'match_end';
      ev('round_end', null, null, null, { winner: winner ?? null, reason: reason ?? null });
    });
    // Warm-up match: Character.js caches soldier geometry per (team, variant)
    // and builds it from the agent's forked rng only on first use, so the first
    // match in a process draws extra numbers. One throwaway reset fills the
    // cache; after it every reset depends on the seed alone, in any process.
    reset(1);
    return info();
  }

  function releaseAll() {
    const inp = game.input;
    for (const code of ['KeyW', 'KeyS', 'KeyA', 'KeyD', 'Space', 'KeyC', 'KeyR', 'KeyB',
      'ShiftLeft']) inp.keys.set(code, false);
    inp.buttons = [false, false, false];
    inp.mouseDX = inp.mouseDY = 0;
    inp.endFrame();
  }

  function reset(seed) {
    seed = (seed >>> 0) || 1;
    mr = (seed * 2654435761) >>> 0;
    releaseAll();
    game.time = 0;
    game.rng.reseed((0x5eed1a7 ^ 0x51de ^ Math.imul(seed, 0x9e3779b1)) >>> 0);
    game.combat.rng.reseed((seed * 7 + 0x1234) >>> 0);
    // State the game carries across a restart, which made two resets with the
    // same seed diverge at step 0: the director spawns the opposition against
    // the player's PREVIOUS position (minEnemyDist), keeps its respawn queue
    // and sense cursor, and the weapon keeps its spread/recoil/rng state.
    const d = game.director;
    if (Array.isArray(d._respawnQueue)) d._respawnQueue.length = 0;
    d._senseCursor = 0;
    restoreSnap();
    const home = game.world.spawns?.A?.[0];
    if (home) {
      game.player.spawn(home);
      game.playerTarget.sync?.();
    }
    game.respawnTimer = 0;
    const w = game.weapon;
    w.rng.reseed(((seed * 31) ^ 0x1f0a ^ 0x77) >>> 0);
    Object.assign(w, { chambered: true, shotIndex: 0, fireTimer: 0, triggerHeld: false,
      triggerPulled: false, burstRemaining: 0, reloading: false, reloadTimer: 0,
      reloadType: null, spread: 0, lastShotTime: -99, boltLocked: false, heat: 0 });
    game.grenades.reset?.();
    game.combat.clear();
    game.rigid?.clear?.();
    game.player.yaw = 0; game.player.pitch = 0;
    ended = null;
    game.startMatch();
    game.player.updateView(DT, 1, game.time);
    game.player.applyToCamera(game.camera);
    events = [];
    tick = 0;
    wasAlive = game.player.alive;
    ev('round_start', null, null, null, { seed });
    return obs();
  }

  function step(a) {
    const inp = game.input;
    events = [];
    for (const code of Object.values(MOVE_KEYS)) inp.keys.set(code, false);
    if (MOVE_KEYS[a.move]) inp.inject({ key: MOVE_KEYS[a.move], down: true });
    inp.inject({ key: 'KeyC', down: !!a.crouch });
    inp.inject({ button: 0, down: !!a.fire });
    if (a.jump) inp.inject({ key: 'Space', down: true });
    if (a.reload) inp.inject({ key: 'KeyR', down: true });
    if (a.next_weapon) inp.inject({ key: 'KeyB', down: true });
    // look (contract 1.1): [dyaw_deg, dpitch_deg], + yaw = left (game yaw +), + pitch = up.
    // Applied as a rate over the 16 ticks; turn and pitch are 0 when look is set.
    const hasLook = Array.isArray(a.look) && a.look.length === 2;
    const dyaw = (hasLook ? Number(a.look[0]) || 0 : (TURN[a.turn] || 0)) * D2R / TICKS_PER_STEP;
    const dpitch = (hasLook ? Number(a.look[1]) || 0 : (PITCH[a.pitch] || 0)) * D2R / TICKS_PER_STEP;
    const p = game.player;
    for (let i = 0; i < TICKS_PER_STEP; i++) {
      if (p.alive && game.state === 'playing') {
        p.yaw += dyaw;
        if (p.yaw > Math.PI) p.yaw -= Math.PI * 2;
        if (p.yaw < -Math.PI) p.yaw += Math.PI * 2;
        p.pitch = Math.max(-PITCH_LIMIT, Math.min(PITCH_LIMIT, p.pitch + dpitch));
      }
      game._fixedUpdate(DT);
      tick++;
      if ((i + 1) % FRAME_TICKS === 0) {
        p.updateView(DT * FRAME_TICKS, 1, game.time);
        p.applyToCamera(game.camera);
        inp.endFrame();
        // presses are held only through the first frame of the step
        if (i + 1 === FRAME_TICKS) {
          inp.keys.set('Space', false); inp.keys.set('KeyR', false); inp.keys.set('KeyB', false);
        }
      }
      if (p.alive && !wasAlive) ev('respawn', null, 'self');
      wasAlive = p.alive;
    }
    return obs();
  }

  // Canonical frame: x = game x, y = -game z, z = game y (up). yaw_deg = game yaw + 90.
  const cv = (v) => [v.x, -v.z, v.y];
  const wrapDeg = (d) => { d = ((d + 180) % 360 + 360) % 360 - 180; return d === -180 ? 180 : d; };
  const _a = { x: 0, y: 0, z: 0 };

  function los(c) {
    const bvh = game.world.bvh;
    const eye = game.player.eye;
    const chest = c.rig?.joints?.[2] ?? c.position;
    const from = eye.clone(), to = chest.clone ? chest.clone() : null;
    if (!to) return null;
    try { return !bvh.occluded(from, to); } catch (e) { return null; }
  }

  function obs() {
    const p = game.player, w = game.weapon, m = game.match;
    const gren = game.grenades;
    const actors = [];
    for (const c of game.director.characters) {
      if (c === game.playerTarget) continue;
      actors.push({
        id: String(c.id), kind: 'enemy_ai', team: c.team ?? null,
        pos: cv(c.position), hp: Number.isFinite(c.health) ? c.health : null,
        alive: !!c.alive, hostile: c.team !== p.team,
        los: c.alive ? los(c) : null,
      });
    }
    const st = game.state;
    const done = st === 'ended' || ended !== null;
    return {
      tick, game_time_s: game.time,   // the engine's own clock (game.time += dt each fixed update)
      self: {
        pos: cv(p.controller.position),
        yaw_deg: wrapDeg(p.yaw * R2D + 90),
        pitch_deg: Math.max(-90, Math.min(90, p.pitch * R2D)),
        vel: cv(p.controller.velocity),
        hp: Math.max(0, p.health), hp_max: p.maxHealth, armor: null,
        weapon: gren.blocksWeapon ? 'grenade' : w.spec.name,
        ammo_mag: Math.trunc(w.ammo), ammo_reserve: Math.trunc(w.reserve),
        alive: !!p.alive, crouched: !!p.crouched,
        fov_deg: game.camera.fov,
      },
      actors,
      events,
      episode: { done, reason: done ? (ended || 'match_end') : null },
      extra: {
        state: st, time_left_s: m.timeLeft, scores: { ...m.scores },
        kills: p.kills ?? null, deaths: p.deaths ?? null,
        grenades: gren.hudState?.() ?? null, reloading: !!w.reloading,
        // the grenade charges on a press and throws on release; the carbine is full auto
        fire_needs_release: !!gren.blocksWeapon,
        eye: cv(p.eye), eye_height_now: p.eye.y - p.controller.position.y,
        stance_blend: p.stanceBlend, map: 'Suq Al-Rimal (procedural, WORLD_SEED fixed)',
      },
    };
  }


  function flat(o, depth = 0, out = {}, pre = '') {
    if (!o || depth > 1) return out;
    for (const k of Object.keys(o)) {
      const v = o[k];
      if (typeof v === 'number' || typeof v === 'boolean' || typeof v === 'string') out[pre + k] = v;
      else if (v && typeof v.x === 'number' && typeof v.y === 'number' && !v.isObject3D)
        out[pre + k] = [v.x, v.y, v.z ?? null, v.w ?? null];
      else if (v && typeof v === 'object' && !v.isObject3D && !Array.isArray(v) && depth < 1
        && (k === 'controller')) flat(v, depth + 1, out, k + '.');
    }
    return out;
  }
  function debug() {
    return { time: game.time, agents: game.director.agents.map((a) => flat(a)),
      rigid: game.rigid.bodies.length, player: flat(game.player) };
  }

  function render() {
    // One real frame through the game's own renderer, for screenshots only.
    for (let k = 0; k < 4; k++) game._render(1 / 60, 1);
    return true;
  }

  function info() {
    let chestH = null;
    try {
      const hs = [];
      for (const c of game.director.characters) {
        if (c === game.playerTarget || !c.alive) continue;
        const j = c.rig?.joints?.[2];
        if (j) hs.push(j.y - c.position.y)  // only valid after the first steps (stale at init);
      }
      if (hs.length) chestH = hs.reduce((x, y) => x + y, 0) / hs.length;
    } catch (e) { /* ignore */ }
    return { chestHeight: chestH, state: game.state, ready: !!window.__ready, ticksPerStep: TICKS_PER_STEP,
      aspect: game.camera.aspect, fov: game.camera.fov, eyeHeight: game.player.eyeHeight,
      nativeRandomKept: typeof nativeRandom === 'function' };
  }

  window.__ufa = { init, reset, step, render, info, obs, debug };
})();
