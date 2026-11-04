/**
 * UFA bridge for Xo Beta (uid R64399). Tier T1.
 *
 * This file is ADDED to a working copy of the game (tests/ufa/ufa_bridge.ts). No
 * game source file is edited. It builds the game's own headless Match exactly as
 * src/sim/simRunner.ts does (same roster builder, same BotController for the nine
 * opponents, same fixed step) but gives the human roster slot an AgentController
 * in place of the PlayerController, and then advances Match.fixedUpdate in
 * lockstep, 8 ticks of 1/60 s per control step (133.33 ms of game time).
 *
 * Protocol: newline-delimited JSON over 127.0.0.1 TCP. Commands:
 *   {cmd:"reset", seed, map, difficulty}  -> raw state
 *   {cmd:"step", action:{...}}            -> raw state
 *   {cmd:"debug", op, ...}                -> test instruments only (verify_aimer.py)
 *   {cmd:"close"}
 */
import net from 'node:net';
import { ensureWorldReady, loadMap, type MapId } from '../../src/world/index';
import { Match, type ActorController } from '../../src/sim/match';
import { BotController } from '../../src/ai/bot';
import { BOT_PERSONALITIES, SIM, WEAPONS, type Difficulty } from '../../src/core/balance';
import { Rng } from '../../src/core/rng';
import { buildRoster, localHumanRosterEntry } from '../../src/sim/roster';
import { emptyCommand, type InputCommand } from '../../src/sim/input';
import type { Actor } from '../../src/sim/actor';
import { feetYFromBodyCenter } from '../../src/physics/physics';

const TICKS_PER_STEP = 8; // 8 x 1/60 s = 133.33 ms

interface AgentAction {
  move: number; dyaw: number; dpitch: number; fire: number; jump: number;
  crouch: number; reload: number; use: number; next_weapon: number;
}

/** The agent's controller: it only writes InputCommands, like PlayerController. */
class AgentController implements ActorController {
  readonly kind = 'human' as const;
  yaw = 0;
  pitch = 0;
  act: AgentAction | null = null;
  tickInStep = 0;
  autoSprint = false;
  private lastCrouch = false;
  private lastFire = false;
  private slotWanted: number | null = null;
  qa: Partial<InputCommand> | null = null;

  updateCommand(actor: Actor, _dt: number): InputCommand {
    const cmd = emptyCommand();
    const a = this.act;
    const first = this.tickInStep === 0;
    if (a) {
      // Turn: the step's rotation is spread evenly over the 8 ticks.
      this.yaw += (a.dyaw * Math.PI / 180) / TICKS_PER_STEP;
      this.pitch += (a.dpitch * Math.PI / 180) / TICKS_PER_STEP;
      const lim = Math.PI / 2 - 0.02;
      this.pitch = Math.max(-lim, Math.min(lim, this.pitch));
      this.yaw = ((this.yaw + Math.PI) % (Math.PI * 2) + Math.PI * 2) % (Math.PI * 2) - Math.PI;
      // move: 0 none, 1 fwd, 2 back, 3 strafe left, 4 strafe right
      if (a.move === 1) cmd.moveZ = 1;
      else if (a.move === 2) cmd.moveZ = -1;
      else if (a.move === 3) cmd.moveX = -1;
      else if (a.move === 4) cmd.moveX = 1;
      cmd.sprint = this.autoSprint && a.move === 1 && !a.fire; // opt-in diagnostic only; shipped sprint is a held key the contract has no action for
      const crouch = a.crouch === 1;
      cmd.crouchHeld = crouch;
      cmd.crouchPressed = crouch && !this.lastCrouch && first;
      if (first) this.lastCrouch = crouch;
      cmd.fireHeld = a.fire === 1;
      // Press edge only on a 0 to 1 transition, held while fire stays 1, like the shipped input.
      cmd.firePressed = a.fire === 1 && first && !this.lastFire;
      if (first) this.lastFire = a.fire === 1;
      cmd.jumpPressed = a.jump === 1 && first;
      cmd.jumpHeld = a.jump === 1;
      cmd.reloadPressed = a.reload === 1 && first;
      cmd.interactPressed = a.use === 1 && first;
      if (a.next_weapon === 1 && first) {
        this.slotWanted = this.nextSlot(actor);
      }
      if (this.slotWanted !== null && first) {
        cmd.slotRequest = this.slotWanted;
        this.slotWanted = null;
      }
    }
    cmd.yaw = this.yaw;
    cmd.pitch = this.pitch;
    if (this.qa) Object.assign(cmd, this.qa);
    return cmd;
  }

