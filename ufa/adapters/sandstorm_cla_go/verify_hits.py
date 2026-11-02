"""Scripted aimer: proves shots can land (hit_verified) with the GPU pass skipped.

Teleports the agent's body to an open spot with the game's own line of sight to a
hostile bot, aims the camera at the bot's chest through the game's own
player.yaw / player.pitch, then fires through the adapter's normal step(). Reports
the hit / damage_dealt / kill events seen. Run from the repository root:

    python -m ufa.adapters.sandstorm_cla_go.verify_hits
"""
from __future__ import annotations

import json
import sys

from ufa.contract import Action
from ufa.adapters.sandstorm_cla_go.adapter import SandstormClaGoAdapter

SETUP = """
(function(){
  const g=Engine.game, P=g.player;
  const foes=g.actors.filter(a=>a.alive&&a.team!==P.team);
  if(!foes.length) return null;
  const e=foes[Math.floor(Math.random()*foes.length)];
  g.frozen=false; g.noFire=false;
  const eyeH=P.eyeHeight();
  for(let k=0;k<300;k++){
    const a=Math.random()*Math.PI*2, d=6+Math.random()*10;
    const x=e.pos.x+Math.sin(a)*d, z=e.pos.z+Math.cos(a)*d;
    if(Math.abs(x)>44||Math.abs(z)>44) continue;
    if(g.world.overlapHull(x,e.pos.y+0.02,z,PHYS.hullHalf+0.05,PHYS.standH)) continue;
    const eye=new THREE.Vector3(x,e.pos.y+eyeH,z);
    const tgt=g.aimPoint(e,'chest',new THREE.Vector3());
    if(!g.visible(eye,tgt)) continue;
    P.pos.set(x,e.pos.y,z); P.prevPos.copy(P.pos); P.vel.set(0,0,0);
    return {id:g.actors.indexOf(e), dist:d};
  }
  return null;
})()
"""

AIM = """
(function(){
  const g=Engine.game, P=g.player, e=g.actors[%d];
  if(!e||!e.alive||!P.alive) return false;
  g.frozen=false; g.noFire=false; P.hp=100; P.spawnProtect=0;
  const eye=P.eyePos(new THREE.Vector3()), t=g.aimPoint(e,'chest',new THREE.Vector3());
  const dx=t.x-eye.x, dy=t.y-eye.y, dz=t.z-eye.z, L=Math.hypot(dx,dy,dz);
  P.yaw=yawOf(dx,dz); P.pitch=Math.asin(dy/L);
  P.recoilP=0; P.recoilY=0; P.recoilIdx=0; P.aimPunchP=0; P.aimPunchY=0; P.punchP=0; P.punchY=0;
  return true;
})()
"""


def main() -> int:
    ad = SandstormClaGoAdapter()
    ad.launch(1, {"end_on_death": False})
    try:
        ad.reset(1)
        cdp = ad._need()
        seen = {"hit": 0, "damage_dealt": 0, "kill": 0, "weapon_fired": 0}
        dmg = 0.0
        tries = 0
        rounds = 0
        obs = None
        while seen["kill"] < 3 and rounds < 200:
            rounds += 1
            s = cdp.eval("JSON.stringify(" + SETUP + ")")
            info = json.loads(s) if s and s != "null" else None
            if not info:
                obs, _ = ad.step(Action())
                continue
            tries += 1
            for _ in range(14):
                ok = cdp.eval(AIM % info["id"])
                if not ok:
                    break
                obs, evs = ad.step(Action(fire=1))
                for e in evs:
                    if e["type"] in seen:
                        seen[e["type"]] += 1
                    if e["type"] == "damage_dealt":
                        dmg += e["amount"] or 0
                if obs["episode"]["done"]:
                    break
            if obs is not None and obs["episode"]["done"]:
                break
        res = {"hit_verified": seen["hit"] > 0 and seen["damage_dealt"] > 0, "events": seen,
               "damage_dealt_total": dmg, "setups": tries, "rounds": rounds}
        print(json.dumps(res))
        return 0 if res["hit_verified"] else 1
    finally:
        ad.close()


if __name__ == "__main__":
    sys.exit(main())
