"""Scripted aimer: proves that shots land through the adapter (brief, hit_verified).

Run from the repository root, after memguard.ps1, with no other game of this adapter running:

    python -m ufa.adapters.nazi_zombies_portable.probe_hits --steps 3000 --out ufa/adapters/nazi_zombies_portable/probes.json

Uses canonical actions only. It picks the nearest zombie with los true, turns and pitches toward it
with the contract's step sizes, fires inside a small tolerance, and reloads when the magazine is
empty. It also holds crouch for a stretch to record the eye height, then walks to read fov.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter

from ufa.adapters.nazi_zombies_portable.adapter import NazizombiesPortableAdapter
from ufa.contract import Action, wrap_deg

EYE = 32.0
AIM_Z = -1.0            # bridges/nzp/HARNESS.md: zombie body centre is origin + (0, 0, -1)


def aim(obs):
    s = obs["self"]
    seen = [a for a in obs["actors"] if a["los"] and a["alive"]]
    if not seen:
        return None
    z = min(seen, key=lambda a: math.dist(a["pos"], s["pos"]))
    dx, dy = z["pos"][0] - s["pos"][0], z["pos"][1] - s["pos"][1]
    eye = s["pos"][2] + float(obs["extra"].get("eye_height_now") or EYE)
    dz = z["pos"][2] + AIM_Z - eye
    yaw = math.degrees(math.atan2(dy, dx))
    pitch = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
    return wrap_deg(yaw - s["yaw_deg"]), pitch - s["pitch_deg"], math.hypot(dx, dy)


def policy(obs):
    s = obs["self"]
    a = dict(reload=int((s["ammo_mag"] or 0) == 0))
    t = aim(obs)
    if t is None:
        return Action(turn=3, **a)     # look around, zombies come to the player
    dyaw, dpitch, dist = t
    turn = 0
    if abs(dyaw) > 15:
        turn = 3 if dyaw > 0 else 4
    elif abs(dyaw) > 5:
        turn = 1 if dyaw > 0 else 2
    pitch = 0
    if abs(dpitch) > 5:
        pitch = 1 if dpitch > 0 else 2
    # the colt is semi automatic: a held button fires once, so the bit must drop between shots
    fire = int(abs(dyaw) < 8 and abs(dpitch) < 8 and not a["reload"] and obs["extra"]["control_step"] % 2 == 0)
    return Action(move=2 if dist < 220 else 0, turn=turn, pitch=pitch, fire=fire, **a)   # back away while firing


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--steps", type=int, default=3000)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--out", required=True)
    p.add_argument("--map", default="nzp_warehouse")
    args = p.parse_args()
    ad = NazizombiesPortableAdapter()
    counts: Counter[str] = Counter()
    detail = {"episodes": 1, "dmg_total": 0.0, "max_round": 0, "eye_values": []}
    try:
        ad.launch(args.seed, {"map": args.map})
        obs = ad.reset(args.seed)
        detail["interactables"] = obs["extra"].get("interactables")
        for n in range(args.steps):
            if obs["episode"]["done"]:
                detail["episodes"] += 1
                obs = ad.reset(args.seed + detail["episodes"])
            obs, ev = ad.step(policy(obs))
            for e in ev:
                counts[e["type"]] += 1
                if e["type"] == "damage_dealt":
                    detail["dmg_total"] += e["amount"] or 0.0
            detail["max_round"] = max(detail["max_round"], obs["extra"].get("round") or 0)
        # stance: hold crouch in a fresh body and record the eye and the flag
        obs = ad.reset(args.seed + 1000)
        for n in range(12):
            obs, _ = ad.step(Action(crouch=1))
            detail["eye_values"].append([obs["self"]["crouched"], obs["extra"].get("eye_height_now"),
                                         obs["extra"].get("stance")])
        for n in range(6):
            obs, _ = ad.step(Action())
            detail["eye_values"].append([obs["self"]["crouched"], obs["extra"].get("eye_height_now"),
                                         obs["extra"].get("stance")])
    finally:
        ad.close()
    rep = {"steps": args.steps, "seed": args.seed, "map": args.map, "events": dict(counts), **detail,
           "hit_verified": counts["hit"] > 0 and counts["damage_dealt"] > 0}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1)
    print(json.dumps({k: rep[k] for k in ("events", "dmg_total", "max_round", "episodes", "hit_verified")}))
    print(str(detail.get("interactables"))[:1500])
    print(rep["eye_values"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
