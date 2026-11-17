// Offline check of ufa/adapters/sandstorm_cla_go/hook/ufa_c14.js against a fake page (no game).
// The fake reproduces the game's scope cycle (actor.js 459-461: each secondary press cycles
// scoped 0 -> 1 -> 2 -> 0 on a def.scope weapon) and the drop key read (game.js 672).
const fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', '..', 'adapters', 'sandstorm_cla_go', 'hook', 'ufa_c14.js'), 'utf8');
let fails = 0; const ok = (c, m) => { if (!c) { fails++; console.log('FAIL ' + m); } };
function page() {
  const P = { alive: true, def: { scope: true }, scoped: 0, reloading: false, rezoom: 0, onGround: true, money: 800, team: 'CT', dropped: 0 };
  const Input = { mPressed: [false, false, false], pressed: new Set() };
  class Game { buy(a, id) { if (a.money < 650) return false; a.money -= 650; return true; } }
  const g = new Game(); g.player = P; g.actors = [P, { id: 'bot' }]; g.over = false;
  g.mode = { bomb: { carrier: g.actors[1] } };
  g.map = { sites: { A: { min: [24, -42], max: [42, -24], center: { x: 33, y: 1.1, z: -35 } } }, buyZones: { CT: { min: [-12, -44], max: [12, -32] } } };
  const ctx = { Engine: { game: g }, Game, Input, HUD: { buyOpen: false }, window: {} };
  ctx.window.__ufaRunFrame = function () { // one game frame: consume presses like the game does
    if (Input.mPressed[2] && P.def.scope && !P.reloading) P.scoped = (P.scoped + 1) % 3;
    if (Input.pressed.has('KeyG')) P.dropped++;
    Input.mPressed[2] = false; Input.pressed.clear(); };
  ctx.window.__ufa = { step(a) { for (let i = 0; i < 8; i++) ctx.window.__ufaRunFrame(i); return { frame: 1 }; },
                       reset() { return { frame: 0 }; } };
  vm.createContext(ctx); vm.runInContext('var window=this.window;' , ctx);
  ok(vm.runInContext(src, ctx) === 'installed', 'installs');
  ok(vm.runInContext(src, ctx) === 'already', 'idempotent');
  return { ctx, P, g, U: ctx.window.__ufa };
}
let { U, P, g } = page();
let s = U.reset({});
ok(s.c14 && s.c14.regions.length === 2 && s.c14.bombCarrier === 1, 'reset block');
s = U.step({ zoom: 0 }); ok(P.scoped === 0 && s.c14.zoomPresses === 0, 'zoom 0 presses nothing');
s = U.step({ zoom: 1 }); ok(P.scoped === 1, 'zoom 1 latches scoped 1, got ' + P.scoped);
s = U.step({ zoom: 1 }); ok(P.scoped === 1 && s.c14.zoomPresses === 0, 'held zoom stays at 1');
s = U.step({ zoom: 0 }); ok(P.scoped === 0, 'release returns to 0, got ' + P.scoped);
P.def = { scope: false }; s = U.step({ zoom: 1 }); ok(P.scoped === 0 && s.c14.zoomPresses === 0 && !s.c14.scopeWeapon, 'no press without a scoped weapon');
P.def = { scope: true }; P.reloading = true; U.step({ zoom: 1 }); ok(P.scoped === 0, 'no press while reloading'); P.reloading = false;
U.step({ drop: 1 }); ok(P.dropped === 1, 'drop presses G once per step');
U.step({}); ok(P.dropped === 1, 'no drop without the bit');
g.over = true; U.step({ drop: 1 }); ok(P.dropped === 1, 'no drop after the game is over'); g.over = false;
g.buy(P, 'kevlar', true); s = U.step({}); ok(s.c14.buys.length === 1 && s.c14.buys[0].price === 650 && s.c14.buys[0].item === 'kevlar', 'buy recorded with the money taken');
g.buy(g.actors[1] = Object.assign(g.actors[1], { money: 9999 }), 'kevlar', true); s = U.step({}); ok(s.c14.buys.length === 0, 'bot buys not recorded');
console.log(fails ? 'FAILED ' + fails : 'ALL_OK');
process.exit(fails ? 1 : 0);
