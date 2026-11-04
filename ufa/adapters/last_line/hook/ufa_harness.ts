/* UFA in-engine hook for Last Line (uid R49685), tier T1.
   Lives in the WORKING COPY at src/ufa/harness.ts and is bundled with esbuild.
   It imports only the game's own pure simulation modules (src/game, src/config,
   src/controllers/BotController, src/ai) and drives GameSimulation.step exactly
   as BattleRoyaleSession.fixedUpdate does, minus rendering. No game rule is
   changed. Newline-delimited JSON over a local TCP port. */
import * as net from "node:net";
import { createMapLayout, type MapLayout } from "../config/map";
import { WEAPONS } from "../config/weapons";
import { createIdleCommand, type ActorCommand } from "../game/commands/ActorCommand";
import { GameSimulation } from "../game/GameSimulation";
import { BattleRoyaleMode, createBattleRoyaleState } from "../game/modes/BattleRoyaleMode";
import { SIMULATION_STEP_SECONDS, SIMULATION_TICK_RATE } from "../game/simulationTiming";
import { getActiveWeapon, getReserveAmmo, type EntityId, type GameEvent, type MatchState } from "../game/state/types";
import { SimulationCombatWorld } from "../game/systems/SimulationCombatWorld";
import { BotController } from "../controllers/BotController";
import { GridNavigator } from "../ai/navigation/GridNavigator";

const PLAYER = "player";
const TICKS_PER_STEP = Math.round(SIMULATION_TICK_RATE / 7.5); // 4 sim ticks = 133.3 ms
const BASE_FOV = 1.18; // the shipped camera's vertical field of view, radians
const LOS_RANGE = 300;

function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// Same construction as createSinglePlayerBotControllers in src/app/BattleRoyaleSession.ts
// (that module imports Babylon and the DOM, so it is not imported here).
function createBots(state: MatchState, layout: MapLayout, disableSnipers: boolean, rng: () => number): Map<EntityId, BotController> {
  const controllers = new Map<EntityId, BotController>();
  const navigator = new GridNavigator(layout);
  Object.values(state.actors).forEach((actor, index) => {
    if (actor.kind !== "bot") return;
    controllers.set(actor.id, new BotController(index, rng, disableSnipers, layout, navigator));
  });
  return controllers;
}

interface Episode {
  state: MatchState;
  sim: GameSimulation;
  world: SimulationCombatWorld;
  bots: Map<EntityId, BotController>;
  botIds: ReadonlySet<EntityId>;
  yaw: number;
  pitch: number;
  tick: number;
  stats: { shots: number; hits: number; kills: number; damageDealt: number; damageTaken: number };
  prelude: { ticks: number; landed_at_s: number; player_died?: any; pilot_index?: number; retries?: number; loot_ticks?: number; seed_requested?: number; seed_used?: number };
  maxSteps: number;
}

let ep: Episode | null = null;

function reset(seed: number, cfg: any): any {
  // If the player is shot down, or lands outside the first safe zone, during the deployment prelude
  // there is no playable episode, so the reset is retried with a derived seed (deterministic in the requested seed, reported in extra).
  const tries = cfg.skip_deployment !== false && cfg.retry_prelude_death !== false ? 25 : 1;
  let last: any = null;
  for (let k = 0; k < tries; k++) {
    const used = (((seed || 1) + Math.imul(k, 1000003)) >>> 0) || 1;
    last = resetOnce(used, cfg, tries);
    last.extra.prelude.retries = k;
    last.extra.prelude.seed_requested = seed;
    last.extra.prelude.seed_used = used;
    if (state_alive(cfg)) break;
  }
  return last;
}

function state_alive(cfg: any): boolean {
  const st = ep!.state;
  const p = st.actors[PLAYER];
  if (!p.alive) return false;
  if (cfg.skip_deployment === false || cfg.require_safe_landing === false) return true;
  // landing outside the first safe zone means zone damage from tick 1 (a random walker dies in ~20 s)
  if (cfg.auto_loot_weapon !== false && !getActiveWeapon(p) && p.deployment === "grounded" && ep!.prelude.loot_ticks !== undefined) return false;
  return Math.hypot(p.position.x - st.safeZone.center.x, p.position.z - st.safeZone.center.z) < st.safeZone.radius - 60;
}

