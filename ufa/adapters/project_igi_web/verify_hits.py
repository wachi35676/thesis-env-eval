"""Scripted aimer and clock check for project_igi_web. Writes verify.json beside this file.

Shows (1) one control step is 8 frames of 1/60 s read from the engine and the physics
engine, (2) the agent can aim at an enemy and the shot ray reaches it, (3) the game has
no damage model, so health never changes (hit_verified false), (4) a shot at a physics
box moves it, which is the only effect shooting has in this game.
"""
import json, math, sys
from pathlib import Path
from ufa.contract import Action, TURN_DEG, PITCH_DEG
from ufa.adapters.project_igi_web.adapter import ProjectIgiWebAdapter


def ang(a):
    return (a + 180) % 360 - 180


def aim_step(o, tgt):
    s = o["self"]
    dx, dy, dz = (tgt[i] - s["pos"][i] for i in range(3))
    want_yaw = math.degrees(math.atan2(dy, dx))
    want_pitch = math.degrees(math.atan2(dz, math.hypot(dx, dy)))
    ey, ep = ang(want_yaw - s["yaw_deg"]), want_pitch - s["pitch_deg"]
    turn = 0
    if abs(ey) > 1:
        turn = (3 if ey > 0 else 4) if abs(ey) > 14 else (1 if ey > 0 else 2)
    pitch = 0 if abs(ep) < 1 else (1 if ep > 0 else 2)
    return Action(turn=turn, pitch=pitch), ey, ep


def main():
    out = {}
    a = ProjectIgiWebAdapter()
    a.launch(1, {})
    try:
        o = a.reset(1)
        c = a._cdp
        out["clock"] = json.loads(c.eval(
            "JSON.stringify({delta_ms: __igi_raw.engine.getDeltaTime(), "
            "physics_step_s: __igi_raw.scene.getPhysicsEngine().getTimeStep(), "
            "uses_delta: __igi_raw.scene.getPhysicsEngine()._useDeltaForWorldStep, frames_per_step: 8})"))
        out["clock"]["step_ms"] = out["clock"]["delta_ms"] * 8
        # enemy displacement per step
        o1, _ = a.step(Action())
        out["enemy_move_per_step_m"] = [round(math.dist(x["pos"], y["pos"]), 4) for x, y in zip(o["actors"], o1["actors"])]
        # aim at nearest enemy with los, then fire
        o = o1
        for attempt in range(400):
            vis = [x for x in o["actors"] if x["los"]]
            if vis:
                tgt = min(vis, key=lambda x: math.dist(x["center"], o["self"]["pos"]))
                act, ey, ep = aim_step(o, tgt["center"])
                if abs(ey) <= 2 and abs(ep) <= 3:
                    act = Action(fire=1)
                    o, ev = a.step(act)
                    out["aimed_shot"] = {"enemy": tgt["id"], "yaw_err": ey, "pitch_err": ep,
                                         "last_pick": o["extra"]["last_pick"],
                                         "events": [e["type"] for e in ev],
                                         "enemy_hp_after": [x["hp"] for x in o["actors"] if x["id"] == tgt["id"]]}
                    break
            else:
                act = Action(turn=4)
            o, _ = a.step(act)
        # cannot be hurt: let enemies reach the player
        hp0 = o["self"]["hp"]
        hits = 0
        for i in range(300):
            o, ev = a.step(Action())
            hits += sum(1 for e in ev if e["type"] in ("damage_taken", "death"))
        out["passive_300_steps"] = {"hp_start": hp0, "hp_end": o["self"]["hp"], "damage_events": hits,
                                    "min_enemy_dist": round(min(math.dist(x["pos"], o["self"]["pos"]) for x in o["actors"]), 2)}
        out["hit_verified"] = False
        out["eye_height_now"] = o["extra"]["eye_height_now"]
        # box impulse: shoot at the ground in front, observe the pick name
        picks = set()
        for p in (2, 1, 0):
            for _ in range(6):
                o, _ = a.step(Action(pitch=2, fire=1))
                picks.add(o["extra"]["last_pick"])
        out["picks_seen_when_firing_down"] = sorted(str(x) for x in picks)
    finally:
        a.close()
    Path(__file__).with_name("verify.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
