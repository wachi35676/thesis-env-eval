// FAKE for tests. Not the game.
import { WEAPONS } from "../../config/weapons";
export type EntityId = string;
export type GameEvent = any;
export type MatchState = any;
export function getActiveWeapon(actor: any): any {
  return actor.inventory.weaponSlots[actor.inventory.activeWeaponSlot] ?? null;
}
export function getReserveAmmo(actor: any): number {
  const w = getActiveWeapon(actor);
  const id = w ? WEAPONS[w.weaponId]?.ammoItemId : undefined;
  if (!id) return 0;
  return actor.inventory.backpack.filter((s: any) => s.itemId === id).reduce((a: number, s: any) => a + s.quantity, 0);
}
