// UFA in-page hook for BALLPOINT BREACH (T1). Evaluated after load, once
// window.__UFA_GAME__ exists (guarded main.ts patch, ?ufa=1). Defines
// window.__UFA__ with reset(seed), step(action), state(), render().
// Reads authoritative game state straight from the Game instance and taps the
// game's own event handlers. Nothing here changes game rules.
(() => {
  if (window.__UFA__) return;
  const g = window.__UFA_GAME__;
  if (!g) throw new Error('window.__UFA_GAME__ missing (page not loaded with ?ufa=1?)');
  const FRAMES = 8;                 // 8 x 1/60 s = 133.3 ms per control step
  const DT = 1 / 60;
  const ev = [];
  let tick = 0;
  let frames = 0;
  let hudDt = 0;                    // game time since the HUD (DOM) was last advanced

  const v3 = (v) => [v.x, v.y, v.z];
  const push = (type, source, target, amount, detail) =>
    ev.push({ type, tick, source, target, amount: amount ?? null, detail: detail ?? null });

  // ---- taps on the game's own handlers (instance properties shadow the prototype)
  const muzzle = g.handleMuzzle.bind(g);
  g.handleMuzzle = (r) => { push('weapon_fired', 'player', null, null, r.weaponId); return muzzle(r); };

  const enemyEv = g.handleEnemyEvent.bind(g);
  g.handleEnemyEvent = (e) => {
    // Attribution: player weapons and the player's own reflection are credited to the agent;
    // falls and the environment damage type are not (source 'environment').
    const envType = (t) => t === 'environment' || t === 'fall';
    if (e.type === 'hit') {
      const src = envType(e.damageType) ? 'environment' : 'player';
      push('hit', src, e.enemyId, e.damage ?? null, { zone: e.hitZone ?? null, type: e.damageType ?? null, headshot: !!e.headshot });
      push('damage_dealt', src, e.enemyId, e.damage ?? null, { kind: e.kind, killed: !!e.killed });
    } else if (e.type === 'death') {
      const src = envType(e.deathCause) ? 'environment' : 'player';
      push('kill', src, e.enemyId, null, { kind: e.kind, cause: e.deathCause ?? null });
    }
    return enemyEv(e);
  };

  const pdmg = g.handlePlayerDamage.bind(g);
  g.handlePlayerDamage = (e) => {
    const before = g.player.health;
    const r = pdmg(e);
    const lost = before - g.player.health;
    if (lost > 0) push('damage_taken', e.sourceEnemyId, 'player', lost, { attack: e.attack, kind: e.sourceKind, raw: e.amount });
    return r;
  };

  const supply = g.handleSupply.bind(g);
  g.handleSupply = (e) => { push('pickup', 'player', e.kind ?? null, null, { health: e.health, ammo: e.ammo }); return supply(e); };

  const wave = g.handleWaveEvent.bind(g);
  g.handleWaveEvent = (e) => {
    if (e.type === 'wave-start') push('level_change', null, null, null, { wave: e.wave });
    else if (e.type === 'wave-clear') push('objective', 'player', null, null, { wave_clear: e.wave });
    return wave(e);
  };

  const fin = g.finish.bind(g);
  g.finish = (mode) => {
    if (g.state.mode !== mode) {
      if (mode === 'defeat') push('death', null, 'player', null, null);
      push('round_end', null, null, null, { result: mode });
    }
    return fin(mode);
  };

  // ---- synthetic input: replaces InputManager.consumeFrame for the stepped frames
  let frame = null;
  g.input.consumeFrame = () => {
    const f = frame || { moveX: 0, moveZ: 0, sprint: false, primary: false, secondary: false,
      jumpPressed: false, reloadPressed: false, grapplePressed: false, restartPressed: false,
      weaponSelection: null, weaponWheel: 0, lookX: 0, lookY: 0, pointerLocked: true,
      controlsActive: true, pausePressed: false };
    return f;
  };

  const eye = () => { const p = new g.camera.position.constructor(); g.camera.getWorldPosition(p); return p; };

  function state() {
    const p = g.player, b = p.body;
    const w = g.weapons.getSnapshot();
    const am = w.ammo[w.activeWeapon];
    const e = eye();
    const actors = [];
    const tmp = new e.constructor();
    for (const en of g.enemies.enemies.values()) {
      let los = null;
      if (en.alive) {
        tmp.set(en.position.x, en.position.y + (en.kind === 'boss' ? 1.6 : 1.05), en.position.z);
        los = g.queries.hasLineOfSight(e, tmp);
      }
      actors.push({ id: en.id, kind: en.kind, pos: v3(en.position), hp: en.health, hp_max: en.maxHealth,
        alive: !!en.alive, state: en.state, los });
    }
    const ws = g.waves.getSnapshot();
    return {
      tick, frames, game_time_s: performance.now() / 1000, frames_time_s: frames * DT,
      mode: g.state.mode,
      self: { pos: v3(b.position), vel: v3(b.velocity), grounded: !!b.grounded, eye: v3(e),
        yaw: p.yaw, pitch: p.pitch, cam_yaw: g.camera.rotation.y, cam_pitch: g.camera.rotation.x,
        hp: p.health, hp_max: p.maxHealth, weapon: w.activeWeapon, phase: w.phase,
        mag: am.infinite ? null : am.magazine, reserve: am.infinite ? null : am.reserve,
        fov: g.camera.fov, aspect: g.camera.aspect },
      actors,
      events: ev.splice(0),
      extra: { eye_height_now: e.y - b.position.y, frames_time_s: frames * DT, score: g.state.score, wave: g.state.wave, combo: g.state.combo, wave_state: ws.state,
        enemies_remaining: ws.enemiesRemaining, queued: ws.queued, victory: !!ws.victory },
    };
  }

  function reset(seed) {
    window.__ufaSeed(seed >>> 0);
    window.__ufaClock.set(0);
    ev.length = 0;
    tick = 0; frames = 0; hudDt = 0;
    frame = null;
    g.beginRound();
    g.capturePlayback = false;
    g.setMode('playing');
    g.player.enabled = true;
    ev.length = 0;
    push('round_start', null, null, null, { seed });
    return state();
  }

  function step(a, turnRad, pitchRad, sens) {
    tick += FRAMES;
    const moveZ = a.move === 1 ? 1 : a.move === 2 ? -1 : 0;
    const moveX = a.move === 3 ? -1 : a.move === 4 ? 1 : 0;
    // yaw -= lookX * sensitivity, pitch -= lookY * sensitivity (PlayerController.update)
    const lookX = -(turnRad / FRAMES) / sens;
    const lookY = -(pitchRad / FRAMES) / sens;
    for (let i = 0; i < FRAMES; i++) {
      const first = i === 0;
      frame = { moveX, moveZ, sprint: false, primary: !!a.fire, secondary: false,
        jumpPressed: first && !!a.jump, reloadPressed: !!a.reload,  // every frame: the game ignores it while a shot phase is running, so the first accepted frame of the step wins
        grapplePressed: first && !!a.use, restartPressed: false, weaponSelection: null,
        weaponWheel: first && a.next_weapon ? 1 : 0, lookX, lookY, pointerLocked: true,
        controlsActive: true, pausePressed: false };
      window.__ufaClock.adv(DT * 1000);
      frames += 1;
      hudDt += DT;
      if (g.state.mode === 'playing') g.updatePlaying(DT);
      window.__ufaRafQueue.length = 0;
    }
    frame = null;
    return state();
  }

  // HUD banners and tips fade in hud.update, which the game calls only from its rAF loop;
  // advance it by the elapsed game time before a screenshot so the frame matches play.
  function render() { try { g.hud.update(Math.min(hudDt, 10)); } catch (e) { /* HUD only */ } hudDt = 0; g.renderFrame(); return true; }

  window.__UFA__ = { reset, step, state, render, sens: () => g.player.sensitivity };
})();
