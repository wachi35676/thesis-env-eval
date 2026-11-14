/* Opt in full loot prelude for Last Line (uid R49685), handicap fix of 2026-11-15.
   Pure decision rules with no game import, so they can be tested without the game.
   Used only by the generated harness ufa_harness_fullloot.ts, and only when the adapter
   config key prelude_full_loot is true. The census harness ufa_harness.ts never imports it.

   What the shipped game offers every human player: once grounded, a player may walk and
   pick up loot (InventorySystem.processCommand needs only alive and grounded), also while
   the match is still in its flight phase and before the combat phase begins. The game's
   own bots do exactly that with BotController. The census prelude instead held the
   grounded player idle until every actor had landed, and then handed control to the agent
   the moment one weapon was in hand, so the agent began with one magazine and no reserve.

   The rule here: while the match is in its flight phase and the player is grounded, the
   game's own bot logic keeps steering the player, with the trigger and grenade throws
   masked so that no damage or kill is ever dealt before episode tick 0. After the combat
   phase begins, the same bot logic keeps steering until the active weapon has reserve
   ammunition, or the player is attacked by another actor while armed, or 60 s of game
   time have passed (the census limit). While unarmed it always continues, as the census
   prelude did. */

export const FULL_LOOT_VERSION = "2026-11-15.1";

export interface LootState {
  finished: boolean;          // state.phase === "finished"
  alive: boolean;             // the player is alive
  armed: boolean;             // getActiveWeapon(player) is set
  reserve: number;            // getReserveAmmo(player) for the active weapon, 0 when unarmed
  attackedSinceArmed: boolean; // damage from another actor arrived while the player was armed
  ticks: number;              // post combat prelude ticks already run
  capTicks: number;           // SIMULATION_TICK_RATE * 60
}

export type LootVerdict =
  | "continue"
  | "finished"
  | "dead"
  | "time_cap"
  | "unarmed_time_cap"
  | "attacked"
  | "armed_with_reserve";

/** The census rule (ufa_harness.ts, opening loot loop), kept here only so tests can compare. */
export function censusContinue(s: LootState): boolean {
  return !s.finished && s.alive && !s.armed && s.ticks < s.capTicks;
}

/** One evaluation of the full loot rule before a post combat prelude tick. */
export function fullLootVerdict(s: LootState): LootVerdict {
  if (s.finished) return "finished";
  if (!s.alive) return "dead";
  if (s.ticks >= s.capTicks) return s.armed ? "time_cap" : "unarmed_time_cap";
  if (!s.armed) return "continue";
  if (s.attackedSinceArmed) return "attacked";
  if (s.reserve > 0) return "armed_with_reserve";
  return "continue";
}

/** The pilot's command with the trigger and grenade throw removed. Never mutates its input. */
export function maskPilotCommand<T extends { fire: boolean; throwGrenade: unknown }>(cmd: T): T {
  return { ...cmd, fire: false, throwGrenade: null };
}

/** True when the pilot asked for something the mask removes. */
export function wouldAttack(cmd: { fire: boolean; throwGrenade: unknown }): boolean {
  return cmd.fire === true || (cmd.throwGrenade !== null && cmd.throwGrenade !== undefined);
}

/** Whether a prelude event is damage to the player from another actor (not the zone, not itself). */
export function isAttackOnPlayer(g: { type: string; actorId?: unknown; sourceId?: unknown }, player: string): boolean {
  return g.type === "actor-damaged" && g.actorId === player && g.sourceId !== null &&
    g.sourceId !== undefined && g.sourceId !== player;
}
