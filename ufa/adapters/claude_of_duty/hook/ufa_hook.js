// UFA T1 hook for Claude of Duty (three.js). Injected by driver.mjs through
// page.evaluate AFTER the game has booted in its own lockstep capture mode
// (?capture=1&lockstep=1), so the engine never schedules frames on its own.
// Nothing in the game's files is edited. It exposes window.__UFA__.
//
// Per control step: 8 engine frames of exactly 1/60 s (the capture-mode clock
// wrapper in src/dev/shots.js), = 133.3 ms of game time, 16 physics ticks at 120 Hz.
(() => {
  if (window.__UFA__) return;
  const engine = window.__ENGINE__;
  const ctx = engine.ctx;
  const input = engine.input;
  const peek = (id) => ctx.peek(id);

  const FRAMES_PER_STEP = 8;
  // Rollout 2026-11-08: observation-only fields for the armed set, on only when the
  // driver was started with --bug-obs=1. Off, every reply is exactly as before.
  const BUG_OBS = window.__UFA_BUG_OBS__ === true;
  const lastKillHead = new Map();     // agent id -> the player's killing round was a headshot
  const DEG = 180 / Math.PI;

  // ---- render gate: gameplay never needs a draw, only the screenshot does ----
  const renderSys = peek('render');
  const origRender = renderSys.render.bind(renderSys);
  let renderOn = false;
  renderSys.render = (c) => { if (renderOn) origRender(c); };

  // ---- live input on (capture mode freezes it) ----
  input.frozen = false;
  input.enabled = true;

  // ---- event capture from the game's own bus ----
  const pending = [];
  let tick = 0;            // engine frames since episode start
  const lastHitByPlayer = new Map();  // agent id -> bool
  const player = peek('player');
  const isPlayer = (t) => t === player || t === 'player';
  const agentId = (a) => (a && typeof a.id === 'number' ? `enemy${a.id}` : null);

  let aiFireDepth = 0;     // above 0 while a soldier's round is being resolved
  let aiOnAiHits = 0;      // soldier rounds that struck a live soldier
  {
    const ai = peek('ai');
    const orig = ai.onAgentFire;
    ai.onAgentFire = function (...args) {
      aiFireDepth++;
      try { return orig.apply(this, args); } finally { aiFireDepth--; }
    };
  }

  ctx.events.on('weapon:fire', (e) => {
    if (!e) return;
    if (e.weapon === 'ai_rifle') return; // enemy muzzle
    if (e.empty) return;
    pending.push({ type: 'weapon_fired', tick, source: 'self', target: null, amount: null,
      detail: { weapon: typeof e.weapon === 'string' ? e.weapon : (e.weapon && e.weapon.id) || null } });
  });
  ctx.events.on('damage:dealt', (e) => {
    if (!e || !e.target) return;
    if (isPlayer(e.target)) return; // arrives as damage:taken from player/health.js
    const id = agentId(e.target);
    // A round into a corpse's ragdoll still emits this event, and the game's ai
    // listener ignores it (`if (!a.alive) return`), so it did no damage: skip it.
    // `killed` is set by that listener when THIS round was the killing one.
    if (e.target.alive === false && !e.killed) return;
    // physics emits every bullet impact with no source, whoever fired it, so a
    // missing source does NOT mean the player. Soldiers fire through
    // ai.onAgentFire, wrapped below, and that is what separates the two.
    const byPlayer = !e.source && aiFireDepth === 0;
    if (id) lastHitByPlayer.set(id, byPlayer);
    if (!byPlayer) { aiOnAiHits++; return; }
    const raw = Number(e.amount) || 0;
    // the game's ai listener scales the round by distance before applying it
    // (ai/index.js _falloff: full inside 22 m, down to 0.45 at 70 m); the same
    // formula is recomputed here on a private vector so no game scratch is touched
    let fall = 1;
    if (e.point) {
      const pp = player.position;
      const dx = pp.x - e.point.x, dy = pp.y + 1.35 - e.point.y, dz = pp.z - e.point.z;
      const d = Math.hypot(dx, dy, dz);
      fall = d < 22 ? 1 : Math.max(0.45, 1 - (d - 22) * 0.0125);
    }
    const amt = raw * fall;
    if (BUG_OBS) {
      // att_dist: the falloff distance exactly as the game's ai/index.js _falloff computes it
      // (player position plus 1.35 m to the impact point, three.js distanceTo), gtime: the
      // engine clock at the hit. Both read only; nothing in the game is touched.
      let attDist = null;
      if (e.point) {
        const pp = player.position;
        const ax = pp.x - e.point.x, ay = (pp.y + 1.35) - e.point.y, az = pp.z - e.point.z;
        attDist = Math.sqrt(ax * ax + ay * ay + az * az);
      }
      const gtime = ctx.time.elapsed;
      if (e.killed && id) lastKillHead.set(id, !!e.headshot);
      pending.push({ type: 'hit', tick, source: 'self', target: id, amount: amt,
        detail: { headshot: !!e.headshot, raw_damage: raw, killed: !!e.killed, att_dist: attDist, gtime } });
      pending.push({ type: 'damage_dealt', tick, source: 'self', target: id, amount: amt,
        detail: { headshot: !!e.headshot, raw_damage: raw, killed: !!e.killed, att_dist: attDist, gtime } });
      return;
    }
    pending.push({ type: 'hit', tick, source: 'self', target: id, amount: amt,
      detail: { headshot: !!e.headshot, raw_damage: raw, killed: !!e.killed } });
    pending.push({ type: 'damage_dealt', tick, source: 'self', target: id, amount: amt,
      detail: { headshot: !!e.headshot, raw_damage: raw, killed: !!e.killed } });
  });
  ctx.events.on('explosion', (e) => {
    // grenades are thrown only by AI in this build; mark nearby agents so a
    // grenade kill is not credited to the player
    if (!e || !e.position) return;
    const ai = peek('ai');
    for (const a of ai?.agents ?? []) {
      // no alive check: the game's own ai listener runs first and may already have killed it
      if (a.position.distanceTo(e.position) <= (e.radius ?? 5)) lastHitByPlayer.set(agentId(a), false);
    }
  });
  // actor:death is emitted INSIDE the game's own damage:dealt / explosion listener
  // (ai/index.js _wireEvents), which was registered before this hook, so the
  // hook's own damage handlers for the killing hit have not run yet. Attribution
  // is therefore resolved after the frame, in resolveKills().
  const unresolved = [];
  ctx.events.on('actor:death', (e) => {
    const id = agentId(e && e.actor);
    if (!id) return;
    const ev = { type: 'kill', tick, source: null, target: id, amount: null,
      detail: { credited_to_self: false } };
    pending.push(ev);
    unresolved.push(ev);
  });
  function resolveKills() {
    while (unresolved.length) {
      const ev = unresolved.shift();
      const mine = lastHitByPlayer.get(ev.target) === true;
      ev.source = mine ? 'self' : null;
      ev.detail.credited_to_self = mine;
      if (BUG_OBS) ev.detail.head = mine && lastKillHead.get(ev.target) === true;
    }
  }
  ctx.events.on('damage:taken', (e) => {
    if (!e) return;
    pending.push({ type: 'damage_taken', tick, source: null, target: 'self',
      amount: Number(e.amount) || 0, detail: { type: (e.type ?? null) } });
  });
  ctx.events.on('player:death', () => {
    pending.push({ type: 'death', tick, source: null, target: 'self', amount: null, detail: null });
  });
  ctx.events.on('weapon:reload', (e) => {
    // no canonical reload event; kept in extra
    if (e && e.weapon !== 'ai_rifle' && e.phase === 'end') reloads++;
  });
  let reloads = 0;

  // ---- input injection ----
  const HOLD = { move: null, fire: false, crouchLatched: false };
  const MOVE_KEYS = [null, 'KeyW', 'KeyS', 'KeyA', 'KeyD'];
  const TURN_DEG = [0, 9.2, -9.2, 27.5, -27.5];
  const PITCH_DEG = [0, 9.2, -9.2];
  const press = (code) => input._pendingDown.add(code);
  const release = (code) => input._pendingUp.add(code);

  function applyHeld(a) {
    const want = MOVE_KEYS[a.move] ?? null;
    for (const k of MOVE_KEYS) if (k && k !== want && input.down.has(k)) release(k);
    if (want && !input.down.has(want)) press(want);
    if (a.fire) { if (!input.down.has('Mouse0')) press('Mouse0'); }
    else if (input.down.has('Mouse0')) release('Mouse0');
    // crouch: the game toggles on KeyC press; the contract holds it
    const crouched = player.stance !== 'stand';
    const wantCrouch = !!a.crouch;
    return wantCrouch !== crouched;
  }

  function step(a) {
    const toggleCrouch = applyHeld(a);
    const edge = [];
    if (a.jump) edge.push('Space');
    if (a.reload) edge.push('KeyR');
    if (a.use) edge.push('KeyF');
    if (a.next_weapon) edge.push('Tab');
    if (toggleCrouch) edge.push('KeyC');
    for (const k of edge) press(k);

    const cfg = ctx.config;
    // contract 1.1: a continuous look is a RATE spread evenly over the step's frames
    // (never one assignment). Positive dyaw = left (yaw +), positive dpitch = up, which is
    // the same sign the discrete turn/pitch tables use. When look is set turn/pitch are 0.
    // The game clamps pitch itself (CAMERA.pitchLimit in player/index.js _consumeLook).
    const lk = Array.isArray(a.look) ? a.look : null;
    const yawDeg = lk ? Number(lk[0]) || 0 : TURN_DEG[a.turn];
    const pitchDeg = lk ? Number(lk[1]) || 0 : PITCH_DEG[a.pitch];
    const dYaw = (yawDeg / DEG) / FRAMES_PER_STEP;
    const dPitch = (pitchDeg / DEG) / FRAMES_PER_STEP;
    for (let f = 0; f < FRAMES_PER_STEP; f++) {
      const sens = 1 + (cfg.adsSensScale - 1) * Math.min(1, Math.max(0, player.adsAmount || 0));
      // player: dYaw = -look.x*sens, look.x = raw.x*cfg.sensitivity (core/input.js)
      input._rawLook.x = -dYaw / (cfg.sensitivity * sens);
      input._rawLook.y = -dPitch / (cfg.sensitivity * sens * (cfg.invertY ? -1 : 1));
      engine.step();
      resolveKills();
      tick++;
      if (f === 0) for (const k of edge) release(k);
    }
    input._rawLook.x = 0; input._rawLook.y = 0;
    return state();
  }

  function state() {
    const m = player.movement;
    const wp = peek('weapons');
    const phys = peek('physics');
    const ai = peek('ai');
    const cam = engine.camera;
    const eye = cam.position;
    const ammo = wp?.ammo ?? null;
    const actors = [];
    for (const a of ai?.agents ?? []) {
      let los = null;
      if (a.alive && phys) {
        try { los = phys.lineOfSight(eye, a.eye); } catch (_) { los = null; }
      } else if (!a.alive) los = false;
      actors.push({
        id: agentId(a), pos: [a.position.x, a.position.y, a.position.z], hp: a.health,
        alive: !!a.alive, team: a.team ?? 1, los, state: a.state ?? null,
      });
    }
    resolveKills();
    const ev = pending.splice(0, pending.length);
    const extraObs = BUG_OBS ? { score_us: peek('ui')?.state?.scoreUs ?? null } : {};
    return {
      ...extraObs,
      frame: engine.time.frame, tick, elapsed: engine.time.elapsed, eye: player.eyeHeight,
      pos: [m.position.x, m.position.y, m.position.z],
      vel: m.velocity ? [m.velocity.x, m.velocity.y, m.velocity.z] : null,
      yaw: m.yaw, pitch: m.pitch,
      hp: player.health.value, hp_max: player.health.max, dead: !!player.health.dead,
      stance: player.stance ?? m.stance, fov: cam.fov,
      weapon: wp?.current?.id ?? null,
      fire_mode: wp?.fireMode ?? null,   // shipped fire mode of the held weapon: auto, burst or semi
      mag: ammo ? ammo.mag : null,   // wp.ammo.mag already counts the chambered round (weapons/index.js:209)
      reserve: ammo ? ammo.reserve : null,
      reloading: !!wp?.reloading, reloads, ai_on_ai_hits: aiOnAiHits,
      aspect: cam.aspect,
      actors, events: ev,
    };
  }

  function render(n = 1) {
    renderOn = true;
    try { for (let i = 0; i < n; i++) origRender(ctx); } finally { renderOn = false; }
  }

  function resetEpisode(seed) {
    // re-seed the gameplay RNG streams the garrison and ballistics draw from,
    // then garrison the level exactly as the shipped populate() does in normal play
    const ai = peek('ai');
    const s = (seed >>> 0) || 1;
    ai.rng.seed((s * 2654435761) >>> 0);
    peek('physics')?.rng?.seed?.((s * 40503 + 7) >>> 0);
    peek('weapons')?.rng?.seed?.((s * 69069 + 3) >>> 0);
    const made = ai.populate();
    // settle one step with no input so actors are placed
    tick = 0;
    pending.length = 0;
    return { made, state: state() };
  }

  window.__UFA__ = { step, state, render, resetEpisode };
})();
