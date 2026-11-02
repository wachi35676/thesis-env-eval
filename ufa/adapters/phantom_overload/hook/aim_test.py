"""Scripted aimer: proves shots can land (hit, damage_dealt, kill) through the adapter.

It steers only through the adapter's own step message (yaw and pitch in degrees, fire),
reading the canonical observation. Fractional yaw and pitch are used because the
canonical turn quanta (9.2 and 27.5 deg) are far wider than a phantom at range
(capsule radius 0.19 m, half angle about 0.5 deg at 20 m). The same hook path applies them.

    python -m ufa.adapters.phantom_overload.hook.aim_test [--steps N] [--seed S] [--shot PATH]
"""
from __future__ import annotations

import argparse
import json
import math
import sys

from ufa.adapters.phantom_overload.adapter import PhantomOverloadAdapter
from ufa.contract import wrap_deg

AIM_HEIGHT = 0.9          # metres above the phantom's feet


def aim_step(obs):
    """Return (yaw_deg, pitch_deg, fire) to track the nearest phantom in line of sight."""
    s = obs["self"]
    eye_h = obs["extra"]["eye_height_now"]
    best, bd = None, 1e18
    for a in obs["actors"]:
        if not a["los"]:
            continue
        d = math.dist(a["pos"], s["pos"])
        if d < bd and d < 45.0:
            best, bd = a, d
    if best is None:
        return 0.0, 0.0, 0
    dx = best["pos"][0] - s["pos"][0]
    dy = best["pos"][1] - s["pos"][1]
    dz = best["pos"][2] + AIM_HEIGHT - (s["pos"][2] + eye_h)
    want_yaw = math.degrees(math.atan2(dy, dx))
    want_pitch = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
    dyaw = wrap_deg(want_yaw - s["yaw_deg"])
    dpit = want_pitch - s["pitch_deg"]
    on = abs(dyaw) < 0.4 and abs(dpit) < 0.4
    return dyaw, dpit, 1 if on else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--shot", default=None)
    ap.add_argument("--world", type=int, default=3)
    a = ap.parse_args(argv)
    ad = PhantomOverloadAdapter()
    ad.launch(a.seed, {"render": a.render, "world": a.world, "connect_timeout": 180.0})
    counts: dict[str, int] = {}
    eyes = []
    shot_ok = None
    try:
        obs = ad.reset(a.seed)
        eps = 0
        for i in range(a.steps):
            dyaw, dpit, fire = aim_step(obs)
            raw = ad._call({"cmd": "step", "action": {"move": 0, "yaw_deg": dyaw,
                                                      "pitch_deg": dpit, "fire": fire}})
            ad._steps += 1
            obs = ad._to_canonical(raw)
            for e in obs["events"]:
                counts[e["type"]] = counts.get(e["type"], 0) + 1
            eyes.append(obs["extra"]["eye_height_now"])
            if a.shot and a.render and shot_ok is None and counts.get("kill", 0) >= 1:
                shot_ok = ad.screenshot(a.shot)
            if obs["episode"]["done"]:
                eps += 1
                obs = ad.reset(a.seed + eps)
        out = {"steps": a.steps, "episodes_ended": eps, "event_counts": counts,
               "eye_height_min": min(eyes), "eye_height_max": max(eyes),
               "hit_verified": counts.get("hit", 0) > 0 and counts.get("damage_dealt", 0) > 0,
               "shot_saved": shot_ok}
        print(json.dumps(out))
        return 0 if out["hit_verified"] else 1
    finally:
        ad.close()


if __name__ == "__main__":
    sys.exit(main())
