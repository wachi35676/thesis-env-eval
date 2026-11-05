/* UFA T1 hook for Zombie Survival FPS (apoorvdarshan/zombie-game, one script.js, three.js r128).
 *
 * Loaded by the WORKING COPY's index.html AFTER three.js and BEFORE script.js, and does
 * nothing unless the page URL carries ?ufa. script.js itself is NOT edited.
 *
 * Once armed it:
 *   - virtualises the clock the game reads (Date.now, performance.now, setTimeout, setInterval,
 *     requestAnimationFrame) so the game advances only when the adapter calls step(): one tick
 *     is 1/60 s of game time, 8 ticks = one 133.3 ms control step (lockstep, faster than real time);
 *   - replays every captured requestAnimationFrame callback once per tick, which reproduces the
 *     shipped page at 60 fps, including its two animate() loops (one from the window load event,
 *     one from init());
 *   - replaces Math.random with a seeded mulberry32 stream and three.js UUIDs with a counter;
 *   - stubs renderer.render during stepping (render() draws on demand for screenshots);
 *   - feeds actions through the game's own input handlers (keydown/keyup, mousedown/up on document)
 *     and applies yaw/pitch exactly as PointerLockControls does (YXZ euler on the camera quaternion);
 *   - wraps the game's own functions (createBullet, hitZombie, takeDamage, gameOver, collect*Pack,
 *     completeWave) to record events where they happen.
 */
