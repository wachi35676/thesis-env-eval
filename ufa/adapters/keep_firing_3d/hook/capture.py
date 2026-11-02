"""Drive the adapter with a small scripted aimer, then save one first-person frame.

    python ufa/adapters/keep_firing_3d/hook/capture.py <out.png> [--report]

A test tool only: it shows that the frame conversion is right (shots aimed through the canonical
yaw and pitch land) and that hit, damage_dealt and kill fire. It stops at the first frame with
an enemy close to the crosshair, once a kill has happened.
"""
from __future__ import annotations

import json
import math
import sys

from ufa.adapters.keep_firing_3d.adapter import KeepFiring3DAdapter
from ufa.contract import Action, wrap_deg


def aim(o: dict) -> tuple[int, int, float]:
    me = o["self"]
    if not o["actors"]:
        return 0, 0, 999.0
    t = min(o["actors"], key=lambda x: math.dist(x["pos"], me["pos"]))
    dx, dy, dz = (t["pos"][k] - me["pos"][k] for k in range(3))
    err = wrap_deg(math.degrees(math.atan2(dy, dx)) - me["yaw_deg"])
    ep = math.degrees(math.atan2(dz, math.hypot(dx, dy))) - me["pitch_deg"]
    turn = ((3 if err > 0 else 4) if abs(err) > 27 else (1 if err > 0 else 2)) if abs(err) > 9 else 0
    pitch = 1 if ep > 9 else 2 if ep < -9 else 0
    return turn, pitch, abs(err) + abs(ep)


def main() -> None:
    out = sys.argv[1]
    ad = KeepFiring3DAdapter()
    ev: dict[str, int] = {}
    try:
        ad.launch(5, {})
        o = ad.reset(5)
        for i in range(600):
            turn, pitch, err = aim(o)
            o, e = ad.step(Action(turn=turn, pitch=pitch, fire=1))
            for x in e:
                ev[x["type"]] = ev.get(x["type"], 0) + 1
            if ev.get("kill", 0) >= 3 and err < 8 and len(o["actors"]) >= 3:
                break
            if o["episode"]["done"]:
                break
        print(json.dumps({"step": i, "events": ev, "hp": o["self"]["hp"], "actors": len(o["actors"]),
                          "extra": o["extra"], "los_true": sum(a["los"] for a in o["actors"]),
                          "shot": ad.screenshot(out)}))
    finally:
        ad.close()


if __name__ == "__main__":
    main()
