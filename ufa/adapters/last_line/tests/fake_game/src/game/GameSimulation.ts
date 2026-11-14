// FAKE for tests. Not the game. A scripted simulation driven by the UFA_FAKE scenario:
//   player_land  tick at which the player becomes grounded
//   bot_land     tick at which the bot becomes grounded (all grounded: phase goes to combat)
//   weapon_after moving player ticks before a weapon is picked up (absent: never)
//   ammo_after   further moving ticks before reserve ammunition is picked up (absent: never)
//   attack_at    moving tick at which bot1 damages the player once (absent: never)
//   die_resets   the first N resets kill the player in the air
//   wander_peak  when set, x walks out to wander_peak and back, one unit per moving tick
// Every grounded player tick is traced, with the command the harness sent.
import * as fs from "node:fs";
const SC: any = JSON.parse(process.env.UFA_FAKE || "{}");
const TRACE = process.env.UFA_FAKE_TRACE || "";
let resets = 0;

export class GameSimulation {
  private events: any[] = [];
  private t = 0;
  private moving = 0;
  private ammoTaken = false;
  private attacked = false;
  private readonly resetIndex: number;

  public constructor(public readonly state: any, _mode: any, _weapons: any, _layout?: any) {
    this.resetIndex = resets++;
  }

  public start(): void {
    this.state.phase = "flight";
    for (const a of Object.values(this.state.actors) as any[]) a.deployment = "aircraft";
    this.events.push({ type: "phase-changed", phase: "flight" });
  }

  public step(dt: number, commands: Map<string, any>, _world: any, _botIds?: any): void {
    const st = this.state;
    if (st.phase === "ready" || st.phase === "finished") return;
    st.elapsedSeconds += dt;
    this.t++;
    const p = st.actors.player;
    const b = st.actors.bot1;
    if (st.phase === "flight") {
      if (p.alive && p.deployment === "aircraft" && this.t >= 2) p.deployment = "parachuting";
      if (b.deployment === "aircraft" && this.t >= 2) b.deployment = "parachuting";
      if ((SC.die_resets ?? 0) > this.resetIndex && p.alive && this.t === (SC.player_land ?? 10) - 1) {
        p.alive = false;
        p.health = 0;
        this.events.push({ type: "actor-died", actorId: "player", sourceId: "bot1", weaponId: "rifle" });
      }
    }
    const c = commands.get("player");
    if (c && p.alive && p.deployment === "grounded") {
      const isMoving = c.move.x !== 0 || c.move.z !== 0;
      if (TRACE) {
        fs.appendFileSync(TRACE, JSON.stringify({ reset: this.resetIndex, t: this.t, phase: st.phase, moving: isMoving,
          fire: !!c.fire, grenade: c.throwGrenade !== null && c.throwGrenade !== undefined,
          interact: !!c.interact, x: p.position.x }) + "\n");
      }
      if (isMoving) {
        this.moving++;
        if (SC.wander_peak != null) {
          const m = this.moving;
          p.position.x = Math.max(0, m <= SC.wander_peak ? m : 2 * SC.wander_peak - m);
        }
      }
      const w = p.inventory.weaponSlots[p.inventory.activeWeaponSlot];
      if (isMoving && !w && SC.weapon_after != null && this.moving >= SC.weapon_after) {
        p.inventory.weaponSlots[0] = { weaponId: "rifle", ammoInMagazine: 30, reloadSeconds: 0 };
        this.events.push({ type: "item-picked", actorId: "player", lootId: "loot1", itemId: "weapon.rifle", quantity: 1 });
      }
      if (isMoving && w && !this.ammoTaken && SC.ammo_after != null && SC.weapon_after != null &&
          this.moving >= SC.weapon_after + SC.ammo_after) {
        this.ammoTaken = true;
        p.inventory.backpack.push({ itemId: "ammo.rifle", quantity: 60 });
        this.events.push({ type: "item-picked", actorId: "player", lootId: "loot2", itemId: "ammo.rifle", quantity: 60 });
      }
      if (c.fire && w && w.ammoInMagazine > 0) {
        w.ammoInMagazine--;
        p.kills++;
        this.events.push({ type: "shot-fired", actorId: "player", weaponId: "rifle" });
      }
      if (c.throwGrenade !== null && c.throwGrenade !== undefined) p.kills += 100;
      if (SC.attack_at != null && !this.attacked && this.moving === SC.attack_at) {
        this.attacked = true;
        p.health -= 10;
        this.events.push({ type: "actor-damaged", actorId: "player", sourceId: "bot1", damage: 10 });
      }
    }
    // landing is applied after the tick's commands, so the landing tick's command is the glide command
    if (st.phase === "flight") {
      if (p.alive && p.deployment === "parachuting" && this.t >= (SC.player_land ?? 10)) p.deployment = "grounded";
      if (b.deployment === "parachuting" && this.t >= (SC.bot_land ?? 100)) b.deployment = "grounded";
    }
    if (st.phase === "flight" && (Object.values(st.actors) as any[]).every((a) => !a.alive || a.deployment === "grounded")) {
      st.phase = "combat";
      this.events.push({ type: "phase-changed", phase: "combat" });
    }
  }

  public drainEvents(): any[] {
    const e = this.events;
    this.events = [];
    return e;
  }
}
