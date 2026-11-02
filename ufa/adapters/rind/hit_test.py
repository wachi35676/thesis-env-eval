"""Recheck for Rind (R15687). Run alone, after memguard. Writes dev/recheck.json.

aimer    : contract actions only, default config, laser. hit, damage_dealt, kill, damage taken
           by source, eye height range, step cadence on the engine clock.
overheat : fires until the gun overheats, then reads the game's own dt driven cooling timer.
fall     : walks in each of 8 headings until the body leaves the arena.
grenade  : alt_attacks, pitches down and throws at its own feet.
"""
import collections
import json
import math
import sys

sys.path.insert(0, r"C:\Users\wasif\Documents\GitHub\thesis-env-eval")
from ufa.adapters.rind.adapter import RindAdapter
from ufa.contract import Action, wrap_deg

OUT = r"D:\fps-slr\adapters\work\R15687\dev\recheck.json"
LOG = r"D:\fps-slr\adapters\work\R15687\dev\game_recheck.log"
out = {}


def aim_action(o, i):
    s = o["self"]
    eye = [s["pos"][0], s["pos"][1], s["pos"][2] + o["extra"]["eye_height_now"]]
    best, bd = None, 1e9
    for e in o["actors"]:
        if e["los"]:
            d = math.dist(eye, e["centre"])
            if d < bd:
                best, bd = e, d
    act = {}
    if best is not None:
        dx, dy, dz = (best["centre"][k] - eye[k] for k in range(3))
        dyaw = wrap_deg(math.degrees(math.atan2(dy, dx)) - s["yaw_deg"])
        dp = math.degrees(math.atan2(dz, math.hypot(dx, dy))) - s["pitch_deg"]
        if abs(dyaw) > 18:
            act["turn"] = 3 if dyaw > 0 else 4
        elif abs(dyaw) > 4.6:
            act["turn"] = 1 if dyaw > 0 else 2
        if abs(dp) > 4.6:
            act["pitch"] = 1 if dp > 0 else 2
        width = math.degrees(math.atan2(1.2, max(bd, 0.1)))
        if abs(dyaw) <= max(width, 4.6) and abs(dp) <= max(width, 4.6):
            act["fire"] = 1
    if o["extra"]["in_heal_zone"] and s["hp"] < 80:
        act["use"] = 1
    return Action(**act)


def tally(rows, ev):
    for e in ev:
        rows["counts"][e["type"]] += 1
        if e["type"] in ("hit", "damage_dealt", "kill", "damage_taken", "death", "pickup"):
            key = f'{e["type"]}|{e["source"]}|{str(e["detail"]).split(":")[0]}'
            rows["by_source"][key] += 1
            if e["type"] in ("damage_dealt", "damage_taken"):
                rows["amount"][e["type"]] += e["amount"] or 0.0


