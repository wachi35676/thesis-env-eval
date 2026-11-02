"""Private checks for the world_of_padman adapter. Run from the repository root:

    python -m ufa.adapters.world_of_padman.probe_hits

Writes ufa/adapters/world_of_padman/probes.json with:
  * a scripted aimer that uses contract actions only and must land hits and kills;
  * the crouch eye height, pitch sign, turn sign, next_weapon and use responses;
  * round_end and episode done, from a run with pointlimit 1.
"""
from __future__ import annotations

import collections
import json
from pathlib import Path

from ufa.adapters.world_of_padman.adapter import WorldOfPadmanAdapter
from ufa.contract import Action


def aimer(steps: int = 1500, seed: int = 5) -> dict:
    ad = WorldOfPadmanAdapter()
    try:
        ad.launch(seed, {})
        obs = ad.reset(seed)
        cnt: collections.Counter[str] = collections.Counter()
        dmg = 0.0
        contact = 0
        for _ in range(steps):
            contact += any(a["los"] and a["alive"] for a in obs["actors"])
            obs, ev = ad.step(ad.aim_action(obs))
            for e in ev:
                cnt[e["type"]] += 1
                if e["type"] == "damage_dealt":
                    dmg += e["amount"] or 0.0
        return {"steps": steps, "seed": seed, "steps_with_los_enemy": contact,
                "events": dict(cnt), "damage_dealt_total": dmg,
                "acc_hits": obs["extra"]["acc_hits"], "acc_shots": obs["extra"]["acc_shots"],
                "kills": obs["extra"]["kills"], "deaths": obs["extra"]["deaths"]}
    finally:
        ad.close()


def body(seed: int = 7) -> dict:
    ad = WorldOfPadmanAdapter()
    out: dict = {}
    try:
        ad.launch(seed, {"bots": 0})
        o0 = ad.reset(seed)
        out["eye_stand"] = o0["extra"]["eye_height_now"]
        out["items_listed"] = len(o0["extra"]["items"])
        seq = [ad.step(Action(crouch=1))[0] for _ in range(6)]
        out["eye_crouch"] = seq[-1]["extra"]["eye_height_now"]
        out["crouched_flag"] = seq[-1]["self"]["crouched"]
        seq = [ad.step(Action())[0] for _ in range(6)]
        out["eye_after_release"] = seq[-1]["extra"]["eye_height_now"]
        y0 = seq[-1]["self"]["yaw_deg"]
        o = ad.step(Action(turn=1))[0]
        out["turn_left_slow_deg"] = round(o["self"]["yaw_deg"] - y0, 3)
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
        out["game_s_per_step"] = round(o["game_time_s"] / (o["tick"] / 7), 5)
        o = ad.step(Action(use=1))[0]
        out["use_step_ok"] = True
    finally:
        ad.close()
    return out


def point_limit(seed: int = 5) -> dict:
    """pointlimit 1: the first frag by anyone ends the match."""
    ad = WorldOfPadmanAdapter()
    try:
        ad.launch(seed, {"pointlimit": 1})
        obs = ad.reset(seed)
        for i in range(2500):
            obs, ev = ad.step(ad.aim_action(obs))
            if obs["episode"]["done"]:
                return {"done_at_step": i + 1, "reason": obs["episode"]["reason"],
                        "round_end_seen": any(e["type"] == "round_end" for e in ev)}
        return {"done_at_step": None}
    finally:
        ad.close()


def main() -> None:
    out = {"aimer": aimer(), "body": body(), "pointlimit": point_limit()}
    p = Path(__file__).with_name("probes.json")
    p.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
