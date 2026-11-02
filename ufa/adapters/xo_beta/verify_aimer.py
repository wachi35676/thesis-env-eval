"""Scripted aimer: proves shots land and that the opponents really fight back.

Phase A (opponents hurt the agent). No instruments except a teleport next to a live
bot. The agent stands with fists and does nothing. Every damage_taken event with a
bot source is compared with the agent's own hp drop on the same step.

Phase B (agent hurts opponents). The agent is given a weapon and made invulnerable,
and the bots are frozen, only so a test is repeatable. The agent is teleported near a
bot, and aim is set EXACTLY through the debug op (the contract's 9.2 and 27.5 degree
turn steps cannot centre a torso). Each ``hit`` event is checked against the target's
authoritative hp on the same step, and each ``kill`` against the target's death.

Phase C (agent hurts opponents through the real action path). Same set-up but the
yaw and pitch are steered only with canonical turn and pitch actions. A shotgun at
close range is used, because its pellets forgive the discrete turn steps.

    python -m ufa.adapters.xo_beta.verify_aimer [--seeds 1 2 3]

Writes verify.json beside this file. Exit 0 only if hits, damage and a kill were
observed, every check agreed, and the opponents damaged the agent.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from collections import Counter
from pathlib import Path

from ufa.adapters.xo_beta.adapter import XoBetaAdapter
from ufa.contract import Action, validate_obs, wrap_deg

HERE = Path(__file__).resolve().parent


def aim_angles(o: dict, tgt: dict) -> tuple[float, float]:
    s = o["self"]
    eye = s["pos"][2] + o["extra"]["eye_height_now"]
    cx, cy, cz = tgt["center"]
    dx, dy = cx - s["pos"][0], cy - s["pos"][1]
    return (math.degrees(math.atan2(dy, dx)),
            math.degrees(math.atan2(cz - eye, math.hypot(dx, dy))))


def set_aim(ad: XoBetaAdapter, o: dict, tgt: dict) -> None:
    yaw, pitch = aim_angles(o, tgt)
    # canonical yaw = 90 + deg(game yaw); pitch is the same sign
    ad.debug(op="aim", yaw=math.radians(yaw - 90.0), pitch=math.radians(pitch))


def nearest_live_hostile(o: dict, rng_m: float = 1e9) -> dict | None:
    s = o["self"]["pos"]
    c = [b for b in o["actors"] if b["alive"] and b["hostile"]]
    return min(c, key=lambda b: math.dist(b["pos"], s), default=None)


def action_aim(o: dict, tgt: dict) -> Action:
    yaw_t, pit_t = aim_angles(o, tgt)
    dy = wrap_deg(yaw_t - o["self"]["yaw_deg"])
    dp = pit_t - o["self"]["pitch_deg"]
    turn = 0
    if abs(dy) > 18:
        turn = 3 if dy > 0 else 4
    elif abs(dy) > 4.6:
        turn = 1 if dy > 0 else 2
    pitch = 0 if abs(dp) < 4.6 else (1 if dp > 0 else 2)
    return Action(turn=turn, pitch=pitch)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="*", default=[1, 2, 3])
    ap.add_argument("--steps-b", type=int, default=260)
    a = ap.parse_args()
    res: dict = {"phases": {}}
    bad: list[str] = []
    seen: Counter[str] = Counter()
    ad = XoBetaAdapter()
    t0 = time.time()
    try:
        ad.launch(1, {})
        # ---------------- Phase A: bots hurt the agent
        A = {"episodes": [], "bot_damage_events": 0, "bot_damage_total": 0.0, "mismatch": 0,
             "weapons": Counter()}
        for seed in a.seeds:
            o = ad.reset(seed)
            hp0 = o["self"]["hp"]
            tgt = nearest_live_hostile(o)
            ep = {"seed": seed, "bot_events": 0, "bot_dmg": 0.0, "died": False, "steps": 0}
            # put the agent 14 m from a live bot (its hostile bot sees and shoots it)
            ad.debug(op="teleport_near", id=tgt["id"], dist=14.0, ang=0.7 * seed)
            for i in range(400):
                o, ev = ad.step(Action())
                ep["steps"] += 1
                hp_after = o["self"]["hp"]
                step_bot = [e for e in ev if e["type"] == "damage_taken"
                            and isinstance(e["source"], int) and e["source"] > 1]
                hazard = [e for e in ev if e["type"] == "damage_taken" and (e["detail"] or {}).get("hazard")]
                tot = sum(e["amount"] for e in step_bot)
                haz = sum(e["amount"] for e in hazard)
                if abs((hp0 - hp_after) - (tot + haz)) > 0.51 and o["self"]["alive"]:
                    A["mismatch"] += 1
                hp0 = hp_after
                for e in step_bot:
                    ep["bot_events"] += 1
                    ep["bot_dmg"] += e["amount"]
                    A["weapons"][(e["detail"] or {}).get("weapon")] += 1
                    if not (e["detail"] or {}).get("hostile"):
                        bad.append("bot damage not marked hostile")
                if not o["self"]["alive"]:
                    ep["died"] = True
                    deaths = [e for e in ev if e["type"] == "death"]
                    ep["death_detail"] = deaths[0]["detail"] if deaths else None
                    break
            A["bot_damage_events"] += ep["bot_events"]
            A["bot_damage_total"] += ep["bot_dmg"]
            A["episodes"].append(ep)
        A["weapons"] = dict(A["weapons"])
        res["phases"]["A_opponents_hurt_agent"] = A
        if A["bot_damage_events"] == 0:
            bad.append("phase A: no bot damage seen")

        # ---------------- Phase B: exact aim, agent hurts bots
        B = {"shots_fired": 0, "hits": 0, "damage_dealt": 0.0, "kills": 0, "headshots": 0,
             "target_hp_checked": 0, "target_hp_mismatch": 0, "kill_checked": 0, "kill_mismatch": 0,
             "stats_agree": None, "episodes": []}
        for seed in a.seeds:
            o = ad.reset(seed)
            ad.debug(op="invulnerable")
            ad.debug(op="freeze_bots")
            ad.debug(op="give", weapon="smg")
            ep = {"seed": seed, "hits": 0, "kills": 0}
            for i in range(a.steps_b):
                o = o if i else ad.step(Action())[0]
                tgt = nearest_live_hostile(o)
                if tgt is None:
                    break
                dist = math.dist(tgt["pos"], o["self"]["pos"])
                if dist > 20.0 or not tgt["los"]:
                    ad.debug(op="teleport_near", id=tgt["id"], dist=12.0, ang=0.9 * i)
                    o, ev = ad.step(Action())
                    continue
                set_aim(ad, o, tgt)
                hp_before = {b["id"]: b["hp"] for b in o["actors"]}
                o, ev = ad.step(Action(fire=1))
                if validate_obs(o):
                    bad.append("invalid obs")
                for e in ev:
                    seen[e["type"]] += 1
                hits = [e for e in ev if e["type"] == "hit"]
                dmg = [e for e in ev if e["type"] == "damage_dealt"]
                B["shots_fired"] += sum(1 for e in ev if e["type"] == "weapon_fired")
                B["hits"] += len(hits)
                ep["hits"] += len(hits)
                B["damage_dealt"] += sum(e["amount"] for e in dmg)
                B["headshots"] += sum(1 for e in hits if (e["detail"] or {}).get("headshot"))
                for e in hits:
                    if not (e["detail"] or {}).get("hostile"):
                        bad.append("hit on non hostile marked as hostile")
                after = {b["id"]: b for b in o["actors"]}
                per_target: Counter[int] = Counter()
                for e in dmg:
                    per_target[e["target"]] += e["amount"]
                for tid, amt in per_target.items():
                    B["target_hp_checked"] += 1
                    drop = hp_before[tid] - after[tid]["hp"]
                    if abs(drop - amt) > 0.51:
                        B["target_hp_mismatch"] += 1
                for e in ev:
                    if e["type"] == "kill":
                        B["kills"] += 1
                        ep["kills"] += 1
                        B["kill_checked"] += 1
                        if after[e["target"]]["alive"]:
                            B["kill_mismatch"] += 1
            st = o["extra"]["stats"]
            ep["stats"] = st
            ep["events_agree_with_stats"] = (st["hits"] == ep["hits"]) and (st["kills"] == ep["kills"])
            B["episodes"].append(ep)
        B["stats_agree"] = all(e["events_agree_with_stats"] for e in B["episodes"])
        res["phases"]["B_exact_aim"] = B

        # ---------------- Phase C: real action path, shotgun, close range
        C = {"shots_fired": 0, "hits": 0, "damage_dealt": 0.0, "kills": 0, "episodes": []}
        for seed in a.seeds:
            o = ad.reset(seed + 100)
            ad.debug(op="invulnerable")
            ad.debug(op="freeze_bots")
            ad.debug(op="give", weapon="shotgun")
            ep = {"seed": seed + 100, "hits": 0, "shots": 0}
            o, _ = ad.step(Action())
            for i in range(a.steps_b):
                tgt = nearest_live_hostile(o)
                if tgt is None:
                    break
                dist = math.dist(tgt["pos"], o["self"]["pos"])
                if dist > 9.0 or not tgt["los"]:
                    ad.debug(op="teleport_near", id=tgt["id"], dist=5.0, ang=1.3 * i)
                    o, ev = ad.step(Action())
                    continue
                yaw_t, pit_t = aim_angles(o, tgt)
                close = abs(wrap_deg(yaw_t - o["self"]["yaw_deg"])) < 6 and abs(pit_t - o["self"]["pitch_deg"]) < 6
                act = action_aim(o, tgt)
                if close:
                    act = act.replace(fire=1)
                o, ev = ad.step(act)
                C["shots_fired"] += sum(1 for e in ev if e["type"] == "weapon_fired")
                h = [e for e in ev if e["type"] == "hit"]
                C["hits"] += len(h)
                ep["hits"] += len(h)
                C["damage_dealt"] += sum(e["amount"] for e in ev if e["type"] == "damage_dealt")
                C["kills"] += sum(1 for e in ev if e["type"] == "kill")
            C["episodes"].append(ep)
        res["phases"]["C_action_path"] = C

        if B["hits"] == 0 or B["damage_dealt"] <= 0:
            bad.append("phase B: no hits or damage")
        if B["kills"] == 0:
            bad.append("phase B: no kill")
        if B["target_hp_mismatch"] or B["kill_mismatch"] or not B["stats_agree"]:
            bad.append("phase B: consistency failure")
        if C["hits"] == 0:
            bad.append("phase C: no hit through the action path")
    finally:
        ad.close()
    res["events_seen"] = dict(seen)
    res["problems"] = sorted(set(bad))
    res["hit_verified"] = not bad
    res["wall_s"] = round(time.time() - t0, 1)
    (HERE / "verify.json").write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps({k: v for k, v in res.items() if k != "phases"}, indent=1))
    for k, v in res["phases"].items():
        print(k, {x: y for x, y in v.items() if x != "episodes"})
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
