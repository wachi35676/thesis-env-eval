"""Scripted checks beyond the smoke harness. Run from the repository root:

    python -m ufa.adapters.warsow.probe_hits --out ufa/adapters/warsow/probes.json

Everything goes through contract actions and the contract observation:
  * hit_verified: an aimer lands shots, damage and kills;
  * next_weapon: pressed once the body holds a second weapon;
  * crouch: eye height standing and crouched;
  * cadence: per step advance of the engine's own level.time;
  * determinism: one action sequence across relaunches, with ASLR off and, for comparison, on.
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import statistics

from ufa.adapters.warsow.adapter import WarsowAdapter
from ufa.contract import Action


def sig(o):
    s = o["self"]
    return (o["tick"], tuple(round(v, 3) for v in s["pos"]), round(s["yaw_deg"], 3), s["hp"], s["alive"],
            tuple((a["id"], tuple(round(v, 3) for v in a["pos"]), a["hp"]) for a in o["actors"]),
            tuple(sorted(e["type"] for e in o["events"])))


def run_seq(ad, seed, n):
    rng = random.Random(seed * 31 + 7)
    out = [sig(ad.reset(seed))]
    for _ in range(n):
        o, _ = ad.step(Action.random(rng))
        out.append(sig(o))
    return out


def first_div(a, b):
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)


def aimer(ad, steps, seed):
    o = ad.reset(seed)
    tot = collections.Counter()
    kinds = collections.Counter()
    weapons = collections.Counter()
    nw = {"presses": 0, "changed": 0, "seen": []}
    dts = []
    last_t = o["extra"]["level_time_ms"]
    press_at = None
    for i in range(steps):
        a = ad.aim_action(o)
        if i % 40 == 39:                         # press next_weapon now and then, with hits still flowing
            a = a.replace(next_weapon=1)
            press_at, w0 = i, o["self"]["weapon"]
            nw["presses"] += 1
        o, ev = ad.step(a)
        t = o["extra"]["level_time_ms"]
        dts.append(t - last_t)
        last_t = t
        weapons[o["self"]["weapon"]] += 1
        for e in ev:
            tot[e["type"]] += 1
            if e["type"] in ("hit", "damage_dealt", "damage_taken"):
                tot[e["type"] + "_amount"] += e["amount"] or 0
            if e["type"] in ("damage_taken", "death"):
                kinds[e["type"] + ":" + str(e["detail"]).split(" ")[0]] += 1
        if press_at is not None and i - press_at == 12:
            if o["self"]["weapon"] != w0 and o["self"]["alive"]:
                nw["changed"] += 1
                if len(nw["seen"]) < 8:
                    nw["seen"].append([w0, o["self"]["weapon"]])
            press_at = None
    return {"steps": steps, "totals": dict(tot), "kinds": dict(kinds), "weapons": dict(weapons),
            "next_weapon": nw,
            "cadence_ms": {"mean": statistics.mean(dts), "min": min(dts), "max": max(dts),
                           "values": dict(collections.Counter(dts))}}


def crouch(ad, seed):
    o = ad.reset(seed)
    for _ in range(6):
        o, _ = ad.step(Action())
    stand = o["extra"]["eye_height_now"]
    seq = []
    for _ in range(6):
        o, _ = ad.step(Action(crouch=1))
        seq.append([o["extra"]["eye_height_now"], o["self"]["crouched"]])
    for _ in range(6):
        o, _ = ad.step(Action())
        seq.append([o["extra"]["eye_height_now"], o["self"]["crouched"]])
    return {"standing": stand, "seq": seq}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="ufa/adapters/warsow/probes.json")
    ap.add_argument("--steps", type=int, default=3000)
    ap.add_argument("--det-steps", type=int, default=1000)
    a = ap.parse_args()
    rep = {}
    ad = WarsowAdapter()
    try:
        ad.launch(11, {})
        rep["aimer"] = aimer(ad, a.steps, 11)
        rep["crouch"] = crouch(ad, 12)
        r1 = run_seq(ad, 5, a.det_steps)
        r2 = run_seq(ad, 5, a.det_steps)
        r3 = run_seq(ad, 5, a.det_steps)
        rep["determinism_aslr_off"] = {"steps": a.det_steps, "relaunches": 3, "first_divergence":
                                       [first_div(r1, r2), first_div(r1, r3)]}
        r4 = run_seq(ad, 6, a.det_steps)
        rep["other_seed_differs_at"] = first_div(r1, r4)
    finally:
        ad.close()
    ad = WarsowAdapter()
    try:
        ad.launch(5, {"argv_prefix": []})
        r5 = run_seq(ad, 5, a.det_steps)
        r6 = run_seq(ad, 5, a.det_steps)
        rep["determinism_aslr_on"] = {"steps": a.det_steps, "first_divergence": first_div(r5, r6),
                                      "vs_aslr_off": first_div(r1, r5)}
    finally:
        ad.close()
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    print(json.dumps(rep)[:1800])


if __name__ == "__main__":
    main()
