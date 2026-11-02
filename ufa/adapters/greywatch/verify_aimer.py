"""Scripted aimer: proves the combat events are real, not just that they exist.

The smoke harness's random agent never lands a shot in 80 s of game time, so the
hit, kill, damage, death, respawn and round_end paths are unexercised by it. This
script plays in two phases. Up to --stage-from it walks at the nearest enemy, with
no navigation, which exercises damage taken, death and redeploy. After that it
STAGES combat: the body is made invulnerable and repositioned beside a foe, because
a straight line walker gets stuck on geometry. AIM, INVULNERABILITY AND POSITION ARE
SET DIRECTLY through CDP. They are test instruments only and not part of the action
contract. Each event is checked against authoritative state on the same step.

    python -m ufa.adapters.greywatch.verify_aimer [--steps N] [--render-every N]

Writes verify.json beside this file. Exit 0 only if every required event was seen
and no consistency check failed.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from collections import Counter
from pathlib import Path

from ufa.adapters.greywatch.adapter import GreywatchAdapter
from ufa.contract import Action, validate_obs

HERE = Path(__file__).resolve().parent
REQUIRED = ("hit", "damage_dealt", "kill", "damage_taken", "death", "respawn")
EYE = 1.55
CLOSE_M = 22.0     # hold position and shoot inside this range, the bursts keep bloom low


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=12000)
    ap.add_argument("--render-every", type=int, default=1)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--stage-from", type=int, default=1200)
    a = ap.parse_args()
    ad = GreywatchAdapter()
    seen: Counter[str] = Counter()
    bad: list[str] = []
    invalid = 0
    samples: dict[str, dict] = {}
    t0 = time.time()
    steps = 0
    staged = 0
    try:
        ad.launch(a.seed, {"render_every": a.render_every})
        o = ad.reset(a.seed)
        for steps in range(1, a.steps + 1):
            if steps % 500 == 0:
                print(f"step {steps} t={time.time() - t0:.0f}s state={o['extra']['state']} "
                      f"tickets={o['extra']['tickets']} events={dict(seen)} ammo={o['self']['ammo_mag']} "
                      f"reloading={o['extra']['reloading']} alive={o['self']['alive']} "
                      f"veh={o['extra']['in_vehicle']} pos={[round(x, 1) for x in o['self']['pos']]} "
                      f"los={sum(1 for b in o['actors'] if b['hostile'] and b['los'])} "
                      f"foes={sum(1 for b in o['actors'] if b['hostile'] and b['alive'])}", flush=True)
            s = o["self"]
            if steps == a.stage_from:
                ad._need().eval("__ufa.g.player.invulnerable=true")
            if steps >= a.stage_from and s["alive"] and steps % 12 == 0:
                near = [b for b in o["actors"] if b["hostile"] and b["alive"]]
                if near and not any(b["los"] and math.dist(b["pos"], s["pos"]) < CLOSE_M for b in near):
                    n = min(near, key=lambda b: math.dist(b["pos"], s["pos"]))
                    ang = steps * 0.7
                    ad._need().eval(
                        "(function(g,x,y,z){var V=g.player.position.constructor;"
                        "g.player.nudgeTo(new V(x,y,z));})"
                        f"(__ufa.g,{n['pos'][0] + 7 * math.cos(ang)},{n['pos'][2]},{n['pos'][1] + 7 * math.sin(ang)})")
                    staged += 1
            foes = [b for b in o["actors"] if b["hostile"] and b["alive"]]
            act = Action()
            if s["alive"] and foes:
                visible = [b for b in foes if b["los"]]
                pool = visible or foes
                tgt = min(pool, key=lambda b: math.dist(b["pos"], s["pos"]))
                dx, dy = tgt["pos"][0] - s["pos"][0], tgt["pos"][1] - s["pos"][1]
                dz = tgt["center"][2] - (s["pos"][2] + EYE)
                by, bp = math.atan2(dx, dy), -math.atan2(dz, math.hypot(dx, dy))
                ad._need().eval(f"(function(c){{c.yaw={by};c.pitch={bp};}})(__ufa.g.cameraSys)")
                reload_now = s["ammo_mag"] == 0
                dist = math.hypot(dx, dy)
                close = bool(visible) and dist < CLOSE_M
                act = Action(move=0 if close else 1,
                             fire=int(close and not reload_now and steps % 4 != 0),
                             reload=int(reload_now))
            before = {b["id"]: b for b in o["actors"]}
            hp0, alive0 = s["hp"], s["alive"]
            o, evs = ad.step(act)
            if validate_obs(o):
                invalid += 1
            now = {b["id"]: b for b in o["actors"]}
            for e in evs:
                seen[e["type"]] += 1
                samples.setdefault(e["type"], dict(e, step=steps))
                t = e["type"]
                if t in ("hit", "damage_dealt") and str(e["target"]).startswith("bot"):
                    k = int(e["target"][3:])
                    if k in before and k in now and e["amount"] is not None:
                        if e["amount"] <= 0:
                            bad.append(f"step {steps}: {t} non positive amount {e['amount']}")
                        # A bot may also be hit by a teammate or respawn in the same step,
                        # so the state drop must be at least the amount unless it respawned.
                        drop = before[k]["hp"] - now[k]["hp"]
                        if now[k]["alive"] and before[k]["alive"] and drop + 1e-6 < e["amount"]:
                            bad.append(f"step {steps}: {t} amount {e['amount']} but hp drop {drop}")
                if t == "kill":
                    k = int(e["target"][3:])
                    if k in now and now[k]["alive"] and now[k]["hp"] >= before.get(k, now[k])["hp"]:
                        samples.setdefault("kill_then_alive", dict(e, step=steps))
                if t == "death" and o["self"]["alive"]:
                    bad.append(f"step {steps}: death event but alive")
                if t == "respawn" and not o["self"]["alive"]:
                    bad.append(f"step {steps}: respawn event but dead")
            if alive0 and not o["self"]["alive"] and "death" not in [e["type"] for e in evs]:
                bad.append(f"step {steps}: died with no death event")
            if not alive0 and o["self"]["alive"] and "respawn" not in [e["type"] for e in evs]:
                bad.append(f"step {steps}: respawned with no respawn event")
            if o["self"]["hp"] < hp0 - 1e-6 and o["self"]["alive"] and "damage_taken" not in [e["type"] for e in evs]:
                bad.append(f"step {steps}: hp fell with no damage_taken event")
            if o["episode"]["done"]:
                break
        error = None
    except Exception as exc:  # keep what was measured, and say how it ended
        error = f"{type(exc).__name__}: {exc}"
    finally:
        result = {
            "error": error if "error" in locals() else "interrupted",
            "seed": a.seed, "render_every": a.render_every, "steps": steps,
            "game_s": o["game_time_s"], "wall_s": round(time.time() - t0, 1),
            "events": dict(seen), "missing_required": [t for t in REQUIRED if not seen[t]],
            "round_end_seen": bool(seen["round_end"]), "episode": o["episode"],
            "tickets": o["extra"]["tickets"], "winner": o["extra"]["winner"],
            "render_errors": o["extra"]["render_errors"], "obs_invalid": invalid,
            "consistency_failures": bad[:20], "consistency_failure_count": len(bad),
            "samples": samples, "aim_set_directly": True,
            "staged_from_step": a.stage_from, "staged_repositions": staged,
            "invulnerable_when_staged": True,
        }
        ad.close()
    (HERE / "verify.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "samples"}, indent=1))
    return 0 if not result["error"] and not result["missing_required"] and not bad and not invalid else 1


if __name__ == "__main__":
    raise SystemExit(main())
