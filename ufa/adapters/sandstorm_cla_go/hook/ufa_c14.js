/* UFA contract 1.4 extension for Sandstorm / Cla-Go (uid R49872). Not part of the game, and not
   written into any served copy: the adapter evaluates it in the page over CDP after the boot, ONLY
   when its fix group contract_1_4 is on (ufa/adapters/sandstorm_cla_go/c14.py). With the group off it
   is never loaded, so ufa_hook.js, ufa_init.js and every served copy stay byte identical.

   It wraps (never replaces the logic of) __ufa.step, __ufa.reset, window.__ufaRunFrame and
   Game.prototype.buy, and only:
   (1) zoom, the step's held zoom bit: before each frame, when the held weapon is the game's own scoped
       weapon (def.scope) and no reload or post-shot rezoom is pending, presses the game's own
       secondary attack (Input.mPressed[2], the shipped right mouse) until the game's own P.scoped is 1
       (zoom held) or 0 (zoom released). The game cycles scoped 0 -> 1 -> 2 -> 0 per press, so a release
       from 1 passes 2 for one frame. Nothing is pressed for any other weapon (the knife's secondary is
       a heavy attack and a grenade's secondary changes the throw), so on those zoom does nothing.
   (2) drop, the step's drop bit: adds the game's own drop key (KeyG, game.js line 672) to
       Input.pressed for the step, as the hook adds KeyR for reload.
   (3) records the agent's purchases through the game's own Game.buy (item id, and the money the game
       took, read before and after the call).
   (4) adds a read-only "c14" block to each state: on ground, the bomb carrier, the map's own site and
       buy zone boxes, the held weapon's scope flag and the game's scoped level, and the purchases.
   No game rule is changed, no random number is drawn and no clock is read. */
(function(){
  if(window.__ufaC14) return 'already';
  const U=window.__ufa, origStep=U.step, origReset=U.reset, runFrame=window.__ufaRunFrame;
  const G=()=>Engine.game;
  const idx=a=>{ const g=G(); if(!g||!a) return null; if(a===g.player) return 'self'; return g.actors.indexOf(a); };
  let zoomWant=0, buys=[], zoomPresses=0;
  window.__ufaRunFrame=function(now){
    const g=G();
    if(g&&!g.over&&!HUD.buyOpen){ const P=g.player;
      if(P&&P.alive&&P.def&&P.def.scope&&!P.reloading&&!P.rezoom){
        const want=zoomWant?1:0;
        if((P.scoped|0)!==want){ Input.mPressed[2]=true; zoomPresses++; } } }
    return runFrame(now); };
  const _buy=Game.prototype.buy;
  Game.prototype.buy=function(a,id,ui){
    const me=!!(a&&a===this.player), m0=me?a.money:null;
    const r=_buy.apply(this,arguments);
    if(me&&r) buys.push({item:String(id), price:(typeof m0==='number'&&typeof a.money==='number')?(m0-a.money):null});
    return r; };
  function box(id,kind,name,z){ return {id,kind,name,min:[z.min[0],z.min[1]],max:[z.max[0],z.max[1]]}; }
  function c14(){
    const g=G(), P=g.player, md=g.mode, B=md.bomb||null, M=g.map, regs=[];
    if(M&&M.sites) for(const k of Object.keys(M.sites)){ const s=M.sites[k];
      const r=box('site_'+k,'objective','bomb site '+k,s); r.center=s.center?[s.center.x,s.center.y,s.center.z]:null; regs.push(r); }
    if(M&&M.buyZones) for(const k of Object.keys(M.buyZones)) regs.push(box('buy_'+k,'buy','buy zone '+k,M.buyZones[k]));
    const out={onGround:!!P.onGround, scopeWeapon:!!(P.def&&P.def.scope), scoped:P.scoped|0,
      bombCarrier:B?idx(B.carrier):null, regions:regs, buys:buys, zoomPresses:zoomPresses};
    buys=[]; zoomPresses=0; return out; }
  U.reset=function(o){ zoomWant=0; buys=[]; zoomPresses=0; const s=origReset.apply(this,arguments); s.c14=c14(); return s; };
  U.step=function(a){ a=a||{}; zoomWant=a.zoom?1:0;
    if(a.drop){ const g=G(); if(g&&!g.over) Input.pressed.add('KeyG'); }
    const s=origStep.apply(this,arguments); s.c14=c14(); return s; };
  window.__ufaC14=true;
  return 'installed';
})()
