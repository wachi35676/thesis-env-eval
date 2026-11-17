// Offline check of ufa/adapters/astra_floor/hook/ufa_c14.js against a fake page (no game).
// The fake Game reproduces the shape of the game's own buy(id) (lib/game.ts:2009-2089): it returns
// nothing, refuses outside the shop or when the cash is short (no message), and on a sale takes the
// price from state.cash and then calls this.message('SUPPLIES RECEIVED') (2041, 2088). The fake
// __ufa.step runs the hook's shop step: buy every item of the buy list (ufa_hook.js advanceMenus).
const fs = require('fs'), vm = require('vm'), path = require('path');
const src = fs.readFileSync(path.join(__dirname, '..', '..', 'adapters', 'astra_floor', 'hook', 'ufa_c14.js'), 'utf8');
let fails = 0; const ok = (c, m) => { if (!c) { fails++; console.log('FAIL ' + m); } };

class Game {
  constructor() { this.state = { mode: 'shop', cash: 500, message: '' }; this.messages = []; }
  message(text) { this.state.message = text; this.messages.push(text); }
  buy(id) {
    if (this.state.mode !== 'shop') return;
    const price = { ammo: 100, armor: 150, rifle: 800 };
    if (!(id in price) || this.state.cash < price[id]) return;
    this.state.cash -= price[id];
    this.message('SUPPLIES RECEIVED');
  }
}

function page() {
  const g = new Game();
  let buyList = [];
  const ctx = { window: {} };
  ctx.window.__UFA_GAME__ = g;
  ctx.window.__ufa = {
    ready: true,
    reset(o) { buyList = (o && o.buy) || []; return { frame: 0 }; },
    step(a) { if (g.state.mode === 'shop') for (const b of buyList) g.buy(b); return { frame: 1 }; },
  };
  vm.createContext(ctx); vm.runInContext('var window=this.window;', ctx);
  return { ctx, g, run: () => vm.runInContext(src, ctx), U: () => ctx.window.__ufa };
}

// not ready: nothing is wrapped
{ const p = page(); p.ctx.window.__ufa.ready = false;
  ok(p.run() === 'not_ready', 'refuses before the hook is ready');
  ok(!Object.prototype.hasOwnProperty.call(p.g, 'buy'), 'buy untouched when not ready'); }

const p = page();
ok(p.run() === 'installed', 'installs');
ok(p.run() === 'already', 'idempotent');
const U = p.U();
let s = U.reset({ buy: ['ammo', 'rifle', 'armor', 'nonsense'] });
ok(s.c14 && Array.isArray(s.c14.buys) && s.c14.buys.length === 0, 'reset block, no buys');
s = U.step({});
// ammo 100 sold (500 -> 400), rifle 800 refused (short), armor 150 sold (400 -> 250), nonsense refused
ok(s.c14.buys.length === 2, 'two sales recorded, got ' + s.c14.buys.length);
ok(s.c14.buys[0].item === 'ammo' && s.c14.buys[0].price === 100, 'ammo with the price the game took');
ok(s.c14.buys[1].item === 'armor' && s.c14.buys[1].price === 150, 'armor with the price the game took');
ok(p.g.state.cash === 250, 'the game rule is unchanged (cash ' + p.g.state.cash + ')');
ok(p.g.messages.length === 2, 'the game still shows its own messages');
ok(!Object.prototype.hasOwnProperty.call(p.g, 'message'), 'message restored to the game method after each call');
s = U.step({});
// cash 250: ammo sold (150 left), rifle refused, armor sold (0 left), nonsense refused
ok(s.c14.buys.length === 2 && s.c14.buys[0].item === 'ammo' && s.c14.buys[1].price === 150 && p.g.state.cash === 0,
   'drained between steps, only the sales of this step');
p.g.state.mode = 'playing'; p.g.state.cash -= 50;  // a cash change outside any buy call
p.g.message('SUPPLIES RECEIVED');                 // the message outside a buy call
s = U.step({}); ok(s.c14.buys.length === 0, 'no buy inferred from a money change or a stray message');
p.g.state.mode = 'shop'; p.g.state.cash = 0;
s = U.step({}); ok(s.c14.buys.length === 0, 'a refused buy records nothing');
// a sale made between two states (here a direct buy call) is reported once, with the next state
p.g.state.cash = 1000; U.reset({ buy: ['ammo'] }); p.g.buy('ammo');
s = U.step({ });
ok(s.c14.buys.length === 2, 'buys since the last state are all reported once');
s = U.reset({ buy: [] }); ok(s.c14.buys.length === 0, 'reset drains the list');
console.log(fails ? 'FAILED ' + fails : 'ALL_OK');
process.exit(fails ? 1 : 0);