a = RindAdapter()
a.launch(1, {"log_path": LOG, "debug_validate": True})
try:
    # ------------------------------------------------------------ aimer
    res = []
    dts = []
    drift = 0.0
    eyes = []
    for seed in (11, 12, 13, 14, 15, 16, 17, 18):
        o = a.reset(seed)
        r = {"counts": collections.Counter(), "by_source": collections.Counter(), "amount": collections.Counter()}
        prev = o["game_time_s"]
        for i in range(3000):
            o, ev = a.step(aim_action(o, i))
            dts.append(o["game_time_s"] - prev)
            prev = o["game_time_s"]
            drift = max(drift, abs(o["game_time_s"] - o["extra"]["virtual_clock_s"]))
            eyes.append(o["extra"]["eye_height_now"])
            tally(r, ev)
            if o["episode"]["done"]:
                break
        row = {"seed": seed, "steps": i + 1, "t": o["game_time_s"], "score": o["extra"]["score"],
               "reason": o["episode"]["reason"], "others_died": o["extra"]["enemy_deaths_not_by_agent"],
               "max_actors_seen": None, "counts": dict(r["counts"]), "by_source": dict(r["by_source"]),
               "amount": {k: round(v, 2) for k, v in r["amount"].items()}}
        print(row, flush=True)
        res.append(row)
    total = collections.Counter()
    for row in res:
        total.update(row["counts"])
    out["aimer"] = {"episodes": res, "total": dict(total),
                    "dmg_dealt": round(sum(r["amount"].get("damage_dealt", 0) for r in res), 2),
                    "dmg_taken": round(sum(r["amount"].get("damage_taken", 0) for r in res), 2),
                    "seeds_with_hit": sum(1 for r in res if r["counts"].get("hit")),
                    "seeds_with_kill": sum(1 for r in res if r["counts"].get("kill")),
                    "deaths": sum(1 for r in res if r["reason"] == "death")}
    dts_ms = [round(d * 1000, 3) for d in dts]
    out["cadence"] = {"steps": len(dts), "dt_ms_min": min(dts_ms), "dt_ms_max": max(dts_ms),
                      "dt_ms_mean": round(sum(dts_ms) / len(dts_ms), 4),
                      "max_abs_gap_to_virtual_clock_s": round(drift, 5)}
    out["eye"] = {"min": min(eyes), "max": max(eyes), "n": len(eyes)}

    # ------------------------------------------------------------ overheat
    o = a.reset(31)
    trace = []
    for i in range(60):
        o, ev = a.step(Action(fire=1))
        c = o["extra"]["gun_cooling_s"]
        if c > 0 or trace:
            trace.append(c)
        if o["episode"]["done"]:
            break
    drops = [round(trace[k] - trace[k + 1], 4) for k in range(len(trace) - 1) if trace[k + 1] > 0]
    out["overheat"] = {"cooling_first": trace[:3], "drops_s": sorted(set(drops)), "n": len(drops)}
    print(out["overheat"], flush=True)

    # ------------------------------------------------------------ fall
    falls = []
    for h in range(8):
        o = a.reset(40 + h)
        for _ in range(h):
            o, _ev = a.step(Action(turn=3))
        evs = []
        for i in range(250):
            o, ev = a.step(Action(move=1, fire=0, jump=1 if i % 3 == 0 else 0))
            evs += [e for e in ev if e["type"] in ("damage_taken", "death")]
            if o["episode"]["done"]:
                break
        last = [(e["type"], e["source"], e["detail"], e["amount"]) for e in evs[-3:]]
        falls.append({"heading": h, "t": o["game_time_s"], "z": o["self"]["pos"][2], "last": last})
        print(falls[-1], flush=True)
    out["fall"] = falls
finally:
    a.close()

# -------------------------------------------------------------- own grenade, separate process
b = RindAdapter()
b.launch(2, {"log_path": LOG, "debug_validate": True, "alt_attacks": True})
try:
    rows = []
    for seed in (51, 52, 53):
        o = b.reset(seed)
        for _ in range(8):
            o, _ev = b.step(Action(pitch=2))
        o, ev = b.step(Action(next_weapon=1))
        evs = list(ev)
        for i in range(30):
            o, ev = b.step(Action())
            evs += ev
            if o["episode"]["done"]:
                break
        rows.append({"seed": seed, "pitch": o["self"]["pitch_deg"], "hp": o["self"]["hp"],
                     "ev": [(e["type"], e["source"], e["detail"], e["amount"]) for e in evs
                            if e["type"] in ("damage_taken", "death", "hit", "damage_dealt", "kill")]})
        print(rows[-1], flush=True)
    # punch and grenade at enemies, only to show the opt-in still reaches them
    mixed = collections.Counter()
    for seed in (61, 62, 63, 64):
        o = b.reset(seed)
        for i in range(600):
            act = aim_action(o, i).to_dict()
            near = [e for e in o["actors"] if e["los"]]
            if near and act.get("fire"):
                act["reload"] = 1
                if i % 30 == 0:
                    act["next_weapon"] = 1
            o, ev = b.step(Action(**act))
            for e in ev:
                if e["type"] in ("hit", "kill", "damage_dealt", "damage_taken", "death"):
                    mixed[f'{e["type"]}|{e["source"]}|{e["detail"]}'] += 1
            if o["episode"]["done"]:
                break
    out["alt_attacks"] = {"self_grenade": rows, "mixed": dict(mixed)}
    print(dict(mixed), flush=True)
finally:
    b.close()
json.dump(out, open(OUT, "w"), indent=1)
print("written", OUT)
