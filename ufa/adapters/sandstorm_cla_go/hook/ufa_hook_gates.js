/*E4{*//* GATES VARIANT (rulings E4 and E5 of 2026-11-07). This file is ufa_hook.js plus the
   observation-only records H1 (victim horizontal speed per agent hit, target_hspeed), H2 (line of
   sight onset per actor, __ufaLosT, and contact_s per agent hit), H3 (attacker to victim distance per
   agent kill, att_dist) and W1 (game time of each agent hit, gtime). Every addition is wrapped in
   E4 markers; removing them gives ufa_hook.js byte for byte. It is served only from the separate
   hook-only copy src-gates (apply_hook variant 'gates'), never from the copy the option D
   pre-test trains on. */
/*}E4*//* UFA in-engine hook for Sandstorm / Cla-Go (uid R49872). Inline script placed
   right after js/main.js in the WORKING COPY of index.html, so it shares the
   game's top level lexical bindings (Engine, Input, Game, Actor, ModeComp, HUD,
   Settings, Sound, WEAPONS, ...). It wraps (never replaces the logic of) the
   game's own methods to emit authoritative events, drives the game's own Input
   state with the agent's action, and steps Engine.frame() in lockstep. */
window.__ufa=(function(){
  const FRAME_MS=1000/60, FRAMES_PER_STEP=8;
  let frameN=0, frameBase=0, renderOn=false, armed=false, cfg={endOnDeath:true};
  let lastRound=null, prevFire=false;

  /* GPU submission is skipped during steps (matrices still update on the CPU) */
  const ER=THREE.EffectComposer.prototype.render;
  THREE.EffectComposer.prototype.render=function(){ if(renderOn) return ER.apply(this,arguments); };
  /* audio synthesis and playback are cosmetic: no-op every Sound method */
  for(const k of Object.keys(Sound)) if(typeof Sound[k]==='function') Sound[k]=function(){};

  let ev=[];
  const push=(type,source,target,amount,detail)=>{ if(armed) ev.push({type,frame:frameN-frameBase,source,target,amount,detail}); };
  const G=()=>Engine.game;
  const idx=a=>{ const g=G(); if(!g||!a) return null; if(a===g.player) return 'self'; return g.actors.indexOf(a); };
  const isMe=a=>!!(a&&G()&&a===G().player);

  /* ---------- events from the game's own methods ---------- */
  const _ad=Game.prototype.applyDamage;
  Game.prototype.applyDamage=function(v,att,dmg,group,def,dir,point,wall,melee){
    const hp0=v.hp, alive0=v.alive, ar0=v.armor, hm0=!!v.helmet;
/*E4{*/    /* H1 the victim's horizontal speed at the call (Actor.hspeed, js/actor.js line 62), H2 game time since
       the victim entered the agent's line of sight (record kept in stateRaw), W1 the game time of the call.
       Read only, and only for the agent's own hits. */
    const me4=isMe(att)&&!!v, ths=(me4&&v.hspeed)?v.hspeed():null, gt0=this.time,
          cs=(me4&&v.__ufaLosT!=null)?(this.time-v.__ufaLosT):null;
/*}E4*/    let sdist=null; if(att&&point&&att.eyePos){ const e0=att.eyePos(new THREE.Vector3()); sdist=e0.distanceTo(point); }
    const r=_ad.apply(this,arguments);
    const dealt=Math.max(0,Math.min(hp0,hp0-v.hp));
    if(alive0 && dealt>0){
      const hazard=group==='fall'?'fall':(def&&def.type==='c4'?'c4':null);
      if(isMe(v)){
        push('damage_taken',(att&&att!==v)?idx(att):null,'self',dealt,
             {raw:dmg,group,hazard,self:att===v,team:att?att.team===v.team:false,armor_absorbed:ar0-v.armor});
      } else if(isMe(att)){
        const tm=att.team===v.team;
        push('hit','self',idx(v),null,{group,head:group==='head',team_hit:tm,self:false,weapon:def?def.id:null});
        push('damage_dealt','self',idx(v),dealt,{raw:dmg,group,head:group==='head',team_hit:tm,friendly_fire:tm,wallbang:!!wall,weapon:def?def.id:null,
             melee:!!melee,armor_before:ar0,helmet_before:hm0,hp_before:hp0,armor_after:v.armor,dist:sdist/*E4{*/,target_hspeed:ths,contact_s:cs,gtime:gt0/*}E4*/});
      }
    }
    return r;
  };
  const _k=Game.prototype.kill;
  Game.prototype.kill=function(v,att,def,hs,dir,wall,group){
/*E4{*/    /* H3 attacker to victim distance at the kill call (feet to feet, metres), read before the shipped body */
    const adist=(isMe(att)&&v&&att.pos&&v.pos)?att.pos.distanceTo(v.pos):null;
/*}E4*/    const r=_k.apply(this,arguments);
    if(isMe(v)){
      const hazard=group==='fall'?'fall':(def&&def.type==='c4'?'c4':null);
      push('death',(att&&att!==v)?idx(att):null,'self',null,{hazard,self:att===v||!att,team_kill:!!(att&&att!==v&&att.team===v.team),weapon:def?def.id:null});
    } else if(isMe(att)){
      push('kill','self',idx(v),null,{head:!!hs,wallbang:!!wall,team_kill:att.team===v.team,weapon:def?def.id:null/*E4{*/,att_dist:adist/*}E4*/});
    }
    return r;
  };
  const _fire=Actor.prototype.fire;
  Actor.prototype.fire=function(now){ const mag0=this.weapon?this.weapon.mag:0; const r=_fire.apply(this,arguments);
    if(this.isPlayer && this.weapon && this.weapon.mag<mag0) push('weapon_fired','self',null,null,{weapon:this.weapon.id});
    return r; };
  const _ka=Actor.prototype.knifeAttack;
  Actor.prototype.knifeAttack=function(heavy,combo){ const r=_ka.apply(this,arguments);
    if(this.isPlayer) push('weapon_fired','self',null,null,{weapon:this.weapon.id,melee:true,heavy:!!heavy}); return r; };
  const _take=Game.prototype.take;
  Game.prototype.take=function(a,d,i){ const id=d.inst&&d.inst.id, nid=d.nid, m0=d.inst?d.inst.mag:null, r0=d.inst?d.inst.reserve:null;
    const r=_take.apply(this,arguments);
    if(isMe(a)) push('pickup','self',nid==null?null:nid,null,{item:id,kind:id,item_id:nid==null?null:nid,mag:m0,reserve:r0}); return r; };
  if(typeof ModeComp!=='undefined'){
    const _pb=ModeComp.prototype.plantBomb;
    ModeComp.prototype.plantBomb=function(a,site){ const r=_pb.apply(this,arguments);
      const B=this.bomb; push('objective',isMe(a)?'self':idx(a),null,null,{action:'plant',kind:'plant',site,by_agent:isMe(a),pos3:B?[B.pos.x,B.pos.y,B.pos.z]:null}); return r; };
    const _pu=ModeComp.prototype.pickupBomb;
    ModeComp.prototype.pickupBomb=function(a){ const r=_pu.apply(this,arguments);
      if(isMe(a)) push('pickup','self',null,null,{item:'c4'}); return r; };
    const _er=ModeComp.prototype.endRound;
    ModeComp.prototype.endRound=function(winner,reason){
      const was=this.phase;
      let defuser=null; if(reason==='defuse'&&this.bomb) defuser=this.bomb.defuser;
      const r=_er.apply(this,arguments);
      if(was==='live'){
        const P=this.g.player, win=winner===P.team;
        lastRound={winner,reason,win};
        if(reason==='defuse') push('objective',isMe(defuser)?'self':idx(defuser),null,null,{action:'defuse',kind:'defuse',by_agent:isMe(defuser)});
        if(reason==='bomb') push('objective',null,null,null,{action:'explode',kind:'explode',by_agent:false});
        push('round_end',null,null,null,{winner,reason,win,score:{CT:this.score.CT,T:this.score.T}});
      }
      return r; };
    const _sr=ModeComp.prototype.startRound;
    ModeComp.prototype.startRound=function(){ const r=_sr.apply(this,arguments);
      push('round_start',null,null,null,{round:this.round}); return r; };
  }
  if(typeof ModeTDM!=='undefined'){
    const _sp=ModeTDM.prototype.spawn;
    ModeTDM.prototype.spawn=function(a){ const r=_sp.apply(this,arguments);
      if(armed&&isMe(a)) push('respawn','self',null,null,{mode:'tdm'}); return r; };
    const _fi=ModeTDM.prototype.finish;
    ModeTDM.prototype.finish=function(){ const was=this.phase; const r=_fi.apply(this,arguments);
      if(was==='live'){ const P=this.g.player, sc=this.score; const w=sc.CT===sc.T?null:(sc.CT>sc.T?'CT':'T');
        lastRound={winner:w,reason:'score',win:w===P.team};
        push('round_end',null,null,null,{winner:w,reason:'score',win:w===P.team,score:{CT:sc.CT,T:sc.T}}); }
      return r; };
  }

  /* ---------- input: drive the game's own Input state ---------- */
  const DIG={primary:'Digit1',secondary:'Digit2',knife:'Digit3',nade:'Digit4',c4:'Digit5'};
  const ORDER=['primary','secondary','knife','nade','c4'];
  const setKey=(code,on)=>{ if(on) Input.down.add(code); else Input.down.delete(code); };
  function clearInput(){ Input.down.clear(); Input.pressed.clear(); Input.mouse.fill(false); Input.mPressed.fill(false); Input.mReleased.fill(false); Input.dx=0; Input.dy=0; Input.wheel=0; }
  function slotAvail(P,s){ if(s==='nade') return Object.values(P.inv.nades).some(n=>n>0); return !!P.slotWeapon(s); }
  function nextSlot(P){ const av=ORDER.filter(s=>slotAvail(P,s)); if(!av.length) return null;
    let i=av.indexOf(P.slot); if(i<0) i=0; return av[(i+1)%av.length]; }

  const _rc1=new THREE.Vector3(), _rc2=new THREE.Vector3(), _eye=new THREE.Vector3();
  function stateRaw(){
    const g=G(), P=g.player, md=g.mode, cam=Engine.camera;
    P.eyePos(_eye);
    const actors=g.actors.filter(a=>a!==P).map(a=>{
      let los=null;
      if(a.alive) los=!!(g.visible(_eye,g.aimPoint(a,'head',_rc1))||g.visible(_eye,g.aimPoint(a,'chest',_rc2)));
/*E4{*/      /* H2 line of sight onset per actor at control step resolution, from the same test that fills los.
         One property on actor objects that no shipped code reads. */
      if(los){ if(a.__ufaLosT==null) a.__ufaLosT=g.time; } else a.__ufaLosT=null;
/*}E4*/      return {id:idx(a),name:a.name,team:a.team,pos:[a.pos.x,a.pos.y,a.pos.z],hp:a.hp,alive:!!a.alive,los,yaw:a.yaw,
              weapon:a.weapon?a.weapon.id:null,ducked:!!a.ducked};
    });
    const w=P.weapon, gun=w&&w.def&&w.def.mag!=null&&w.def.type!=='grenade'&&w.def.type!=='c4'&&w.def.type!=='knife';
    const B=md.bomb||null;
    let over=false, reason=null;
    if(g.over){ over=true; reason=lastRound?(lastRound.win?'victory':'defeat'):'time_limit'; }
    else if(md.id==='comp'&&(md.phase==='post'||md.phase==='over')){ over=true; reason=lastRound?(lastRound.win?'victory':'defeat'):'time_limit'; }
    else if(cfg.endOnDeath&&!P.alive){ over=true; reason='death'; }
    return {frame:frameN-frameBase, over, reason,
      player:{pos:[P.pos.x,P.pos.y,P.pos.z],vel:[P.vel.x,P.vel.y,P.vel.z],yaw:P.yaw,pitch:P.pitch,hp:P.hp,armor:P.armor,helmet:!!P.helmet,
        alive:!!P.alive,ducked:!!P.ducked,sliding:!!P.sliding,onGround:!!P.onGround,scoped:P.scoped|0,fov:cam.fov,aspect:cam.aspect,
        eye:P.eyeHeight()+P.stepOffset,team:P.team,money:P.money,planting:!!P.planting,defusing:!!P.defusing,sprinting:!!P.sprinting,
        needsRelease:!(P.def&&P.def.auto),slot:P.slot,hasC4:!!P.inv.c4,hasDefuser:!!P.inv.defuser,reloading:!!P.reloading},
      weapon:w?w.id:null, ammo:gun?w.mag:null, reserve:gun?w.reserve:null,
      actors, events:ev,
      mode:md.id, phase:md.phase||null, round:md.round||null, score:md.score||null,
      timeLeft:(md.timeLeft?md.timeLeft():null), frozen:!!g.frozen,
      inSite:g.map.inSite?g.map.inSite(P.pos):null, inBuyZone:(md.id==='comp')?g.map.inBuyZone(P.team,P.pos):null,
      bomb:B?{planted:!!B.planted,dropped:!!B.dropped,site:B.site||null,timer:B.timer,exploded:!!B.exploded,defused:!!B.defused,
              pos:[B.pos.x,B.pos.y,B.pos.z],carrierIsAgent:B.carrier===P}:null,
      kills:P.kills,deaths:P.deaths,
      items:g.drops.filter(d=>!d.c4).map(d=>({id:d.nid,kind:d.inst.id,pos3:[d.pos.x,d.pos.y,d.pos.z],rest:!!d.rest})),
      canBuy:(md.canBuy?!!md.canBuy(P):null),
      hud:{money:hudText('money'),mag:hudText('mag'),reserve:hudText('reserve'),buyhint:hudShown('buyhint')},
      defuseT:B?B.defuseT:null, defuserIsAgent:!!(B&&B.defuser===P),
      inv:{primary:P.inv.primary?{id:P.inv.primary.id,mag:P.inv.primary.mag,reserve:P.inv.primary.reserve}:null,
           secondary:P.inv.secondary?{id:P.inv.secondary.id,mag:P.inv.secondary.mag,reserve:P.inv.secondary.reserve}:null},
      gtime:g.time};
  }
  function hudText(id){ const el=document.getElementById(id); return el?el.textContent:null; }
  function hudShown(id){ const el=document.getElementById(id); return el?!el.classList.contains('hidden'):null; }
  function runFrames(n,pre,afterFirst){
    for(let i=0;i<n;i++){
      if(pre) pre();
      frameN++; window.__ufaRunFrame(frameN*FRAME_MS);
      if(i===0&&afterFirst) afterFirst();
    }
  }
  function skipFreeze(){
    const g=G(), md=g.mode;
    if(md.id==='comp'&&md.phase==='freeze'){ md.phase='live'; md.t=md.roundTime; g.frozen=false; g.noFire=false; }
  }
  return {
    ready(){ return !!(window.__engine&&Engine.composer&&Engine.final&&$('loading').classList.contains('hidden')&&Engine.forceRun); },
    reset(o){
      o=o||{};
      cfg.endOnDeath=o.end_on_death!==false;
      clearInput(); prevFire=false; armed=false; ev=[]; lastRound=null;
      /* rebase the virtual clock so every episode sees the same float frame times
         (the game's fixed tick accumulator is sensitive to ulp noise in dt) */
      frameN=0; window.__ufaT=0; Engine.last=0;
      window.__ufaSeed(o.seed>>>0);
      Object.assign(Engine.opts,{mode:o.mode||'comp',team:o.team||'CT',diff:o.diff||'normal',size:o.size||5,ff:false});
      Engine.startGame();
      HUD.closeBuy();
      if(o.skip_freeze) skipFreeze();
      frameBase=frameN; armed=true;
      push('round_start',null,null,null,{reset:true,mode:Engine.opts.mode,team:Engine.opts.team});
      const s=stateRaw(); ev=[]; return s; },
    step(a){ ev=[];
      const g=G(), P=g.player;
      let first=null, pre=null;
      if(!g.over){
        if(HUD.buyOpen) HUD.closeBuy();
        setKey('KeyW',a.move===1); setKey('KeyS',a.move===2); setKey('KeyA',a.move===3); setKey('KeyD',a.move===4);
        setKey('KeyC',!!a.crouch);
        setKey('KeyE',!!a.use); if(a.use) Input.pressed.add('KeyE');
        if(a.fire){ Input.mouse[0]=true; if(!prevFire) Input.mPressed[0]=true; } else Input.mouse[0]=false;
        prevFire=!!a.fire;
        if(a.reload) Input.pressed.add('KeyR');
        if(a.next_weapon){ const s=nextSlot(P); if(s) Input.pressed.add(DIG[s]); }
        if(a.jump){ Input.pressed.add('Space'); setKey('Space',true); first=()=>setKey('Space',false); }
        const dy=(a.dyaw||0)*Math.PI/180/FRAMES_PER_STEP, dp=(a.dpitch||0)*Math.PI/180/FRAMES_PER_STEP;
        if((dy||dp)&&P.alive) pre=()=>{ P.yaw=wrapAngle(P.yaw+dy); P.pitch=clamp(P.pitch+dp,-89*DEG,89*DEG); };
      }
      runFrames(FRAMES_PER_STEP,pre,first);
      return stateRaw(); },
    state:stateRaw, skipFreeze, clearInput,
    render(){ renderOn=true; try{ Engine.composer.render(1/60); } finally { renderOn=false; } return true; },
    framesPerStep:FRAMES_PER_STEP, frameMs:FRAME_MS
  };
})();
