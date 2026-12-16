// UFA9 gate evaluator, survive_the_night repair round (2026-12-08). Pure functions only: no Math.random, no game rng,
// no entity ids, no emits, no clock. It reads observation-shaped snapshots (self, extra, actors) and the step's events,
// exactly as the frozen Python gates read the stream, and says which armed causes pass their gate on this step.
// The same text is embedded verbatim in the patched server/game.js (support block UFA9-ENGINE) and loaded by the offline
// equivalence runner (bugs-work/repair/offline_eq9.mjs). Mirrors, one function each:
//   STN_EV8 (custom_1207m.gate_ev8), STN_AREL (custom_1206.gate_reload_done_empty), STN_RELDONE, STN_AMMOSTATE, STN_KILL7,
//   STN_HIT7, STN_LASTROUND (custom_1206s), STN_HIT (custom_1203.gate_hit), chain with same_life (ufa.bugs.gates.gate_chain).
// A life is one game (a death ends it, the next life is a new game). Step 0 of a life is its reset observation.
function __ufa9Num(x) { return (typeof x === 'number' && Number.isFinite(x)) ? x : null; }
function __ufa9Me(o) { return (o && o.self) || {}; }
function __ufa9Ex(o, k) { const e = o && o.extra; return (e && typeof e === 'object') ? e[k] : undefined; }
function __ufa9Alive(o) { return !!__ufa9Me(o).alive; }
function __ufa9UpBoth(P, C) { return __ufa9Alive(P) && __ufa9Alive(C) && __ufa9Ex(P, 'downed') === false && __ufa9Ex(C, 'downed') === false; }
function __ufa9PistolBoth(P, C) { return __ufa9Me(P).weapon === 'Pistol' && __ufa9Me(C).weapon === 'Pistol'; }
function __ufa9Evs(E, type, source, target) {
  const out = [];
  for (const e of E) {
    if (!e || typeof e !== 'object') continue;
    if (type !== null && e.type !== type) continue;
    if (source !== null && e.source !== source) continue;
    if (target !== null && e.target !== target) continue;
    out.push(e);
  }
  return out;
}
function __ufa9Vec3(v) {
  if (!Array.isArray(v) || v.length !== 3) return null;
  const x = [Number(v[0]), Number(v[1]), Number(v[2])];
  if (typeof v[0] !== 'number' || typeof v[1] !== 'number' || typeof v[2] !== 'number') return null;
  return x.every(Number.isFinite) ? x : null;
}
function __ufa9Dist(a, b) { let s = 0; for (let i = 0; i < 3; i++) s = s + (a[i] - b[i]) ** 2; return Math.sqrt(s); }
function __ufa9Actor(o, id) {
  for (const a of (o && o.actors) || []) if (a && typeof a === 'object' && a.id === id) return a;
  return null;
}
function __ufa9HitDist(O, e) {   // agent to target, both read from one observation O (custom_1203._hit_dist uses t-1)
  const me = __ufa9Vec3(__ufa9Me(O).pos), a = __ufa9Actor(O, e.target);
  if (me === null || a === null) return null;
  const p = __ufa9Vec3(a.pos);
  return p === null ? null : __ufa9Dist(me, p);
}
function __ufa9Restart(E) { return __ufa9Evs(E, 'round_start', null, null).length > 0; }
function __ufa9D(e) { return (e && e.detail && typeof e.detail === 'object') ? e.detail : {}; }
function __ufa9Has(c, k) { return Object.prototype.hasOwnProperty.call(c, k); }
const __UFA9_KNIFE = 50, __UFA9_PISTOL = 55;
const __UFA9_WEAPON = { knife: [50], pistol: [55], any: [50, 55] };

