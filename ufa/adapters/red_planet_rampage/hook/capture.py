"""Drive the adapter with a small scripted aimer, then save one first-person frame.

    python ufa/adapters/red_planet_rampage/hook/capture.py <out.png> [seed] [map]

A test tool only: it shows that the frame conversion is right (shots aimed through the canonical
yaw and pitch land) and that hit, damage_dealt and kill fire. It steers only through the contract's
turn, pitch, move and fire fields, so its aim is limited to the coarse 9.2 degree step: it walks at
the nearest living bot and fires when the error is under one turn step. It also checks the stance
report: extra.eye_height_now must drop while crouched.
"""
from __future__ import annotations

import json
import math
import sys

from ufa.adapters.red_planet_rampage.adapter import RedPlanetRampageAdapter
from ufa.contract import Action, STEP_S, wrap_deg


def steer(o: dict) -> tuple[int, int, float, float, bool]:
    me = o["self"]
    eye = o["extra"]["eye"]
    live = [a for a in o["actors"] if a["alive"]]
    if not live:
        return 0, 0, 999.0, 999.0, False
    t = min(live, key=lambda a: (not a["los"], math.dist(a["pos"], me["pos"])))
    p = t["aim_point"]
    dx, dy, dz = p[0] - eye[0], p[1] - eye[1], p[2] - eye[2]
    h = math.hypot(dx, dy)
    ey = wrap_deg(math.degrees(math.atan2(dy, dx)) - me["yaw_deg"])
    ep = math.degrees(math.atan2(dz, h)) - me["pitch_deg"]
    turn = ((3 if ey > 0 else 4) if abs(ey) > 20 else (1 if ey > 0 else 2)) if abs(ey) > 4.6 else 0
    pitch = (1 if ep > 0 else 2) if abs(ep) > 4.6 else 0
    return turn, pitch, ey, ep, bool(t["los"])


def main() -> None:
    out = sys.argv[1]
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    cfg = {"map": sys.argv[3]} if len(sys.argv) > 3 else {}
    ad = RedPlanetRampageAdapter()
    ev: dict[str, int] = {}
    dts: list[float] = []
    rep: dict = {}
    los_true = los_all = 0
    shot = False
    try:
        ad.launch(seed, cfg)
        print(ad.ping(), flush=True)
        for ep in range(12):
            o = ad.reset(seed + ep)
            eyes = []
            for i in range(4):
                o, _ = ad.step(Action(crouch=1))
                eyes.append(o["extra"]["eye_height_now"])
            rep["eye_crouch"] = eyes
            o, _ = ad.step(Action())
            rep["eye_after_release"] = o["extra"]["eye_height_now"]
            trigger = 0
            for i in range(1300):
                turn, pitch, ey, ep_, los = steer(o)
                aimed = los and abs(ey) < 7 and abs(ep_) < 9
                trigger = 0 if (aimed and trigger) else int(aimed)
                g0 = o["game_time_s"]
                o, e = ad.step(Action(move=1, turn=turn, pitch=pitch, fire=trigger))
                dts.append(o["game_time_s"] - g0)
                for x in e:
                    ev[x["type"]] = ev.get(x["type"], 0) + 1
                    if x["type"] in ("hit", "kill", "death"):
                        print(ep, i, x, flush=True)
                for a in o["actors"]:
                    los_all += 1
                    los_true += bool(a["los"])
                if not shot and ev.get("hit", 0) >= 1 and aimed:
                    shot = ad.screenshot(out)
                if o["episode"]["done"]:
                    break
            if ev.get("kill", 0) >= 2 and ev.get("hit", 0) >= 3 and shot:
                break
        rep.update(events=ev, last_episode_steps=i, hp=o["self"]["hp"], extra=o["extra"],
                   los_true=los_true, los_all=los_all, shot=shot,
                   step_s_min=min(dts), step_s_max=max(dts), step_s_mean=sum(dts) / len(dts),
                   contract_step_s=STEP_S, steps=len(dts))
        print(json.dumps(rep), flush=True)
    finally:
        ad.close()


if __name__ == "__main__":
    main()
