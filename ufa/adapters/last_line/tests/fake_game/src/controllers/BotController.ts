// FAKE for tests. Not the game. A grounded player is walked forward with interact held. It asks
// for the trigger whenever it is armed and for a grenade every 7th call, so the tests can check
// that the full loot prelude masks both. Bots stand still.
import { createIdleCommand } from "../game/commands/ActorCommand";
let calls = 0;
export class BotController {
  public constructor(..._args: any[]) {}
  public update(actor: any, _state: any, _world: any, _dt: number, _playerId: string, _living?: number): any {
    const c = createIdleCommand();
    if (actor.id !== "player" || actor.deployment !== "grounded") return c;
    calls++;
    c.move = { x: 1, y: 0, z: 0 };
    c.interact = true;
    c.sprint = true;
    const armed = actor.inventory.weaponSlots[actor.inventory.activeWeaponSlot] != null;
    c.fire = armed;
    if (armed && calls % 7 === 0) c.throwGrenade = "throw";
    return c;
  }
}
