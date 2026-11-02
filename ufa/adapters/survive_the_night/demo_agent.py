"""Scripted aimer for the Survive The Night adapter: proves that shots can land.

Draws the pistol, turns toward the nearest zombie with line of sight (yaw only, level pitch), and fires
once the aim is within a few degrees. Prints hit / damage_dealt / kill counts.

    python -m ufa.adapters.survive_the_night.demo_agent [seed] [steps] [shot.png]
"""
from __future__ import annotations

import math
import sys

from ufa.contract import Action, wrap_deg
from ufa.adapters.survive_the_night.adapter import SurviveTheNightAdapter


def pick_action(obs: dict, state: dict) -> Action:
    s = obs["self"]
    px, py, pz = s["pos"]
    if s["weapon"] != "Pistol" and not state.get("drew"):
        state["drew"] = True
        return Action(next_weapon=1)
    best = None
    for a in obs["actors"]:
        if not a["hostile"] or a["los"] is not True:
            continue
        d = math.hypot(a["pos"][0] - px, a["pos"][1] - py)
        if best is None or d < best[0]:
            best = (d, a)
    # level the view
    pitch = s["pitch_deg"]
    pitch_a = 2 if pitch > 4.6 else (1 if pitch < -4.6 else 0)
    if best is None:
        return Action(turn=3, pitch=pitch_a)
    d, a = best
    bearing = math.degrees(math.atan2(a["pos"][1] - py, a["pos"][0] - px))
    err = wrap_deg(bearing - s["yaw_deg"])            # + means the target is to the left
    if abs(err) > 14:
        return Action(turn=3 if err > 0 else 4, pitch=pitch_a)
    if abs(err) > 3:
        return Action(turn=1 if err > 0 else 2, pitch=pitch_a)
    if (s["ammo_mag"] or 0) == 0 and (s["ammo_reserve"] or 0) > 0:
        return Action(reload=1)
    if d > 18:
        return Action(move=1, pitch=pitch_a)           # close the distance, the pitch step is 9.2 deg
    return Action(fire=1, pitch=pitch_a)


def main() -> None:
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    steps = int(sys.argv[2]) if len(sys.argv) > 2 else 1500
    shot = sys.argv[3] if len(sys.argv) > 3 else None
    ad = SurviveTheNightAdapter()
    ad.launch(seed, {"god_mode": True})
    try:
        obs = ad.reset(seed)
        counts: dict[str, int] = {}
        dmg = 0.0
        state: dict = {}
        shot_taken = False
        for i in range(steps):
            obs, evs = ad.step(pick_action(obs, state))
            for e in evs:
                counts[e["type"]] = counts.get(e["type"], 0) + 1
                if e["type"] == "damage_dealt":
                    dmg += e["amount"] or 0
            if shot and not shot_taken and counts.get("hit", 0) >= 2:
                shot_taken = ad.screenshot(shot)
            if obs["episode"]["done"]:
                break
        print({"steps": i + 1, "events": counts, "damage_dealt": round(dmg, 1), "stats": obs["extra"]["stats"],
               "screenshot": shot_taken})
    finally:
        ad.close()


if __name__ == "__main__":
    main()
