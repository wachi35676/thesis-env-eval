/* UFA in-engine hook for Operation Ironhold (uid R00119). Inserted at script
   scope just before the final requestAnimationFrame(frame) of the WORKING COPY,
   so it shares the game's own top level bindings (player, G, WEAPONS, enemies,
   camera, ...). It wraps (never replaces the logic of) fireWeapon, damageEnemy,
   killEnemy, damagePlayer and endGame to emit authoritative events, drives the
   game's own input handlers with synthetic keyboard and mouse events, and steps
   the real frame() in lockstep. */
window.__ufa=(function(){
  const FRAME_MS=1000/60, FRAMES_PER_STEP=8;
  let frameN=0;
  let renderOn=false;
  const realRender=renderer.render.bind(renderer);
  renderer.render=function(s,c){ if(renderOn) return realRender(s,c); scene.updateMatrixWorld(); };
  /* GPU work is skipped during steps: clears and target switches are CPU bound under SwiftShader */
  const realClear=renderer.clear.bind(renderer), realClearDepth=renderer.clearDepth.bind(renderer), realSRT=renderer.setRenderTarget.bind(renderer);
  renderer.clear=function(a,b,c){ if(renderOn) return realClear(a,b,c); };
  renderer.clearDepth=function(){ if(renderOn) return realClearDepth(); };
  renderer.setRenderTarget=function(t){ if(renderOn) return realSRT(t); };
  let ev=[];
  const push=(type,source,target,amount,detail)=>ev.push({type,frame:frameN,source,target,amount,detail});
  const idOf=e=>e.idx;

  const _fw=fireWeapon;
  fireWeapon=function(){ const s0=G.shots, w=WEAPONS[player.weapon].id; const r=_fw.apply(this,arguments);
    if(G.shots>s0) push('weapon_fired','self',null,null,{weapon:w}); return r; };
  const _de=damageEnemy;
  damageEnemy=function(e,dmg,head,dir,point){ const hp0=e.hp, id=idOf(e);
    const r=_de.apply(this,arguments);
    push('hit','self',id,null,{head:!!head});
    push('damage_dealt','self',id,Math.min(dmg,Math.max(0,hp0)),{raw:dmg,head:!!head});
    return r; };
  const _ke=killEnemy;
  killEnemy=function(e,head,dir){ const r=_ke.apply(this,arguments);
    push('kill','self',idOf(e),null,{head:!!head,name:e.name}); return r; };
  const _dp=damagePlayer;
  damagePlayer=function(amount,from){ if(player.dead||G.over) return _dp.apply(this,arguments);
    const hp0=player.hp, ar0=player.armor; let src=null;
    if(from){ for(const e of enemies){ if(e.obj.position===from){ src=idOf(e); break; } } }
    const r=_dp.apply(this,arguments);
    push('damage_taken',src,'self',hp0-player.hp,{raw:amount,armor_absorbed:ar0-player.armor});
    if(player.dead) push('death',src,'self',null,{kills:G.kills});
    return r; };
  const _eg=endGame;
  endGame=function(win){ const was=G.over; const r=_eg.apply(this,arguments);
    if(!was){ push('round_end',null,null,null,{win:!!win,reason:win?'victory':(player.dead?'death':'time_limit')});
      if(win) push('objective','self',null,null,{victory:true,kills:G.kills}); }
    return r; };

  const key=(type,code,k)=>window.dispatchEvent(new KeyboardEvent(type,{code:code,key:k,bubbles:true,cancelable:true}));
  const held={}; let firePrev=false;
  const hold=(code,k,want)=>{ if(want&&!held[code]){ held[code]=1; key('keydown',code,k); } else if(!want&&held[code]){ held[code]=0; key('keyup',code,k); } };
  const tap=(code,k)=>{ key('keydown',code,k); key('keyup',code,k); };
  const mouse=(type,b)=>window.dispatchEvent(new MouseEvent(type,{button:b,bubbles:true,cancelable:true}));
  const DIG=['Digit1','Digit2','Digit3','Digit4'];

  const _rc=new THREE.Raycaster(), _o=new THREE.Vector3(), _t=new THREE.Vector3(), _d=new THREE.Vector3();
  function los(e){
    camera.getWorldPosition(_o);
    _t.set(e.obj.position.x,e.obj.position.y+1.2,e.obj.position.z);
    _d.copy(_t).sub(_o); const dist=_d.length(); if(dist<1e-6) return true; _d.divideScalar(dist);
    _rc.set(_o,_d); _rc.far=dist;
    const h=_rc.intersectObjects(worldSolid,false);
    return !(h.length && h[0].distance<dist-0.05);
  }
  function state(){
    const w=WEAPONS[player.weapon];
    const acts=enemies.map(e=>({id:e.idx,name:e.name,pos:[e.obj.position.x,e.obj.position.y,e.obj.position.z],hp:e.hp,
      dead:!!e.dead,los:e.dead?null:los(e),yaw:e.yaw,state:e.state}));
    return {frame:frameN,
      over:G.over,started:G.started,running:G.running,
      player:{pos:[player.pos.x,player.pos.y,player.pos.z],vel:[player.vel.x,player.vel.y,player.vel.z],
        yaw:player.yaw,pitch:player.pitch,hp:player.hp,armor:player.armor,dead:player.dead,crouch:player.crouch,
        sprint:player.sprint,onGround:player.onGround,ads:player.ads,
        fov:camera.fov,aspect:camera.aspect,eye:camera.position.y-player.pos.y},
      weapon:w.id,ammo:w.mag,reserve:w.res,reloading:player.reloadT>0,
      enemies:acts,events:ev,
      kills:G.kills,headshots:G.headshots,shots:G.shots,hits:G.hits,time:G.time,grace:G.grace,elapsed:G.elapsed};
  }
  function runFrames(n,afterFirst,pre){
    for(let i=0;i<n;i++){
      if(pre) pre();
      frameN++; window.__ufaRunFrame(frameN*FRAME_MS);
      if(i===0&&afterFirst) afterFirst();
    }
  }
  function drawFrame(){
    renderer.setRenderTarget(sceneRT); renderer.clear(true,true,true);
    renderer.render(scene,camera);
    if(G.started){ renderer.clearDepth(); renderer.render(vmScene,vmCamera); }
    brightMat.uniforms.tDiffuse.value=sceneRT.texture; blit(brightMat,bloomA);
    const bw=1/Math.max(1,(RTW>>2)), bh=1/Math.max(1,(RTH>>2));
    blurMat.uniforms.tDiffuse.value=bloomA.texture; blurMat.uniforms.dir.value.set(bw*1.0,0); blit(blurMat,bloomB);
    blurMat.uniforms.tDiffuse.value=bloomB.texture; blurMat.uniforms.dir.value.set(0,bh*1.0); blit(blurMat,bloomA);
    blurMat.uniforms.tDiffuse.value=bloomA.texture; blurMat.uniforms.dir.value.set(bw*2.6,0); blit(blurMat,bloomB);
    blurMat.uniforms.tDiffuse.value=bloomB.texture; blurMat.uniforms.dir.value.set(0,bh*2.6); blit(blurMat,bloomA);
    compMat.uniforms.tScene.value=sceneRT.texture; compMat.uniforms.tBloom.value=bloomA.texture;
    blit(compMat,null);
  }
  return {
    reset(o){
      for(const c in held){ if(held[c]){ held[c]=0; key('keyup',c,c); } }
      startGame(); firePrev=false;
      ev=[]; push('round_start',null,null,null,{reset:true});
      const s=state(); ev=[]; return s; },
    step(a){ ev=[];
      let jumpHold=false, lookPre=null;
      if(G.running&&!G.over){
        hold('KeyW','w',a.move===1); hold('KeyS','s',a.move===2);
        hold('KeyA','a',a.move===3); hold('KeyD','d',a.move===4);
        hold('KeyC','c',!!a.crouch);
        { /* contract 1.1: every view change (look, turn, pitch) is a rate, 1/8 of the step's change before each of the 8 frames (R10, pass 3) */
          const dy=a.look?a.look[0]:(a.dyaw||0), dp=a.look?a.look[1]:(a.dpitch||0);
          if(dy||dp) lookPre=()=>{ player.yaw+=dy/FRAMES_PER_STEP*Math.PI/180; player.pitch+=dp/FRAMES_PER_STEP*Math.PI/180;
            player.pitch=clamp(player.pitch,-PI/2+0.02,PI/2-0.02); };
        }
        if(a.reload) tap('KeyR','r');
        if(a.next_weapon){ const n=(player.weapon+1)%WEAPONS.length; tap(DIG[n],String(n+1)); }
        if(a.jump){ key('keydown','Space',' '); jumpHold=true; }
        /* pass 3: press only on the 0 to 1 edge, hold while fire stays 1, release on 1 to 0, as shipped input does */
        if(a.fire){ if(!firePrev) mouse('mousedown',0); }
        else if(firePrev||player.triggerHeld) mouse('mouseup',0);
        firePrev=!!a.fire;
      }
      runFrames(FRAMES_PER_STEP, jumpHold?()=>key('keyup','Space',' '):null, lookPre);
      return state(); },
    render(){ renderOn=true; try{ drawFrame(); } finally { renderOn=false; } return true; },
    state, framesPerStep:FRAMES_PER_STEP, frameMs:FRAME_MS
  };
})();
