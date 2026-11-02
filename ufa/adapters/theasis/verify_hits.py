"""Scripted aimer: proves shots can land (hit_verified) with the GPU draw skipped.

Teleports the camera to a spot with line of sight to a monster, aims at the centre of the body the
game's shot ray can hit (the page helper recomputes the aim each step), selects the lightning gun
and fires through the adapter's normal step(). Prints a JSON summary of the hit, damage_dealt and
kill events seen. Run from the repository root:

    python -m ufa.adapters.theasis.verify_hits
"""
from __future__ import annotations

import json
import math
import sys

from ufa.contract import Action
from ufa.adapters.theasis.adapter import TheasisAdapter


def main() -> int:
    ad = TheasisAdapter()
    ad.launch(1, {})
    seen = {"hit": 0, "damage_dealt": 0, "kill": 0, "weapon_fired": 0, "damage": 0.0}
    tried = []
    try:
        ad.reset(1)
        cdp = ad._need()
        cdp.eval("1")
        # pick the weapon: lightning gun is index 4 (damage 40, range 25), press next_weapon four times
        for _ in range(4):
            ad.step(Action(next_weapon=1))
        target = None
        for idx in (14, 15, 16, 5, 3, 0):                    # dragons, a skeleton, a skull
            for k in range(8):
                ang = k * math.pi / 4
                cdp.eval(f"__ufa.place({idx}, 12, {ang}); __ufa.aimAt({idx})")
                obs, _ = ad.step(Action())
                a = obs["actors"][idx]
                tried.append([idx, round(ang, 2), a["los"]])
                if a["los"] and a["alive"]:
                    target = (idx, ang)
                    break
            if target:
                break
        out = {"target": target, "tried": tried[-8:]}
        if target:
            idx, ang = target
            for _ in range(40):
                cdp.eval(f"__ufa.aimAt({idx})")
                obs, evs = ad.step(Action(fire=1))
                for e in evs:
                    if e["type"] in seen:
                        seen[e["type"]] += 1
                    if e["type"] == "damage_dealt":
                        seen["damage"] += e["amount"]
                if obs["extra"]["enemies_left"] < 19 and seen["kill"] > 0:
                    break
            out["final_actor"] = obs["actors"][idx]
            out["ammo_all"] = obs["extra"]["ammo_all"]
        out["seen"] = seen
        out["hit_verified"] = seen["hit"] > 0 and seen["damage_dealt"] > 0
        print(json.dumps(out, indent=1))
        return 0 if out["hit_verified"] else 1
    finally:
        ad.close()


if __name__ == "__main__":
    sys.exit(main())
