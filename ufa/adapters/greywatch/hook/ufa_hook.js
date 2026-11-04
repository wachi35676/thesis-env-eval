/* UFA hook for Greywatch (uid R40000). Classic script in the WORKING COPY only.
 * Attaches through the game's own debug handle window.__celshock (Game).
 *
 * Lockstep: once a round has been built on the real clock, the render loop is
 * stopped and Game.tick() is called by hand with engine.getDeltaTime() pinned to
 * 1/60 s. One control step is exactly 8 ticks = 133.3 ms of game time.
 * Frames are drawn every render_every ticks (the adapter's default is 1, as shipped).
 * Input: InputManager.update() is wrapped; after it runs, the fields the game
 * reads are overwritten from the canonical action. Nothing else is altered.
 * Game state is READ here. Only input fields and the two aim angles are written.
 */
(function () {
  var TICK_MS = 1000 / 60, TICKS = 8, DEG = Math.PI / 180;
  var U = { ready: false, tick: 0, events: [], act: null, sub: 0, renderEvery: 1, rendered: 0 };
  window.__ufa = U;
  function ev(type, source, target, amount, detail) {
    U.events.push({ type: type, tick: U.tick, source: source, target: target,
      amount: amount === undefined ? null : amount, detail: detail === undefined ? null : detail });
  }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  async function until(fn, ms, what) {
    var end = performance.now() + ms;
    while (!fn()) {
      if (performance.now() > end) throw new Error("timeout: " + what);
      await sleep(30);
    }
  }
  function bv(v) { return [v.x, v.y, v.z]; }
  function wire(g) {
    var i = g.input, orig = i.update.bind(i);
    i.update = function () {
      orig();
      var a = U.act, first = U.sub === 0;
      i.mouseLookX = i.mouseLookY = i.stickLookX = i.stickLookY = 0;
      i.touchLookX = i.touchLookY = i.gyroYaw = i.gyroPitch = 0;
      i.pointerLocked = true;  /* Game.updateOnFoot gates the trigger on it; headless has no lock */
      i.pausePressed = i.loadoutPressed = i.scoreboard = i.ads = i.sprint = false;
      i.moveX = i.moveY = 0;
      i.fire = i.crouch = i.jumpPressed = i.reloadPressed = i.usePressed = i.swapPressed = false;
      if (!a) return;
      if (a.move === 1) i.moveY = 1; else if (a.move === 2) i.moveY = -1;
      else if (a.move === 3) i.moveX = -1; else if (a.move === 4) i.moveX = 1;
      i.fire = !!a.fire; i.crouch = !!a.crouch;
      if (first) {
        i.jumpPressed = !!a.jump; i.reloadPressed = !!a.reload;
        i.usePressed = !!a.use; i.swapPressed = !!a.next_weapon;
      }
    };
    g.requestLock = function () {};
    var p = g.player, tryShot = p.tryShot.bind(p), armed = false;
    p.tryShot = function (t) {
      var ok = tryShot(t);
      if (ok) { armed = true; ev("weapon_fired", "self", null, null, p.weaponName); }
      return ok;
    };
    var fire = g.combat.fire.bind(g.combat);
    g.combat.fire = function () {
      var mine = armed; armed = false;
      var bots = g.battle.bots, before = mine ? bots.map(function (b) { return b.hp; }) : null;
      var s = fire.apply(null, arguments);
      if (mine && s.target) {
        var k = bots.indexOf(s.target), amt = k >= 0 ? before[k] - Math.max(0, s.target.hp) : p.damage;
        ev("hit", "self", k >= 0 ? "bot" + k : "object", amt, s.headshot ? "headshot" : null);
        ev("damage_dealt", "self", k >= 0 ? "bot" + k : "object", amt, s.killed ? "lethal" : null);
      }
      return s;
    };
    var rbk = g.registerBotKill.bind(g);
    g.registerBotKill = function (bot, killer, byPlayer) {
      rbk(bot, killer, byPlayer);
      if (byPlayer) ev("kill", "self", "bot" + g.battle.bots.indexOf(bot), null, null);
    };
  }
  function diff(g) {
    var p = g.player, s = U.prev;
    if (s.hp > p.health) ev("damage_taken", null, "self", s.hp - p.health, null);
    if (s.alive && !p.alive) ev("death", null, "self", null, null);
    if (!s.alive && p.alive) ev("respawn", null, "self", null, null);
    s.hp = p.health; s.alive = p.alive;
    g.conquest.points.forEach(function (q, n) {
      if (s.own[n] !== q.owner) {
        ev("objective", null, q.def.id, null, { point: q.def.id, owner: q.owner, was: s.own[n] });
        s.own[n] = q.owner;
      }
    });
    if (!s.over && (g.conquest.winner !== null || g.state === "roundover")) {
      s.over = true; ev("round_end", null, null, null, { winner: g.conquest.winner });
    }
  }
  function tick(g) {
    if (g.state === "deploy") g.deployScreen.confirm();
    U.rendering = U.renderEvery > 0 && (U.tick % U.renderEvery) === U.renderEvery - 1;
    U.tick++;
    /* runRenderLoop brackets every frame with these; a hand driven drawn tick must
     * too, or the WebGPU command buffers are never submitted and the world is black. */
    if (U.rendering) g.engine.beginFrame();
    try { g.tick(); } finally { if (U.rendering) g.engine.endFrame(); }
    diff(g);
  }
  U.boot = async function (opt) {
    await until(function () { return !!window.__celshock; }, 90000, "__celshock");
    var g = window.__celshock; U.g = g;
    U.renderEvery = opt.render_every;
    U.sync = opt.sync !== false;
    g.startRound();
    await until(function () { return g.state === "deploy"; }, 120000, "deploy");
    wire(g);
    g.engine.stopRenderLoop();
    await sleep(50);
    g.engine.getDeltaTime = function () { return TICK_MS; };
    var sr = g.scene.render.bind(g.scene);
    U.realRender = sr;
    /* A WebGPU draw can throw while a pipeline is still compiling. That is a
     * presentation failure, it must not end a simulation step, so it is counted
     * and reported in the observation rather than hidden. */
    U.renderErrors = 0; U.renderError = null;
    /* A skipped draw also skips the world matrix refresh that moveWithCollisions
     * reads (VERIFYING.md: "owes the same call"), so undrawn ticks do it by hand. */
    function syncMatrices() {
      var p = g.player, hulls = g.vehicles && g.vehicles.hulls || [];
      if (p.root && p.root.computeWorldMatrix) p.root.computeWorldMatrix(true);
      for (var h = 0; h < hulls.length; h++) {
        var body = hulls[h].body;
        if (body && body.computeWorldMatrix) body.computeWorldMatrix(true);
      }
      var bots = g.battle.bots;
      for (var b = 0; b < bots.length; b++) {
        var root = bots[b].rig && bots[b].rig.root;
        if (root && root.computeWorldMatrix) root.computeWorldMatrix(true);
      }
    }
    g.scene.render = function () {
      if (!U.rendering) { if (U.sync) syncMatrices(); return; }
      U.rendered++;
      try { sr(); } catch (e) { U.renderErrors++; U.renderError = String(e && e.message || e); }
    };
    /* The two compute systems are presentation only (GiVolume, Atmosphere). They
     * run on drawn frames only, behind the same counted catch, so a GPU fault
     * cannot end a simulation step. */
    ["gi", "atmosphere"].forEach(function (k) {
      var o = g[k], u = o && o.update && o.update.bind(o);
      if (!u) return;
      o.update = function () {
        if (!U.rendering) return;
        try { return u.apply(null, arguments); }
        catch (e) { U.renderErrors++; U.renderError = String(e && e.message || e); }
      };
    });
    window.__ufa_reseed(window.__ufa_seed);
    U.prev = { hp: g.player.health, alive: false, own: g.conquest.points.map(function (q) { return q.owner; }), over: false };
    U.act = null;
    for (var n = 0; n < 240 && g.state !== "playing"; n++) tick(g);
    if (g.state !== "playing") throw new Error("never reached playing, state " + g.state);
    U.tick = 0; U.events = []; U.clock0 = g.lightningClock;
    ev("round_start", null, null, null, { map: g.mapDef.id });
    U.ready = true;
    return JSON.stringify(U.obs());
  };
  U.step = function (a) {
    var g = U.g, c = g.cameraSys, cfgMin = -1.45, cfgMax = 1.45;
    U.act = a;
    for (U.sub = 0; U.sub < TICKS; U.sub++) {
      if (g.state === "playing") {
        c.yaw -= a.dyaw * DEG / TICKS;
        c.pitch = Math.max(cfgMin, Math.min(cfgMax, c.pitch - a.dpitch * DEG / TICKS));
      }
      tick(g);
    }
    return JSON.stringify(U.obs());
  };
  U.obs = function () {
    var g = U.g, p = g.player, c = g.cameraSys, eye = p.eyePos, b = g.battle, out = [];
    b.bots.forEach(function (o, n) {
      if (b.aside(o)) return;
      var ctr = o.center || o.position;
      out.push({ id: n, team: o.team, pos: bv(o.position), center: bv(ctr), hp: o.hp, alive: !!o.alive,
        hostile: o.team !== p.team,
        los: o.alive ? !g.map.rays.blocked(eye, ctr) : false });
    });
    var ev0 = U.events; U.events = [];
    return { tick: U.tick, clock: g.lightningClock - U.clock0, state: g.state, pos: bv(p.position), floorY: p.floorY, eye: bv(eye),
      yaw: c.yaw, pitch: c.pitch, hp: p.health, hpMax: p.maxHealth, alive: !!p.alive,
      fireNeedsRelease: !!(p.fireMode && p.fireMode.semiAuto), crouched: !!p.crouching, grounded: !!p.grounded, weapon: p.weaponName, ammo: p.ammo,
      mag: p.magSize, reloading: !!p.reloading, fov: c.camera.fov, team: p.team, bots: out,
      seat: g.driving ? 1 : 0, tickets: Array.from(g.conquest.tickets || []),
      winner: g.conquest.winner, map: g.mapDef.id,
      points: g.conquest.points.map(function (q) { return { id: q.def.id, owner: q.owner, pos: [q.def.pos.x, q.def.pos.y, q.def.pos.z] }; }),
      rendered: U.rendered, renderErrors: U.renderErrors, renderError: U.renderError, events: ev0 };
  };
  U.draw = async function () {
    /* One extra draw with no simulation tick, then two animation frames so the
     * compositor has a frame for Page.captureScreenshot. */
    var g = U.g;
    U.rendering = true;
    g.engine.beginFrame();
    try { U.realRender(); } catch (e) { U.renderErrors++; U.renderError = String(e && e.message || e); }
    g.engine.endFrame();
    U.rendering = false;
    await new Promise(function (r) { requestAnimationFrame(function () { requestAnimationFrame(r); }); });
    await sleep(100);
  };
})();
