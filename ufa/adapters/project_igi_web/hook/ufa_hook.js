// UFA hook for project_igi_web. Defines window.__ufa; attaches to the game through
// window.__igi_raw, which the patched src/main.ts sets at the end of startGame().
(function () {
  var FPS = 60, TICKS = 8;
  var st = null;
  function raw() { return window.__igi_raw; }
  function r6(x) { return Math.round(x * 1e6) / 1e6; }
  function v3(v) { return [r6(v.x), r6(v.y), r6(v.z)]; }

  // Lockstep clock: the shipped loop reads engine.getDeltaTime() and getFps() each frame
  // (camera speed, physics step). Pin them to what a steady 60 fps would report.
  function pinClock(engine) {
    engine.getDeltaTime = function () { return 1000 / FPS; };
    engine.getFps = function () { return FPS; };
  }

  var KEYS = { 1: [87], 2: [83], 3: [65], 4: [68] }; // W S A D
  function setKeys(cam, move) {
    var kb = cam.inputs.attached.keyboard;
    if (kb) kb._keys = KEYS[move] ? KEYS[move].slice() : [];
  }

  function losTo(e) {
    var R = raw(), sc = R.scene, p = R.camera.position;
    var c = e.mesh.position.clone(); c.y += 1;
    var d = c.subtract(p), dist = d.length();
    if (dist < 1e-6) return true;
    var ray = new R.Ray(p, d.normalize(), dist);
    var hit = sc.pickWithRay(ray, function (m) { return m.name === "ground" || m.name.indexOf("box") === 0; });
    return !(hit && hit.hit);
  }

  function enemies() {
    var R = raw(), out = [];
    var list = R.enemyAI.enemies || [];
    for (var i = 0; i < list.length; i++) {
      var e = list[i], m = e.mesh.position;
      out.push({ id: "enemy" + i, pos: [r6(m.x), r6(m.y), r6(m.z)],
                 center: [r6(m.x), r6(m.y + 1), r6(m.z)],
                 hp: e.health, alive: e.health > 0, state: e.state, los: losTo(e) });
    }
    return out;
  }

  function snapshot(events) {
    var R = raw(), cam = R.camera;
    var p = cam.position, fwd = cam.getForwardRay().direction;
    return JSON.stringify({
      tick: st.tick, pos: v3(p), yaw: cam.rotation.y, pitch: cam.rotation.x,
      fov: cam.fov, forward: v3(fwd), enemies: enemies(),
      events: events, shots: st.shots, lastPick: st.lastPick,
      ellipsoidY: cam.ellipsoid.y, blocked: window.__ufa_blocked || 0,
      renderErrors: st.renderErrors, renderError: st.renderError
    });
  }

  function renderOnce() {
    try { raw().scene.render(); }
    catch (e) { st.renderErrors++; st.renderError = String(e); }
  }

  window.__ufa = {
    boot: function (opt) {
      return new Promise(function (resolve, reject) {
        var t0 = Date.now();
        (function wait() {
          var R = raw();
          if (R && R.enemyAI && R.enemyAI.enemies && R.enemyAI.enemies.length > 0) {
            R.engine.stopRenderLoop();
            pinClock(R.engine);
            st = { tick: 0, shots: 0, lastPick: null, renderErrors: 0, renderError: null };
            // settle: let the camera fall onto the ground (the game's own gravity)
            for (var i = 0; i < 4; i++) renderOnce();
            st.tick = 0;
            resolve(snapshot([]));
          } else if (Date.now() - t0 > ((opt && opt.timeout) || 120000)) {
            reject(new Error("game did not finish loading: " + JSON.stringify(window.__ufa_errs || [])));
          } else setTimeout(wait, 100);
        })();
      });
    },
    step: function (a) {
      var R = raw(), cam = R.camera, events = [];
      var dyaw = (a.dyaw || 0) * Math.PI / 180 / TICKS;       // canonical left = +yaw = babylon rotation.y -=
      var dpitch = (a.dpitch || 0) * Math.PI / 180 / TICKS;   // canonical up = -rotation.x
      for (var k = 0; k < TICKS; k++) {
        setKeys(cam, a.move | 0);
        cam.rotation.y -= dyaw;
        var np = cam.rotation.x - dpitch, lim = 89 * Math.PI / 180;
        cam.rotation.x = Math.max(-lim, Math.min(lim, np));
        if (k === 0 && a.fire) {
          // the shipped shoot(): ray from the camera, impulse on a "box" mesh. One click per step.
          var ray = new R.Ray(cam.position, cam.getForwardRay().direction, 100);
          var pk = R.scene.pickWithRay(ray);
          st.lastPick = pk && pk.hit && pk.pickedMesh ? pk.pickedMesh.name : null;
          R.shoot();
          st.shots++;
          events.push({ type: "weapon_fired", tick: st.tick + 1, source: "self", target: null,
                        amount: null, detail: { picked: st.lastPick } });
        }
        renderOnce();
        st.tick++;
      }
      setKeys(cam, 0);
      return snapshot(events);
    },
    draw: function () { renderOnce(); }
  };
})();
