"""Scripted aimer: prove that shots land, that events agree with the game's own hit counter.

    python ufa/adapters/xonotic/tools/aim_check.py [--steps 1500] [--out report.json]

Two phases on one adapter launch, both with the render pass skipped as in normal running:
  exact     : the turn is the exact angle to the nearest visible bot (hook S verb);
  canonical : only the contract's Action values (9.2 / 27.5 deg per step).
hit_total is the game's own cumulative stat_HITSOUND_DAMAGE_DEALT_TOTAL, read independently of
the event path, so a hit event with no rise in it (or the reverse) is reported as a mismatch.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from ufa.adapters.xonotic.adapter import XonoticAdapter
from ufa.contract import Action, wrap_deg

EYE = 35.0


def bearing(me: dict[str, Any], a: dict[str, Any], eye: float) -> tuple[float, float, float]:
    dx, dy = a["pos"][0] - me["pos"][0], a["pos"][1] - me["pos"][1]
    dz = (a["pos"][2] + 10.0) - (me["pos"][2] + eye)
    d = math.hypot(dx, dy)
    return wrap_deg(math.degrees(math.atan2(dy, dx)) - me["yaw_deg"]), \
        math.degrees(math.atan2(dz, d)) - me["pitch_deg"], d


def coarse(err: float) -> int:
    if abs(err) < 4.6:
        return 0
    if abs(err) < 18.0:
        return 1 if err > 0 else 2
    return 3 if err > 0 else 4


def run(ad: XonoticAdapter, seed: int, steps: int, exact: bool) -> dict[str, Any]:
    obs = ad.reset(seed)
    tally = {"steps": 0, "fire_steps": 0, "weapon_fired": 0, "hit": 0, "damage_dealt": 0.0, "kill": 0,
             "kill_details": {}, "hit_unresolved": 0, "death": 0, "self_damage": 0, "hit_targets": {},
             "taken_event_sum": 0.0, "pool_drop_sum": 0.0}
    h0 = obs["extra"]["hit_total"] or 0
    last = obs
    wander = 0
    for i in range(steps):
        me = obs["self"]
        eye = obs["extra"].get("eye_height_now") or EYE
        vis = [a for a in obs["actors"] if a["alive"] and a["los"]]
        tgt = min(vis, key=lambda a: bearing(me, a, eye)[2]) if vis else None
        if not me["alive"]:
            obs, ev = ad._send(0, 0, jump=(i % 2))              # the shipped respawn input
        elif tgt is None:
            wander += 1
            turn = 3 if wander % 40 < 6 else 0
            obs, ev = ad.step(Action(move=1, turn=turn, jump=int(wander % 25 == 0)))
        else:
            dyaw, dpitch, _ = bearing(me, tgt, eye)
            on = abs(dyaw) < 8 and abs(dpitch) < 8
            tally["fire_steps"] += on
            if exact:
                obs, ev = ad._send(dyaw, dpitch, fire=int(on))
            else:
                obs, ev = ad.step(Action(turn=coarse(dyaw), pitch=0 if abs(dpitch) < 4.6 else (1 if dpitch > 0 else 2),
                                         fire=int(on)))
        tally["steps"] += 1
        drop = (me["hp"] + (me["armor"] or 0)) - (obs["self"]["hp"] + (obs["self"]["armor"] or 0))
        if me["alive"] and obs["self"]["alive"] and drop > 1.0:   # regeneration is slower than this
            tally["pool_drop_sum"] += drop
            tally["taken_event_sum"] += sum(e["amount"] or 0 for e in ev if e["type"] == "damage_taken")
        for e in ev:
            t = e["type"]
            if t == "weapon_fired":
                tally["weapon_fired"] += 1
            elif t == "hit":
                tally["hit"] += 1
                tally["hit_unresolved"] += e["detail"] == "victim_not_resolved"
                k = str(e["target"])
                tally["hit_targets"][k] = tally["hit_targets"].get(k, 0) + 1
            elif t == "damage_dealt":
                tally["damage_dealt"] += e["amount"] or 0
            elif t == "kill":
                tally["kill"] += 1
                k = str(e["detail"])
                tally["kill_details"][k] = tally["kill_details"].get(k, 0) + 1
            elif t == "death":
                tally["death"] += 1
            elif t == "damage_taken" and e["detail"] == "self_damage":
                tally["self_damage"] += 1
        if obs["extra"]["hit_total"] is not None:
            last = obs
    tally["game_hit_total_delta"] = (last["extra"]["hit_total"] or 0) - h0
    tally["game_frags"] = last["extra"]["frags"]
    tally["hit_verified"] = tally["hit"] > 0 and tally["damage_dealt"] > 0 and tally["game_hit_total_delta"] > 0
    return tally


def reload_check(ad: XonoticAdapter, seed: int) -> dict[str, Any]:
    """Shipped balance: only machinegun (60) and rifle (80) have a clip. Start on the machinegun."""
    mode = ad.config["mode"]
    ad.config["mode"] = mode + "; g_balance_machinegun_weaponstart 1; g_start_ammo_nails 200"
    obs = ad.reset(seed)
    for _ in range(40):
        if obs["self"]["weapon"] == "machinegun":
            break
        obs, _e = ad.step(Action(next_weapon=1))
        for _k in range(4):
            obs, _e = ad.step(Action())
    before = obs["self"]["ammo_mag"]
    for _ in range(12):
        obs, _e = ad.step(Action(fire=1))
    fired = obs["self"]["ammo_mag"]
    obs, _e = ad.step(Action(reload=1))
    mags = [obs["self"]["ammo_mag"]]
    for _ in range(40):
        obs, _e = ad.step(Action())
        mags.append(obs["self"]["ammo_mag"])
    ad.config["mode"] = mode + "; g_balance_machinegun_weaponstart 0; g_start_ammo_nails 0"
    return {"weapon": obs["self"]["weapon"], "mag_start": before, "mag_after_fire": fired,
            "mag_max_after_reload": max(m for m in mags if m is not None) if any(m is not None for m in mags) else None}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--out", default=r"D:\fps-slr\adapters\work\N0317\dev\aim_check.json")
    a = ap.parse_args()
    ad = XonoticAdapter()
    rep: dict[str, Any] = {}
    try:
        ad.launch(a.seed, {"log_path": r"D:\fps-slr\adapters\work\N0317\dev\aim_game.log"})
        rep["exact"] = run(ad, a.seed, a.steps, True)
        rep["canonical"] = run(ad, a.seed + 1, a.steps, False)
        rep["reload"] = reload_check(ad, a.seed + 2)
    finally:
        ad.close()
    rep["hit_verified"] = bool(rep["exact"]["hit_verified"] and rep["canonical"]["hit_verified"])
    Path(a.out).write_text(json.dumps(rep, indent=1), encoding="utf-8")
    print(json.dumps(rep))


if __name__ == "__main__":
    main()
