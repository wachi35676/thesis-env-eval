"""Scripted aimer: proves shots land through the canonical action path. Writes aim_result.json."""
import collections
import json
import math
import sys

sys.path.insert(0, r"C:\Users\wasif\Documents\GitHub\thesis-env-eval")
from ufa.adapters.open_quartz.adapter import OpenQuartzAdapter
from ufa.contract import Action

OUT = r"D:\fps-slr\adapters\work\R61888\dev"
N = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
cfg = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
ad = OpenQuartzAdapter()
res = {}
try:
    ad.launch(1, cfg)
    obs = ad.reset(11)
    print("reset ok", obs["tick"], len(obs["actors"]), obs["self"]["pos"], flush=True)
    t0 = obs["extra"]["sv_time"]
    for _ in range(9):
        obs, _e = ad.step(Action())
    res["sv_time_per_step"] = (obs["extra"]["sv_time"] - t0) / 9
    res["eye"] = obs["extra"]["eye_height_now"]
    cnt = collections.Counter()
    first = {}
    samples = []
    for i in range(N):
        me = obs["self"]
        tg = [a for a in obs["actors"] if a["alive"] and a["los"]]
        act = dict(move=0, turn=0, pitch=0, fire=0)
        if not me["alive"]:
            act = dict(move=0, turn=0, pitch=0, fire=int(i % 6 == 0))
        elif tg:
            t = min(tg, key=lambda a: math.dist(a["pos"], me["pos"]))
            dx, dy, dz = (t["pos"][k] - me["pos"][k] for k in range(3))
            yaw = math.degrees(math.atan2(dy, dx))
            h = math.hypot(dx, dy)
            pit = math.degrees(math.atan2(dz, h))
            ey = (yaw - me["yaw_deg"] + 180) % 360 - 180
            ep = pit - me["pitch_deg"]
            if abs(ey) > 18:
                act["turn"] = 3 if ey > 0 else 4
            elif abs(ey) > 5:
                act["turn"] = 1 if ey > 0 else 2
            if abs(ep) > 5:
                act["pitch"] = 1 if ep > 0 else 2
            act["fire"] = int(abs(ey) < 7 and abs(ep) < 7)
            if h > 300:
                act["move"] = 1
        else:
            act["move"] = 1
            act["turn"] = 1 if (i // 40) % 2 else 0
            if abs(me["pitch_deg"]) > 5:
                act["pitch"] = 2 if me["pitch_deg"] > 0 else 1
        obs, ev = ad.step(Action(**act))
        if i > 200 and "alive_shot" not in res and obs["self"]["alive"] and any(
                a["alive"] and a["los"] and math.dist(a["pos"], obs["self"]["pos"]) < 500 for a in obs["actors"]):
            res["alive_shot"] = ad.screenshot(OUT + "/view.png")
        for e in ev:
            cnt[e["type"]] += 1
            first.setdefault(e["type"], e)
            if e["type"] in ("kill", "hit", "death", "damage_taken") and len(samples) < 40:
                samples.append(e)
        if i % 500 == 0:
            print(i, dict(cnt), obs["extra"]["frags"], flush=True)
    res.update(events=dict(cnt), first=first, samples=samples, frags=obs["extra"]["frags"],
               actors=[(a["name"], a["pos"]) for a in obs["actors"]])
    res["shot"] = ad.screenshot(OUT + r"\aim.png")
finally:
    ad.close()
json.dump(res, open(OUT + r"\aim_result.json", "w"), indent=1, default=str)
print(json.dumps({k: res.get(k) for k in ("eye", "sv_time_per_step", "events", "frags", "shot")}))
