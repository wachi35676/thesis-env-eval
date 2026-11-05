/* UFA hook for Theasis (uid R00162). Inserted after <script src="main.js"> in the WORKING COPY's
   dist/index.html. Needs window.__ufaG (the Engine object, exposed by the one-line patch to
   main.js) and the lockstep clock from ufa_init.js. Exposes window.__ufa:
     ready()           true once the world setup has run (19 enemies, 5 weapons, 30 pickups)
     reset()           runs the first frame, returns the raw state
     step(action)      one 133.3 ms control step = 8 frames of 1/60 s, returns the raw state
     render()          draws one real frame (for screenshots)
   Every number it returns is read from the game's own objects. The game is never changed. */
(function () {
  var FRAME_MS = 1000 / 60, FRAMES_PER_STEP = 8;
  var DEG = 180 / Math.PI;
  var F = 0;                      // frames run since page load
  var F0 = 0; var E0 = 0;                     // frames at reset
  var prev = null;
  var keysDown = {};              // keyCode -> true while we hold it
  var KEY = { 1: 87, 2: 83, 3: 65, 4: 68 };       // move -> W S A D
  var GROUND = { ground: 1, dessert: 1, forest: 1, lakeGround: 1, village: 1 };
  var GUI_PLANES = { plane: 1, plane2: 1, sdsdsdsd: 1 };
  var lastEye = 2.0;
  var lastPos = null;
  var fireHeld = false;           // the action's fire was 1 on the previous step

  function G() { return window.__ufaG; }
  function canvas() { return document.getElementById('renderCanvas'); }

  function ready() {
    var g = G();
    if (!g || !g.player || !g.scene || !g.enemyList || g.enemyList.length < 19) return false;
    var gl = g.player.gunLoadout;
    if (!gl || gl.length !== 5 || typeof gl[4].ammo !== 'number') return false;
    if (!g.collectibleList || g.collectibleList.length < 30) return false;
    return true;
  }

  function runFrames(n, draw, look) {
    var cam = G().camera, hide = cam.layerMask;
    if (!draw) cam.layerMask = 0;          // no mesh is drawn; game logic, physics and animation still run
    for (var i = 0; i < n; i++) {
      if (look) {                          // contract 1.1 look: a rate, 1/n of the step's change before every frame
        cam.rotation.y -= look[0] / DEG / n;
        cam.rotation.x = Math.max(-1.5, Math.min(1.5, cam.rotation.x - look[1] / DEG / n));
      }
      F++;
      window.__ufaRunFrame(F * FRAME_MS);
    }
    cam.layerMask = hide;
  }

  function key(type, code, k) {
    canvas().dispatchEvent(new KeyboardEvent(type, { keyCode: code, which: code, key: k || '', bubbles: true, cancelable: true }));
  }
  function releaseAll() {
    Object.keys(keysDown).forEach(function (c) { key('keyup', +c); });
    keysDown = {};
  }
  function setMove(m) {
    var want = {};
    if (m >= 1 && m <= 4) want[KEY[m]] = true;
    Object.keys(keysDown).forEach(function (c) { if (!want[c]) { key('keyup', +c); delete keysDown[c]; } });
    Object.keys(want).forEach(function (c) { if (!keysDown[c]) { key('keydown', +c); keysDown[c] = true; } });
  }

  function isOwn(m) {
    var cam = G().camera, n = m;
    while (n) { if (n === cam) return true; n = n.parent; }
    return m.name === 'aim1' || m.name === 'CameraImpostor';
  }
  function enemyOwns(e, m) {
    // the game's own damage rule (engine.js onPointerDown)
    return !!(m.parent && (e.name === m.parent.name || (m.parent.parent && e.name === m.parent.parent.name)));
  }

  function aimCentre(e) {
    // centre of the body the game's shot ray can hit (the collision box where the enemy has one)
    var mesh = e.mesh;
    mesh.computeWorldMatrix(true);
    var kids = mesh.getChildMeshes(false);
    for (var i = 0; i < kids.length; i++) kids[i].computeWorldMatrix(true);
    var lo = null, hi = null;
    function add(m) {
      var b = m.getBoundingInfo().boundingBox, a = b.minimumWorld, z = b.maximumWorld;
      if (!lo) { lo = a.clone(); hi = z.clone(); return; }
      lo.minimizeInPlace(a); hi.maximizeInPlace(z);
    }
    if (e.collisionMesh) add(e.collisionMesh);
    else kids.forEach(function (m) { if (m.isPickable && !GUI_PLANES[m.name]) add(m); });
    if (!lo) { var p = mesh.getAbsolutePosition(); return [p.x, p.y, p.z, 0]; }
    return [(lo.x + hi.x) / 2, (lo.y + hi.y) / 2, (lo.z + hi.z) / 2, (hi.y - lo.y) / 2];
  }

  function groundY() {
    var g = G(), cam = g.camera;
    var r = new BABYLON.Ray(cam.position, new BABYLON.Vector3(0, -1, 0), 30);
    var h = g.scene.pickWithRay(r, function (m) { return !!GROUND[m.name] && m.isEnabled(); });
    return h && h.hit ? h.pickedPoint.y : null;
  }

  function los(e, c) {
    var g = G(), o = g.camera.position;
    var t = new BABYLON.Vector3(c[0], c[1], c[2]);
    var d = t.subtract(o), dist = d.length();
    if (dist < 1e-3) return true;
    var r = new BABYLON.Ray(o.clone(), d.scale(1 / dist), dist + 0.05);
    var h = g.scene.pickWithRay(r, function (m) { return m.isPickable && m.isEnabled() && !isOwn(m); });
    if (!h || !h.hit) return true;
    return enemyOwns(e, h.pickedMesh);
  }

  function snapshot() {
    var g = G(), p = g.player, cam = g.camera;
    var door = g.scene.getTransformNodeByName('villageDoor');
    return {
      frame: F - F0,
      player: { health: p.health, energy: p.energy, cw: p.currentWeapon,
                pos: [cam.position.x, cam.position.y, cam.position.z],
                rot: [cam.rotation.x, cam.rotation.y], fov: cam.fov },
      ammo: p.gunLoadout.map(function (w) { return w.ammo; }),
      wnames: p.gunLoadout.map(function (w) { return w.name; }),
      enemies: g.enemyList.map(function (e, i) {
        var c = aimCentre(e);
        return { i: i, name: e.name, hp: e.health, destroyed: !!e.destroyed, enabled: e.mesh.isEnabled(),
                 kind: e.constructor.name, pos: c.slice(0, 3), half_h: c[3] };
      }),
      pick: g.collectibleList.map(function (c) { return c.mesh.isDisposed(); }),
      pickNames: g.collectibleList.map(function (c) { return c.name; }),
      gateOpen: door ? !door.isEnabled() : false,
      won: !!window.__ufaWon
    };
  }

  function nearestEnemy(s) {
    var best = null, bd = 1e9, cp = s.player.pos;
    s.enemies.forEach(function (e) {
      if (e.destroyed) return;
      var dx = e.pos[0] - cp[0], dy = e.pos[1] - cp[1], dz = e.pos[2] - cp[2];
      var d = Math.sqrt(dx * dx + dy * dy + dz * dz);
      if (d < bd) { bd = d; best = e; }
    });
    return { e: best, d: bd };
  }

  function ev(type, fr, src, tgt, amt, det) {
    return { type: type, frame: fr, source: src, target: tgt, amount: amt, detail: det };
  }

  function deriveEvents(a, b, fired) {
    var out = [], fr = b.frame, cw = a.player.cw;
    if (fired) out.push(ev('weapon_fired', fr, 'self', null, null, b.wnames[cw]));
    for (var i = 0; i < b.enemies.length; i++) {
      var ea = a.enemies[i], eb = b.enemies[i];
      var dmg = Math.min(ea.hp, ea.hp - eb.hp);
      if (!ea.destroyed && dmg > 0) {
        out.push(ev('hit', fr, 'self', eb.name, null, b.wnames[cw]));
        out.push(ev('damage_dealt', fr, 'self', eb.name, dmg, b.wnames[cw]));
      }
      if (eb.destroyed && !ea.destroyed) out.push(ev('kill', fr, 'self', eb.name, null, eb.kind));
    }
    var ne = nearestEnemy(b);
    var dh = a.player.health - b.player.health;
    if (dh > 1e-9) {
      var melee = ne.e && ne.d < 8 && ne.e.kind !== 'Tn';
      out.push(ev('damage_taken', fr, ne.e ? ne.e.name : 'projectile', 'self', dh,
        melee ? 'melee (nearest enemy within 8 units)' : 'projectile or contact (attributed to the nearest enemy)'));
    }
    if (a.player.health > 0 && b.player.health <= 0)
      out.push(ev('death', fr, ne.e ? ne.e.name : null, 'self', null, 'health reached 0'));
    for (var k = 0; k < b.pick.length; k++)
      if (b.pick[k] && !a.pick[k]) out.push(ev('pickup', fr, 'self', b.pickNames[k], null, b.pickNames[k]));
    if (b.gateOpen && !a.gateOpen)
      out.push(ev('objective', fr, 'self', 'villageDoor', null, 'gate opened (all 14 non-skeleton enemies destroyed)'));
    var alive = b.enemies.filter(function (e) { return !e.destroyed; }).length;
    var aliveA = a.enemies.filter(function (e) { return !e.destroyed; }).length;
    if (alive === 0 && aliveA > 0) out.push(ev('objective', fr, 'self', 'all_enemies', null, 'all 19 enemies destroyed'));
    return out;
  }

  function observe(evs) {
    var g = G(), s = snapshot(), vel = [0, 0, 0];
    if (lastPos) {
      var dt = FRAMES_PER_STEP * FRAME_MS / 1000;
      vel = [(s.player.pos[0] - lastPos[0]) / dt, (s.player.pos[1] - lastPos[1]) / dt, (s.player.pos[2] - lastPos[2]) / dt];
    }
    lastPos = s.player.pos.slice();
    var gy = groundY();
    if (gy !== null) lastEye = s.player.pos[1] - gy;
    var actors = s.enemies.map(function (e, i) {
      return { i: e.i, name: e.name, kind: e.kind, pos: e.pos, hp: e.hp, destroyed: e.destroyed, half_h: e.half_h,
               los: e.destroyed ? false : los(g.enemyList[i], e.pos) };
    });
    prev = s;
    return {
      frame: s.frame, eframe: G().scene.getFrameId() - E0, player: s.player, ammo: s.ammo, wnames: s.wnames, vel: vel, actors: actors,
      eye: lastEye, ground: gy, pick_left: s.pick.filter(function (x) { return !x; }).length,
      gateOpen: s.gateOpen, won: s.won, events: evs || [],
      errors: (window.__ufaErrors || []).slice(-3)
    };
  }

  // Start check (readiness fix, 2026-11-05). A good start has every live enemy enabled together with every
  // ancestor, not disposed, and reachable from one of the scene's root nodes. In the bad start the five
  // skulls sit under a disabled glTF __root__, so isEnabled() is false and their own move() never runs.
  function startCheck() {
    var g = G(), sc = g.scene, bad = [];
    var roots = sc.rootNodes || null;
    g.enemyList.forEach(function (e) {
      if (e.destroyed) return;
      var m = e.mesh;
      if (!m || (m.isDisposed && m.isDisposed()) || m.getScene() !== sc) {
        bad.push({ name: e.name, why: 'disposed or not in this scene' }); return;
      }
      var chain = [], n = m, ok = true, top = m;
      while (n) {
        var en = n.isEnabled(false), dz = !!(n.isDisposed && n.isDisposed());
        chain.push([n.name, en, dz]);
        if (!en || dz) ok = false;
        top = n; n = n.parent;
      }
      var inGraph = roots ? roots.indexOf(top) >= 0 : true;
      if (!ok || !inGraph || !m.isEnabled()) bad.push({ name: e.name, chain: chain, in_graph: inGraph });
    });
    var rootsInfo = sc.transformNodes.concat(sc.meshes).filter(function (n) { return n.name === '__root__'; })
      .map(function (n) { return { id: n.uniqueId, enabled: n.isEnabled(false), children: n.getChildren().length }; });
    // A failed asset load (the loader rejects, so it never enables its model root) also makes a bad start,
    // even when the model is not an enemy. Good loads log no console error at all.
    var loadErrors = (window.__ufaConsole || []).filter(function (c) {
      return c.indexOf('unhandledrejection:') === 0 || c.indexOf('Error while trying to load') >= 0;
    });
    return { good: bad.length === 0 && loadErrors.length === 0, bad: bad, load_errors: loadErrors.length,
             gltf_roots: rootsInfo, pending: sc._pendingData.length,
             console: (window.__ufaConsole || []).slice(-12), errors: (window.__ufaErrors || []).slice(-6) };
  }

  window.__ufa = {
    ready: ready,
    startCheck: startCheck,
    frames: function () { return F; },
    pending: function () { var sc = G().scene; return sc._pendingData.length; },
    clockStarted: function () { return !!G().scene._animationTimeLast; },
    reset: function () {
      prev = null; lastPos = null; fireHeld = false;
      releaseAll();
      runFrames(30);                       // settle: load-time races (animation clock start) must not reach tick 0
      E0 = G().scene.getFrameId(); F0 = F;                              // tick 0 = after the first frame
      return observe([ev('round_start', 0, null, null, null, 'page load')]);
    },
    step: function (a) {
      var g = G(), cam = g.camera, p = g.player;
      var a0 = prev || snapshot();
      var lk = a.look && (a.look[0] || a.look[1]) ? a.look : null;
      // discrete turn and pitch verbs are spread evenly over the step's frames exactly like look (R10):
      // contract + = left (Babylon rotation.y + = clockwise), + = up (Babylon rotation.x + = down)
      if (!lk && (a.dyaw || a.dpitch)) lk = [a.dyaw || 0, a.dpitch || 0];
      setMove(a.move);
      if (a.next_weapon) {
        var nx = ((p.currentWeapon + 1) % 5) + 1;
        // DOM key events never reach scene.onKeyboardObservable here, so the same KeyboardInfo the
        // engine's input manager would deliver is notified directly (the game's own switch handler runs)
        var kt = BABYLON.KeyboardEventTypes;
        g.scene.onKeyboardObservable.notifyObservers(new BABYLON.KeyboardInfo(kt.KEYDOWN, { key: String(nx) }));
        g.scene.onKeyboardObservable.notifyObservers(new BABYLON.KeyboardInfo(kt.KEYUP, { key: String(nx) }));
      }
      var cwBefore = p.currentWeapon, ammoBefore = p.gunLoadout[cwBefore].ammo, fireErr = null;
      // the game fires from a pointer-down event only (no auto fire, no release handler): press on the 0 to 1
      // edge of the action's fire and hold (no new press) while it stays 1
      var pressed = false;
      if (a.fire && !fireHeld) {
        pressed = true;
        try { g.scene.onPointerDown({ button: 0 }); } catch (e) { fireErr = String(e && e.message || e); }
      }
      fireHeld = !!a.fire;
      runFrames(FRAMES_PER_STEP, false, lk);
      var b = snapshot();
      var fired = pressed && p.currentWeapon === cwBefore && p.gunLoadout[cwBefore].ammo < ammoBefore;
      var evs = deriveEvents(a0, b, fired);
      if (fireErr) evs.push(ev('error', b.frame, 'game', null, null, 'fire handler threw: ' + fireErr));
      return observe(evs);
    },
    render: function () { runFrames(1, true); },
    aimAt: function (i) {                                       // test helper only (scripted aimer)
      var g = G(), c = aimCentre(g.enemyList[i]), cp = g.camera.position;
      var dx = c[0] - cp.x, dy = c[1] - cp.y, dz = c[2] - cp.z;
      g.camera.rotation.y = Math.atan2(dx, dz);
      g.camera.rotation.x = Math.atan2(-dy, Math.sqrt(dx * dx + dz * dz));
    },
    place: function (i, dist, ang) {                            // test helper only: stand dist units from enemy i
      var g = G(), c = aimCentre(g.enemyList[i]), cam = g.camera;
      cam.position.set(c[0] + dist * Math.sin(ang), 2.0, c[2] + dist * Math.cos(ang));
    },
    setPose: function (x, y, z, rx, ry) {                       // test helper only (scripted aimer)
      var cam = G().camera; cam.position.set(x, y, z); cam.rotation.x = rx; cam.rotation.y = ry;
    }
  };
})();
