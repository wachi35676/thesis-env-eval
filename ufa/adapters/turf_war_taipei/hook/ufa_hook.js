/* UFA hook for Turf War: Taipei (uid R48980). Injected with
   Page.addScriptToEvaluateOnNewDocument into the WORKING COPY build only, and
   active only when the URL carries ?ufa. The game must be started in its own
   ?bench dev mode (which skips the Terms clickwrap, so Play is never clicked)
   with ?capture, so no requestAnimationFrame loop runs and this hook decides
   when a frame happens.

   It (1) seeds Math.random from ?seed=N, (2) virtualises performance.now once
   the first step starts, so the client's interpolation clock advances exactly
   1/30 s per frame, (3) steps the game's real Game.frame() 4 times at dt = 1/30
   per control step (133.3 ms; TICK_RATE is 30 so each frame is one simulation
   tick), (4) drives the player through the game's own Input layer (forced
   actions and touchPress, the seam the ?bench bot uses) and sets yaw/pitch on
   the player object, (5) reads every observation field from the live Game,
   MatchState and Player objects, and (6) taps link.drainEvents() for events.
   No game rule is changed. */
(function () {
  var q = new URLSearchParams(location.search);
  if (!q.has('ufa')) return;
  // Solo reads the player's career round count from localStorage ('lawbreaker.progress') to ease the bots
  // (rookieEase), so a second episode in one browser process met different bots. Every episode starts as a fresh install.
  try { localStorage.clear(); sessionStorage.clear(); } catch (e) { /* storage disabled */ }
  var s = (parseInt(q.get('seed') || '1', 10) >>> 0) || 1;
  var draws = 0, drawLog = null;
  Math.random = function () { draws++; if (drawLog && drawLog.length < 4000) drawLog.push(draws + ' ' + (new Error().stack || '').split('\n').slice(2, 4).join('|').replace(/\s+/g, ' ')); s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; };
  window.__ufaDrawLog = function (on) { drawLog = on ? [] : null; return drawLog; };
  window.__ufaDraws = function () { return draws; };
  // Dedicated stream for the body's own draws (player.ts reads window.__ufaPR in the working copy); re-seeded at reset.
  var ps = s;
  window.__ufaPR = function () { ps = (Math.imul(ps, 1664525) + 1013904223) >>> 0; return ps / 4294967296; };
  var s0 = s;
  window.__ufaSeed = function (v) { s = (v >>> 0) || 1; };
  // The offline link seeds its simulation RNG from Math.random() at construction, and how many draws
  // came before depends on page timing. reset() therefore replaces the sim RNG with a fixed generator
  // seeded from ?seed (same mulberry32 the game's own rng() uses), so a seed fixes the whole round.
  function simRng(seed) {
    var q2 = seed >>> 0;
    return function () {
      q2 = (q2 + 0x6d2b79f5) >>> 0;
      var t = q2;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  var realNow = performance.now.bind(performance);
  var virt = null;
  performance.now = function () { return virt === null ? realNow() : virt; };

  var FRAMES = 4, MS = 1000 / 30;
  var me = 0, evbuf = [], frames = 0, tapped = false;
  var stats = { shots: 0, hits: 0, kills: 0, headshots: 0, dmg: 0, taken: 0 };

  function game() { return window.__lb && window.__lb.game; }
  function ready() {
    var G = game();
    if (!(G && G.link && G.running)) return false;
    var st = G.link.state();
    if (!st) return false;
    var id = G.link.myId();
    return st.soldiers.some(function (x) { return x.id === id; });
  }
  function tap(G) {
    if (tapped) return;
    tapped = true;
    var orig = G.link.drainEvents.bind(G.link);
    G.link.drainEvents = function () { var e = orig(); for (var i = 0; i < e.length; i++) evbuf.push(e[i]); return e; };
  }
  function frame() {
    if (virt === null) virt = 1e7;   // fixed origin: rounding of clock differences must not depend on page age
    virt += MS;
    window.__lb.step(1, false);
    frames++;
  }
  var KEYS = ['forward', 'back', 'left', 'right', 'jump', 'crouch', 'fire', 'use', 'sprint', 'aim'];
  function setHeld(G, held) {
    var f = G.input.forced;
    for (var i = 0; i < KEYS.length; i++) f.delete(KEYS[i]);
    for (var k in held) if (held[k]) f.add(k);
  }

  function snapshot() {
    var G = game(), st = G.link.state(), p = G.player, w = G.map.world;
    me = G.link.myId();
    var self = null, actors = [], i;
    for (i = 0; i < st.soldiers.length; i++) if (st.soldiers[i].id === me) self = st.soldiers[i];
    var eye = p.eye();
    for (i = 0; i < st.soldiers.length; i++) {
      var o = st.soldiers[i];
      if (o.id === me) continue;
      var los = null;
      if (o.alive && self && self.alive) {
        try { los = !!w.lineOfSight(eye, { x: o.m.x, y: o.m.y + 1.25, z: o.m.z }, self.team); } catch (e) { los = null; }
      }
      actors.push({ id: o.id, bot: !!o.bot, team: o.team, name: o.name, pos: [o.m.x, o.m.y, o.m.z],
                    hp: o.health, alive: !!o.alive, los: los, weapon: o.weapons[o.weapon === 2 ? 0 : o.weapon],
                    yaw: o.yaw, crouch: o.m.crouch });
    }
    var slot = p.slot, wd = p.weapon, ws = slot === 2 ? 0 : slot;
    return {
      frame: frames, time: st.time,
      st: { phase: st.phase, roundPhase: st.roundPhase, round: st.round, scores: st.scores, phaseLeft: st.phaseLeft,
            winner: st.winner, roundWinner: st.roundWinner, mode: st.config.mode, map: st.mapId, tick: st.tick },
      me: { id: me, team: self ? self.team : -1, hp: self ? self.health : 0, alive: self ? !!self.alive : false,
            money: self ? self.money : 0, kills: self ? self.kills : 0, deaths: self ? self.deaths : 0 },
      player: { pos: [p.m.x, p.m.y, p.m.z], vel: [p.m.vx, p.m.vy, p.m.vz], yaw: p.yaw, pitch: p.pitch,
                crouch: p.m.crouch, grounded: !!p.m.grounded, ads: p.ads, sprint: !!p.sprinting,
                eye: eye.y - p.m.y, alive: !!p.alive },
      weapon: wd.id, slot: slot, ammo: p.ammo[ws], reserve: p.reserve[ws],
      reloading: p.reloadLeft > 0, auto: !!wd.auto, melee: wd.class === 'melee',
      fov: G.renderer.camera.fov, actors: actors, stats: stats
    };
  }
  function convertEvents() {
    var out = [], st = game().link.state(), team = {}, i;
    for (i = 0; i < st.soldiers.length; i++) team[st.soldiers[i].id] = st.soldiers[i].team;
    var myTeam = team[me];
    for (i = 0; i < evbuf.length; i++) {
      var e = evbuf[i];
      switch (e.type) {
        case 'shot':
          if (e.shooter === me) { stats.shots++; out.push({ type: 'weapon_fired', source: 'self', target: null, amount: null, detail: { weapon: e.weapon, hit: e.hit } }); }
          break;
        case 'damage':
          if (e.attacker === me && e.target !== me) {
            var friendly = team[e.target] === myTeam;
            stats.hits++; stats.dmg += e.amount;
            var d = { zone: e.zone, friendly_fire: friendly };
            out.push({ type: 'hit', source: friendly ? 'friendly' : 'self', target: e.target, amount: null, detail: d });
            out.push({ type: 'damage_dealt', source: friendly ? 'friendly' : 'self', target: e.target, amount: e.amount, detail: d });
          } else if (e.target === me) {
            var selfd = e.attacker === me, fr = e.attacker >= 0 && team[e.attacker] === myTeam && !selfd;
            stats.taken += e.amount;
            out.push({ type: 'damage_taken', source: selfd ? 'self' : (fr ? 'friendly' : (e.attacker >= 0 ? e.attacker : 'hazard')), target: me, amount: e.amount,
                       detail: { zone: e.zone, self_damage: selfd, friendly_fire: fr, hazard: e.attacker < 0 } });
          }
          break;
        case 'kill':
          if (e.killer === me && e.victim !== me) {
            var fk = team[e.victim] === myTeam;
            if (!fk) { stats.kills++; if (e.head) stats.headshots++; }
            out.push({ type: 'kill', source: fk ? 'friendly' : 'self', target: e.victim, amount: null, detail: { weapon: e.weapon, head: !!e.head, team_kill: fk } });
          } else if (e.victim === me) {
            out.push({ type: 'death', source: e.killer === me ? 'self' : (e.killer >= 0 ? e.killer : 'hazard'), target: me, amount: null,
                       detail: { weapon: e.weapon, self_damage: e.killer === me, hazard: e.killer < 0 } });
          }
          break;
        case 'spawn':
          if (e.id === me) out.push({ type: 'respawn', source: null, target: me, amount: null, detail: null });
          break;
        case 'round':
          if (e.phase === 'over') out.push({ type: 'round_end', source: null, target: null, amount: null, detail: { winner: e.winner, reason: e.reason || null } });
          break;
        case 'bomb':
          out.push({ type: 'objective', source: e.by === me ? 'self' : (e.by >= 0 ? e.by : null), target: e.site, amount: null, detail: { action: e.action } });
          break;
        case 'phase':
          if (e.phase === 'ended') out.push({ type: 'level_change', source: null, target: null, amount: null, detail: { phase: 'ended', winner: e.winner } });
          break;
      }
    }
    evbuf = [];
    return out;
  }

  window.__ufa = {
    ready: ready,
    reset: function () {
      var G = game();
      tap(G);
      if (G.link && G.link.ctx) {
        var rr = simRng(s0 ^ 0x5bd1e995);
        G.link.ctx.random = rr;
        // Construction-time randomness (bot skill, the first spawn slots) already depended on page timing.
        // Re-draw bot skill from the fixed generator. With the opt-in ?diag_clear_alive, also clear 'alive' so round 1's
        // spawn scoring sees an empty base (determinism diagnostic, off by default).
        var sol = G.link.state().soldiers, bs = G.link.state().config.botSkill;
        for (var k = 0; k < sol.length; k++) {
          if (sol[k].brain) sol[k].brain.skill = Math.max(0.15, Math.min(0.95, bs + (rr() - 0.5) * 0.3));
          // Opt-in diagnostic only (?diag_clear_alive): the shipped game does not clear 'alive' during warm-up.
          if (q.has('diag_clear_alive') && G.link.state().phase === 'warmup') sol[k].alive = false;
        }
      }
      s = s0; ps = (s0 ^ 0x9e3779b9) >>> 0 || 1;
      evbuf = []; frames = 0; stats = { shots: 0, hits: 0, kills: 0, headshots: 0, dmg: 0, taken: 0 };
      setHeld(G, {});
      // Advance the game's own warm-up and buy freeze to the first live round (no input).
      var n = 0, st = G.link.state();
      while (!(st.phase === 'live' && st.roundPhase === 'live') && n < 3000) { frame(); n++; st = G.link.state(); }
      evbuf = []; frames = 0;
      var snap = snapshot();
      snap.events = [{ type: 'round_start', source: null, target: null, amount: null, detail: { warmup_frames: n, round: st.round } }];
      snap.warmup_frames = n;
      return snap;
    },
    step: function (a) {
      var G = game(), p = G.player;
      var dyaw = (a.dyaw || 0) * Math.PI / 180, dpitch = (a.dpitch || 0) * Math.PI / 180;
      var held = { forward: a.move === 1, back: a.move === 2, left: a.move === 3, right: a.move === 4,
                   jump: !!a.jump, crouch: !!a.crouch, use: !!a.use };
      for (var f = 0; f < FRAMES; f++) {
        // The trigger is held on every frame while fire stays 1, as the shipped input does: a semi-automatic
        // weapon fires once per press (player.ts triggerHeld) and the aim macro clicks (extra.fire_needs_release).
        held.fire = !!a.fire;
        setHeld(G, held);
        if (f === 0) {
          if (a.reload) G.input.touchPress('reload');
          if (a.next_weapon) {
            var to = (p.slot + 1) % 3;
            G.input.touchPress(to === 0 ? 'primary' : to === 1 ? 'secondary' : 'knife');
          }
          if (a.use) G.input.touchPress('use');
        }
        p.yaw += dyaw / FRAMES;
        p.pitch = Math.max(-1.48, Math.min(1.48, p.pitch + dpitch / FRAMES));
        frame();
      }
      setHeld(G, {});
      var snap = snapshot();
      snap.events = convertEvents();
      return snap;
    },
    render: function () { window.__lb.step(1, true); return 1; }
  };
})();
