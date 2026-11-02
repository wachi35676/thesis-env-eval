"""Scripted aimer: proves shots can land (hit_verified) with render skipped.

Teleports the player to an open spot with line of sight to an enemy, aims the
camera at the enemy's torso through the game's own player.yaw / player.pitch,
then fires through the adapter's normal step(). Reports hit / damage_dealt / kill
events seen, and prints a JSON summary. Run from the repository root:

    python -m ufa.adapters.operation_ironhold.verify_hits
"""
from __future__ import annotations

import json
import sys

from ufa.contract import Action
from ufa.adapters.operation_ironhold.adapter import OperationIronholdAdapter

SETUP = """
(function(){
  const e = enemies.find(x=>!x.dead); if(!e) return null;
  const ex=e.obj.position.x, ez=e.obj.position.z, ey=e.obj.position.y;
  G.grace = 99;
  for(let k=0;k<200;k++){
    const a=Math.random()*Math.PI*2, d=5+Math.random()*10;
    const x=ex+Math.sin(a)*d, z=ez+Math.cos(a)*d;
    if(Math.abs(x)>26||Math.abs(z)>26) continue;
    if(blocked(x,z,ey+0.3,ey+1.65,0.5)) continue;
    player.pos.set(x,ey,z); player.vel.set(0,0,0);
    camera.position.set(x,ey+player.eye,z); camera.updateMatrixWorld(true);
    const o=camera.position.clone(), t=new THREE.Vector3(ex,ey+1.2,ez);
    const dir=t.clone().sub(o); const dist=dir.length(); dir.normalize();
    const rc=new THREE.Raycaster(o,dir,0,dist); const h=rc.intersectObjects(worldSolid,false);
    if(h.length && h[0].distance<dist-0.05) continue;
    player.yaw=Math.atan2(-dir.x,-dir.z); player.pitch=Math.asin(dir.y);
    player.recoilPitch=player.recoilYaw=player.recoilVelP=player.recoilVelY=0;
    return {id:e.idx, dist:dist};
  }
  return null;
})()
"""

AIM = """
(function(){
  const e = enemies.find(x=>x.idx===%d); if(!e||e.dead) return false;
  const o=new THREE.Vector3(player.pos.x,player.pos.y+player.eye,player.pos.z), t=new THREE.Vector3(e.obj.position.x,e.obj.position.y+1.2,e.obj.position.z);
  const dir=t.sub(o).normalize();
  player.yaw=Math.atan2(-dir.x,-dir.z); player.pitch=Math.asin(dir.y);
  player.recoilPitch=player.recoilYaw=player.recoilVelP=player.recoilVelY=0; G.grace=99;
  return true;
})()
"""


def main() -> int:
    ad = OperationIronholdAdapter()
    ad.launch(1, {})
    try:
        ad.reset(1)
        cdp = ad._need()
        seen = {"hit": 0, "damage_dealt": 0, "kill": 0, "weapon_fired": 0}
        dmg = 0.0
        tries = 0
        rounds = 0
        while seen["kill"] < 3 and rounds < 400:
            rounds += 1
            s = cdp.eval("JSON.stringify(" + SETUP + ")")
            info = json.loads(s) if s and s != "null" else None
            if not info:
                ad.step(Action())
                continue
            tries += 1
            for _ in range(12):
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
            if obs["episode"]["done"]:
                break
        res = {"hit_verified": seen["hit"] > 0 and seen["damage_dealt"] > 0, "events": seen,
               "damage_dealt_total": dmg, "setups": tries, "rounds": rounds}
        print(json.dumps(res))
        return 0 if res["hit_verified"] else 1
    finally:
        ad.close()


if __name__ == "__main__":
    sys.exit(main())