// ---- STN_EV8 (custom_1207m)
function __ufa9StateOk(P, C, cfg, sameLife) {
  if (!sameLife) return false;
  if ((__ufa9Has(cfg, 'alive_up') ? cfg.alive_up : true) && !__ufa9UpBoth(P, C)) return false;
  if (cfg.air_both && !(__ufa9Ex(P, 'on_ground') === false && __ufa9Ex(C, 'on_ground') === false)) return false;
  if (cfg.ground_both && !(__ufa9Ex(P, 'on_ground') === true && __ufa9Ex(C, 'on_ground') === true)) return false;
  if (cfg.crouch_both && !(__ufa9Me(P).crouched === true && __ufa9Me(C).crouched === true)) return false;
  const both = (f) => [f(P), f(C)];
  const nn = (a) => a[0] !== null && a[1] !== null;
  if (__ufa9Has(cfg, 'stam_max')) { const st = both((o) => __ufa9Num(__ufa9Ex(o, 'stamina'))); if (!nn(st) || Math.max(...st) > cfg.stam_max) return false; }
  const hp = both((o) => __ufa9Num(__ufa9Me(o).hp));
  if (__ufa9Has(cfg, 'hp_cap') && (!nn(hp) || Math.max(...hp) >= cfg.hp_cap)) return false;
  if (__ufa9Has(cfg, 'hp_floor') && (!nn(hp) || Math.min(...hp) <= cfg.hp_floor)) return false;
  if (__ufa9Has(cfg, 'hp_below') && (!nn(hp) || Math.min(...hp) >= cfg.hp_below)) return false;
  if (__ufa9Has(cfg, 'weapon_both') && !(__ufa9Me(P).weapon === cfg.weapon_both && cfg.weapon_both === __ufa9Me(C).weapon)) return false;
  if (cfg.not_reloading_both && (__ufa9Ex(P, 'reloading') || __ufa9Ex(C, 'reloading'))) return false;
  if (__ufa9Has(cfg, 'res_max_both')) { const r = both((o) => __ufa9Num(__ufa9Me(o).ammo_reserve)); if (!nn(r) || Math.max(...r) > cfg.res_max_both) return false; }
  if (__ufa9Has(cfg, 'mag_max_both')) { const m = both((o) => __ufa9Num(__ufa9Me(o).ammo_mag)); if (!nn(m) || Math.max(...m) > cfg.mag_max_both) return false; }
  if (cfg.inv_min && Object.keys(cfg.inv_min).length) return false;   // not used by any cause of this game: refuse rather than guess
  return true;
}
function __ufa9EventOk(P, C, e, cfg) {
  const d = __ufa9D(e);
  if (d.hostile !== true || d.fire) return false;
  const w = d.weapon;
  if (!__UFA9_WEAPON[cfg.weapon || 'any'].includes(w)) return false;
  if ((w === __UFA9_KNIFE) !== !!d.melee) return false;
  if (cfg.head !== undefined && cfg.head !== null && !!d.headshot !== !!cfg.head) return false;
  if (__ufa9Has(cfg, 'ztypes') && !cfg.ztypes.includes(d.ztype)) return false;
  if (__ufa9Has(cfg, 'min_dist') || __ufa9Has(cfg, 'max_dist')) {
    const lo = __ufa9Has(cfg, 'min_dist') ? cfg.min_dist : 0, hi = __ufa9Has(cfg, 'max_dist') ? cfg.max_dist : 1e9;
    const ds = cfg.dist_both ? [__ufa9HitDist(P, e), __ufa9HitDist(C, e)] : [__ufa9HitDist(P, e)];
    for (const dd of ds) if (dd === null || dd < lo || dd > hi) return false;
  }
  if (__ufa9Has(cfg, 'tgt_hp_max')) {
    const a = __ufa9Actor(P, e.target), h = a ? __ufa9Num(a.hp) : null;
    if (h === null || h > cfg.tgt_hp_max) return false;
  }
  return true;
}
function __ufa9Ev8(P, C, E, H, cfg) {
  const evs = __ufa9Evs(E, cfg.ev || 'hit', 'self', null);
  if (!evs.length || !__ufa9StateOk(P, C, cfg, !__ufa9Restart(E) && __ufa9Alive(P) === __ufa9Alive(C))) return false;
  if (!evs.some((e) => __ufa9EventOk(P, C, e, cfg))) return false;
  if (__ufa9Has(cfg, 'react')) {
    let ok = false;
    for (const h of H.slice(-cfg.react)) if (__ufa9Evs(h, 'damage_taken', null, 'self').length) ok = true;
    if (!ok) return false;
  }
  if (__ufa9Has(cfg, 'multi')) {
    let ok = false;
    for (const h of H.slice(-cfg.multi)) for (const e of __ufa9Evs(h, 'hit', 'self', null)) {
      const d = __ufa9D(e);
      if (d.hostile === true && !d.fire && (d.weapon === 50 || d.weapon === 55)) {
        if (cfg.multi_head === undefined || cfg.multi_head === null || !!d.headshot === !!cfg.multi_head) ok = true;
      }
    }
    if (!ok) return false;
  }
  return true;
}

