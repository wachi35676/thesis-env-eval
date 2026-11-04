// UFA T1 hook for Dead Signal: Exclusion Zone.
// Installed ONLY when the page URL carries ?ufa (see apply_hook.py, which patches main.ts in a
// working copy). Without that flag this module is never called, so the game is unchanged.
//
// What it does once installed:
//   * cancels the game's own requestAnimationFrame loop, so the fixed 60 Hz simulation advances
//     only when the adapter calls step() (lockstep, faster than real time, no rendering cost);
//   * replaces Math.random with a seeded mulberry32 stream on reset(seed) (rendering uses a
//     separate stream so screenshots never perturb the simulation);
//   * feeds the canonical action through the game's own Input paths (simulateKey / simulateMouse /
//     wheel) and sets yaw/pitch exactly as the mouse-look code does (player.look semantics);
//   * wraps the game's own callbacks (onKill, onPlayerHit, onDeath, onMissionEvent, lootCrate,
//     enemies.damage, interact.collectDrops) to record events where they happen.
/* eslint-disable @typescript-eslint/no-explicit-any */
import { SIM_DT, WEAPONS, PLAYER } from './config';

function mulberry32(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    let t = (s += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

interface UfaAction {
  move: number; turn: number; pitch: number; fire: number; jump: number;
  crouch: number; reload: number; use: number; next_weapon: number;
  look?: [number, number]; // contract 1.1: (dyaw_deg, dpitch_deg) per step, + = left / up
}

const MOVE_KEYS: Record<number, string[]> = { 0: [], 1: ['KeyW'], 2: ['KeyS'], 3: ['KeyA'], 4: ['KeyD'] };
const ALL_MOVE = ['KeyW', 'KeyS', 'KeyA', 'KeyD'];
const DEG = Math.PI / 180;
const TURN_DEG: Record<number, number> = { 0: 0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5 };
const PITCH_DEG: Record<number, number> = { 0: 0, 1: 9.2, 2: -9.2 };

export function installUfa(game: any): any {
  const g = game;
  // Stop the free-running loop: the adapter owns time from now on.
  g.dispose();
  const nativeRandom = Math.random;
  let simRandom: () => number = nativeRandom;
  let renderRandom: () => number = mulberry32(12345);
  Math.random = () => simRandom();

  let tick = 0;
  let tickHealthReported = 0; // health loss already reported this tick through onPlayerHit
  let events: any[] = [];
  const push = (type: string, source: any, target: any, amount: any, detail: any) =>
    events.push({ type, tick, source, target, amount, detail });

  // Stable per-episode actor ids (the pool array is spliced when corpses are removed, and
  // pooled objects are reused, so ids are keyed on spawn order).
  let ids = new WeakMap<any, number>();
  let nextId = 0;
  let lastAlive = new WeakMap<any, boolean>();
  const zid = (z: any) => {
    if (z.alive && lastAlive.get(z) === false) ids.delete(z); // pooled object respawned
    lastAlive.set(z, !!z.alive);
    let n = ids.get(z);
    if (n === undefined) { n = nextId++; ids.set(z, n); }
    return n;
  };

  // ---- wrap the game's own event points (instance overrides of prototype methods)
  const P = Object.getPrototypeOf(g);
  g.onKill = function (z: any, head: boolean) {
    const live = g.state === 'playing' || g.state === 'dying';
    P.onKill.call(g, z, head);
    if (live) push('kill', 'self', `z${zid(z)}`, null, { head, zombie_type: z.type, elite: !!z.elite });
  };
  g.onPlayerHit = function (dmg: number, fx: number, fz: number, heavy: boolean) {
    const v = g.player.vitals;
    const h0 = v.health, a0 = v.armor;
    P.onPlayerHit.call(g, dmg, fx, fz, heavy);
    if (g.state === 'playing') {
      tickHealthReported += h0 - v.health;
      push('damage_taken', 'enemy', 'self', (h0 - v.health) + (a0 - v.armor), { raw: dmg, heavy, health_loss: h0 - v.health, armor_loss: a0 - v.armor });
    }
  };
  g.onDeath = function () {
    const was = g.state;
    P.onDeath.call(g);
    if (was === 'playing') push('death', null, 'self', null, { outcome: g.mission.outcome });
  };
  g.onTimeout = function () {
    const was = g.state;
    P.onTimeout.call(g);
    if (was === 'playing') push('round_end', null, null, null, { reason: 'timeout' });
  };
  g.onVictory = function () {
    P.onVictory.call(g);
    push('round_end', null, null, null, { reason: 'victory' });
  };
  g.onMissionEvent = function (e: any) {
    P.onMissionEvent.call(g, e);
    push('objective', null, null, null, { mission_event: e.type });
  };
  g.lootCrate = function (c: any) {
    P.lootCrate.call(g, c);
    push('pickup', 'self', null, null, { item: 'crate' });
  };
  const enemies = g.enemies;
  const EP = Object.getPrototypeOf(enemies);
  enemies.damage = function (z: any, dmg: number, head: boolean, ...rest: any[]) {
    const hp0 = z.hp, helm0 = z.helmetHp, alive0 = !!z.alive;
    const out = EP.damage.call(enemies, z, dmg, head, ...rest);
    if (alive0) push('damage_dealt', 'self', `z${zid(z)}`, Math.max(0, hp0 - z.hp), { raw: dmg, head, helmet_loss: Math.max(0, helm0 - z.helmetHp), outcome: out });
    return out;
  };
  // Zombie meshes are pooled; building a NEW mesh draws three.js UUIDs from Math.random, so
  // whether the pool was empty would shift the simulation stream. Mesh construction therefore
  // draws from its own stream, and the zombie seed counter is rewound on reset.
  const models = enemies.models;
  const MP = Object.getPrototypeOf(models);
  const auxRandom = mulberry32(777);
  models.instantiate = function (...a: any[]) {
    const saved = simRandom;
    simRandom = auxRandom;
    try { return MP.instantiate.apply(models, a); } finally { simRandom = saved; }
  };
  const inter = g.interact;
  const IP = Object.getPrototypeOf(inter);
  inter.collectDrops = function (...a: any[]) {
    const n = IP.collectDrops.apply(inter, a);
    if (n > 0) push('pickup', 'self', null, n, { item: 'ammo_drop' });
    return n;
  };
  const ws = g.weapons;

  function canonicalState(): any {
    const p = g.player, v = p.vitals, w = ws.active;
    const eyeY = p.eyeY;
    const actors = enemies.zombies.map((z: any) => {
      const i = zid(z);
      const hy = z.pos.y + 1.45 * (z.scale || 1);
      let los: boolean | null = null;
      if (z.alive) los = !g.level.world.segmentBlocked(p.pos.x, eyeY, p.pos.z, z.pos.x, hy, z.pos.z);
      return { id: `z${i}`, type: z.type, elite: !!z.elite, x: z.pos.x, y: z.pos.y, z: z.pos.z, hp: z.hp, maxHp: z.maxHp,
        helmet: z.helmetHp, alive: !!z.alive, state: z.state, los, yaw: z.yaw };
    });
    const reduced = g.settings.reducedMotion;
    const zoom = w ? 1 + (WEAPONS[w.id as keyof typeof WEAPONS].adsZoom - 1) * ws.adsT : 1;
    const fov = (g.settings.fov + (p.sprinting && !reduced ? 4 : 0)) * zoom;
    return {
      tick, state: g.state,
      pos: { ...p.pos }, vel: { ...p.vel }, yaw: p.yaw, pitch: p.pitch, eyeY, height: p.height,
      health: v.health, maxHealth: PLAYER.maxHealth, armor: v.armor, plates: v.plates, alive: !!v.alive,
      crouched: !!p.crouched, grounded: !!p.grounded, sprinting: !!p.sprinting, fov,
      weapon: w ? w.id : null, mag: w ? w.mag : null, reserve: w ? w.reserve : null,
      cash: g.loadout.cash, grenades: g.loadout.grenades,
      mission: { time: g.mission.time, remaining: g.mission.remaining, outcome: g.mission.outcome,
        defense: g.mission.defense.status, defenseProgress: g.mission.defense.progress, hunt: g.mission.hunt.status,
        extraction: g.mission.extraction.state },
      stats: { ...g.mission.stats }, weaponStats: { ...ws.stats },
      actors, events,
    };
  }

  const animateEnemies = (dt: number) => {
    const c = g.renderer.camera.position;
    enemies.animate(dt, c.x, c.z);
  };

  let fireDown = false;
  const api = {
    ready: () => true,
    reset(seed: number) {
      simRandom = mulberry32(seed);
      renderRandom = mulberry32((seed ^ 0x9e3779b9) >>> 0);
      enemies.seedCounter = 1;
      // EnemyManager.time (animation clock) is never reset by the shipped EnemyManager.reset(), so
      // a second episode in one process started with the first one's clock and zombie head
      // positions differed by ~1e-4 m (found by ufa.replay, seed 2). A fresh process starts at 0.
      enemies.time = 0;
      g.resetMission();
      g.state = 'playing';
      g.menus.showScreen('none');
      g.hud.show(true);
      g.renderer.showViewModel(true);
      g.input.virtualLock = true;
      g.input.clear(false);
      fireDown = false;
      tick = 0;
      ids = new WeakMap(); lastAlive = new WeakMap(); nextId = 0;
      g.updateCamera();
      animateEnemies(0);
      events = [];
      push('round_start', null, null, null, { seed });
      const s = canonicalState();
      events = [];
      return s;
    },
    step(a: UfaAction, ticks = 8) {
      events = [];
      const inp = g.input, p = g.player;
      if (g.state !== 'playing') return canonicalState();
      // held movement keys
      const want = new Set(MOVE_KEYS[a.move] || []);
      for (const k of ALL_MOVE) inp.simulateKey(k, want.has(k));
      // held trigger
      if (a.fire && !fireDown) { inp.simulateMouse(0, true); fireDown = true; }
      else if (!a.fire && fireDown) { inp.simulateMouse(0, false); fireDown = false; }
      // presses (edge triggered, consumed by the first tick)
      if (a.jump) { inp.simulateKey('Space', true); inp.simulateKey('Space', false); }
      if ((a.crouch ? 1 : 0) !== (p.crouched ? 1 : 0)) { inp.simulateKey('KeyC', true); inp.simulateKey('KeyC', false); }
      if (a.reload) { inp.simulateKey('KeyR', true); inp.simulateKey('KeyR', false); }
      if (a.use) { inp.simulateKey('KeyE', true); inp.simulateKey('KeyE', false); }
      if (a.next_weapon) inp.wheel += 1;
      // contract 1.1 look: a rate spread over the step's ticks; turn and pitch are 0 then, and
      // `aim` and unknown keys are ignored. Yaw grows turning left and pitch grows looking up,
      // the same signs as the discrete turn/pitch tables, so no conversion is needed.
      const lk = a.look;
      const dyaw = (lk ? Number(lk[0]) || 0 : (TURN_DEG[a.turn] || 0)) * DEG / ticks;
      const dpitch = (lk ? Number(lk[1]) || 0 : (PITCH_DEG[a.pitch] || 0)) * DEG / ticks;
      const lim = Math.PI / 2 - 0.02;
      let worldLoss = 0;
      for (let i = 0; i < ticks; i++) {
        // view rotation spread evenly over the step's ticks (rate, not a snap)
        p.yaw += dyaw;
        p.pitch = Math.max(-lim, Math.min(lim, p.pitch + dpitch));
        tick++;
        const health0 = p.vitals.health;
        tickHealthReported = 0;
        g.step(SIM_DT);
        // Contamination calls applyDamage directly in Game.step and skips onPlayerHit, so its
        // loss is the part of this tick's health drop that onPlayerHit did not report.
        worldLoss += Math.max(0, health0 - p.vitals.health - tickHealthReported);
        inp.endStep();
        inp.endFrame();
        // The shipped game poses the zombie skeletons, and so refreshes each zombie's head
        // position, in its RENDER pass (EnemyManager.animate, called from renderFrame once per
        // displayed frame). Bullet hit tests (EnemyManager.raycast) read that head position and
        // derive the body box from it, so without this call no shot can ever connect. One
        // animate per 60 Hz tick reproduces the shipped loop at 60 fps.
        animateEnemies(SIM_DT);
        if (g.state !== 'playing') break;
      }
      if (worldLoss > 1e-9) push('damage_taken', 'world', 'self', worldLoss, { cause: 'contamination', health_loss: worldLoss, armor_loss: 0 });
      return canonicalState();
    },
    state: () => canonicalState(),
    render() {
      const saved = simRandom;
      simRandom = renderRandom;
      try {
        const st = canonicalState();
        g.renderer.camera.fov = st.fov;
        g.renderer.camera.updateProjectionMatrix();
        // dt = 0: re-poses and draws the current state without advancing any animation clock,
        // so a screenshot never changes what the simulation sees.
        g.renderFrame(0);
      } finally { simRandom = saved; }
      return true;
    },
    resize(w: number, h: number) { void w; void h; g.onResize(); return true; },
    // Debugging handle for validation scripts. It can write game state; adapter.py never uses it.
    game: g,
  };
  return api;
}
