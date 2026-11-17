/* UFA contract 1.4 extension for Astra Floor (uid R15350). Not part of the game, and not written into
   any served copy or any file under the shared work folder: the adapter evaluates it in the page over
   CDP after the boot, ONLY when its fix group contract_1_4 is on (ufa/adapters/astra_floor/c14.py), once
   per page load, after window.__ufa is ready and before __ufa.reset. With the group off it is never
   loaded, so ufa_hook.js and every page stay byte identical.

   It wraps (never replaces the logic of) the game instance's own buy(id) (lib/game.ts:2009) and
   __ufa.reset and __ufa.step, and only records the agent's purchases. The game's buy() returns nothing
   whether it sells or refuses, so a sale is taken from the game's own success path: buy() calls
   this.message('SUPPLIES RECEIVED') only after it has taken the price (lib/game.ts:2041 and 2088), and
   every refusal returns before that (2010 and 2024-2040). The message method is wrapped for the
   duration of the buy call only and put back as it was. The price is the money the game took inside
   that call (state.cash before minus after). A cash change outside a buy call is never read.

   The game is single player, so every buy is the agent's; the only caller is the hook's shop step
   (ufa_hook.js advanceMenus, the launch key buy list). Each reset and step state gets a read-only
   "c14" block {buys: [{item, price}]}, drained when it is returned.
   No game rule is changed, no random number is drawn and no clock is read. */
(function(){
  if(window.__ufaC14) return 'already';
  var g=window.__UFA_GAME__, U=window.__ufa;
  if(!g||!U||!U.ready) return 'not_ready';
  var buys=[], origStep=U.step, origReset=U.reset, origBuy=g.buy;
  var has=Object.prototype.hasOwnProperty;
  g.buy=function(id){
    var self=this, ok=false, c0=self.state?self.state.cash:null;
    var own=has.call(self,'message'), m=self.message;
    self.message=function(text){ if(text==='SUPPLIES RECEIVED') ok=true; return m.apply(this,arguments); };
    var r;
    try{ r=origBuy.apply(self,arguments); }
    finally{ if(own) self.message=m; else delete self.message; }
    if(ok){ var c1=self.state?self.state.cash:null;
      buys.push({item:String(id), price:(typeof c0==='number'&&typeof c1==='number')?(c0-c1):null}); }
    return r; };
  function block(){ var o={buys:buys}; buys=[]; return o; }
  U.reset=function(){ buys=[]; var s=origReset.apply(this,arguments); s.c14=block(); return s; };
  U.step=function(){ var s=origStep.apply(this,arguments); s.c14=block(); return s; };
  window.__ufaC14=true;
  return 'installed';
})()