  private nextSlot(actor: Actor): number | null {
    const slots = actor.inv.slots;
    const occ: number[] = [];
    for (let i = 0; i < slots.length; i++) if (slots[i] !== null) occ.push(i);
    if (occ.length === 0) return null;
    const cur = actor.inv.selected;
    const nxt = occ.find((i) => i > cur);
    return nxt !== undefined ? nxt : occ[0]!;
  }
}

interface Ev { type: string; tick: number; source: unknown; target: unknown; amount: number | null; detail: unknown }

class Session {
  match!: Match;
  agent!: Actor;
  ctrl!: AgentController;
  events: Ev[] = [];
  tick = 0;
  mapId: MapId = 'neocity';
  difficulty: Difficulty = 'hard';
  private hitsInStep = 0;
  private explained = 0;
  private lastEff = 0;
  private startedTime = 0;
  private prevPhase = 'transport';
  shotsFired = 0;
  shotsHit = 0;
  damageDealt = 0;
  kills = 0;
  private offs: Array<() => void> = [];

  async reset(seed: number, map: MapId, difficulty: Difficulty, skipDrop = false, loadout: string[] = [], autoSprint = false): Promise<void> {
    this.dispose();
    await ensureWorldReady();
    this.mapId = map;
    this.difficulty = difficulty;
    const loaded = loadMap(map);
    const roster = buildRoster({ mode: 'solo', humans: [localHumanRosterEntry()], seed });
    const match = new Match({ mapDef: loaded.def, seed, difficulty, mode: 'solo', roster });
    match.populateInitialLoot();
    this.ctrl = new AgentController();
    this.ctrl.autoSprint = autoSprint;
    for (const actor of match.actors) {
      if (match.isLocalActor(actor)) {
        const fdx = match.transportTo[0] - match.transportFrom[0];
        const fdz = match.transportTo[1] - match.transportFrom[1];
        const fl = Math.hypot(fdx, fdz) || 1;
        this.ctrl.yaw = Math.atan2(-fdx / fl, -fdz / fl); // same initial look as main.ts
        this.ctrl.pitch = -0.12;
        actor.yaw = this.ctrl.yaw;
        actor.pitch = this.ctrl.pitch;
        match.controllers.set(actor.id, this.ctrl);
        this.agent = actor;
      } else if (actor.personality) {
        match.controllers.set(actor.id,
          new BotController(actor, match, new Rng(match.rng.next() * 0xffffffff), actor.personality, match.difficulty));
      }
    }
    this.match = match;
    this.events = [];
    this.tick = 0;
    this.shotsFired = this.shotsHit = this.damageDealt = this.kills = 0;
    this.lastEff = this.agent.effectiveHealth();
    this.prevPhase = match.phase;
    this.startedTime = match.time;
    this.wire();
    this.preRollSteps = 0;
    if (skipDrop) this.preRoll(seed);
    for (const w of loadout) this.debug({ op: 'give', weapon: w }); // test instrument, off by default
    this.events = [];
    this.tick = 0;
    this.startedTime = match.time;
    this.shotsFired = this.shotsHit = this.damageDealt = this.kills = 0;
    this.lastEff = this.agent.effectiveHealth();
    this.prevPhase = match.phase;
    this.push('round_start', null, null, null, { map, difficulty, seed, pre_roll_steps: this.preRollSteps });
  }

  preRollSteps = 0;

