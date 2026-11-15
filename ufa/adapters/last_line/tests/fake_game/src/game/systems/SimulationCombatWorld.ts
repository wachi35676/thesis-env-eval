// FAKE for tests. Not the game.
export class SimulationCombatWorld {
  public constructor(_state: any, _flag: boolean, _layout: any) {}
  public hasLineOfSight(_a: string, _b: string): boolean { return true; }
}