(function () {
  'use strict';
  if (!/[?&]ufa(=|&|$)/.test(location.search)) return;

  var TICK_MS = 1000 / 60;
  var T0 = 1700000000000, PB = 5000;
  var vnow = 0, tickNo = 0, seqNo = 0;
  var timers = new Map();
  var rafQ = [], rafId = 0;

  Date.now = function () { return Math.floor(T0 + vnow); };
  performance.now = function () { return PB + vnow; };
  window.setTimeout = function (fn, ms) {
    var a = Array.prototype.slice.call(arguments, 2);
    var id = ++seqNo; var d = Math.max(0, +ms || 0);
    timers.set(id, { id: id, fn: fn, args: a, due: vnow + d, every: 0, seq: id });
    return id;
  };
  window.setInterval = function (fn, ms) {
    var a = Array.prototype.slice.call(arguments, 2);
    var id = ++seqNo; var d = Math.max(1, +ms || 1);
    timers.set(id, { id: id, fn: fn, args: a, due: vnow + d, every: d, seq: id });
    return id;
  };
  window.clearTimeout = window.clearInterval = function (id) { timers.delete(id); };
  window.requestAnimationFrame = function (cb) { rafQ.push(cb); return ++rafId; };
  window.cancelAnimationFrame = function () {};

  function mulberry32(seed) {
    var s = seed >>> 0;
    return function () {
      var t = (s += 0x6d2b79f5);
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  var simRandom = mulberry32(1);
  Math.random = function () { return simRandom(); };
  var uuidN = 0;
  try { if (window.THREE && THREE.MathUtils) THREE.MathUtils.generateUUID = function () { return 'u' + (uuidN++); }; } catch (e) { /* frozen namespace in r128: UUIDs then come from the seeded Math.random */ }

  var errors = [];
  var events = [];

  function runTimers() {
    for (;;) {
      var best = null;
      timers.forEach(function (t) {
        if (t.due <= vnow && (best === null || t.due < best.due || (t.due === best.due && t.seq < best.seq))) best = t;
      });
      if (best === null) return;
      if (best.every) { best.due += best.every; best.seq = ++seqNo; } else timers.delete(best.id);
      try { best.fn.apply(window, best.args); } catch (e) { errors.push(String((e && e.message) || e)); }
    }
  }
  function tick() {
    vnow += TICK_MS; tickNo++;
    runTimers();
    var q = rafQ; rafQ = [];
    for (var i = 0; i < q.length; i++) {
      try { q[i](PB + vnow); } catch (e) { errors.push(String((e && e.message) || e)); }
    }
  }

  var DEG = Math.PI / 180;
  var TURN = { 0: 0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5 };
  var PITCH = { 0: 0, 1: 9.2, 2: -9.2 };
  var MOVE_KEYS = { 0: [], 1: ['KeyW'], 2: ['KeyS'], 3: ['KeyA'], 4: ['KeyD'] };
  var heldKeys = {};
  var realRender = null, installed = false;
  var eul = null;
  var fireHeld = false;
  var zidNext = 0;

  function push(type, source, target, amount, detail) {
    events.push({ type: type, tick: tickNo, source: source, target: target, amount: amount, detail: detail });
  }
  function key(code, down) {
    document.dispatchEvent(new KeyboardEvent(down ? 'keydown' : 'keyup', { code: code, bubbles: true, cancelable: true }));
  }
  function mouse(type, button) {
    document.dispatchEvent(new MouseEvent(type, { button: button, bubbles: true, cancelable: true }));
  }
  function zid(z) {
    if (z.userData.ufaId === undefined) z.userData.ufaId = zidNext++;
    return 'z' + z.userData.ufaId;
  }
  function zDead(z) {
    var u = z.userData || {};
    return !!(u.isDead || u.isFalling || (u.health !== undefined && u.health <= 0));
  }

  function install() {
    if (installed) return;
    installed = true;
    eul = new THREE.Euler(0, 0, 0, 'YXZ');
    // wrap the game's own functions (function declarations are writable window properties)
    var o_bullet = window.createBullet;
    window.createBullet = function () {
      o_bullet.apply(this, arguments);
      push('weapon_fired', 'self', null, 1, { weapon: currentWeapon });
    };
    var o_hit = window.hitZombie;
    window.hitZombie = function (zombie, idx) {
      var u = zombie.userData || {};
      var hp0 = u.health, wasDead = zDead(zombie), id = zid(zombie), kills0 = zombieKills;
      o_hit.apply(this, arguments);
      var ty = u.zombieType || 'NORMAL';
      push('hit', 'self', id, 1, { corpse: wasDead, zombie_type: ty });
      if (!wasDead) {
        push('damage_dealt', 'self', id, Math.min(1, hp0), { zombie_type: ty, hp_before: hp0, hp_after: u.health });
        if (u.health <= 0) push('kill', 'self', id, null, { zombie_type: ty, game_counter_increment: zombieKills - kills0 });
      }
    };
    var o_take = window.takeDamage;
    window.takeDamage = function (amount) {
      var h0 = playerHealth, over0 = isGameOver;
      var src = null;
      if (!over0) {
        var p = controls.getObject().position;
        for (var i = 0; i < zombies.length; i++) {
          var z = zombies[i];
          if (!z || !z.userData || z.userData.isDead || z.userData.isFalling) continue;
          var dx = p.x - z.position.x, dz = p.z - z.position.z;
          if (Math.sqrt(dx * dx + dz * dz) < 3.0) { src = z; break; }
        }
      }
      o_take.apply(this, arguments);
      if (!over0) push('damage_taken', 'enemy', 'self', h0 - playerHealth,
        { raw: amount, zombie_id: src ? zid(src) : null, zombie_type: src ? (src.userData.zombieType || 'NORMAL') : null });
    };
    var o_over = window.gameOver;
    window.gameOver = function () {
      o_over.apply(this, arguments);
      push('death', null, 'self', null, { wave: currentWave });
      push('round_end', null, null, null, { reason: 'death', wave_reached: currentWave, kills: zombieKills });
    };
    var o_hp = window.collectHealthPack;
    window.collectHealthPack = function () {
      var h0 = playerHealth;
      o_hp.apply(this, arguments);
      push('pickup', 'self', null, playerHealth - h0, { item: 'health_pack' });
    };
    var o_ap = window.collectAmmoPack;
    window.collectAmmoPack = function () {
      var a0 = WEAPONS.machinegun.currentAmmo;
      o_ap.apply(this, arguments);
      push('pickup', 'self', null, WEAPONS.machinegun.currentAmmo - a0, { item: 'ammo_pack' });
    };
    var o_cw = window.completeWave;
    window.completeWave = function () {
      var w = currentWave;
      o_cw.apply(this, arguments);
      push('objective', 'self', null, null, { kind: 'wave_complete', wave: w });
    };
    // rendering stub: stepping never draws, but keeps render()'s matrix update; render() draws on demand
    realRender = renderer.render.bind(renderer);
    // The shipped render() also refreshes world matrices, and the game reads camera.matrix for
    // its walking heading (PointerLockControls.moveForward). Keep that part, skip only the drawing.
    renderer.render = function (sc, cam) {
      if (sc && sc.autoUpdate !== false) sc.updateMatrixWorld();
      if (cam && cam.parent === null) cam.updateMatrixWorld();
    };
  }

  // Launch state of the scene, captured by the FIRST reset of the process (right after the shipped
  // resetGameState(), before any tick has run). Every later reset returns the scene to it.
  // Why (reset fix 2026-11-05, DIAG-REPLAY-1.2): an episode that ends in death can leave the shipped
  // zombie attack cone and claw particles (and hit/death particles) in the scene, still animated by
  // their own requestAnimationFrame loops; the shipped muzzle flash mesh is removed by a 100 ms
  // setTimeout that timers.clear() drops, and the red damage overlay div by a 200 ms one. resetGameState()
  // removes zombies, bullets and packs only. Leftovers shift scene.children indices, and the shipped
  // decorative loop in animate() sets every sphere's height (bullets included) from its index.
  // This touches only objects the shipped code itself would have removed, or the hook's own queues.
  var base = null;
  function restoreLaunchScene() {
    var kids = scene.children;
    if (base === null) {
      base = {
        children: kids.slice(),
        tf: kids.map(function (c) { return [c.position.clone(), c.quaternion.clone(), c.scale.clone()]; }),
        body: Array.prototype.slice.call(document.body.children),
        rafLen: rafQ.length
      };
      return;
    }
    var keep = new Set(base.children);
    kids.slice().forEach(function (c) { if (!keep.has(c)) scene.remove(c); });
    var same = scene.children.length === base.children.length &&
      base.children.every(function (c, i) { return scene.children[i] === c; });
    if (!same) {
      scene.children.slice().forEach(function (c) { scene.remove(c); });
      base.children.forEach(function (c) { scene.add(c); });
    }
    // the decorative loop rotates box children and moves sphere children every frame: launch values
    base.children.forEach(function (c, i) {
      c.position.copy(base.tf[i][0]); c.quaternion.copy(base.tf[i][1]); c.scale.copy(base.tf[i][2]);
    });
    var bodyKeep = new Set(base.body);
    Array.prototype.slice.call(document.body.children).forEach(function (el) {
      if (!bodyKeep.has(el) && el.parentNode) el.parentNode.removeChild(el);
    });
    // the hook's own queue: keep only the game's two animate() loops, drop effect callbacks
    rafQ = rafQ.filter(function (cb) { return cb === window.animate; });
    // the muzzle light fade is a setInterval that timers.clear() drops: put both lights at launch values
    [gun, machineGun].forEach(function (g) {
      if (!g) return;
      g.children.forEach(function (ch) { if (ch.isLight) { ch.intensity = 0; ch.color.setHex(0xffaa00); } });
    });
  }

  function clearGameKeys() {
    Object.keys(heldKeys).forEach(function (k) { if (heldKeys[k]) { key(k, false); heldKeys[k] = false; } });
  }

  function reset(seed) {
    timers.clear(); vnow = 0; tickNo = 0; events = []; errors = [];
    if (!gameInitialized) { window.startGame(); install(); }
    timers.clear();
    gameState = 'playing';
    hideAllMenus();
    document.getElementById('gameUI').style.display = 'block';
    var bl = document.getElementById('blocker'); if (bl) bl.style.display = 'none';
    controls.isLocked = true;
    simRandom = mulberry32(seed); uuidN = 0; zidNext = 0;
    clearGameKeys(); heldKeys = {};
    if (mouseHeld || isAutoFiring) mouse('mouseup', 0);
    fireHeld = false;
    zombieSpawnTimer = null; nextWaveTimer = null;
    resetGameState();
    restoreLaunchScene();
    controls.getObject().position.set(0, 2, 0);
    camera.quaternion.set(0, 0, 0, 1);
    velocity.set(0, 0, 0); direction.set(0, 0, 0);
    moveForward = moveBackward = moveLeft = moveRight = false;
    prevTime = performance.now();
    // the audio listener's THREE.Clock reads performance.now(), which restarts at PB on reset;
    // without this its first delta is negative and the panner ramp throws (render-pass matrix update)
    try { if (audioListener && audioListener._clock) { audioListener._clock.oldTime = performance.now(); audioListener.timeDelta = 0; } } catch (e) { /* no audio */ }
    // camera.matrix is read for the walking heading: refresh it, do not carry the last episode's
    scene.updateMatrixWorld(true);
    startWaveSystem();
    return snapshot(0, null);
  }

  function snapshot(nTicks, p0) {
    var p = controls.getObject().position;
    eul.setFromQuaternion(camera.quaternion, 'YXZ');
    var dt = nTicks > 0 ? nTicks * TICK_MS / 1000 : 0;
    var vel = (p0 && dt > 0) ? [(p.x - p0.x) / dt, (p.y - p0.y) / dt, (p.z - p0.z) / dt] : [0, 0, 0];
    var actors = zombies.map(function (z) {
      var u = z.userData || {};
      return { id: zid(z), x: z.position.x, y: z.position.y, z: z.position.z,
               hp: u.health === undefined ? null : u.health, alive: !zDead(z),
               type: u.zombieType || 'NORMAL', scale: z.scale.x, attacking: !!u.isAttacking };
    });
    var w = WEAPONS[currentWeapon];
    var out = {
      tick: tickNo, clock_s: (prevTime - PB) / 1000, events: events, errors: errors.slice(),
      pos: { x: p.x, y: p.y, z: p.z }, vel: { x: vel[0], y: vel[1], z: vel[2] },
      yaw: eul.y, pitch: eul.x, fov: camera.fov, aspect: camera.aspect,
      health: playerHealth, maxHealth: maxHealth, weapon: currentWeapon,
      mag: w.currentAmmo, magMax: w.maxAmmo,
      machinegunAmmo: WEAPONS.machinegun.currentAmmo,
      alive: playerHealth > 0 && !isGameOver, state: gameState, done: gameState !== 'playing',
      actors: actors,
      game: { wave: currentWave, kills: zombieKills, zombiesThisWave: zombiesThisWave,
              spawned: zombiesSpawnedThisWave, waveInProgress: waveInProgress,
              healthPacks: healthPacks.length, ammoPacks: ammoPacks.length,
              healthPacksCollected: healthPacksCollected, ammoPacksCollected: ammoPacksCollected,
              timers: timers.size, rafLoops: rafQ.length }
    };
    events = [];
    return out;
  }

  function step(a, n) {
    var p0 = controls.getObject().position.clone();
    var want = {};
    (MOVE_KEYS[a.move | 0] || []).forEach(function (k) { want[k] = true; });
    ['KeyW', 'KeyS', 'KeyA', 'KeyD'].forEach(function (k) {
      if (!!want[k] !== !!heldKeys[k]) { key(k, !!want[k]); heldKeys[k] = !!want[k]; }
    });
    if (a.next_weapon) mouse('mousedown', 2);
    // trigger, as the shipped input: press on the 0 -> 1 edge, hold while fire stays 1, release on 0.
    // The rifle fires once per press (it clears mouseHeld itself), so it needs a release between
    // shots (the adapter declares fire_release); the machine gun auto-fires while held.
    if (a.fire) { if (!fireHeld) { mouse('mousedown', 0); fireHeld = true; } }
    else if (fireHeld) { mouse('mouseup', 0); fireHeld = false; }
    var dyaw, dpit;
    if (a.look) {
      // continuous look (dyaw, dpitch in degrees, + = left / up) as a RATE: 1/n of it on every tick
      dyaw = (+a.look[0] || 0) * DEG / n; dpit = (+a.look[1] || 0) * DEG / n;
    } else {
      dyaw = (TURN[a.turn | 0] || 0) * DEG / n; dpit = (PITCH[a.pitch | 0] || 0) * DEG / n;
    }
    for (var i = 0; i < n; i++) {
      if (dyaw || dpit) {
        eul.setFromQuaternion(camera.quaternion, 'YXZ');
        eul.y += dyaw;
        eul.x = Math.max(-Math.PI / 2, Math.min(Math.PI / 2, eul.x + dpit));
        camera.quaternion.setFromEuler(eul);
      }
      tick();
    }
    return snapshot(n, p0);
  }

  window.__UFA = {
    ready: function () { return typeof window.startGame === 'function' && typeof THREE !== 'undefined' && document.readyState === 'complete'; },
    reset: reset,
    step: step,
    render: function () {
      if (!realRender) return false;
      scene.updateMatrixWorld(true);
      realRender(scene, camera);
      return true;
    },
    errors: function () { return errors.slice(); }
  };
})();