  /**
   * The match starts aboard a transport and the agent must jump, skydive and glide
   * before it can fight. This scripted drop uses only the shipped actions (jump
   * press at the open gate, a second press to deploy the canopy, forward move) and
   * ends at the first grounded on-foot frame. Episode tick and game time are
   * rebased there. The opponents simulate normally meanwhile. skip_drop=false
   * gives the policy the whole drop.
   */
  private preRoll(seed: number): void {
    const a = this.agent;
    // Seeded drop heading, so different seeds land in different places.
    this.ctrl.yaw += (((Math.imul(seed | 0, 2654435761) >>> 8) % 360) - 180) * Math.PI / 180 * 0.5;
    const base: AgentAction = { move: 1, dyaw: 0, dpitch: 0, fire: 0, jump: 0, crouch: 0, reload: 0, use: 0, next_weapon: 0 };
    for (let n = 0; n < 1200 && a.alive && !this.match.finished; n++) {
      const landed = a.deployed && a.body.grounded && a.state !== 'freefall' && a.state !== 'glide';
      if (landed) break;
      const jump = !a.deployed ? (this.match.transportJumpAllowed ? 1 : 0) : (a.state === 'freefall' ? 1 : 0);
      this.step({ ...base, jump });
      this.preRollSteps++;
    }
  }

  private push(type: string, source: unknown, target: unknown, amount: number | null, detail: unknown): void {
    this.events.push({ type, tick: this.tick, source, target, amount, detail });
  }

  private wire(): void {
    const m = this.match;
    const me = this.agent.id;
    const on = <K extends Parameters<typeof m.events.on>[0]>(k: K, fn: Parameters<typeof m.events.on<K>>[1]) => {
      this.offs.push(m.events.on(k, fn as never) as unknown as () => void);
    };
    on('shotFired', (e) => {
      if (e.actorId === me && !e.dry) { this.shotsFired++; this.push('weapon_fired', 'self', null, null, { weapon: e.weaponId }); }
    });
    on('actorHit', (e) => {
      const att = e.attackerId;
      const hostile = att > 0 && m.areHostile(att, e.targetId);
      if (att === me && e.targetId !== me) {
        this.shotsHit++;
        this.damageDealt += e.damage;
        const detail = { region: e.region, headshot: e.headshot, weapon: e.weaponId, shield: e.shieldDamage, hostile, friendly_fire: !hostile };
        this.push('hit', 'self', e.targetId, e.damage, detail);
        this.push('damage_dealt', 'self', e.targetId, e.damage, detail);
      } else if (e.targetId === me) {
        this.explained += e.damage;
        this.push('damage_taken', att > 0 ? att : null, 'self', e.damage,
          { region: e.region, weapon: e.weaponId, self_damage: att === me, hostile });
      }
    });
    on('meleeSwing', (e) => {
      if (e.actorId === me) this.push('weapon_fired', 'self', null, null, { weapon: 'fists', melee: true });
    });
    on('eliminated', (e) => {
      if (e.victimId === me) {
        this.push('death', e.killerId > 0 ? e.killerId : null, 'self', null,
          { storm: e.storm, headshot: e.headshot, weapon: e.weaponId, hazard: e.storm || e.killerId <= 0, placement: e.placement });
      } else if (e.killerId === me) {
        this.kills++;
        this.push('kill', 'self', e.victimId, null, { weapon: e.weaponId, headshot: e.headshot, hostile: m.areHostile(me, e.victimId) });
      }
    });
    on('itemPickedUp', (e) => {
      if (e.actorId === me) this.push('pickup', 'self', e.itemId, null, { kind: e.kind ?? 'item', rare: e.rare ?? false });
    });
    on('chestOpened', (e) => {
      if (e.actorId === me) this.push('objective', 'self', e.chestId, null, { kind: 'chest_opened', tier: e.kind });
    });
    on('transportJumped', (e) => { if (e.actorId === me) this.push('objective', 'self', null, null, { kind: 'left_transport' }); });
    on('stormShrinking', (e) => this.push('objective', null, null, null, { kind: 'storm_shrinking', index: e.index }));
  }

