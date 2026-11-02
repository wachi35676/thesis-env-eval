"""A tiny scripted agent that walks to the nearest living bot, aims and fires.

Used to show the event types a random agent does not reach (hit, damage_dealt, kill, pickup)
and to take the adapter screenshot at a moment with an enemy in view. It reads only the
canonical observation. Run from the repository root:

    python -m ufa.adapters.last_line.demo_agent [seed] [max_steps] [screenshot.png]
"""
from __future__ import annotations

import json
import math
import sys

from ufa.adapters.last_line.adapter import LastLineAdapter
from ufa.contract import Action, wrap_deg


def choose(obs: dict) -> Action:
    me = obs["self"]
    if not me["alive"]:
        return Action()
    bots = [a for a in obs["actors"] if a["alive"] and a["deployment"] == "grounded"]
    if not bots:
        return Action(move=1)
    mx, my, mz = me["pos"]
    tgt = min(bots, key=lambda a: math.dist((a["pos"][0], a["pos"][1]), (mx, my)))
    dx, dy, dz = tgt["pos"][0] - mx, tgt["pos"][1] - my, tgt["pos"][2] - mz
    dist = math.hypot(dx, dy)
    want_yaw = math.degrees(math.atan2(dy, dx))
    dyaw = wrap_deg(want_yaw - me["yaw_deg"])          # + means the target is to the left
    want_pitch = math.degrees(math.atan2(dz, max(dist, 1e-6)))
    dp = want_pitch - me["pitch_deg"]
    turn = 0
    if abs(dyaw) > 30:
        turn = 3 if dyaw > 0 else 4
    elif abs(dyaw) > 4.6:
        turn = 1 if dyaw > 0 else 2
    pitch = 1 if dp > 4.6 else 2 if dp < -4.6 else 0
    aimed = abs(dyaw) <= 4.6 and abs(dp) <= 4.6
    seen = tgt["los"] is True
    fire = 1 if (aimed and seen and dist < 30 and me["weapon"]) else 0
    move = 1 if (dist > 8 or not seen) else 0
    reload = 1 if (me["ammo_mag"] == 0 and me["ammo_reserve"]) else 0
    use = 1 if (me["weapon"] is None or dist > 60) else 0   # interact: pick up nearby loot
    return Action(move=move, turn=turn, pitch=pitch, fire=fire, reload=reload, use=use)


def main() -> int:
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    steps = int(sys.argv[2]) if len(sys.argv) > 2 else 1500
    shot = sys.argv[3] if len(sys.argv) > 3 else None
    ad = LastLineAdapter()
    ad.launch(seed, {})
    seen: dict[str, int] = {}
    shot_taken = False
    try:
        obs = ad.reset(seed)
        for i in range(steps):
            obs, evs = ad.step(choose(obs))
            for e in evs:
                seen[e["type"]] = seen.get(e["type"], 0) + 1
            if shot and not shot_taken and any(a["los"] is True and a["alive"] for a in obs["actors"]) \
                    and obs["self"]["weapon"]:
                shot_taken = ad.screenshot(shot)
            if obs["episode"]["done"]:
                break
        print(json.dumps({"steps": i + 1, "events": seen, "episode": obs["episode"],
                          "stats": obs["extra"]["stats"], "alive_count": obs["extra"]["alive_count"],
                          "screenshot": shot_taken}))
    finally:
        ad.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
