"""Private checks for the unvanquished adapter. Run from the repository root:

    python -m ufa.adapters.unvanquished.probe_hits

Writes ufa/adapters/unvanquished/probes.json with:
  * a scripted aimer that uses contract actions only and must land hits;
  * the crouch eye height, pitch sign, turn sign and weapon toggle;
  * a same seed replay of 2,000 steps with bots, across a relaunch.
"""
from __future__ import annotations

import collections
import json
import random
from pathlib import Path

from ufa.adapters.unvanquished.adapter import UnvanquishedAdapter
from ufa.contract import Action, wrap_deg
from ufa.smoke import obs_signature


def aimer(steps: int = 3000, seed: int = 5) -> dict:
    ad = UnvanquishedAdapter()
    try:
        ad.launch(seed, {})
        obs = ad.reset(seed)
        cnt: collections.Counter[str] = collections.Counter()
        dmg = 0.0
        contact = 0
        rels: collections.Counter[str] = collections.Counter()
        for _ in range(steps):
            contact += any(a["los"] and a["alive"] and a["hostile"] and a["kind"] != "npc"
                           for a in obs["actors"])
            obs, ev = ad.step(ad.aim_action(obs))
            for e in ev:
                cnt[e["type"]] += 1
                if e["type"] == "damage_dealt":
                    dmg += e["amount"] or 0.0
                    rels[str((e["detail"] or {}).get("rel")) + "/" + str((e["detail"] or {}).get("kind"))] += 1
            if obs["episode"]["done"]:
                break
        return {"steps": steps, "seed": seed, "steps_with_los_enemy": contact, "events": dict(cnt),
                "damage_dealt_total": round(dmg, 1), "damage_by_rel": dict(rels),
                "kills": obs["extra"]["kills"], "deaths": obs["extra"]["deaths"],
                "game_s": obs["game_time_s"], "boots_s": ad.boots}
    finally:
        ad.close()


def body(seed: int = 7) -> dict:
    ad = UnvanquishedAdapter()
    out: dict = {}
    try:
        ad.launch(seed, {"bots": 0})
        o0 = ad.reset(seed)
        out["weapon_at_spawn"] = o0["self"]["weapon"]
        out["fov_deg"] = o0["self"]["fov_deg"]
        out["eye_stand"] = o0["extra"]["eye_height_now"]
        seq = [ad.step(Action(crouch=1))[0] for _ in range(6)]
        out["eye_crouch"] = seq[-1]["extra"]["eye_height_now"]
        out["crouched_flag"] = seq[-1]["self"]["crouched"]
        seq = [ad.step(Action())[0] for _ in range(6)]
        out["eye_after_release"] = seq[-1]["extra"]["eye_height_now"]
        y0 = seq[-1]["self"]["yaw_deg"]
        o = ad.step(Action(turn=1))[0]
        out["turn_left_slow_deg"] = round(wrap_deg(o["self"]["yaw_deg"] - y0), 3)
        y0 = o["self"]["yaw_deg"]
        o = ad.step(Action(turn=4))[0]
        out["turn_right_fast_deg"] = round(wrap_deg(o["self"]["yaw_deg"] - y0), 3)
        p0 = o["self"]["pitch_deg"]
        o = ad.step(Action(pitch=1))[0]
        out["pitch_up_deg"] = round(o["self"]["pitch_deg"] - p0, 3)
        o = ad.step(Action(pitch=2))[0]
        z0 = o["self"]["pos"][2]
        zs = [ad.step(Action(jump=1 if i == 0 else 0))[0]["self"]["pos"][2] for i in range(8)]
        out["jump_rise"] = round(max(zs) - z0, 2)
        w = [o["self"]["weapon"]]
        for i in range(10):
            o = ad.step(Action(next_weapon=1 if i == 0 else 0))[0]
            w.append(o["self"]["weapon"])
        out["next_weapon_seq"] = w
        out["game_s_per_step"] = round(o["game_time_s"] / (o["tick"] / 7), 5)
    finally:
        ad.close()
    return out


def match_end(seed: int = 5) -> dict:
    """timelimit 1: the match ends in game, which must give round_end and done."""
    ad = UnvanquishedAdapter()
    try:
        ad.launch(seed, {"bots": 1, "server_args": ["-set", "timelimit", "1"]})
        obs = ad.reset(seed)
        for i in range(1500):
            obs, ev = ad.step(Action())
            if obs["episode"]["done"]:
                return {"done_at_step": i + 1, "reason": obs["episode"]["reason"],
                        "round_end": [e["detail"] for e in ev if e["type"] == "round_end"],
                        "game_s": obs["game_time_s"]}
        return {"done_at_step": None, "game_s": obs["game_time_s"]}
    finally:
        ad.close()


def replay(steps: int = 2000, seed: int = 11) -> dict:
    runs = []
    for _ in range(2):
        ad = UnvanquishedAdapter()
        try:
            ad.launch(seed, {})
            rng = random.Random(seed)
            sig = [obs_signature(ad.reset(seed))]
            for _ in range(steps):
                sig.append(obs_signature(ad.step(Action.random(rng))[0]))
            runs.append(sig)
        finally:
            ad.close()
    first = next((i for i, (a, b) in enumerate(zip(*runs)) if a != b), None)
    out: dict = {"steps": steps, "seed": seed, "identical": first is None, "first_divergence": first}
    if first is not None:
        a, b = runs[0][first], runs[1][first]
        out["fields"] = [k for k in a if a[k] != b[k]]
    return out


if __name__ == "__main__":
    res = {"body": body(), "aimer": aimer(), "replay": replay(), "match_end": match_end()}
    Path(__file__).with_name("probes.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res)[:1500])
