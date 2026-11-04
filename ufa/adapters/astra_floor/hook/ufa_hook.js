/* UFA runtime hook for Astra Floor (uid R15350).

   Injected by the adapter through the Chrome DevTools Protocol
   (Page.addScriptToEvaluateOnNewDocument), so it runs before any page script on
   every load. It is NOT written into any game file. It:

   1. sets window.__UFA_HOOK__, which arms the single guarded line in the
      working copy's app/page.tsx that publishes the Game instance as
      window.__UFA_GAME__ (with the hook absent that line is a no-op);
   2. seeds Math.random from ?seed=N (spawn sides, enemy kinds, spread);
   3. takes over requestAnimationFrame, so the adapter decides when a frame runs
      and with which timestamp (lockstep: 8 frames of 1/60 s per control step);
   4. once the Game exists, wraps (never replaces the logic of) shoot,
      damageEnemy, damagePlayer, enemyMelee, spawn and finish to emit
      authoritative events, and drives the game's own input paths (the keys set,
      applyAimDelta, shoot, handleKeyDown, equipWeapon) instead of OS input,
      because headless Chromium has no pointer lock.

   Nothing here changes a game rule. GPU submission is skipped during steps
   (scene matrices are still updated, so every raycast is unchanged) and done
   only for screenshots. */
