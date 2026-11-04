"""Pass 2: shipped start route to the first fight, then the core aim macro (look) fights; replay x2 + relaunch."""
import json, sys
from pathlib import Path
REPO = Path(r"C:\Users\wasif\Documents\GitHub\thesis-env-eval")
sys.path.insert(0, str(REPO)); sys.path.insert(0, str(REPO / "ufa/adapters/system_hazard/hook"))
import nav
from nav import Runner, bfs, grid
from ufa.adapters.system_hazard.adapter import SystemHazardAdapter
from ufa.contract import Action
from ufa.aim import ActionResolver
import importlib.util
spec = importlib.util.spec_from_file_location("cap", str(REPO / "ufa/adapters/system_hazard/hook/capture.py"))

objs = []
class R2(Runner):
    def st(s, a):
        objs.append(a); return super().st(a)

def route(ad, o):
    R = R2(ad); R.o = o
    scan = ad._ch.request({"cmd": "scan"})
    rows = grid(ad, 0.1, [i for i in scan["items"] if i["type"] == "OpenDoor"])
    R.st(Action(move=4)); R.st(Action(move=4))
    while R.o["self"]["pos"][1] < 5.3 and R.o["tick"] < 60: R.st(Action(move=1))
    for _ in range(5): R.st(Action(turn=1))
    for _ in range(4): R.st(Action())
    R.st(Action(move=1, jump=1))
    for _ in range(20):
        R.st(Action(move=1))
        if R.o["self"]["pos"][1] > 7.2: break
    p = R.o["self"]["pos"]
    R.follow(bfs(rows, (p[0], p[1]), (17, -30.2))); R.go(9, -30.2, radius=1.0)
    p = R.o["self"]["pos"]
    R.follow(bfs(rows, (p[0], p[1]), (-23.1, -22.4)), abort=lambda o: o["self"]["ammo_reserve"] > 0)
    print("corpse", R.o["tick"], R.o["self"]["ammo_reserve"])
    R.st(Action(reload=1)); R.st(Action())
    res = ActionResolver(ad).configure(ad.capabilities()); res.reset(1)
    n_aim = 0
    for _ in range(80):
        if R.o["episode"]["done"]: break
        if not any(a["los"] for a in R.o["actors"]): break
        act = res(Action(aim=1), R.o)
        n_aim += 1
        R.st(act)
    print("aim steps", n_aim, "res macro", dict(res.macro.counters))
    return R

def sig(o):
    return (round(o["game_time_s"], 4), [round(x, 3) for x in o["self"]["pos"]], round(o["self"]["yaw_deg"], 3), round(o["self"]["pitch_deg"], 3),
            o["self"]["hp"], o["self"]["ammo_mag"],
            [(a["id"], [round(x, 3) for x in a["pos"]], a["hp"], a["los"]) for a in o["actors"]], [e["type"] for e in o["events"]])
def replay(ad):
    s = [sig(ad.reset(1))]
    for a in objs:
        o, _ = ad.step(a); s.append(sig(o))
    return s
def fd(a, b): return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)

ad = SystemHazardAdapter(); out = {}
try:
    ad.launch(1, {})
    R = route(ad, ad.reset(1))
    ex = R.o["extra"]
    out.update(steps=len(objs), shots=ex["shots"], hits=ex["hits"], kills=ex["kills_agent"], looks=sum(1 for a in objs if a.look is not None))
    print(json.dumps(out))
    a = replay(ad); b = replay(ad)
    out["same_process_first_diff"] = fd(a, b)
    ad.close(); ad.launch(1, {})
    c = replay(ad)
    out["relaunch_first_diff"] = fd(a, c)
    if out["relaunch_first_diff"] is not None: out["example"] = [a[out["relaunch_first_diff"]], c[out["relaunch_first_diff"]]]
finally:
    ad.close()
print(json.dumps(out, indent=1))
Path("macro_fight.json").write_text(json.dumps(out, indent=1))
