"""Scripted aimer: proves shots land with drawing off, through the canonical action path only.

Usage (repository root): python -m ufa.adapters.dungeon_of_quake.hit_test [--map test_bum] [--seeds 6]
Writes hit_test.json, and screenshot.png at the first step with a live enemy in the crosshair.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from ufa.adapters.dungeon_of_quake.adapter import EYE_HEIGHT, DungeonOfQuakeAdapter
from ufa.contract import Action

HERE = Path(__file__).resolve().parent


def wrap(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def aim_action(obs: dict, target: dict, fire: bool, move: int = 0) -> tuple[Action, float, float]:
    s = obs["self"]
    ex, ey, ez = s["pos"][0], s["pos"][1], s["pos"][2] + EYE_HEIGHT
    tx, ty, tz = target["pos"]
    half = 3.0 if target["class"] == "knight" else 3.7
    dx, dy, dz = tx - ex, ty - ey, tz + half - ez
    want_yaw = math.degrees(math.atan2(dy, dx))
    want_pitch = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
    ey_err = wrap(want_yaw - s["yaw_deg"])
    ep_err = want_pitch - s["pitch_deg"]
    if abs(ey_err) > 18.4:
        turn = 3 if ey_err > 0 else 4
    elif abs(ey_err) > 4.6:
        turn = 1 if ey_err > 0 else 2
    else:
        turn = 0
    pitch = 0 if abs(ep_err) <= 4.6 else (1 if ep_err > 0 else 2)
    return Action(move=move, turn=turn, pitch=pitch, fire=int(fire)), ey_err, ep_err


def get_laser(ad: DungeonOfQuakeAdapter, obs: dict) -> dict:
    """test_bum has a laser rifle pickup one diagonal tile from the start. Walk onto it."""
    sx, sy, _ = obs["extra"]["start_pos"]
    for dx, dy in ((30, 30), (-30, 30), (30, -30), (-30, -30)):
        goal = {"pos": [sx + dx, sy + dy, obs["self"]["pos"][2] + EYE_HEIGHT - 3.7], "class": "grunt"}
        for _ in range(14):
            act, ye, _ = aim_action(obs, goal, False)
            obs, _ = ad.step(Action(move=1 if abs(ye) < 12 else 0, turn=act.turn))
            if obs["self"]["weapon"] == "laserrifle" or obs["episode"]["done"]:
                return obs
    return obs


def run(map_name: str, seeds: int, steps: int, shot: bool, laser: bool = False) -> dict:
    ad = DungeonOfQuakeAdapter()
    out = {"map": map_name, "steps_per_seed": steps, "seeds": []}
    taken = False
    try:
        ad.launch(1, {"map": map_name})
        for seed in range(1, seeds + 1):
            obs = ad.reset(seed)
            if laser:
                obs = get_laser(ad, obs)
            hits = kills = fired = 0
            damage = 0.0
            spin = 0
            for _ in range(steps):
                vis = [a for a in obs["actors"] if a["alive"] and a["los"]]
                if vis:
                    px, py, _pz = obs["self"]["pos"]
                    t = min(vis, key=lambda a: math.hypot(a["pos"][0] - px, a["pos"][1] - py))
                    probe, ye, pe = aim_action(obs, t, False)
                    on = abs(ye) < 6.0 and abs(pe) < 8.0
                    act, _, _ = aim_action(obs, t, on)
                    if on and shot and not taken:
                        taken = ad.screenshot(HERE / "screenshot.png")
                else:
                    spin += 1
                    act = Action(turn=3, move=1 if spin % 6 == 0 else 0)
                obs, ev = ad.step(act)
                for e in ev:
                    if e["type"] == "hit" and e["source"] == "player":
                        hits += 1
                    elif e["type"] == "damage_dealt" and e["source"] == "player":
                        damage += e["amount"]
                    elif e["type"] == "kill" and e["source"] == "player":
                        kills += 1
                    elif e["type"] == "weapon_fired":
                        fired += 1
                if obs["episode"]["done"]:
                    break
            out["seeds"].append({"seed": seed, "fired": fired, "hits": hits,
                                 "damage_dealt": round(damage, 3), "kills": kills,
                                 "end": obs["episode"]["reason"], "steps": obs["tick"],
                                 "weapon": obs["self"]["weapon"]})
    finally:
        ad.close()
    out["hit_verified"] = any(s["hits"] > 0 and s["damage_dealt"] > 0 for s in out["seeds"])
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--map", default="test_bum")
    ap.add_argument("--seeds", type=int, default=6)
    ap.add_argument("--steps", type=int, default=400)
    ap.add_argument("--out", default=str(HERE / "hit_test.json"))
    ap.add_argument("--shot", action="store_true")
    ap.add_argument("--laser", action="store_true", help="walk to the laser rifle first")
    a = ap.parse_args()
    r = run(a.map, a.seeds, a.steps, a.shot, a.laser)
    Path(a.out).write_text(json.dumps(r, indent=1))
    print(json.dumps(r))