(function () {
  'use strict';
  window.__UFA_HOOK__ = true;
  var q = new URLSearchParams(location.search);
  var s = (parseInt(q.get('seed') || '1', 10) >>> 0) || 1;
  // mulberry32
  Math.random = function () {
    s = (s + 0x6D2B79F5) >>> 0;
    var t = s;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  var callbacks = new Map(), next = 0;
  window.requestAnimationFrame = function (cb) { callbacks.set(++next, cb); return next; };
  window.cancelAnimationFrame = function (id) { callbacks.delete(id); };
  function runFrame(now) {
    var batch = callbacks; callbacks = new Map();
    batch.forEach(function (cb) { try { cb(now); } catch (e) { window.__ufaErrors = (window.__ufaErrors || 0) + 1; window.__ufaLastError = String(e && e.stack || e); } });
  }

  var FRAME_MS = 1000 / 60, FRAMES_PER_STEP = 8;
  var DEG = Math.PI / 180;

  function attach(g) {
    var frameN = 0, renderOn = false, ev = [], curSrc = null;
    var ids = new WeakMap(), nextId = 1;
    function idOf(e) { if (!ids.has(e)) ids.set(e, nextId++); return ids.get(e); }
    function push(type, source, target, amount, detail) {
      ev.push({ type: type, frame: frameN, source: source, target: target, amount: amount, detail: detail || null });
    }
    // ---- rendering and HUD only when a screenshot is wanted
    var realRender = g.renderer.render.bind(g.renderer);
    g.renderer.render = function (scene, cam) {
      if (renderOn) return realRender(scene, cam);
      scene.updateMatrixWorld();
    };
    var realCallback = g.callback;
    g.callback = function (snap) { if (renderOn && realCallback) realCallback(snap); };
    // No pointer lock exists headless; the adapter owns the view. lock() would
    // only fail and pause, so it is a no-op while the adapter drives the game.
    g.lock = function () {};
    // ---- event wrappers
    var _shoot = g.shoot.bind(g);
    g.shoot = function (allow) {
      var i = g.weaponIndex, a0 = g.ammo[i];
      var r = _shoot(allow);
      if (g.ammo[i] < a0) push('weapon_fired', 'player', null, null, { weapon: g.getWeapon(i).name });
      return r;
    };
    var _de = g.damageEnemy.bind(g);
    g.damageEnemy = function (e, amount, point) {
      var live = !e.dead, hp0 = e.hp, id = idOf(e);
      var r = _de(e, amount, point);
      if (live) {
        var dealt = Math.max(0, Math.min(hp0, hp0 - e.hp));
        push('hit', 'player', id, null, { kind: e.kind });
        push('damage_dealt', 'player', id, dealt, { raw: amount, kind: e.kind });
        if (e.dead) push('kill', 'player', id, null, { kind: e.kind });
      }
      return r;
    };
    var _em = g.enemyMelee.bind(g);
    g.enemyMelee = function (e) { curSrc = idOf(e); try { return _em(e); } finally { curSrc = null; } };
    // Blasts from the player's own rocket (explode) and grenade (explodeGrenade) can hurt the player.
    // Tag that damage as self damage so it is never read as an enemy or credited to the agent.
    var selfBlast = false;
    ['explode', 'explodeGrenade'].forEach(function (nm) {
      var f = g[nm].bind(g);
      g[nm] = function () { var o = selfBlast; selfBlast = true; try { return f.apply(null, arguments); } finally { selfBlast = o; } };
    });
    var _dp = g.damagePlayer.bind(g);
    g.damagePlayer = function (amount, bypass) {
      var st = g.state, m0 = st.mode, h0 = st.health, a0 = st.armor;
      var r = _dp(amount, bypass);
      if (m0 === 'playing') {
        var dh = h0 - g.state.health, da = (a0 || 0) - (g.state.armor || 0);
        var selfD = selfBlast && curSrc === null;
        push('damage_taken', selfD ? 'self' : curSrc, 'player', dh + da, { raw: amount, health_lost: dh, armor_absorbed: da, self_damage: selfD });
        if (g.state.mode === 'dead') push('death', selfD ? 'self' : curSrc, 'player', null, { wave: g.state.wave, self_damage: selfD });
      }
      return r;
    };
    var _sp = g.spawn.bind(g);
    g.spawn = function () { var n0 = g.enemies.length; var r = _sp(); if (g.enemies.length > n0) idOf(g.enemies[g.enemies.length - 1]); return r; };
    var _fin = g.finish.bind(g);
    g.finish = function (mode) {
      var r = _fin(mode);
      if (mode === 'cleared' || mode === 'won') push('round_end', null, null, null, { wave: g.state.wave, result: mode });
      return r;
    };
    var _nw = g.nextWave.bind(g);
    g.nextWave = function () {
      var w0 = g.state.wave; var r = _nw();
      if (g.state.wave > w0) push('round_start', null, null, null, { wave: g.state.wave });
      return r;
    };

    // ---- line of sight with the game's own raycaster against its wall meshes
    var V = g.camera.position.constructor;
    var _o = new V(), _t = new V(), _d = new V();
    function los(e) {
      g.camera.getWorldPosition(_o);
      if (e.head) e.head.getWorldPosition(_t); else _t.copy(e.root.position).setY(e.root.position.y + 1.4 * e.root.scale.y);
      _d.copy(_t).sub(_o); var dist = _d.length(); if (dist < 1e-6) return true; _d.divideScalar(dist);
      var ray = g.ray, far = ray.far, near = ray.near;
      ray.set(_o, _d); ray.far = dist; ray.near = 0;
      var h = ray.intersectObjects(g.walls, false);
      ray.far = far; ray.near = near;
      return !(h.length && h[0].distance < dist - 0.05);
    }
    var lastPos = null, buyList = [], prevFire = false;
    // Aim point above the enemy's pos (feet), read from the game's own hit meshes: the vertical centre of the
    // world-space bounding box of every hit part except the head. Tracks kind, scale and the crawler's pitched pose.
    var _c = new V();
    function aimHeight(e) {
      var lo = Infinity, hi = -Infinity;
      g.scene.updateMatrixWorld(true);
      for (var i = 0; i < e.parts.length; i++) {
        var m = e.parts[i];
        if (m.userData.hitZone === 'head' || !m.geometry) continue;
        if (!m.geometry.boundingBox) m.geometry.computeBoundingBox();
        var b = m.geometry.boundingBox;
        for (var c = 0; c < 8; c++) {
          _c.set(c & 1 ? b.max.x : b.min.x, c & 2 ? b.max.y : b.min.y, c & 4 ? b.max.z : b.min.z).applyMatrix4(m.matrixWorld);
          if (_c.y < lo) lo = _c.y; if (_c.y > hi) hi = _c.y;
        }
      }
      if (!(hi > lo)) return null;
      return (lo + hi) / 2 - e.root.position.y;
    }
    // Weapons that keep firing while the trigger is held (game.ts frame loop: weaponIndex 1, or the pistol with g18c).
    function heldAuto() { return g.weaponIndex === 1 || (g.weaponIndex === 0 && !!g.state.g18c); }
    function state() {
      var c = g.camera.position, st = g.state;
      var acts = [];
      for (var k = 0; k < g.enemies.length; k++) {
        var e = g.enemies[k], p = e.root.position;
        acts.push({ id: idOf(e), kind: e.kind, pos: [p.x, p.y, p.z], hp: e.hp, max: e.maxHp, dead: !!e.dead,
          los: e.dead ? null : los(e), yaw: e.root.rotation.y, aim: e.dead ? null : aimHeight(e) });
      }
      // pos is the body at the feet (g.feet is the game's own height above the floor); the eye adds 1.7.
      var pos = [c.x, g.feet, c.z];
      var vel = lastPos ? [(pos[0] - lastPos[0]) * 7.5, g.vertical, (pos[2] - lastPos[2]) * 7.5] : [0, 0, 0];
      return {
        frame: frameN, mode: st.mode, wave: st.wave, health: st.health, armor: st.armor, maxArmor: g.getMaxArmor(),
        stamina: st.stamina, cash: st.cash, kills: st.kills, remaining: st.remaining, pending: g.pending,
        weapon: g.getWeapon(g.weaponIndex).name, weaponIndex: g.weaponIndex,
        ammo: g.ammo[g.weaponIndex], reserve: g.reserve[g.weaponIndex], reloading: g.reloadTime > 0,
        grenades: st.grenades, medicalKits: st.medicalKits, owned: st.owned.slice(),
        pos: pos, vel: vel, eye_y: c.y, clock: g.elapsed, yaw: g.yaw, pitch: g.pitch, fov: g.camera.fov, aspect: g.camera.aspect,
        enemies: acts, fireNeedsRelease: !heldAuto(), events: ev, errors: window.__ufaErrors || 0
      };
    }
    // look = [dyaw_deg, dpitch_deg] is applied as a RATE: 1/n of it before each of the n frames
    // (contract 1.1, ruling R10). Positive dyaw turns left, which is +game yaw (three.js y-up, YXZ);
    // positive dpitch looks up, which is +game pitch. applyAimDelta clamps pitch to LOOK_PITCH_LIMIT.
    function runFrames(n, look) {
      for (var i = 0; i < n; i++) {
        if (look) g.applyAimDelta(look[1] * DEG / n, look[0] * DEG / n);
        frameN++;
        runFrame((frameN + 1) * FRAME_MS);   // +1: frame 0 ran at FRAME_MS, so every later frame sees dt = 1/60 s
      }
    }
    function out() { var o = state(); ev = []; lastPos = o.pos; return o; }
    function advanceMenus() {
      if (g.state.mode === 'paused') g.resume();
      if (g.state.mode === 'cleared') g.openShop();
      if (g.state.mode === 'shop') {
        // The game's own buy(), which applies its own prices and limits. Default list is empty.
        for (var b = 0; b < buyList.length; b++) g.buy(buyList[b]);
        g.nextWave();
      }
    }

    window.__ufa = {
      ready: false,
      reset: function (opts) {
        opts = opts || {};
        // Frame 0 is the clock origin: the game's first frame sees dt = 0.
        frameN = 0; ev = []; lastPos = null; prevFire = false; buyList = opts.buy || [];
        g.start(opts.difficulty === 'hard' ? 'hard' : 'normal', {});
        advanceMenus();
        ev = ev.filter(function (x) { return x.type === 'round_start'; });
        runFrame(FRAME_MS);   // first frame: dt = 0, sets the game's own clock (the game treats last = 0 as unset)
        return out();
      },
      step: function (a) {
        advanceMenus();
        var st = g.state;
        // when look is set, turn and pitch are 0 and the discrete dyaw/dpitch are ignored
        var look = (a.look && (a.look[0] || a.look[1])) ? [Number(a.look[0]) || 0, Number(a.look[1]) || 0] : null;
        // the discrete turn and pitch verbs are a rate too: spread over the step's frames, never one snap (R10)
        if (!look && (a.dyaw || a.dpitch)) look = [Number(a.dyaw) || 0, Number(a.dpitch) || 0];
        if (st.mode === 'playing') {
          var keys = g.keys;
          keys.delete('KeyW'); keys.delete('KeyS'); keys.delete('KeyA'); keys.delete('KeyD');
          if (a.move === 1) keys.add('KeyW'); else if (a.move === 2) keys.add('KeyS');
          else if (a.move === 3) keys.add('KeyA'); else if (a.move === 4) keys.add('KeyD');
          if (a.jump) { g.handleKeyDown({ code: 'Space', repeat: false }); keys.delete('Space'); }
          if (a.reload) { g.handleKeyDown({ code: 'KeyR', repeat: false }); keys.delete('KeyR'); }
          if (a.use) { g.handleKeyDown({ code: 'KeyQ', repeat: false }); keys.delete('KeyQ'); }
          if (a.next_weapon) {
            var own = g.state.owned, n = own.length;
            for (var j = 1; j < n; j++) { var ix = (g.weaponIndex + j) % n; if (own[ix]) { g.equipWeapon(ix); break; } }
          }
          // As shipped input: a press on the 0 to 1 edge (mousedown), held while fire stays 1 (the game's frame
          // loop repeats automatic weapons), released on 1 to 0 (mouseup).
          if (a.fire) { if (!prevFire) { g.shooting = true; g.shoot(); } }
          else if (prevFire) g.shooting = false;
          prevFire = !!a.fire;
        } else prevFire = false;
        runFrames(FRAMES_PER_STEP, st.mode === 'playing' ? look : null);
        return out();
      },
      render: function () {
        renderOn = true;
        try { g.updateCameraAim(); realRender(g.scene, g.camera); g.emit(); } finally { renderOn = false; }
        return true;
      },
      frame: function () { return frameN; }
    };
    window.__ufa.ready = true;
  }

  var t0 = Date.now();
  function poll() {
    var g = window.__UFA_GAME__;
    // Wait for resources (prepareResources) so start() behaves like the menu's DEPLOY.
    if (g && !g.disposed && g.renderer) {
      g.prepareResources().then(function () {
        if (window.__UFA_GAME__ === g && !g.disposed) attach(g); else setTimeout(poll, 50);
      }, function (e) { window.__ufaBootError = String(e); });
      return;
    }
    if (Date.now() - t0 < 120000) setTimeout(poll, 50);
  }
  setTimeout(poll, 0);
})();
