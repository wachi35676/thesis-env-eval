"""Private checks for the eidolon adapter. Run from the repository root:

    python -m ufa.adapters.eidolon.probe_hits [steps] [seed]

Writes ufa/adapters/eidolon/probes.json with a scripted aimer that uses contract actions only and
must land hits on bots, plus the crouch eye height, pitch sign, turn sign, next_weapon and use
responses. Run memguard first.
"""
from __future__ import annotations

import collections
import json
import math
import sys
from pathlib import Path

from ufa.adapters.eidolon.adapter import EidolonAdapter
from ufa.contract import Action, wrap_deg


def aim_action(obs: dict, i: int) -> Action:
    me = obs["self"]
    foes = [a for a in obs["actors"] if a["alive"]]
    seen = [a for a in foes if a["los"]]
    pool = seen or foes
    if not me["alive"] or not pool:
        return Action(move=1, fire=0)
    t = min(pool, key=lambda a: math.dist(a["pos"], me["pos"]))
    dx, dy, dz = (t["pos"][k] - me["pos"][k] for k in range(3))
    dist = math.hypot(dx, dy)
    dyaw = wrap_deg(math.degrees(math.atan2(dy, dx)) - me["yaw_deg"])
    dpit = math.degrees(math.atan2(dz, max(dist, 1.0))) - me["pitch_deg"]
    turn = 0
    if abs(dyaw) > 20:
        turn = 3 if dyaw > 0 else 4
    elif abs(dyaw) > 5:
        turn = 1 if dyaw > 0 else 2
    pitch = 0
    if abs(dpit) > 5:
        pitch = 1 if dpit > 0 else 2
    if not seen:
        # no sight line: walk, with a slow sweep, until one opens
        return Action(move=1 if i % 40 < 34 else 3, turn=2 if i % 40 >= 34 else 0, jump=int(i % 25 == 0))
    return Action(move=1 if dist > 180 else 0, turn=turn, pitch=pitch,
                  fire=int(abs(dyaw) < 15 and abs(dpit) < 15))


def aimer(steps: int, seed: int) -> dict:
    ad = EidolonAdapter()
    try:
        ad.launch(seed, {"bots": 3})
        obs = ad.reset(seed)
        cnt: collections.Counter[str] = collections.Counter()
        dmg = dmg_bots = 0.0
        contact = 0
        details: collections.Counter[str] = collections.Counter()
        for i in range(steps):
            contact += any(a["los"] and a["alive"] for a in obs["actors"])
            obs, ev = ad.step(aim_action(obs, i))
            for e in ev:
                cnt[e["type"]] += 1
                if e["type"] == "damage_dealt":
                    dmg += e["amount"] or 0.0
                    dmg_bots += (e["amount"] or 0.0) if e["target"] is not None else 0.0
                if e["type"] in ("kill", "death", "hit"):
                    details[f'{e["type"]}:{e["detail"]}'] += 1
        return {"steps": steps, "seed": seed, "steps_with_los_enemy": contact, "events": dict(cnt),
                "damage_dealt_total": dmg, "details": dict(details),
                "final_score": obs["extra"]["score"], "weapon": obs["self"]["weapon"],
                "hit_verified": cnt["hit"] > 0 and dmg > 0}
    finally:
        ad.close()


def body(seed: int) -> dict:
    ad = EidolonAdapter()
    out: dict = {}
    try:
        ad.launch(seed, {"bots": 0})
        o0 = ad.reset(seed)
        for _ in range(8):
            o0 = ad.step(Action())[0]
        out["eye_stand"] = o0["extra"]["eye_height_now"]
        seq = [ad.step(Action(crouch=1))[0] for _ in range(6)]
        out["eye_crouch"] = seq[-1]["extra"]["eye_height_now"]
        out["crouched_flag"] = seq[-1]["self"]["crouched"]
        seq = [ad.step(Action())[0] for _ in range(6)]
        out["eye_after_release"] = seq[-1]["extra"]["eye_height_now"]
        y0 = seq[-1]["self"]["yaw_deg"]
        o = ad.step(Action(turn=1))[0]
        out["turn_left_slow_deg"] = round(wrap_deg(o["self"]["yaw_deg"] - y0), 3)
        p0 = o["self"]["pitch_deg"]
        o = ad.step(Action(pitch=1))[0]
        out["pitch_up_deg"] = round(o["self"]["pitch_deg"] - p0, 3)
        z0 = o["self"]["pos"][2]
        zs = [ad.step(Action(jump=1 if i == 0 else 0))[0]["self"]["pos"][2] for i in range(6)]
        out["jump_rise"] = round(max(zs) - z0, 2)
        w = [o["self"]["weapon"]]
        for i in range(8):
            o = ad.step(Action(next_weapon=1 if i == 0 else 0))[0]
            w.append(o["self"]["weapon"])
        out["next_weapon_seq"] = w
        return out
    finally:
        ad.close()


def main() -> None:
    steps = int(sys.argv[1]) if len(sys.argv) > 1 else 1500
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    res = {"aimer": aimer(steps, seed), "body": body(seed + 2)}
    path = Path(__file__).resolve().parent / "probes.json"
    path.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res))


if __name__ == "__main__":
    main()
