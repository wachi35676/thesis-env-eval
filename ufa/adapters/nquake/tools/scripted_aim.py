"""Private verification: a scripted aimer proves shots land on real targets, and a fraglimit match ends.

Not part of the smoke harness. It drives only the adapter's public step(), with contract actions.
Writes probes.json beside the adapter.
"""
import collections
import json
import math
import pathlib
import sys

from ufa.adapters.nquake.adapter import EYE, NQuakeAdapter
from ufa.contract import Action, wrap_deg


def aim(o):
    me = o["self"]
    eye = [me["pos"][0], me["pos"][1], me["pos"][2] + EYE]
    best = None
    for a in o["actors"]:
        if a["alive"] and a["los"]:
            d = math.dist(eye, a["pos"])
            if best is None or d < best[0]:
                best = (d, a)
    if best is None:
        return None
    d, a = best
    dx, dy, dz = (a["pos"][i] - eye[i] for i in range(3))
    ey = wrap_deg(math.degrees(math.atan2(dy, dx)) - me["yaw_deg"])
    ep = math.degrees(math.atan2(dz, math.hypot(dx, dy))) - me["pitch_deg"]
    turn = 3 if ey > 14 else 4 if ey < -14 else 1 if ey > 4.6 else 2 if ey < -4.6 else 0
    pitch = 1 if ep > 4.6 else 2 if ep < -4.6 else 0
    return turn, pitch, abs(ey) < 12, d


def run(steps, cfg, seed):
    ad = NQuakeAdapter()
    ad.launch(seed, cfg)
    o = ad._to_canonical(ad.first)
    ev, details, end = collections.Counter(), collections.Counter(), None
    for t in range(steps):
        r = aim(o) if o["self"]["alive"] else None
        if r is None:
            a = Action(move=1, turn=3 if t % 40 < 6 else 0, jump=1 if t % 25 == 0 else 0)
        else:
            a = Action(turn=r[0], pitch=r[1], fire=1 if r[2] else 0, move=1 if r[3] > 300 else 0)
        o, evs = ad.step(a)
        for e in evs:
            ev[e["type"]] += 1
            if e["type"] in ("kill", "death", "hit"):
                details[e["type"] + " " + ":".join(str(e["detail"]).split(":")[:2])] += 1
        if o["episode"]["done"]:
            end = {"step": t, "reason": o["episode"]["reason"], "frags": o["extra"]["frags"]}
            break
    ad.close()
    return {"steps": t + 1, "events": dict(ev), "details": dict(details), "end": end,
            "game_s": o["game_time_s"], "frags": o["extra"]["frags"]}


if __name__ == "__main__":
    out = {"aimer": run(int(sys.argv[1]) if len(sys.argv) > 1 else 3000, {}, 7),
           "fraglimit_5": run(6000, {"fraglimit": 5}, 8)}
    p = pathlib.Path(__file__).resolve().parent.parent / "probes.json"
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out))
