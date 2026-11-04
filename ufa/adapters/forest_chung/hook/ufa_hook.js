// UFA T1 hook for forest_chung (custom WebGL, plain scripts). Injected into the page once the
// game boot is complete (tinit==1). It edits no game file. It
//   * virtualises the clock (global timer(), Date.now, setTimeout inside a step) so that every
//     piece of game logic that reads wall time sees exactly 33.33 ms per sub-tick;
//   * stops the requestAnimFrame loop and calls the game's own tick() 4 times per control step
//     (133.3 ms of game time), so the game runs in LOCKSTEP and faster than real time;
//   * presses the game's own keys (keys[38] forward, keys[40] back, keys[32] sword swing) and
//     applies turn and pitch to the game's o1 / o2 spread over the sub-ticks;
//   * reads every observation field from the live game globals and derives events from the
//     changes the game makes to them (skeletonvie[], vie, tattacksword, tskeletonattack[]).
// Exposes window.__ufa = { init, reset(seed), step(a), info() }.
(() => {
  if (window.__ufa) return;
  const STEP_MS = 400 / 3, SUB = 4, SUBMS = STEP_MS / SUB;
  const TURN = [0, 9.2, -9.2, 27.5, -27.5];   // deg per step, + = left (o1 grows to the left)
  const PITCH = [0, 9.2, -9.2];               // deg per step, + = up (o2 grows when looking up)
  const realTick = window.tick;
  const realSetTimeout = window.setTimeout.bind(window);
  let vt = 2.0e12;   // fixed and above any real time, so parity tests on tframe (sidestep direction) repeat
  let inStep = false, vq = [], vid = 1000000;
  let prevFire = 0, forceWar = false;
  let t0 = 0, tickN = 0, events = [], ended = null, start = null, prev = null, dead = false;

  // Gameplay randomness (skeleton moves, sword damage, the skeleton rider and its horse) runs on its
  // own seeded stream, so the cosmetic animals, birds and the AI aircraft, whose state depends on how
  // long the page ran before the hook, cannot change what the skeletons do.
  let gs = 1;
  function grng() {
    gs = (gs + 0x6D2B79F5) >>> 0;
    let t = gs;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  }
  const ISO = ['resetskeleton', 'moveskeleton', 'attacksword', 'attackskeletoncav', 'drawhorselow',
    'drawskeletoncav', 'testcollideskeletoncav'];
  function isolate() {
    for (const name of ISO) {
      const f = window[name];
      if (typeof f !== 'function') throw new Error('missing game function ' + name);
      window[name] = function (...a) {
        const r = Math.random; Math.random = grng;
        try { return f.apply(this, a); } finally { Math.random = r; }
      };
    }
  }

  function init() {
    isolate();
    window.requestAnimFrame = () => 0;
    window.requestAnimationFrame = () => 0;
    window.timer = () => vt;
    Date.now = () => vt;
    window.tick = function (t) { if (inStep) return realTick(t); };
    window.setTimeout = function (fn, ms, ...args) {
      if (!inStep) return realSetTimeout(fn, ms, ...args);
      vq.push({ t: vt + (+ms || 0), fn, args, id: ++vid });
      return vid;
    };
    start = { x: x, y: y, o1: o1 };
    for (let i = 0; i < 6; i++) subTick();            // settle zsol, textures and the first frames
    tfps = tfpsmoy = SUBMS; fps = fpsmoy = 1000 / SUBMS; dtime = SUBMS;
    takeSnap();
    reset(1);
    return info();
  }

  // Snapshot of every numeric / boolean / string global and every numeric array the game declares,
  // taken once after the first frames and restored on every reset, so a reset is a function of the
  // seed only and not of the previous episode (timestamps, smoke, impacts, wind, AI aircraft).
  const SNAP = { prim: {}, arr: {} };
  const SKIP = new Set(['vt', 'window', 'self', 'top', 'parent', 'frames', 'length', 'name', 'status', 'innerWidth',
    'innerHeight', 'outerWidth', 'outerHeight', 'scrollX', 'scrollY', 'pageXOffset', 'pageYOffset', 'screenX',
    'screenY', 'screenLeft', 'screenTop', 'devicePixelRatio', 'closed', 'isSecureContext', 'origin']);
  function isNumArr(v) {
    if (ArrayBuffer.isView(v)) return !(v instanceof DataView);
    if (!Array.isArray(v) || v.length > 3e6) return false;
    for (let i = 0; i < v.length; i++) { const e = v[i]; if (e !== undefined && typeof e !== 'number') return false; }
    return true;
  }
  function takeSnap() {
    for (const k of Object.getOwnPropertyNames(window)) {
      if (SKIP.has(k) || k.startsWith('__') || k.startsWith('on')) continue;
      let d; try { d = Object.getOwnPropertyDescriptor(window, k); } catch (e) { continue; }
      if (!d || !('value' in d) || !d.writable) continue;
      const v = d.value;
      if (typeof v === 'number' || typeof v === 'boolean' || typeof v === 'string') SNAP.prim[k] = v;
      else if (v && typeof v === 'object' && isNumArr(v)) SNAP.arr[k] = v.slice();
    }
  }
  function restoreSnap() {
    for (const k in SNAP.prim) { try { window[k] = SNAP.prim[k]; } catch (e) { /* read only */ } }
    for (const k in SNAP.arr) {
      const cur = window[k], s = SNAP.arr[k];
      if (!cur || cur.length !== s.length) continue;
      for (let i = 0; i < s.length; i++) cur[i] = s[i];
    }
  }

  function runDue() {
    vq.sort((a, b) => a.t - b.t);
    while (vq.length && vq[0].t <= vt) {
      const e = vq.shift();
      try { typeof e.fn === 'string' ? (0, eval)(e.fn) : e.fn(...e.args); } catch (err) { /* game audio etc */ }
    }
  }

  function ev(type, source = null, target = null, amount = null, detail = null) {
    events.push({ type, tick: tickN, source, target, amount, detail });
  }

  function subTick() {
    if (window.__dbg) console.log('subTick vt=' + vt + ' vq=' + vq.length);
    vt += SUBMS; runDue();
    if (window.__dbg) console.log('due done');
    inStep = true;
    try { realTick(0); } finally { inStep = false; }
  }

  function reset(seed, opts) {
    seed = (seed >>> 0) || 1;
    forceWar = !!(opts && opts.force_war); prevFire = 0;
    vq = []; ended = null; dead = false; events = []; tickN = 0;
    restoreSnap();
    vt = 2.0e12 + 1e5; t0 = vt;
    Math.seedrandom(String(seed));
    gs = (seed * 2654435761) >>> 0;
    // the skeleton rider and its horse start where the game puts them, not where the page left them
    horselowx = start.x + 8; horselowy = start.y; horselowz = 0; horselowo1 = 0; horselowo2 = 0;
    horselowo10 = 0; horselowv = 1; horselowco1 = 1; horselowsi1 = 0; tframehorselow = 0;
    to2skeleton = 0; o1skeleton = 0; to1skeleton = 0; tattackskeleton = 0; tcollideskeleton = 0;
    tmovehorselow = 0; o2horselow = 0; roto1skeleton = 0; o2skeleton = 0; vieskeleton = 200;
    tfoot = 1; thorse = 0; vhorse = 0; weapon = 'sword'; waitkey = 0; tinventory = 0;
    x = start.x; y = start.y; o1 = start.o1; o2 = 0; o22 = 0; vie = 100;
    cos1 = Math.cos(degtorad(o1)); sin1 = Math.sin(degtorad(o1));
    cos2 = 1; sin2 = 0;
    resetkeys(); tkeytir = 0; tattacksword = 0; tsoundouch = 0; tblood = 0; nouch = 0;
    // shipped: the rider is peaceful with probability 0.5 (forest_chung.html init). Drawn here from the
    // seed alone, so it is 0.5 and repeatable. force_war is an opt-in diagnostic only.
    warskeleton = forceWar ? 1 : ((((seed * 2246822519) >>> 0) / 4294967296) < 0.5 ? 0 : 1); tcollide = 0; tmovehorse = 0;
    for (let i = 0; i < ttir.length; i++) { ttir[i] = 0; tirsize[i] = 1.0; }
    resetskeleton();
    for (let i = 0; i <= nskeleton; i++) { tskeletonmove[i] = 0; tskeletonattack[i] = 0; }
    prev = snapshot();
    ev('round_start', null, null, null, { seed });
    return obs();
  }

  function snapshot() {
    return { vie, sv: skeletonvie.slice(0, nskeleton + 1), sa: tskeletonattack.slice(0, nskeleton + 1),
             ta: tattacksword, x, y, z };
  }

  const wrapDeg = (d) => { d = ((d + 180) % 360 + 360) % 360 - 180; return d === -180 ? 180 : d; };

  function step(a) {
    events = [];
    tickN++;
    // look (dyaw_deg, dpitch_deg per step) is a RATE: 1/SUB of it is added on each of the SUB sub-ticks,
    // never assigned at once (R10). Positive dyaw = left = o1 grows, positive dpitch = up = o2 grows.
    // While look is set the core sends turn = pitch = 0; aim and unknown keys are ignored.
    const lk = Array.isArray(a.look) && a.look.length === 2 && isFinite(a.look[0]) && isFinite(a.look[1]) ? a.look : null;
    const dyaw = (lk ? lk[0] : (TURN[a.turn] || 0)) / SUB, dpitch = (lk ? lk[1] : (PITCH[a.pitch] || 0)) / SUB;
    // fire is edge triggered: press on 0 to 1, no new press while it stays 1 (the game clears keys[32]
    // itself when it takes the swing, and one keydown is one swing). Release is 1 to 0.
    const press = a.fire && !prevFire ? 1 : 0;
    prevFire = a.fire ? 1 : 0;
    if (a.next_weapon) weapon = weapon === 'sword' ? 'axe' : 'sword';
    for (let s = 0; s < SUB; s++) {
      if (dead || ended) { vt += SUBMS; runDue(); continue; }
      if (vie < -19) { markDead(); continue; }       // the game's own death test; its handler would busy-wait on the clock
      if (dyaw) { o1 += dyaw; while (o1 > 180) o1 -= 360; while (o1 < -180) o1 += 360; }
      if (dpitch) { o2 = Math.max(-79, Math.min(79, o2 + dpitch)); }
      keys[38] = a.move === 1 ? 1 : 0;
      keys[40] = a.move === 2 ? 1 : 0;
      keys[32] = (press && s === 0) ? 1 : 0;
      const before = snapshot();
      subTick();
      keys[32] = 0;
      const after = snapshot();
      diff(before, after, press && s === 0);
      if (vie < -19) markDead();
    }
    keys[38] = 0; keys[40] = 0;
    if (!dead && !ended && skeletonvie.slice(0, nskeleton + 1).every((v) => v < 0)) {
      ended = 'cleared'; ev('round_end', null, null, null, { reason: 'all_enemies_dead' });
    }
    const o = obs();
    prev = snapshot();
    return o;
  }

  function markDead() {
    if (dead) return;
    dead = true; ended = 'death';
    ev('death', 'skeleton', 'self', null, { hp: vie });
    ev('round_end', null, null, null, { reason: 'player_died' });
  }

  function diff(b, a, pressed) {
    if (a.ta !== b.ta) ev('weapon_fired', 'self', null, null, { weapon });
    for (let i = 0; i <= nskeleton; i++) {
      const d = b.sv[i] - a.sv[i];
      if (d > 0) {
        const id = 'skel' + i;
        ev('hit', 'self', id, d, { weapon });
        ev('damage_dealt', 'self', id, d, { weapon, hp_left: a.sv[i] });
        if (b.sv[i] >= 0 && a.sv[i] < 0) ev('kill', 'self', id, null, { weapon });
      }
    }
    const dv = b.vie - a.vie;
    if (dv > 0.0001) {
      let src = 'skeleton';
      for (let i = 0; i < nskeleton; i++) if (a.sa[i] > b.sa[i]) { src = 'skel' + i; break; }
      if (src === 'skeleton' && a.sa[nskeleton] > b.sa[nskeleton]) src = 'skel' + nskeleton;
      ev('damage_taken', src, 'self', dv, { hp_left: a.vie });
    }
  }

  function los(i) {
    const ex = x, ey = y, ez = z;
    const tx = skeletonx[i], ty = skeletony[i], tz = skeletonz[i] + 0.5;
    const n = 16;
    for (let k = 1; k < n; k++) {
      const f = k / n, px = ex + (tx - ex) * f, py = ey + (ty - ey) * f, pz = ez + (tz - ez) * f;
      if (getterrainheight2(px, py) > pz) return false;
    }
    return true;
  }

  function obs() {
    const actors = [];
    for (let i = 0; i <= nskeleton; i++) {
      const alive = skeletonvie[i] >= 0;
      actors.push({ id: 'skel' + i, kind: 'enemy_ai', team: 'skeleton',
        pos: [skeletonx[i], skeletony[i], skeletonz[i]], hp: Math.max(0, skeletonvie[i]),
        alive, hostile: true, los: alive ? los(i) : null, name: i === nskeleton ? 'skeleton rider' : 'skeleton' });
    }
    const vx = prev ? (x - prev.x) / (STEP_MS / 1000) : 0, vy = prev ? (y - prev.y) / (STEP_MS / 1000) : 0;
    const eyeH = z - zsol;
    return {
      tick: tickN, game_time_s: Math.max(0, (tframe - t0) / 1000),
      self: { pos: [x, y, zsol], yaw_deg: wrapDeg(o1), pitch_deg: Math.max(-90, Math.min(90, o2)),
        vel: [vx, vy, 0], hp: Math.max(0, vie), hp_max: 100, armor: null, weapon,
        ammo_mag: null, ammo_reserve: null, alive: !dead, crouched: null, fov_deg: 47 },
      actors, events,
      episode: { done: ended !== null, reason: ended },
      extra: { eye_height_now: eyeH, hp_raw: vie, map: 'initial', thorse, virtual_ms: vt,
        skeletons_alive: skeletonvie.slice(0, nskeleton + 1).filter((v) => v >= 0).length },
    };
  }

  function info() {
    return { tinit, tfoot, nskeleton, x, y, z, zsol, o1, o2, vie, w: windx, h: windy,
             aspect: windx / windy, eyeHeight: z - zsol };
  }

  function dump() {
    const arr = {};
    for (const k in SNAP.arr) { let s = 0; const a = SNAP.arr[k]; for (let i = 0; i < a.length; i++) { const e = a[i]; if (e !== undefined) s += e * ((i % 97) + 1); } arr[k] = [a.length, s]; }
    return { prim: SNAP.prim, arr };
  }
  window.__ufa = { init, reset, step, info, obs, dump };
})();