function resetOnce(seed: number, cfg: any, tries = 1): any {
  const rng = mulberry32(seed || 1);
  Math.random = rng; // CombatSystem and any default Math.random use inside the game
  const mapId = cfg.map_id ?? "island";
  const state = createBattleRoyaleState(PLAYER, undefined, rng, { startWithBandage: true, mapId });
  const layout = createMapLayout(state.mapId, state.mapSeed);
  const mode = new BattleRoyaleMode(undefined, rng);
  const sim = new GameSimulation(state, mode, WEAPONS, layout);
  const world = new SimulationCombatWorld(state, true, layout);
  const bots = createBots(state, layout, cfg.disable_ai_snipers !== false, rng);
  const botIds = new Set(bots.keys());
  const e: Episode = {
    state, sim, world, bots, botIds, yaw: 0, pitch: 0, tick: 0,
    stats: { shots: 0, hits: 0, kills: 0, damageDealt: 0, damageTaken: 0 },
    prelude: { ticks: 0, landed_at_s: 0 }, maxSteps: (cfg.max_steps | 0) || 0,
  };
  ep = e;
  sim.start();
  sim.drainEvents();
  // Deployment prelude: the game's own bot logic flies and lands the player (a human only
  // presses jump and steers the glide), then the sim runs until every actor is grounded and
  // the combat phase begins. It is not counted in the episode tick.
  if (cfg.skip_deployment !== false) {
    const pilotIndex = Math.floor(rng() * 1000);
    e.prelude.pilot_index = pilotIndex;
    const pilot = new BotController(pilotIndex, rng, true, layout, new GridNavigator(layout));
    let guard = 0;
    while (state.phase === "flight" && guard++ < SIMULATION_TICK_RATE * 400) {
      const commands = new Map<EntityId, ActorCommand>();
      const player = state.actors[PLAYER];
      if (player.alive) {
        if (player.deployment === "grounded") commands.set(PLAYER, createIdleCommand());
        else commands.set(PLAYER, pilot.update(player, state, world, SIMULATION_STEP_SECONDS, PLAYER, undefined));
      }
      botCommands(e, commands);
      sim.step(SIMULATION_STEP_SECONDS, commands, world, botIds);
      for (const g of sim.drainEvents()) {
        if (g.type === "actor-died" && g.actorId === PLAYER) {
          e.prelude.player_died = { tick: e.prelude.ticks, by: g.sourceId, weapon: g.weaponId, deployment: player.deployment, y: player.position.y };
        }
      }
      e.prelude.ticks++;
      if (!player.alive) break; // no playable episode: the caller retries
      if (player.deployment === "grounded" && tries > 1 && !state_alive(cfg)) break;
    }
    // Opening loot: the game ships every player unarmed, and its own bot logic walks to a weapon
    // at the landing spot. Keep that logic in charge of the player until a weapon is in hand
    // (at most 60 s of game time), so an episode starts with something to shoot with.
    if (cfg.auto_loot_weapon !== false && state.actors[PLAYER].alive) {
      const pl = state.actors[PLAYER];
      let n = 0;
      e.prelude.loot_ticks = 0;
      while (state.phase !== "finished" && pl.alive && !getActiveWeapon(pl) && n++ < SIMULATION_TICK_RATE * 60) {
        const commands = new Map<EntityId, ActorCommand>();
        const living = Object.values(state.actors).filter((c) => c.alive).length;
        commands.set(PLAYER, pilot.update(pl, state, world, SIMULATION_STEP_SECONDS, PLAYER, living));
        botCommands(e, commands);
        sim.step(SIMULATION_STEP_SECONDS, commands, world, botIds);
        for (const g of sim.drainEvents()) {
          if (g.type === "actor-died" && g.actorId === PLAYER) {
            e.prelude.player_died = { tick: e.prelude.ticks, by: g.sourceId, weapon: g.weaponId, deployment: pl.deployment, y: pl.position.y };
          }
        }
        e.prelude.ticks++;
        e.prelude.loot_ticks = n;
      }
    }
    const p = state.actors[PLAYER];
    e.yaw = p.yaw;
    e.pitch = 0;
    p.pitch = 0;
    e.prelude.landed_at_s = state.elapsedSeconds;
  }
  return observe(e, [ev("round_start", 0, null, null, null, { reset: true, phase: state.phase, prelude_ticks: e.prelude.ticks })]);
}

function botCommands(e: Episode, commands: Map<EntityId, ActorCommand>): void {
  let living: number | undefined;
  for (const [id, ctl] of e.bots) {
    const a = e.state.actors[id];
    if (!a.alive) continue;
    if (a.deployment === "grounded") living ??= Object.values(e.state.actors).filter((c) => c.alive).length;
    commands.set(id, ctl.update(a, e.state, e.world, SIMULATION_STEP_SECONDS, PLAYER, living));
  }
}

function ev(type: string, tick: number, source: any, target: any, amount: number | null, detail: any): any {
  // the agent's own actor id is the contract string "self" in source and target
  const me = (x: any) => (x === PLAYER ? "self" : x);
  return { type, tick, source: me(source), target: me(target), amount, detail };
}

