  const __u9=(function(){
    /* SS9 repair engine (2026-12-08). Line by line port of sat() in custom_2026_12_08.py. Runs only when a cause of
       the SS9 set is armed (UFA_ON9). At the end of every control step it builds the step record from the raw state
       the adapter is about to receive, evaluates every armed predicate, requires the cause's game site mark of this
       step, and REPLACES the code word in the agent's death and kill counters. */
    const MK={HIT:1,KILL2:2,KKILL:2,RDONE:4,RSTART:8,SHOT:16,SWCANCEL:32,DRAWBACK:32,DRY:64,REFUSED:128,DEFSTART:256,DEFDONE:512,HURTRL:1024};
    const KN=['knife','butterfly'], EVT=['damage_dealt','damage_taken','kill','weapon_fired','objective'];
    const T=[]; let L=[];
    const num=x=>(typeof x==='number')?x:null;
    const has=(A,x)=>A.indexOf(x)>=0;
    function rec(s,a){
      const p=s.player, v=p.vel, ev=[];
      for(const e of s.events){
        if(!has(EVT,e.type)) continue;
        const d=(e.detail&&typeof e.detail==='object')?e.detail:{};
        ev.push({type:e.type,source:e.source,target:e.target,weapon:(d.weapon===undefined?null:d.weapon),dist:num(d.dist),head:!!d.head,
                 melee:!!d.melee,raw:num(d.raw),team:!!(d.team_hit||d.team_kill),action:(d.action===undefined?null:d.action),by_agent:!!d.by_agent});
      }
      return {alive:!!p.alive,w:s.weapon,mag:num(s.ammo),res:num(s.reserve),hp:Math.max(0,p.hp),cr:!!p.ducked,gr:!!p.onGround,rl:!!p.reloading,
              slot:p.slot,h2:v[0]*v[0]+(-v[2])*(-v[2]),vz:v[1],dfa:!!s.defuserIsAgent,ev,fire:(a&&a.fire)?1:0,reload:(a&&a.reload)?1:0};
    }
    const hits=(r,W,melee)=>r.ev.filter(e=>e.type==='damage_dealt'&&e.source==='self'&&!e.team&&has(W,e.weapon)&&e.melee===melee);
    const kills=(r,W)=>r.ev.filter(e=>e.type==='kill'&&e.source==='self'&&!e.team&&has(W,e.weapon));
    function sat(c,k){
      if(k<1) return false;
      const p=L[k-1], r=L[k];
      if(!(p.alive&&r.alive)) return false;
      const t=c.t, W=c.W||['usp'];
      if(c.hold!=null){ if(!(has(c.hold,p.w)&&has(c.hold,r.w))) return false; }
      if(c.res_le!=null){ const R=c.res_le; if(!(p.w==='usp'&&r.w==='usp'&&p.res!==null&&r.res!==null&&p.res<=R&&r.res<=R)) return false; }
      if(t==='PRE') return true;
      if(t==='HIT'){
        const melee=!!c.melee;
        if(c.stance!=null){ const want=(c.stance==='down'); if(!(p.cr===want&&r.cr===want)) return false; }
        if(c.still){ if(!(p.h2<0.25&&r.h2<0.25)) return false; }
        if(c.move!=null){ const m2=c.move*c.move; if(!(p.h2>m2&&r.h2>m2)) return false; }
        if(c.air){ if(p.gr||r.gr) return false; if(!(r.vz-p.vz<=-2.5)) return false; }
        if(c.react!=null){ let ok=false; for(let j=Math.max(1,k-c.react);j<=k;j++) for(const e of L[j].ev) if(e.type==='damage_taken') ok=true; if(!ok) return false; }
        if(c.rapid!=null){ let n=0; for(let j=Math.max(1,k-c.rapid);j<=k;j++) n+=hits(L[j],W,melee).length; if(n<2) return false; }
        const kt=r.ev.filter(e=>e.type==='kill'&&e.source==='self'&&!e.team).map(e=>e.target);
        for(const e of hits(r,W,melee)){
          if(c.dmin!=null&&(e.dist===null||!(e.dist>=c.dmin))) continue;
          if(c.dmax!=null&&(e.dist===null||!(e.dist<=c.dmax))) continue;
          if(c.head!=null&&e.head!==c.head) continue;
          if(c.kill&&!has(kt,e.target)) continue;
          if(c.raw!=null&&e.raw!==c.raw) continue;
          return true;
        }
        return false;
      }
      if(t==='KILL2'){
        let n=0; for(let j=Math.max(1,k-c.win);j<=k;j++) n+=kills(L[j],W).length;
        if(n<2) return false;
        const ds=new Map(); for(const e of hits(r,W,false)) ds.set(e.target,e.dist);
        for(const e of kills(r,W)){ const d=ds.has(e.target)?ds.get(e.target):null; if(d!==null&&d<=c.dmax) return true; }
        return false;
      }
      if(t==='KKILL') return kills(r,KN).length>0;
      if(t==='RDONE'){
        if(!(has(W,p.w)&&r.w===p.w&&p.rl&&p.res!==null&&r.res!==null&&r.res<p.res)) return false;
        if(c.take!=null&&p.res-r.res!==c.take) return false;
        if(c.rle!=null&&!(r.res<=c.rle)) return false;
        return true;
      }
      if(t==='RSTART'){
        if(!(has(W,r.w)&&p.w===r.w&&!p.rl&&r.rl)) return false;
        if(c.mag_eq!=null&&r.mag!==c.mag_eq) return false;
        return true;
      }
      if(t==='SHOT'){
        if(!(has(W,p.w)&&r.w===p.w)) return false;
        if(!r.ev.some(e=>e.type==='weapon_fired'&&e.source==='self'&&has(W,e.weapon)&&!e.melee)) return false;
        if(c.rle!=null&&!(p.res!==null&&r.res!==null&&p.res<=c.rle&&r.res<=c.rle)) return false;
        if(c.mag_le!=null&&!(r.mag!==null&&r.mag<=c.mag_le)) return false;
        return true;
      }
      if(t==='SWCANCEL') return (p.w==='usp'&&p.slot==='secondary'&&p.rl&&r.slot!=='secondary'&&!r.rl);
      if(t==='DRAWBACK'){
        if(!(p.slot!=='secondary'&&r.slot==='secondary'&&r.w==='usp'&&r.mag!==null)) return false;
        if(c.mag_lt!=null&&!(r.mag<c.mag_lt)) return false;
        if(c.mag_eq!=null&&r.mag!==c.mag_eq) return false;
        return true;
      }
      if(t==='DRY') return (p.w==='usp'&&r.w==='usp'&&p.mag===0&&r.mag===0&&p.res===0&&r.res===0&&r.fire===1&&p.fire===0);
      if(t==='REFUSED') return (p.w==='usp'&&r.w==='usp'&&p.res===0&&r.res===0&&r.mag!==null&&r.mag<12&&!p.rl&&!r.rl&&r.reload===1);
      if(t==='HURTRL') return (p.w==='usp'&&r.w==='usp'&&p.rl&&r.rl&&r.ev.some(e=>e.type==='damage_taken'));
      if(t==='DEFSTART') return (!p.dfa)&&r.dfa;
      if(t==='DEFDONE') return r.ev.some(e=>e.type==='objective'&&e.action==='defuse'&&e.by_agent);
      throw new Error('SS9: unknown predicate type '+t);
    }
    function code(P,key,mkey,val){ const old=P[mkey]||0; P[key]=P[key]-old+val; P[mkey]=val; }
    return {
      add(id,ctr,bit,c){ T.push({id,ctr,bit,c}); },
      reset(s){ const P=G().player; L=[rec(s,{})]; if(P){ P._u9m=0; } },
      step(s,a){
        const P=G().player;
        L.push(rec(s,a));
        const k=L.length-1, mk=(P&&P._u9m)||0;
        let cd=0, ck=0;
        for(const e of T){ if((mk&MK[e.c.t])&&sat(e.c,k)){ if(e.ctr==='deaths') cd+=2**e.bit; else ck+=2**e.bit; } }
        if(P){ code(P,'deaths','_u9d',cd); code(P,'kills','_u9k',ck); P._u9m=0; s.deaths=P.deaths; s.kills=P.kills; }
      },
      sat, rec, _L:()=>L
    };
  })();
