"""Scripted aimer: proves shots land through the canonical action path. Writes aim_result.json."""
import json, math, sys, collections
sys.path.insert(0, r"C:\Users\wasif\Documents\GitHub\thesis-env-eval")
from ufa.adapters.rexuiz_nexuiz_classic.adapter import RexuizAdapter
from ufa.contract import Action
ad = RexuizAdapter()
res = {}
try:
    ad.launch(1, {})
    obs = ad.reset(11)
    print("reset ok", obs["tick"], flush=True)
    # eye height while crouched, sv_time per step
    t0 = obs["extra"]["sv_time"]
    eyes = []
    for c in [0, 1, 1, 1, 1, 0, 0, 0, 0]:
        o, _ = ad.step(Action(crouch=c))
        eyes.append((c, o["extra"]["eye_height_now"], o["self"]["crouched"], o["self"]["pos"][2]))
    res["eye"] = eyes
    res["sv_time_per_step"] = (o["extra"]["sv_time"] - t0) / len(eyes)
    cnt = collections.Counter(); first = {}; samples = []
    N = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    obs = o
    for i in range(N):
        me = obs["self"]
        tg = [a for a in obs["actors"] if a["alive"] and a["los"]]
        act = dict(move=0, turn=0, pitch=0, fire=0)
        if not me["alive"]:
            act = dict(move=0, turn=0, pitch=0, fire=int(i % 6 == 0))
        elif tg:
            t = min(tg, key=lambda a: math.dist(a["pos"], me["pos"]))
            dx, dy, dz = (t["pos"][k] - me["pos"][k] for k in range(3))
            yaw = math.degrees(math.atan2(dy, dx)); h = math.hypot(dx, dy)
            pit = math.degrees(math.atan2(dz, h))
            ey = (yaw - me["yaw_deg"] + 180) % 360 - 180; ep = pit - me["pitch_deg"]
            if abs(ey) > 18: act["turn"] = 3 if ey > 0 else 4
            elif abs(ey) > 5: act["turn"] = 1 if ey > 0 else 2
            if abs(ep) > 5: act["pitch"] = 1 if ep > 0 else 2
            act["fire"] = int(abs(ey) < 7 and abs(ep) < 7)
            if h > 300: act["move"] = 1
        else:
            act["move"] = 1; act["turn"] = 1 if (i // 40) % 2 else 0
        obs, ev = ad.step(Action(**act))
        for e in ev:
            cnt[e["type"]] += 1
            first.setdefault(e["type"], e)
            if e["type"] in ("kill", "hit", "death", "damage_taken") and len(samples) < 40:
                samples.append(e)
        if i % 500 == 0:
            print(i, dict(cnt), flush=True)
    res.update(events=dict(cnt), first=first, samples=samples, frags=obs["extra"]["frags"])
    res["shot"] = ad.screenshot(r"D:\fps-slr\adapters\work\R64445\dev\aim.png")
finally:
    ad.close()
json.dump(res, open(r"D:\fps-slr\adapters\work\R64445\dev\aim_result.json", "w"), indent=1, default=str)
print(json.dumps({k: res.get(k) for k in ("eye", "sv_time_per_step", "events", "frags", "shot")}))
