/**
 * UFA in-engine hook for IRONSIGHT (T1). Copied by apply_hook.py into the WORKING
 * COPY as src/ufa_hook.ts and called from main.ts right after installSoak(engine).
 * The pristine clone is never touched.
 *
 * It exposes window.__ufa. Stepping uses the engine's own sim-only path
 * (`engine.stepSimOnly`, the path tools/soak.mjs uses): 8 fixed ticks at 1/60 s per
 * control step, so exactly 133.3 ms of game time. Input goes through the game's
 * own scripted intent seam (`InputService.setScripted`), so the local player runs
 * the same locomotion, fire control and ballistics as every bot.
 */
import * as THREE from 'three';
import { Btn, LAYER_SOLID, MatchPhase, Sim, Team, BotBehaviour, MoveMode, Stance } from '@/engine/types';
import type { IronEngine } from '@/engine/engine';

const TICKS_PER_STEP = 8;
const SETTLE_TICKS = 4;

type Ev = { type: string; tick: number; source: unknown; target: unknown; amount: number | null; detail: unknown };

export function installUfa(engine: IronEngine): void {
  const s = engine.services;
  const local = (): number => s.player.localEntity as number;
  const eyeA = new THREE.Vector3();
  const eyeB = new THREE.Vector3();

  let events: Ev[] = [];
  let tick0 = 0;
  let lastReserve: number | null = null;
  let ended = false;

  // Entity ids carry a generation that never rewinds, so the contract id is the
  // order of first appearance in the episode. Stable across same-seed episodes.
  const ids = new Map<number, number>();
  const idOf = (e: number): number => {
    let i = ids.get(e);
    if (i === undefined) {
      i = ids.size + 1;
      ids.set(e, i);
    }
    return i;
  };

  const rel = (): number => engine.clock.tick - tick0;
  const push = (type: string, source: unknown, target: unknown, amount: number | null, detail: unknown): void => {
    events.push({ type, tick: rel(), source, target, amount, detail });
  };
  const nameOf = (e: unknown): string => s.mode.nameOf(e as never);

  s.events.on('weapon.fired', (e) => {
    if ((e.shooter as number) === local()) push('weapon_fired', 'player', null, null, { weapon: e.weapon, ammo_left: e.ammoLeft });
  });
  // Event honesty: a hit on the agent's own team, self damage and damage with no
  // attacker (hazards, world) are never credited to the agent as a hit or kill.
  const teamOfEnt = (e: number): number | null => {
    const st = s.player.stateOf(e as never);
    return st ? (st.team as number) : null;
  };
  const isFriendly = (victim: number): boolean => {
    const vt = teamOfEnt(victim);
    return vt !== null && vt === (s.player.state.team as number);
  };
  const srcOf = (a: number): string | number => {
    if (a === local()) return 'player';
    if (!a || teamOfEnt(a) === null) return 'environment';
    return isFriendly(a) ? `ally:${idOf(a)}` : idOf(a);
  };
  s.events.on('damage.applied', (e) => {
    const a = e.attacker as number;
    const t = e.target as number;
    const me = local();
    const d = { weapon: e.weapon, zone: e.zone, kind: e.kind };
    if (a === me && t !== me) {
      if (isFriendly(t)) {
        push('hit', 'friendly_fire', idOf(t), e.amount, { ...d, friendly_fire: true });
        push('damage_dealt', 'friendly_fire', idOf(t), e.amount, { ...d, friendly_fire: true });
      } else {
        push('hit', 'player', idOf(t), e.amount, d);
        push('damage_dealt', 'player', idOf(t), e.amount, d);
      }
    }
    if (t === me) {
      const dd = a === me ? { ...d, self_damage: true } : !a || teamOfEnt(a) === null ? { ...d, hazard: true } : isFriendly(a) ? { ...d, friendly_fire: true } : d;
      push('damage_taken', srcOf(a), 'player', e.amount, dd);
    }
  });
  s.events.on('entity.killed', (e) => {
    const me = local();
    const k = e.killer as number;
    const v = e.victim as number;
    if (k === me && v !== me) {
      if (isFriendly(v)) push('kill', 'friendly_fire', idOf(v), null, { weapon: e.weapon, headshot: e.headshot, victim: nameOf(e.victim), friendly_fire: true });
      else push('kill', 'player', idOf(v), null, { weapon: e.weapon, headshot: e.headshot, victim: nameOf(e.victim) });
    }
    if (v === me) {
      const dd = k === me ? { self_damage: true } : !k || teamOfEnt(k) === null ? { hazard: true } : isFriendly(k) ? { friendly_fire: true } : {};
      push('death', srcOf(k), 'player', null, { weapon: e.weapon, headshot: e.headshot, ...dd });
    }
  });
  s.events.on('entity.spawned', (e) => {
    if ((e.entity as number) === local()) push('respawn', null, 'player', null, null);
  });
  s.events.on('objective.captured', (e) => push('objective', Team[e.team], e.point, null, { kind: 'captured' }));
  s.events.on('objective.neutralised', (e) => push('objective', Team[e.from], e.point, null, { kind: 'neutralised' }));
  s.events.on('match.phase', (e) => {
    if (e.phase === MatchPhase.Live) push('round_start', null, null, null, { phase: 'live' });
  });
  s.events.on('match.end', (e) => {
    ended = true;
    push('round_end', null, null, null, { winner: e.winner === null ? null : Team[e.winner], tickets: e.tickets });
  });

  const scripted = {
    moveX: 0, moveZ: 0, lookYaw: 0, lookPitch: 0, buttons: 0, weaponSlot: -1, aimAt: null as null,
  };

  function vec(v: THREE.Vector3): number[] {
    return [v.x, v.y, v.z];
  }

  function snapshot(): Record<string, unknown> {
    const ps = s.player.state;
    const me = local();
    const w = s.weapons.stateOf(me as never);
    if (w) {
      // Derived: the only thing that raises the reserve is a resupply crate.
      if (lastReserve !== null && w.reserve > lastReserve) push('pickup', 'player', 'ammo', w.reserve - lastReserve, { derived: true });
      lastReserve = w.reserve;
    }
    eyeA.copy(ps.position);
    eyeA.y += ps.eyeHeight;
    const actors: Record<string, unknown>[] = [];
    const physOk = s.physics.ready;
    for (const b of s.ai.bots) {
      const st = s.player.stateOf(b.entity);
      const alive = st ? st.alive : b.health > 0;
      let vis: number | null = null;
      if (physOk && st && alive && ps.alive) {
        eyeB.copy(st.position);
        eyeB.y += st.eyeHeight;
        vis = s.physics.visibility(eyeA, eyeB, LAYER_SOLID);
      }
      // Torso centre of the zone stack: ai/hitbox.ts centres the Torso zone at 0.755 of the
      // capsule height for the bot's CURRENT stance (stand 1.8, crouch 1.28, prone 0.63).
      const cfg = s.player.configOf(b.entity as never);
      const capH = !cfg ? null : st && st.stance === Stance.Prone ? cfg.proneHeight : st && st.stance === Stance.Crouch ? cfg.crouchHeight : cfg.standHeight;
      actors.push({
        aim_height: capH === null ? null : 0.755 * capH, stance: st ? Stance[st.stance] : null,
        id: idOf(b.entity as number), entity: b.entity as number, name: b.name, team: b.team, pos: vec(b.position as THREE.Vector3),
        hp: b.health, alive, hostile: b.team !== ps.team, vis,
        behaviour: BotBehaviour[b.behaviour], squad: b.squad,
        target: (b.target as number) === 0 ? null : (b.target as number) === me ? 'player' : idOf(b.target as number),
        forward: vec(b.forward as THREE.Vector3), downed: st ? !!st.downed : false,
      });
    }
    const m = s.mode.state;
    const out = events;
    events = [];
    return {
      tick: rel(),
      simTime: engine.clock.simTime - tick0 * Sim.TICK_DT,
      player: {
        pos: vec(ps.position as THREE.Vector3), vel: vec(ps.velocity as THREE.Vector3),
        yaw: ps.yaw, pitch: ps.pitch, hp: ps.health, alive: ps.alive, downed: !!ps.downed,
        team: ps.team, stance: Stance[ps.stance], grounded: ps.grounded,
        move: ps.move === undefined ? null : MoveMode[ps.move], stamina: ps.stamina,
        suppression: ps.suppression, eye: ps.eyeHeight,
      },
      weapon: w ? { def: w.def, ammo: w.ammo, reserve: w.reserve, reloading: w.reloading, heat: w.heat } : null,
      fov: s.camera.state.fovDeg, aspect: s.camera.state.aspect,
      actors, events: out,
      match: {
        phase: MatchPhase[m.phase], time: m.timeRemaining, tickets: [m.tickets[Team.Coalition], m.tickets[Team.Insurgent]],
        winner: m.winner === null ? null : Team[m.winner],
        points: m.points.map((p) => ({ id: p.id, owner: Team[p.owner], progress: p.progress, contested: p.contested })),
        score: m.localScore,
      },
      ended,
    };
  }

  (globalThis as Record<string, unknown>).__ufa = {
    reset(seed: number): Record<string, unknown> {
      engine.driver.setLoopSuspended(true);
      // The chain runs twice with a short settle between. The ground snap of the first
      // ticks depends on where the capsule was before the teleport, so a single pass
      // lands 0.2 m differently after a long episode. The second pass always starts
      // from the spawn itself.
      for (let pass = 0; pass < 2; pass++) {
        s.input.setScripted(null);
        engine.clock.tick = 0; // nothing is rendered, so no shader sees the rewind
        engine.driver.context.seed(seed);
        engine.driver.context.setOverlays({ viewmodel: true, hud: true });
        engine.driver.context.setPlayerState('idle');
        scripted.moveX = scripted.moveZ = scripted.lookYaw = scripted.lookPitch = scripted.buttons = 0;
        s.input.setScripted(scripted);
        // Drain the input service's remembered buttons, or the first tick's pressed and
        // released edges depend on the last action of the previous episode.
        engine.input.tickInput(1);
        // Rapier's query structures only catch up with a teleport on a physics step.
        for (let i = 0; i < SETTLE_TICKS; i++) engine.stepSimOnly(Sim.TICK_DT);
        s.fx.clear();
      }
      tick0 = engine.clock.tick;
      events = [];
      lastReserve = null;
      ended = false;
      ids.clear();
      push('round_start', null, null, null, { seed });
      return snapshot();
    },
    step(a: { moveX: number; moveZ: number; dyaw: number; dpitch: number; fire: number; crouch: number; jump: number; reload: number; use: number }): Record<string, unknown> {
      const dy = (a.dyaw * Math.PI / 180) / TICKS_PER_STEP;
      const dp = (a.dpitch * Math.PI / 180) / TICKS_PER_STEP;
      const held = (a.fire ? Btn.Fire : 0) | (a.crouch ? Btn.Crouch : 0);
      const edge = (a.jump ? Btn.Jump : 0) | (a.reload ? Btn.Reload : 0) | (a.use ? Btn.Use : 0);
      scripted.moveX = a.moveX;
      scripted.moveZ = a.moveZ;
      scripted.lookYaw = dy;
      scripted.lookPitch = dp;
      for (let i = 0; i < TICKS_PER_STEP; i++) {
        scripted.buttons = i === 0 ? held | edge : held;
        engine.stepSimOnly(Sim.TICK_DT);
      }
      // Nothing renders here, and the render stage is what drains the FX bus.
      s.fx.clear();
      return snapshot();
    },
    /** Render frames with no tick, for a screenshot. dt 0 adds nothing to the accumulator. */
    async render(): Promise<void> {
      for (let i = 0; i < 4; i++) engine.stepFrame(0);
      await engine.driver.flush();
    },
  };
}