function translate(e: Episode, g: GameEvent, out: any[]): void {
  const t = e.tick;
  switch (g.type) {
    case "shot-fired":
      if (g.actorId === PLAYER) { e.stats.shots++; out.push(ev("weapon_fired", t, PLAYER, null, null, { weapon: g.weaponId })); }
      break;
    case "shot-traced":
      if (g.actorId === PLAYER && g.hitType === "actor") { e.stats.hits++; out.push(ev("hit", t, PLAYER, g.targetId, null, null)); }
      break;
    case "actor-damaged":
      if (g.sourceId === PLAYER && g.actorId !== PLAYER) { e.stats.damageDealt += g.damage; out.push(ev("damage_dealt", t, PLAYER, g.actorId, g.damage, null)); }
      if (g.actorId === PLAYER) { e.stats.damageTaken += g.damage; out.push(ev("damage_taken", t, g.sourceId, PLAYER, g.damage, { zone: g.sourceId === null, self: g.sourceId === PLAYER })); }
      break;
    case "actor-died":
      if (g.sourceId === PLAYER && g.actorId !== PLAYER) { e.stats.kills++; out.push(ev("kill", t, PLAYER, g.actorId, null, { weapon: g.weaponId })); }
      if (g.actorId === PLAYER) out.push(ev("death", t, g.sourceId, PLAYER, null, { weapon: g.weaponId, self: g.sourceId === PLAYER, hazard: g.sourceId === null }));
      break;
    case "item-picked":
      if (g.actorId === PLAYER) out.push(ev("pickup", t, PLAYER, g.lootId, g.quantity, { item: g.itemId }));
      break;
    case "phase-changed":
      if (g.phase === "combat") out.push(ev("round_start", t, null, null, null, { phase: "combat" }));
      if (g.phase === "finished") out.push(ev("round_end", t, null, null, null, { phase: "finished" }));
      break;
    case "safe-zone-changed":
      out.push(ev("objective", t, null, null, null, { safe_zone_stage: g.stageIndex, status: g.status }));
      break;
    case "match-finished":
      out.push(ev("objective", t, null, null, null, { winner: g.result.winnerId, reason: g.result.reason }));
      break;
    default:
      break;
  }
}

function step(a: any): any {
  const e = ep!;
  const { state } = e;
  const player = state.actors[PLAYER];
  const out: any[] = [];
  const turn = a.dyaw_deg ?? 0; // canonical: + is left
  const dpitch = a.dpitch_deg ?? 0; // canonical: + is up
  // game yaw grows clockwise seen from above, so a canonical left turn decreases it;
  // game pitch is positive looking DOWN
  // Contract 1.1 look: a continuous (dyaw, dpitch) for the step, applied as a RATE, an equal
  // share on each of the step's 4 sim ticks, never as one snap (Stage 3 ruling R10). When look is
  // set the discrete turn and pitch are 0. The discrete turn and pitch are spread the same way.
  const look: number[] | null = Array.isArray(a.look) ? a.look : null;
  // Discrete turn and pitch are spread like look: delta / ticks on each tick (pass 3, R10).
  const yawDeg = look ? (look[0] ?? 0) : turn;
  const pitchDeg = look ? (look[1] ?? 0) : dpitch;
  const lookYawTick = (yawDeg * Math.PI) / 180 / TICKS_PER_STEP;
  const lookPitchTick = (pitchDeg * Math.PI) / 180 / TICKS_PER_STEP;
  for (let k = 0; k < TICKS_PER_STEP && state.phase !== "finished"; k++) {
    e.tick++;
    e.yaw -= lookYawTick;
    e.pitch = Math.max(-1.45, Math.min(1.45, e.pitch - lookPitchTick));
    const commands = new Map<EntityId, ActorCommand>();
    if (player.alive) {
      const cmd = createIdleCommand();
      const fwd = (a.move === 1 ? 1 : 0) - (a.move === 2 ? 1 : 0);
      const right = (a.move === 4 ? 1 : 0) - (a.move === 3 ? 1 : 0);
      const f = { x: Math.sin(e.yaw), z: Math.cos(e.yaw) };
      const r = { x: Math.cos(e.yaw), z: -Math.sin(e.yaw) };
      cmd.move = { x: f.x * fwd + r.x * right, y: 0, z: f.z * fwd + r.z * right };
      const h = Math.cos(e.pitch);
      cmd.aimDirection = { x: Math.sin(e.yaw) * h, y: -Math.sin(e.pitch), z: Math.cos(e.yaw) * h };
      cmd.fire = !!a.fire;
      if (k === 0) {
        cmd.jump = !!a.jump;
        cmd.reload = !!a.reload;
        cmd.interact = !!a.use;
        if (a.next_weapon) cmd.switchWeapon = player.inventory.activeWeaponSlot === 0 ? 1 : 0;
      }
      commands.set(PLAYER, cmd);
    }
    botCommands(e, commands);
    e.sim.step(SIMULATION_STEP_SECONDS, commands, e.world, e.botIds);
    for (const g of e.sim.drainEvents()) {
      translate(e, g, out);
      if (g.type === "shot-fired" && g.actorId === PLAYER) {
        e.pitch = Math.max(-1.45, e.pitch - (WEAPONS[g.weaponId]?.recoil ?? 0)); // HumanController.applyRecoil
      }
    }
  }
  return observe(e, out);
}

