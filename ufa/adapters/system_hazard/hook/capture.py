"""Scripted run on the shipped start. Proves that shots land, then replays it for determinism.

    python ufa/adapters/system_hazard/hook/capture.py [out.json]

The route is the one a player takes: side step, jump the bench at the gap, leave by the east door,
go round to the west door, reach the corpse at (-8.6, -35.6), take its pack and magazine, reload,
then fight the walker near the next corpse. All steering uses the canonical yaw, pitch and
position, so it also confirms the frame conversion. The route finder reads a floor plan from the
game and is not something the policy sees.
"""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]))
sys.path.insert(0, str(HERE))
from nav import Runner, bfs, grid                                  # noqa: E402
from ufa.adapters.system_hazard.adapter import SystemHazardAdapter  # noqa: E402
from ufa.contract import Action                                     # noqa: E402

SHOT = HERE.parent / "screenshot.png"


class NetWatch(threading.Thread):
    """Every endpoint the game process holds, polled from netstat."""
    def __init__(self, ad):
        super().__init__(daemon=True)
        self.ad, self.seen, self.polls, self.stop = ad, set(), 0, False

    def run(self):
        while not self.stop:
            pid = getattr(self.ad, "pid", None)
            if pid:
                out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
                self.polls += 1
                for ln in out.splitlines():
                    p = ln.split()
                    if p and p[-1] == str(pid):
                        self.seen.add(" ".join(p[:3]))
            time.sleep(0.5)


def route(ad, o):
    R = Runner(ad)
    R.o = o
    scan = ad._ch.request({"cmd": "scan"})
    rows = grid(ad, 0.1, [i for i in scan["items"] if i["type"] == "OpenDoor"])
    R.st(Action(move=4)); R.st(Action(move=4))
    while R.o["self"]["pos"][1] < 5.3 and R.o["tick"] < 60:
        R.st(Action(move=1))
    for _ in range(5):
        R.st(Action(turn=1))
    for _ in range(4):
        R.st(Action())
    R.st(Action(move=1, jump=1))
    for _ in range(20):
        R.st(Action(move=1))
        if R.o["self"]["pos"][1] > 7.2:
            break
    p = R.o["self"]["pos"]
    R.follow(bfs(rows, (p[0], p[1]), (17, -30.2)))
    R.go(9, -30.2, radius=1.0)
    p = R.o["self"]["pos"]
    R.follow(bfs(rows, (p[0], p[1]), (-23.1, -22.4)), abort=lambda o: o["self"]["ammo_reserve"] > 0)
    print("corpse", R.o["tick"], R.o["self"]["ammo_reserve"], R.o["extra"]["energy_packs"], R.o["self"]["hp"])
    R.st(Action(reload=1))
    R.st(Action())
    print("after reload: ammo", R.o["self"]["ammo_mag"], "hp", R.o["self"]["hp"])
    shot = False
    for _ in range(30):
        v = [a for a in R.o["actors"] if a["los"]]
        if not v or R.o["episode"]["done"]:
            break
        R.shoot(v[0]["id"], 12)
        if not shot and R.o["extra"]["hits"] > 0:
            shot = ad.screenshot(SHOT)
    # the corpse that holds an energy pack, then the use verb
    p = R.o["self"]["pos"]
    if not R.o["episode"]["done"]:
        R.follow(bfs(rows, (p[0], p[1]), (-8.6, -35.6)), abort=lambda o: o["extra"]["energy_packs"] > 0)
        print("pack", R.o["tick"], R.o["self"]["pos"], R.o["extra"]["energy_packs"], R.o["self"]["hp"])
        R.st(Action(use=1))
        R.st(Action())
        print("after use: hp", R.o["self"]["hp"], "packs", R.o["extra"]["energy_packs"])
    return R


def sig(o):
    return (round(o["game_time_s"], 4), [round(x, 3) for x in o["self"]["pos"]], round(o["self"]["yaw_deg"], 3),
            o["self"]["hp"], o["self"]["ammo_mag"],
            [(a["id"], [round(x, 3) for x in a["pos"]], a["hp"], a["los"]) for a in o["actors"]],
            [e["type"] for e in o["events"]])


def replay(ad, acts):
    sigs = [sig(ad.reset(1))]
    for code in acts:
        o, _ = ad.step(Action.decode(code))
        sigs.append(sig(o))
    return sigs


def first_diff(a, b):
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), None)


def main():
    ad = SystemHazardAdapter()
    net = NetWatch(ad)
    net.start()
    out = {}
    try:
        ad.launch(1, {})
        R = route(ad, ad.reset(1))
        kinds = sorted({e["type"] for e in R.seen})
        ex = R.o["extra"]
        out.update(steps=len(R.acts), shots=ex["shots"], hits=ex["hits"], kills=ex["kills_agent"],
                   events=kinds, hit_verified=ex["hits"] > 0, end_hp=R.o["self"]["hp"],
                   cadence_s_per_step=R.o["game_time_s"] / R.o["tick"])
        print(json.dumps(out))
        a = replay(ad, R.acts)
        b = replay(ad, R.acts)
        out["replay_same_process_first_diff"] = first_diff(a, b)
        ad.close()
        ad.launch(1, {})
        c = replay(ad, R.acts)
        i = first_diff(a, c)
        out["replay_relaunch_first_diff"] = i
        if i is not None:
            out["relaunch_example"] = [a[i], c[i]]
        out["replay_steps"] = len(a) - 1
    finally:
        net.stop = True
        ad.close()
    out["net_polls"] = net.polls
    out["net_endpoints"] = sorted(net.seen)
    print(json.dumps(out, indent=1))
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
