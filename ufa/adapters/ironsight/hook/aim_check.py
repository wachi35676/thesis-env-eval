"""Scripted aimer: proves shots can land, and that kill, death and respawn events flow.

    python -m ufa.adapters.ironsight.hook.aim_check [steps] [screenshot.png]

Walks toward the nearest hostile, turns onto any hostile the game says is in line of
sight, and fires inside a 3 degree cone. Prints the event counts as JSON.
"""
from __future__ import annotations

import json
import math
import sys
from collections import Counter

from ufa.adapters.ironsight.adapter import IronsightAdapter
from ufa.contract import Action, wrap_deg


def choose(o: dict) -> Action:
    me = o["self"]
    hostile = [a for a in o["actors"] if a["hostile"] and a["alive"]]
    if not me["alive"] or not hostile:
        return Action()
    px, py, pz = me["pos"]
    dist = lambda a: math.dist(a["pos"], me["pos"])
    seen = [a for a in hostile if a["los"]]
    t = min(seen or hostile, key=dist)
    tx, ty, tz = t["pos"]
    yaw_err = wrap_deg(math.degrees(math.atan2(ty - py, tx - px)) - me["yaw_deg"])
    d = max(0.1, math.hypot(tx - px, ty - py))
    pitch_err = math.degrees(math.atan2(tz - pz, d)) - me["pitch_deg"] if seen else -me["pitch_deg"]
    turn = 0
    if abs(yaw_err) > 15:
        turn = 3 if yaw_err > 0 else 4
    elif abs(yaw_err) > 4.6:
        turn = 1 if yaw_err > 0 else 2
    pitch = 0 if abs(pitch_err) < 4.6 else (1 if pitch_err > 0 else 2)
    aligned = abs(yaw_err) < 3 + 200 / max(d, 20) and abs(pitch_err) < 6
    fire = 1 if seen and aligned else 0
    reload = 1 if (me["ammo_mag"] == 0) else 0
    return Action(move=1 if not seen or d > 25 else 0, turn=turn, pitch=pitch, fire=fire, reload=reload)


def main() -> None:
    steps = int(sys.argv[1]) if len(sys.argv) > 1 else 1500
    shot = sys.argv[2] if len(sys.argv) > 2 else None
    ad = IronsightAdapter()
    c: Counter[str] = Counter()
    saved = False
    try:
        ad.launch(1, {"reload_on_reset": False})
        o = ad.reset(3)
        for i in range(steps):
            o, ev = ad.step(choose(o))
            c.update(e["type"] for e in ev)
            if shot and not saved and any(a["hostile"] and a["los"] and a["alive"] for a in o["actors"]):
                saved = ad.screenshot(shot)
        print(json.dumps({"steps": steps, "events": c, "pos": o["self"]["pos"], "hp": o["self"]["hp"],
                          "tickets": o["extra"]["match"]["tickets"], "score": o["extra"]["match"]["score"]}))
    finally:
        ad.close()


if __name__ == "__main__":
    main()
