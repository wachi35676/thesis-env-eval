"""Scripted aimer: proves that shots land, using canonical actions only.

Run from the repository root:  python -m ufa.adapters.digital_paint_paintball_2.probe_hits 6000 2
It hunts the nearest hostile, aims when one is in line of sight, and prints each hit, kill and death.
"""
from __future__ import annotations

import json
import math
import sys

from ufa.adapters.digital_paint_paintball_2.adapter import Paintball2Adapter, norm_deg
from ufa.contract import Action


def choose(o: dict, i: int, last: list[float]) -> Action:
    me = o["self"]
    if not me["alive"]:
        return Action()
    live = [x for x in o["actors"] if x["hostile"] and x["alive"]]
    if not live:
        return Action(move=1, turn=1 if i % 40 < 10 else 0)
    seen = [x for x in live if x["los"]]
    x = min(seen or live, key=lambda t: math.dist(t["pos"], me["pos"]))
    dx, dy, dz = (x["pos"][j] - me["pos"][j] for j in range(3))
    err = norm_deg(math.degrees(math.atan2(dy, dx)) - me["yaw_deg"])
    turn = (3 if err > 0 else 4) if abs(err) > 20 else (1 if err > 0 else 2) if abs(err) > 5 else 0
    if seen:
        dist = math.hypot(dx, dy)
        perr = math.degrees(math.atan2(dz, dist)) - me["pitch_deg"]
        pitch = (1 if perr > 0 else 2) if abs(perr) > 6 else 0
        return Action(move=1 if dist > 300 else 0, turn=turn, pitch=pitch, fire=1 if i % 2 == 0 and abs(err) < 10 else 0)
    stuck = i > 10 and math.dist(me["pos"], last) < 8
    return Action(move=3 if stuck else 1, turn=3 if stuck else turn, jump=1 if stuck or i % 30 == 0 else 0)


def main(steps: int, seed: int) -> None:
    a = Paintball2Adapter()
    seen: dict[str, int] = {}
    try:
        a.launch(seed, {})
        o = a.reset(seed)
        for i in range(steps):
            last = list(o["self"]["pos"])
            o, ev = a.step(choose(o, i, last))
            for e in ev:
                seen[e["type"]] = seen.get(e["type"], 0) + 1
                if e["type"] in ("hit", "kill", "death"):
                    print(i, json.dumps({k: e[k] for k in ("type", "source", "target", "detail")}), flush=True)
            if o["episode"]["done"]:
                print("done", o["episode"])
                break
        print("seen", seen)
    finally:
        a.close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 6000, int(sys.argv[2]) if len(sys.argv) > 2 else 2)