function observe(e: Episode, events: any[]): any {
  const { state } = e;
  const p = state.actors[PLAYER];
  const w = getActiveWeapon(p);
  const actors: any[] = [];
  for (const id of Object.keys(state.actors)) {
    if (id === PLAYER) continue;
    const o = state.actors[id];
    let los: boolean | null = null;
    if (o.alive && p.alive && o.deployment === "grounded" && p.deployment === "grounded") {
      const dx = o.position.x - p.position.x, dz = o.position.z - p.position.z, dy = o.position.y - p.position.y;
      if (Math.hypot(dx, dz, dy) <= LOS_RANGE) los = e.world.hasLineOfSight(PLAYER, id);
    }
    actors.push({ id, p: [o.position.x, o.position.y, o.position.z], hp: o.health, ar: o.armor, alive: o.alive, los,
      dep: o.deployment, yaw: o.yaw, pitch: o.pitch, w: getActiveWeapon(o)?.weaponId ?? null });
  }
  const timeUp = e.maxSteps > 0 && e.tick >= e.maxSteps * TICKS_PER_STEP;
  let reason: string | null = null;
  if (!p.alive) reason = "death";
  else if (state.phase === "finished") reason = state.result?.winnerId === PLAYER ? "victory" : "match_end";
  else if (timeUp) reason = "time_limit";
  const alive = Object.values(state.actors).filter((a) => a.alive).length;
  return {
    tick: e.tick, t: e.tick * SIMULATION_STEP_SECONDS, sim_t: state.elapsedSeconds, phase: state.phase, ufa_seed_used: e.prelude.seed_used,
    me: { p: [p.position.x, p.position.y, p.position.z], v: [p.velocity.x, p.velocity.y, p.velocity.z],
      yaw: e.yaw, pitch: e.pitch, hp: p.health, hpmax: p.maxHealth, armor: p.armor,
      weapon: w ? w.weaponId : null, mag: w ? w.ammoInMagazine : null, reserve: w ? getReserveAmmo(p) : null,
      alive: p.alive, dep: p.deployment, fov: BASE_FOV, ar: p.armor, reloading: w ? w.reloadSeconds > 0 : false,
      kills: p.kills, slot: p.inventory.activeWeaponSlot },
    actors, events, done: reason !== null, reason,
    extra: { map_id: state.mapId, map_seed: state.mapSeed, alive_count: alive, stats: e.stats,
      safe_zone: { cx: state.safeZone.center.x, cz: state.safeZone.center.z, r: state.safeZone.radius,
        status: state.safeZone.status, dps: state.safeZone.damagePerSecond, stage: state.safeZone.stageIndex },
      prelude: e.prelude, ufa_render: true,
      loot: Object.values(state.groundLoot).filter((l) => l.available &&
        Math.hypot(l.position.x - p.position.x, l.position.z - p.position.z) < 40)
        .slice(0, 20).map((l) => ({ id: l.id, item: l.itemId, p: [l.position.x, l.position.y, l.position.z] })) },
  };
}

const port = Number(process.argv[2]);
const server = net.createServer((sock) => {
  sock.setNoDelay(true);
  let buf = "";
  sock.on("data", (d) => {
    buf += d.toString("utf8");
    let i: number;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i);
      buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      let reply: any;
      try {
        const m = JSON.parse(line);
        if (m.cmd === "reset") reply = { ok: true, obs: reset(m.seed, m.config || {}) };
        else if (m.cmd === "step") reply = { ok: true, obs: step(m.action) };
        else if (m.cmd === "quit") { sock.end(JSON.stringify({ ok: true }) + "\n"); setTimeout(() => process.exit(0), 50); return; }
        else reply = { ok: false, error: "unknown cmd" };
      } catch (err: any) {
        reply = { ok: false, error: String((err && err.stack) || err) };
      }
      sock.write(JSON.stringify(reply) + "\n");
    }
  });
  sock.on("close", () => process.exit(0));
});
server.listen(port, "127.0.0.1", () => console.log("ufa-last-line listening " + port));
