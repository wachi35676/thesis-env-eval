// FAKE for tests. Not the game.
export class BattleRoyaleMode {
  public constructor(..._args: any[]) {}
}
function actor(id: string, kind: string): any {
  return { id, kind, position: { x: 0, y: 1.76, z: 0 }, velocity: { x: 0, y: 0, z: 0 }, health: 100, maxHealth: 100,
    armor: 0, alive: true, deployment: "aircraft", yaw: 0.5, pitch: 0, kills: 0,
    inventory: { activeWeaponSlot: 0, weaponSlots: [null, null], backpack: [] } };
}
export function createBattleRoyaleState(playerId: string, _x: any, _rng: any, opts: any): any {
  return { phase: "ready", elapsedSeconds: 0, mapId: opts?.mapId ?? "island", mapSeed: 7, result: null,
    groundLoot: {}, actors: { [playerId]: actor(playerId, "human"), bot1: actor("bot1", "bot") },
    safeZone: { center: { x: 0, y: 0, z: 0 }, radius: 1000, status: "waiting", damagePerSecond: 0, stageIndex: 0 } };
}
