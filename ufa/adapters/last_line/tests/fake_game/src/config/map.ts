// FAKE for tests. Not the game.
export type MapLayout = any;
export function createMapLayout(_mapId: any, _seed?: any): MapLayout {
  return { fake: true };
}