  step(a: AgentAction): void {
    const m = this.match;
    this.ctrl.act = a;
    this.explained = 0;
    const effBefore = this.agent.effectiveHealth();
    for (let i = 0; i < TICKS_PER_STEP; i++) {
      this.ctrl.tickInStep = i;
      if (!(m.finished && m.phase === 'results')) m.fixedUpdate(SIM.fixedDt);
      this.tick++;
    }
    // Damage the hit events did not explain (storm, fall) is a hazard, never an agent kill.
    const lost = effBefore - this.agent.effectiveHealth();
    const resid = lost - this.explained;
    if (resid > 0.5) this.push('damage_taken', null, 'self', resid, { hazard: true, self_damage: false });
    if (m.phase !== this.prevPhase) {
      this.push('objective', null, null, null, { kind: 'phase', phase: m.phase });
      this.prevPhase = m.phase;
    }
    if (m.finished && !this.events.some((e) => e.type === 'round_end')) {
      this.push('round_end', null, null, null, { winner: m.winner?.name ?? null, agent_won: m.winner === this.agent });
    }
  }

  drain(): Ev[] { const e = this.events; this.events = []; return e; }

  state(): Record<string, unknown> {
    const m = this.match;
    const a = this.agent;
    const p = a.body.position;
    const feetY = feetYFromBodyCenter(p.y);
    const eyeY = a.eyeY;
    const aboard = m.phase === 'transport' && !a.deployed;
    const w = a.inv.selectedWeapon;
    const def = w ? WEAPONS[w.weaponId] : null;
    const actors = m.actors.filter((o) => o !== a).map((o) => {
      const op = o.body.position;
      let los: boolean | null = null;
      if (a.alive && o.alive) {
        los = aboard ? false : !m.phys.losBlocked(p.x, eyeY, p.z, op.x, o.eyeY - 0.25, op.z);
      }
      return {
        id: o.id, name: o.name, team: m.teamForActor(o), pos: [op.x, -op.z, feetYFromBodyCenter(op.y)],
        hp: o.alive ? o.health + o.shield : 0, alive: o.alive, hostile: m.areHostile(a, o), los,
        center: [op.x, -op.z, op.y], eye: [op.x, -op.z, o.eyeY], state: o.state, crouched: o.crouched,
      };
    });
    return {
      tick: this.tick, time: m.time - this.startedTime, phase: m.phase, finished: m.finished,
      pos: aboard ? [m.transportPos.x, -m.transportPos.z, m.transportPos.y] : [p.x, -p.z, feetY], vel: [a.body.velocity.x, -a.body.velocity.z, a.body.velocity.y],
      yaw: a.yaw, pitch: a.pitch, eye_h: eyeY - feetY,
      health: a.health, shield: a.shield, alive: a.alive, crouched: a.crouched,
      weapon: w ? w.weaponId : (a.inv.isMeleeSelected ? 'fists' : null),
      ammo: w ? w.ammoInMag : null, mag: def ? def.magSize : null,
      reserve: def ? a.inv.ammo[def.ammoType] : null, reloading: a.wpn.reloadTimer > 0,
      move_state: a.state, deployed: a.deployed, grounded: a.body.grounded,
      slots: a.inv.slots.map((s) => (s ? (s.kind === 'weapon' ? s.weaponId : s.itemId) : null)),
      actors, alive_count: m.aliveCount,
      gate_open: m.transportJumpAllowed,
      map: this.mapId, difficulty: this.difficulty,
      stats: { shots: a.stats.shotsFired, hits: a.stats.shotsHit, dmg: a.stats.damageDealt, kills: a.stats.kills },
      pre_roll_steps: this.preRollSteps, winner: m.winner ? m.winner.name : null, agent_won: m.winner === a,
      placement: a.placement,
      events: this.drain(),
    };
  }

