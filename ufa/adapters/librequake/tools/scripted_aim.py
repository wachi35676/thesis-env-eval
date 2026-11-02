"""Private verification: a scripted aimer proves shots land, then a passive body dies and respawns.

Not part of the smoke harness. It drives the adapter's public step() only, except that the
level-end check uses the console to reach an intermission that a short run cannot reach.
"""
import collections, json, math, sys
from ufa.adapters.librequake.adapter import LibreQuakeAdapter
from ufa.contract import Action, wrap_deg

def aim(o):
    me = o["self"]
    eye = [me["pos"][0], me["pos"][1], me["pos"][2] + 22]
    best = None
    for a in o["actors"]:
        if a["alive"] and a["los"]:
            d = math.dist(eye, a["pos"])
            if best is None or d < best[0]:
                best = (d, a)
    if best is None:
        return None
    d, a = best
    dx, dy, dz = (a["pos"][i] - eye[i] for i in range(3))
    want_yaw = math.degrees(math.atan2(dy, dx))
    want_pitch = math.degrees(math.atan2(dz + 4, math.hypot(dx, dy)))
    ey = wrap_deg(want_yaw - me["yaw_deg"])
    ep = want_pitch - me["pitch_deg"]
    turn = 0
    if ey > 14: turn = 3
    elif ey < -14: turn = 4
    elif ey > 4.6: turn = 1
    elif ey < -4.6: turn = 2
    pitch = 1 if ep > 4.6 else 2 if ep < -4.6 else 0
    return turn, pitch, abs(ey) < 12, d

ad = LibreQuakeAdapter()
ad.launch(7, {"map": sys.argv[1] if len(sys.argv) > 1 else "lq_e0m6"})
ev = collections.Counter()
samples = {}
o = ad.reset(7)
for t in range(4000):
    r = aim(o) if o["self"]["alive"] else None
    if not o["self"]["alive"]:
        a = Action(fire=t % 2)                       # a button press restarts, as the game asks
    elif r is None:
        a = Action(move=1, turn=3 if t % 40 < 8 else 0, jump=1 if t % 25 == 0 else 0)
    else:
        a = Action(turn=r[0], pitch=r[1], fire=1 if r[2] else 0, move=1 if r[3] > 500 else 0)
    o, evs = ad.step(a)
    for e in evs:
        ev[e["type"]] += 1
        samples.setdefault(e["type"], e)
    if t % 500 == 0:
        print(t, dict(ev), o["extra"]["killed_monsters"], o["self"]["hp"], o["self"]["pos"], flush=True)
print("EVENTS", dict(ev))
print(json.dumps(samples)[:1800])
# level end, through the game's own changelevel path
ad._raw("C changelevel lq_e0m7")
for t in range(120):
    o, evs = ad.step(Action())
    for e in evs:
        ev[e["type"]] += 1
print("after changelevel", o["extra"]["map"], o["episode"], o["self"]["alive"], dict(ev))
ad.close()