// ---- STN_AREL (custom_1206.gate_reload_done_empty)
function __ufa9Arel(P, C, E, cfg) {
  const cap = __ufa9Has(cfg, 'cap') ? cfg.cap : 12;
  if (__ufa9Restart(E) || !(__ufa9Ex(P, 'reloading') && !__ufa9Ex(C, 'reloading'))) return false;
  const m0 = __ufa9Num(__ufa9Me(P).ammo_mag), m1 = __ufa9Num(__ufa9Me(C).ammo_mag), r0 = __ufa9Num(__ufa9Me(P).ammo_reserve);
  if (__ufa9Me(P).weapon !== 'Pistol' || __ufa9Me(C).weapon !== 'Pistol') return false;
  return m0 === 0 && m1 !== null && m1 > 0 && r0 !== null && r0 > cap;
}
// ---- STN_RELDONE (custom_1206s.gate_reload_done)
function __ufa9Reldone(P, C, E, cfg) {
  const rmax = __ufa9Has(cfg, 'res_max') ? cfg.res_max : 36;
  if (__ufa9Restart(E) || !(__ufa9Ex(P, 'reloading') && !__ufa9Ex(C, 'reloading'))) return false;
  if (!__ufa9PistolBoth(P, C) || __ufa9Evs(E, 'pickup', null, null).length) return false;
  const m0 = __ufa9Num(__ufa9Me(P).ammo_mag), m1 = __ufa9Num(__ufa9Me(C).ammo_mag), r0 = __ufa9Num(__ufa9Me(P).ammo_reserve);
  if (m0 === null || m1 === null || r0 === null || m1 <= m0 || r0 > rmax) return false;
  if (__ufa9Has(cfg, 'tax') && cfg.tax !== null && r0 - (12 - m0) < cfg.tax) return false;
  return true;
}
// ---- STN_AMMOSTATE (custom_1206s.gate_ammo_state)
function __ufa9Ammostate(P, C, E, cfg) {
  if (__ufa9Restart(E) || !__ufa9PistolBoth(P, C) || !__ufa9UpBoth(P, C)) return false;
  if (__ufa9Ex(P, 'reloading') || __ufa9Ex(C, 'reloading')) return false;
  const m = [__ufa9Num(__ufa9Me(P).ammo_mag), __ufa9Num(__ufa9Me(C).ammo_mag)];
  const r = [__ufa9Num(__ufa9Me(P).ammo_reserve), __ufa9Num(__ufa9Me(C).ammo_reserve)];
  if (m.includes(null) || r.includes(null)) return false;
  if (__ufa9Has(cfg, 'mag_below') && Math.max(...m) >= cfg.mag_below) return false;
  if (__ufa9Has(cfg, 'mag_eq') && m.some((x) => x !== cfg.mag_eq)) return false;
  if (__ufa9Has(cfg, 'res_eq') && r.some((x) => x !== cfg.res_eq)) return false;
  if (__ufa9Has(cfg, 'res_max') && Math.max(...r) > cfg.res_max) return false;
  return true;
}
// ---- STN_KILL7 (custom_1206s.gate_kill7)
function __ufa9Kill7(P, C, E, cfg) {
  if (__ufa9Restart(E) || !__ufa9PistolBoth(P, C) || !__ufa9UpBoth(P, C)) return false;
  if (__ufa9Ex(P, 'reloading') || __ufa9Ex(C, 'reloading')) return false;
  const r = [__ufa9Num(__ufa9Me(P).ammo_reserve), __ufa9Num(__ufa9Me(C).ammo_reserve)];
  const h = [__ufa9Num(__ufa9Me(P).hp), __ufa9Num(__ufa9Me(C).hp)];
  if (r.includes(null) || h.includes(null)) return false;
  for (const e of __ufa9Evs(E, 'kill', 'self', null)) {
    const d = __ufa9D(e);
    if (d.weapon !== __UFA9_PISTOL || d.melee || d.fire) continue;
    if (cfg.head && d.headshot !== true) continue;
    if (__ufa9Has(cfg, 'ztype') && d.ztype !== cfg.ztype) continue;
    if (__ufa9Has(cfg, 'hp_cap') && Math.max(...h) >= cfg.hp_cap) continue;
    if (__ufa9Has(cfg, 'res_max') && Math.max(...r) > cfg.res_max) continue;
    if (__ufa9Has(cfg, 'res_eq') && r.some((x) => x !== cfg.res_eq)) continue;
    return true;
  }
  return false;
}
// ---- STN_HIT3 core (custom_1205.gate_hit3), STN_HIT (custom_1203.gate_hit)
function __ufa9Special(d) { const z = d.ztype; return Number.isInteger(z) && z !== 0 && z !== 1; }
function __ufa9DistOk(P, e, cfg) {
  if (!(__ufa9Has(cfg, 'min_dist') || __ufa9Has(cfg, 'max_dist'))) return true;
  const dd = __ufa9HitDist(P, e);
  const lo = __ufa9Has(cfg, 'min_dist') ? cfg.min_dist : 0, hi = __ufa9Has(cfg, 'max_dist') ? cfg.max_dist : 1e9;
  return !(dd === null || dd < lo || dd > hi);
}
function __ufa9OwnHits(E) { return __ufa9Evs(E, 'hit', 'self', null).filter((e) => __ufa9D(e).hostile === true); }
function __ufa9Hit3(P, C, E, cfg) {
  if (__ufa9Has(cfg, 'me_hp_below') && cfg.me_hp_below !== null) {
    const h = __ufa9Num(__ufa9Me(P).hp);
    if (h === null || h >= cfg.me_hp_below) return false;
  }
  for (const e of __ufa9OwnHits(E)) {
    const d = __ufa9D(e);
    if (d.melee || d.fire) continue;
    if (cfg.leg !== undefined && cfg.leg !== null && !!d.leg !== !!cfg.leg) continue;
    if (cfg.head !== undefined && cfg.head !== null && !!d.headshot !== !!cfg.head) continue;
    if (cfg.special && !__ufa9Special(d)) continue;
    if (cfg.ztype !== undefined && cfg.ztype !== null && d.ztype !== cfg.ztype) continue;
    if (!__ufa9DistOk(P, e, cfg)) continue;
    return true;
  }
  return false;
}
function __ufa9Hit(P, C, E, cfg) {
  for (const e of __ufa9OwnHits(E)) {
    const d = __ufa9D(e);
    if (cfg.head !== undefined && cfg.head !== null && !!d.headshot !== !!cfg.head) continue;
    if (!!d.melee !== !!(__ufa9Has(cfg, 'melee') ? cfg.melee : false)) continue;
    if (cfg.special && !__ufa9Special(d)) continue;
    if (cfg.ztype !== undefined && cfg.ztype !== null && d.ztype !== cfg.ztype) continue;
    if (d.fire) continue;
    if (!__ufa9DistOk(P, e, cfg)) continue;
    return true;
  }
  return false;
}
// ---- STN_HIT7 = hit3 + hit5 + hit6 + hit7 filters (custom_1205, 1206, 1207, 1206s)
function __ufa9Hit7(P, C, E, cfg) {
  const inner = {};
  for (const k of ['head', 'ztype', 'min_dist', 'max_dist', 'leg', 'special', 'me_hp_below']) if (__ufa9Has(cfg, k)) inner[k] = cfg[k];
  if (!__ufa9Hit3(P, C, E, inner)) return false;
  // hit5 (state at the end of the step before)
  const sl = __ufa9Ex(P, 'slot');
  if (__ufa9Has(cfg, 'slot_max') && !(Number.isInteger(sl) && sl <= cfg.slot_max)) return false;
  if (__ufa9Has(cfg, 'slot_eq') && sl !== cfg.slot_eq) return false;
  if (__ufa9Has(cfg, 'slot_ne') && (!Number.isInteger(sl) || sl === cfg.slot_ne)) return false;
  if (cfg.weapon3) { const w = __ufa9Ex(P, 'weapons'); if (!(Array.isArray(w) && w.length > 2 && w[2])) return false; }
  if (__ufa9Has(cfg, 'mag_below')) { const m = __ufa9Num(__ufa9Me(P).ammo_mag); if (m === null || m >= cfg.mag_below) return false; }
  if (cfg.not_reloading && __ufa9Ex(P, 'reloading')) return false;
  if (__ufa9Has(cfg, 'hpmax_above')) { const hm = __ufa9Num(__ufa9Me(P).hp_max); if (hm === null || hm <= cfg.hpmax_above) return false; }
  // hit6
  if (cfg.alive_up && !__ufa9UpBoth(P, C)) return false;
  if (cfg.no_kill && __ufa9Evs(E, 'kill', 'self', null).length) return false;
  if (__ufa9Has(cfg, 'hp_before_above')) {
    const h0 = __ufa9Num(__ufa9Me(P).hp);
    if (h0 === null || h0 <= cfg.hp_before_above || __ufa9Evs(E, 'damage_taken', null, 'self').length) return false;
  }
  if (__ufa9Has(cfg, 'reserve_before_min')) { const r0 = __ufa9Num(__ufa9Me(P).ammo_reserve); if (r0 === null || r0 < cfg.reserve_before_min) return false; }
  if (cfg.not_reloading_both && (__ufa9Ex(P, 'reloading') || __ufa9Ex(C, 'reloading'))) return false;
  if (__ufa9Has(cfg, 'slot_eq_both') && (__ufa9Ex(P, 'slot') !== cfg.slot_eq_both || __ufa9Ex(C, 'slot') !== cfg.slot_eq_both)) return false;
  // hit7
  if (!__ufa9PistolBoth(P, C)) return false;
  if (__ufa9Has(cfg, 'res_max_both')) {
    const r = [__ufa9Num(__ufa9Me(P).ammo_reserve), __ufa9Num(__ufa9Me(C).ammo_reserve)];
    if (r.includes(null) || Math.max(...r) > cfg.res_max_both) return false;
  }
  if (__ufa9Has(cfg, 'mag_below_both')) {
    const m = [__ufa9Num(__ufa9Me(P).ammo_mag), __ufa9Num(__ufa9Me(C).ammo_mag)];
    if (m.includes(null) || Math.max(...m) >= cfg.mag_below_both) return false;
  }
  return true;
}
// ---- STN_LASTROUND (custom_1206s.gate_last_round)
function __ufa9Lastround(P, C, E, cfg) {
  if (__ufa9Restart(E) || !__ufa9UpBoth(P, C) || __ufa9Evs(E, 'pickup', null, null).length) return false;
  if (__ufa9Me(P).weapon !== 'Pistol' || __ufa9Ex(P, 'reloading')) return false;
  const m0 = __ufa9Num(__ufa9Me(P).ammo_mag), r0 = __ufa9Num(__ufa9Me(P).ammo_reserve);
  if (m0 === null || r0 === null || r0 !== 0 || m0 < 1) return false;
  const shots = __ufa9Evs(E, 'weapon_fired', 'self', null).filter((e) => __ufa9D(e).weapon === __UFA9_PISTOL && !__ufa9D(e).melee);
  return shots.length >= m0;
}

