/* UFA in-engine hook for Ashworth Station (uid R41865). Inserted INSIDE boot(),
   just before the final requestAnimationFrame(frame) of the WORKING COPY, so it
   shares the game's own scope. It wraps (never replaces the logic of) fire,
   damageEnemy, killEnemy, damagePlayer, startWave and SFX.pickup to emit
   authoritative events, drives the game's own input handlers with synthetic
   keyboard and mouse events, and steps the real frame() in lockstep. */
window.__ufa=(function(){
  const FRAME_MS=1000/60, FRAMES_PER_STEP=8;
  let frameN=0; last=0;                 // frame clock origin is 0 on every page load
  let renderOn=false;
  const realRender=renderer.render.bind(renderer);
  renderer.render=function(s,c){ if(renderOn) return realRender(s,c); scene.updateMatrixWorld(); };
  pointerLocked=true;                   // the agent owns the view; resume() accepts this
  const ids=new WeakMap(); let nextId=1;
  const idOf=e=>{ if(!ids.has(e)) ids.set(e,nextId++); return ids.get(e); };
  let ev=[], suspends=0, waveCleared=0;
  const push=(type,source,target,amount,detail)=>ev.push({type,frame:frameN,source,target,amount,detail});

  const _fire=fire;
  fire=function(){ const w=weapons[curWeapon], a0=w.ammo, k=curWeapon; const r=_fire.apply(this,arguments);
    if(w.ammo<a0) push('weapon_fired','self',null,null,{weapon:k}); return r; };
  const _de=damageEnemy;
  damageEnemy=function(e,amount,head,dir){ const live=!e.dead, hp0=e.hp, id=idOf(e);
    const r=_de.apply(this,arguments);
    if(live){ push('hit','self',id,null,{head:!!head,enemy:e.type});
      push('damage_dealt','self',id,Math.min(amount,Math.max(0,hp0)),{raw:amount,head:!!head}); }
    return r; };
  const _ke=killEnemy;
  killEnemy=function(e,head,dir){ const r=_ke.apply(this,arguments);
    push('kill','self',idOf(e),null,{enemy:e.type,head:!!head}); return r; };
  const _dp=damagePlayer;
  damagePlayer=function(amount,from){ const st=gameState, hp0=player.hp;
    let src=null; if(from){ for(const e of enemies){ if(e.pos===from){ src=idOf(e); break; } } }
    const r=_dp.apply(this,arguments);
    if(st==='playing'){ push('damage_taken',src,'self',hp0-player.hp,{raw:amount});
      if(gameState==='over') push('death',src,'self',null,{wave:waveNum}); }
    return r; };
  const _sw=startWave;
  startWave=function(){ const r=_sw.apply(this,arguments);
    push('round_start',null,null,null,{wave:waveNum,final:waveNum>=FINAL_WAVE}); return r; };
  const _pk=SFX.pickup;
  SFX.pickup=function(){ let kind=null;
    for(const p of pickups){ if(Math.hypot(p.m.position.x-player.pos.x,p.m.position.z-player.pos.z)<1.5){ kind=p.med?'med':'ammo'; break; } }
    push('pickup','self',null,null,{kind}); return _pk.apply(this,arguments); };

  const key=(type,code,k)=>window.dispatchEvent(new KeyboardEvent(type,{code:code,key:k,bubbles:true,cancelable:true}));
  const hold=(code,k,want)=>{ if(want&&!keys[k]) key('keydown',code,k); else if(!want&&keys[k]) key('keyup',code,k); };
  const tap=(code,k)=>{ key('keydown',code,k); key('keyup',code,k); };
  const mouse=(type,b)=>{ const t=type==='mousedown'?canvasEl:window;
    t.dispatchEvent(new MouseEvent(type,{button:b,bubbles:true,cancelable:true})); };
  const ORDER=['pistol','smg','shotgun'], DIG={pistol:['Digit1','1'],smg:['Digit2','2'],shotgun:['Digit3','3']};

  const _o=new THREE.Vector3(), _t=new THREE.Vector3(), _d=new THREE.Vector3();
  function los(e){
    camera.getWorldPosition(_o);
    _t.set(e.pos.x,e.pos.y+e.aimY*e.scale,e.pos.z);
    _d.copy(_t).sub(_o); const dist=_d.length(); if(dist<1e-6) return true; _d.divideScalar(dist);
    const far=rc.far; rc.set(_o,_d); rc.far=dist;
    const h=rc.intersectObjects(hitTargets,false); rc.far=far;
    return !(h.length && h[0].distance<dist-0.05);
  }
  function state(){
    const w=weapons[curWeapon];
    const acts=enemies.map(e=>({id:idOf(e),type:e.type,pos:[e.pos.x,e.pos.y,e.pos.z],hp:e.hp,max:e.max,
      dead:!!e.dead,los:e.dead?null:los(e),yaw:e.yaw,state:e.state,
      aimh:e.crawl?HITBOX_CRAWL[1].y*e.scale:null}));   // crawler torso hit sphere centre above pos (index.html HITBOX_CRAWL)
    return {frame:frameN,gameState,
      player:{pos:[player.pos.x,player.pos.y,player.pos.z],y:player.y,vel:[player.vel.x,player.vy,player.vel.z],
        yaw:player.yaw,pitch:player.pitch,hp:player.hp,onGround:player.onGround,fov:camera.fov,aspect:camera.aspect,
        eye:camera.position.y-player.y},
      gameT:elapsedT,
      weapon:curWeapon,fireNeedsRelease:!w.def.auto,ammo:w.ammo,reserve:w.reserve,reloading:w.reloading>0,
      enemies:acts,events:ev,
      wave:{num:waveNum,state:wave.state,queue:wave.queue,t:wave.t},
      score,kills:stats.kills,shots:stats.shots,hits:stats.hits,train:trainState.mode,
      pickups:pickups.map(p=>({kind:p.med?'med':'ammo',pos:[p.m.position.x,p.m.position.y,p.m.position.z]})),
      casual,suspends,waveCleared};
  }
  let prevFire=false;
  let rateYaw=0, ratePitch=0;           // radians per tick, set per step (contract 1.1: a rate, never a snap)
  function runFrames(n){
    for(let i=0;i<n;i++){
      const ws=wave.state;
      if(rateYaw||ratePitch){ player.yaw+=rateYaw; player.pitch=clamp(player.pitch+ratePitch,-1.35,1.35); }
      frameN++; window.__ufaRunFrame(frameN*FRAME_MS);
      if(ws==='fighting'&&wave.state==='intermission'){ waveCleared++; push('round_end',null,null,null,{wave:waveNum}); }
      if(gameState==='won') push('objective','self',null,null,{victory:true,wave:waveNum});
      if(gameState==='suspended'||gameState==='paused'){ suspends++; pointerLocked=true; resume(); }
    }
  }
  return {
    reset(o){ o=o||{};
      if('casual' in o) setDiff(!!o.casual);
      startGame(); pointerLocked=true; prevFire=false;
      ev=[]; push('round_start',null,null,null,{wave:0,reset:true});
      const s=state(); ev=[]; return s; },
    step(a){ ev=[];
      if(gameState==='playing'){
        hold('KeyW','w',a.move===1); hold('KeyS','s',a.move===2);
        hold('KeyA','a',a.move===3); hold('KeyD','d',a.move===4);
        rateYaw=(a.dyaw||0)*Math.PI/180/FRAMES_PER_STEP; ratePitch=(a.dpitch||0)*Math.PI/180/FRAMES_PER_STEP;
        if(a.jump) tap('Space',' ');
        if(a.reload) tap('KeyR','r');
        if(a.next_weapon){ const n=ORDER[(ORDER.indexOf(curWeapon)+1)%ORDER.length]; tap(DIG[n][0],DIG[n][1]); }
        if(a.fire&&!prevFire) mouse('mousedown',0);           // press only on the 0 to 1 edge, as shipped input
        else if(!a.fire&&prevFire) mouse('mouseup',0);        // release on 1 to 0; hold while fire stays 1
        prevFire=!!a.fire;
      }
      runFrames(FRAMES_PER_STEP);
      rateYaw=0; ratePitch=0;
      return state(); },
    render(){ renderOn=true; try{ realRender(scene,camera); } finally { renderOn=false; } return true; },
    state, framesPerStep:FRAMES_PER_STEP, frameMs:FRAME_MS
  };
})();
