"""Private checks for the unreal_arena adapter. Run from the repository root:

    python -m ufa.adapters.unreal_arena.probe_hits [body|aimer|replay|match_end|death ...]

Writes ufa/adapters/unreal_arena/probes.json (merging into what is there) with:
  * a scripted aimer that uses contract actions only and must land hits;
  * the crouch eye height, pitch sign, turn sign, reload and game clock per step;
  * a same seed replay of 2,000 steps, across a relaunch;
  * the time limit ending a match.
"""
from __future__ import annotations

import collections
import json
import random
import sys
from pathlib import Path

from ufa.adapters.unreal_arena.adapter import UnrealArenaAdapter
from ufa.contract import Action, wrap_deg
from ufa.smoke import obs_signature


def aimer(steps: int = 3000, seed: int = 5) -> dict:
    ad = UnrealArenaAdapter()
    try:
        ad.launch(seed, {})
        obs = ad.reset(seed)
        cnt: collections.Counter[str] = collections.Counter()
        dmg = 0.0
        contact = 0
        rels: collections.Counter[str] = collections.Counter()
        for _ in range(steps):
            contact += any(a["los"] and a["alive"] and a["hostile"] for a in obs["actors"])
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
                "actors_alive_end": sum(a["alive"] for a in obs["actors"]),
                "game_s": obs["game_time_s"], "boots_s": ad.boots}
    finally:
        ad.close()


def body(seed: int = 7) -> dict:
    ad = UnrealArenaAdapter()
    out: dict = {}
    try:
        ad.launch(seed, {"targets": 0})
        o0 = ad.reset(seed)
        out["weapon_at_spawn"] = o0["self"]["weapon"]
        out["ammo_at_spawn"] = [o0["self"]["ammo_mag"], o0["self"]["ammo_reserve"]]
        out["hp_at_spawn"] = [o0["self"]["hp"], o0["self"]["hp_max"]]
        out["fov_deg"] = o0["self"]["fov_deg"]
        out["class"] = o0["extra"]["class"]
        out["eye_stand"] = o0["extra"]["eye_height_now"]
        seq = [ad.step(Action())[0] for _ in range(4)]
        out["game_ms_per_step"] = [seq[i + 1]["extra"]["server_time_ms"] - seq[i]["extra"]["server_time_ms"]
                                   for i in range(3)]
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
        ammo = []
        for i in range(12):
            o = ad.step(Action(fire=1))[0]
        ammo.append(o["self"]["ammo_mag"])
        for i in range(25):
            o = ad.step(Action(reload=1 if i == 0 else 0))[0]
            ammo.append(o["self"]["ammo_mag"])
        out["reload_ammo_seq"] = ammo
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
    ad = UnrealArenaAdapter()
    try:
        ad.launch(seed, {"targets": 1, "server_args": ["-set", "timelimit", "1"]})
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


def death(seed: int = 7) -> dict:
    """Nothing in this release can hurt the agent (no armed opponent, fallDamage 0, no
    hazard entity on the map), so the death and respawn path is proven with the stock
    kill command."""
    ad = UnrealArenaAdapter()
    cnt: collections.Counter[str] = collections.Counter()
    first = None
    try:
        ad.launch(seed, {"targets": 1})
        obs = ad.reset(seed)
        for k in range(2):
            ev = ad._events(ad._line("SUICIDE"))
            for i in range(120):
                for e in ev:
                    cnt[e["type"]] += 1
                    if e["type"] == "death" and first is None:
                        first = {x: e[x] for x in ("type", "source", "target", "detail")}
                if cnt["respawn"] > k:
                    break
                obs, ev = ad.step(Action())
        return {"events": dict(cnt), "first_death": first, "hp_end": obs["self"]["hp"],
                "weapon_end": obs["self"]["weapon"], "deaths": obs["extra"]["deaths"]}
    finally:
        ad.close()


def replay(steps: int = 2000, seed: int = 11) -> dict:
    runs = []
    for _ in range(2):
        ad = UnrealArenaAdapter()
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
    fns = {"body": body, "aimer": aimer, "replay": replay, "match_end": match_end, "death": death}
    want = sys.argv[1:] or list(fns)
    path = Path(__file__).with_name("probes.json")
    res = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    for w in want:
        res[w] = fns[w]()
    path.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({w: res[w] for w in want})[:3000])
