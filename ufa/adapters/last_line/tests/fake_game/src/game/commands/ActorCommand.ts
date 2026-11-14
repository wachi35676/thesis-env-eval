// FAKE for tests. Field list copied from the shipped ActorCommand.ts.
export type ActorCommand = any;
export function createIdleCommand(): ActorCommand {
  return {
    move: { x: 0, y: 0, z: 0 }, aimDirection: { x: 0, y: 0, z: 1 }, fire: false, reload: false,
    sprint: false, jump: false, interact: false, interactLootId: null, interactLootGeneration: null,
    switchWeapon: null, useItem: null, dropItem: null, throwGrenade: null,
  };
}