  /** Test instruments for verify_aimer.py only. Not part of the action contract. */
  debug(msg: Record<string, unknown>): Record<string, unknown> {
    const a = this.agent;
    const m = this.match;
    switch (msg.op) {
      case 'invulnerable': a.health = 1e6; a.shield = 1e6; return { ok: true };
      case 'teleport': {
        a.body.teleport(Number(msg.x), Number(msg.y), Number(msg.z));
        return { ok: true };
      }
      case 'aim': this.ctrl.yaw = Number(msg.yaw); this.ctrl.pitch = Number(msg.pitch); return { ok: true };
      case 'give': {
        const id = String(msg.weapon) as keyof typeof WEAPONS;
        const def = WEAPONS[id];
        const item = { kind: 'weapon' as const, weaponId: id, rarity: 'common' as const, ammoInMag: def.magSize };
        const r = a.inv.add(item as never);
        if (r.ok && r.slot !== undefined) a.inv.select(r.slot);
        a.inv.ammo[def.ammoType] = def.reserveMax;
        return { ok: r.ok, slot: r.slot ?? null };
      }
      case 'actor_pose': {
        const t = m.actors.find((o) => o.id === Number(msg.id));
        if (!t) return { ok: false };
        return { ok: true, pos: [t.body.position.x, t.body.position.y, t.body.position.z], hp: t.health + t.shield, alive: t.alive };
      }
      case 'teleport_near': {
        const t = m.actors.find((o) => o.id === Number(msg.id));
        if (!t) return { ok: false };
        const ang = Number(msg.ang ?? 0), d = Number(msg.dist ?? 12);
        a.body.teleport(t.body.position.x + Math.cos(ang) * d, t.body.position.y + 0.05, t.body.position.z + Math.sin(ang) * d);
        a.body.velocity.x = 0; a.body.velocity.y = 0; a.body.velocity.z = 0;
        return { ok: true };
      }
      case 'freeze_bots': {
        for (const o of m.actors) if (o !== a) m.controllers.set(o.id, { updateCommand: (ac: Actor) => { const c = emptyCommand(); c.yaw = ac.yaw; c.pitch = ac.pitch; return c; } });
        return { ok: true };
      }
      case 'sample_rate': return { ok: true, fixed_dt: SIM.fixedDt, ticks_per_step: TICKS_PER_STEP, match_time: m.time };
      default: return { ok: false, error: 'unknown debug op' };
    }
  }

  dispose(): void {
    for (const off of this.offs) { try { off(); } catch { /* ignore */ } }
    this.offs = [];
    const m = this.match as Match | undefined;
    if (m) { try { m.dispose(); } catch { /* ignore */ } }
  }
}

function arg(name: string, def: string): string {
  const hit = process.argv.find((x) => x.startsWith(`--${name}=`));
  return hit ? hit.split('=')[1]! : def;
}

async function main(): Promise<void> {
  const port = parseInt(arg('port', '41440'), 10);
  const sess = new Session();
  let lastActivity = Date.now();
  const server = net.createServer((sock) => {
    sock.setNoDelay(true);
    let buf = '';
    let chain: Promise<void> = Promise.resolve();
    sock.on('data', (d) => {
      lastActivity = Date.now();
      buf += d.toString('utf8');
      let nl: number;
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl);
        buf = buf.slice(nl + 1);
        if (!line.trim()) continue;
        chain = chain.then(async () => {
          let reply: unknown;
          try {
            const msg = JSON.parse(line) as Record<string, unknown>;
            switch (msg.cmd) {
              case 'reset':
                await sess.reset(Number(msg.seed) | 0, String(msg.map ?? 'neocity') as MapId, String(msg.difficulty ?? 'hard') as Difficulty, msg.skip_drop === true, Array.isArray(msg.loadout) ? (msg.loadout as string[]) : [], msg.auto_sprint === true);
                reply = sess.state();
                break;
              case 'step':
                sess.step(msg.action as AgentAction);
                reply = sess.state();
                break;
              case 'debug': reply = sess.debug(msg); break;
              case 'close':
                sock.write(JSON.stringify({ ok: true }) + '\n');
                sess.dispose();
                server.close();
                setTimeout(() => process.exit(0), 100);
                return;
              default: reply = { error: `unknown cmd ${String(msg.cmd)}` };
            }
          } catch (err) {
            reply = { error: String((err as Error)?.stack ?? err) };
          }
          sock.write(JSON.stringify(reply) + '\n');
        });
      }
    });
    sock.on('error', () => undefined);
  });
  server.listen(port, '127.0.0.1', () => console.log(`ufa_bridge listening ${port}`));
  // The adapter owns this process by PID; an idle bridge must not outlive it.
  setInterval(() => { if (Date.now() - lastActivity > 600_000 && server.listening) process.exit(0); }, 30_000).unref();
}

void main();