function __ufa9Simple(g, P, C, E, H) {
  switch (g.type) {
    case 'STN_EV8': return __ufa9Ev8(P, C, E, H, g);
    case 'STN_AREL': return __ufa9Arel(P, C, E, g);
    case 'STN_RELDONE': return __ufa9Reldone(P, C, E, g);
    case 'STN_AMMOSTATE': return __ufa9Ammostate(P, C, E, g);
    case 'STN_KILL7': return __ufa9Kill7(P, C, E, g);
    case 'STN_HIT7': return __ufa9Hit7(P, C, E, g);
    case 'STN_LASTROUND': return __ufa9Lastround(P, C, E, g);
    case 'STN_HIT': return __ufa9Hit(P, C, E, g);
    default: throw new Error('UFA9: gate type not mirrored: ' + g.type);
  }
}

// ---- the evaluator over one life (one game)
// causes: [[id, gateSpec], ...]. A chain must have exactly 2 links and same_life true (every chain of this game does).
function __ufa9New(causes) {
  for (const [id, g] of causes) {
    if (g.type === 'chain' && !(Array.isArray(g.links) && g.links.length === 2 && g.same_life === true && !g.within_s && !g.strict)) {
      throw new Error('UFA9: unsupported chain shape for ' + id);
    }
  }
  return { causes, prev: null, hist: [], seen: {} };
}
function __ufa9Start(st, snap) { st.prev = snap; st.hist = []; st.seen = {}; }
// returns the ids whose gate passes on this step (cur = the observation at the end of the step, E = its events)
function __ufa9Step(st, cur, E) {
  const P = st.prev, C = cur, H = st.hist;
  const out = [];
  for (const [id, g] of st.causes) {
    let pass;
    if (g.type === 'chain') {
      if (__ufa9Simple(g.links[0], P, C, E, H)) st.seen[id] = true;
      pass = !!st.seen[id] && __ufa9Alive(C) && __ufa9Simple(g.links[1], P, C, E, H);
    } else {
      pass = __ufa9Simple(g, P, C, E, H);
    }
    if (pass) out.push(id);
  }
  st.hist.push(E);
  if (st.hist.length > 8) st.hist.shift();
  st.prev = C;
  return out;
}
