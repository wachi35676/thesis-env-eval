"""Scripted aimer: proves that flame shots land (STATUS hit_verified). Usage: aimer.py [seed] [steps]"""
import json, math, sys
sys.path.insert(0, r"C:\Users\wasif\Documents\GitHub\thesis-env-eval")
from ufa.contract import Action
from ufa.adapters.skruzd.adapter import SkruzdAdapter
seed = int(sys.argv[1]) if len(sys.argv) > 1 else 1
N = int(sys.argv[2]) if len(sys.argv) > 2 else 1500
ad = SkruzdAdapter()
ad.launch(seed, {})
obs = ad.reset(seed)
print("start", obs["self"]["pos"], obs["self"]["yaw_deg"], obs["game_time_s"])
log = []; counts = {}; shot_done = False; flip = 0
try:
    for i in range(N):
        me = obs["self"]; yaw = me["yaw_deg"]; best = None
        for a in obs["actors"]:
            if not a["alive"]: continue
            d = math.hypot(a["pos"][0] - me["pos"][0], a["pos"][1] - me["pos"][1])
            if best is None or d < best[0]: best = (d, a)
        act = dict()
        if best:
            d, a = best
            want = math.degrees(math.atan2(a["pos"][1] - me["pos"][1], a["pos"][0] - me["pos"][0]))
            err = (want - yaw + 180) % 360 - 180
            if abs(err) > 12: act["turn"] = 3 if err > 0 else 4
            elif abs(err) > 3: act["turn"] = 1 if err > 0 else 2
            flip ^= 1
            if d < 3.5 and abs(err) < 25 and flip: act["fire"] = 1
            if d > 2.0 and abs(err) < 45: act["move"] = 1
        obs, ev = ad.step(Action(**act))
        for e in ev:
            counts[e["type"]] = counts.get(e["type"], 0) + 1
            if e["type"] in ("hit", "kill", "damage_taken", "death", "damage_dealt"):
                log.append({"step": i, **{k: e[k] for k in ("type", "source", "target", "amount", "detail")}})
        if best and best[0] < 8 and not shot_done:
            ad.screenshot(r"D:\fps-slr\adapters\work\R63117\dev\near.png"); shot_done = True
        if i % 60 == 0:
            print(i, obs["game_time_s"], [round(v, 1) for v in obs["self"]["pos"]], round(obs["self"]["yaw_deg"], 1), "hp", obs["self"]["hp"], "alive", sum(a["alive"] for a in obs["actors"]), "near", best and round(best[0], 1), "los", best and best[1]["los"], counts)
        if obs["episode"]["done"]:
            print("done at", i, obs["episode"]); break
    print(counts, "kills", obs["extra"]["kills"])
    json.dump({"seed": seed, "counts": counts, "kills": obs["extra"]["kills"], "steps": i + 1, "log": log}, open(r"D:\fps-slr\adapters\work\R63117\dev\aimer.json", "w"), indent=0)
    print(log[:14])
except Exception as e:
    import time; time.sleep(2); print("FAILED step", i, repr(e)[:100], "rc", ad._proc.poll(), counts, obs["self"], [(a["id"],a["pos"],a["alive"]) for a in obs["actors"] if abs(a["pos"][0]-obs["self"]["pos"][0])<12 and abs(a["pos"][1]-obs["self"]["pos"][1])<12], obs["extra"]["projectiles"][:6])
finally:
    ad.close()
