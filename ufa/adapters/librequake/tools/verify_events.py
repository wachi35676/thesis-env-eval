"""Private verification of events a random agent rarely reaches: death, respawn, secret, intermission.

Death is real: a body that walks in and does not shoot. The secret and the level end are reached
with the engine's cheat commands (noclip, setpos) to the map's own trigger brushes, so the triggers
and the game code that fire are the shipped ones. The cheats are used here only, never by the adapter.
"""
import collections, re, struct
from ufa.adapters.librequake.adapter import LibreQuakeAdapter, DATA
from ufa.contract import Action

def bsp(map_name):
    for pak in sorted((DATA / "id1").glob("pak*.pak")):
        b = pak.read_bytes()
        ofs, ln = struct.unpack("<ii", b[4:12])
        for i in range(ln // 64):
            n = b[ofs + i * 64: ofs + i * 64 + 56].split(b"\0")[0].decode("latin1")
            if n == f"maps/{map_name}.bsp":
                fo, fl = struct.unpack("<ii", b[ofs + i * 64 + 56: ofs + i * 64 + 64])
                return b[fo: fo + fl]
    raise SystemExit("no map")

def trigger_centres(data, classname):
    eo, el = struct.unpack("<ii", data[4:12])
    mo, ml = struct.unpack("<ii", data[4 + 14 * 8: 4 + 14 * 8 + 8])
    ents = data[eo: eo + el].decode("latin1")
    out = []
    for blk in re.findall(r"\{[^}]*\}", ents):
        kv = dict(re.findall(r'"([^"]*)"\s+"([^"]*)"', blk))
        if kv.get("classname") == classname and kv.get("model", "").startswith("*"):
            mins = struct.unpack("<3f", data[mo + 64 * int(kv["model"][1:]):][:12])
            maxs = struct.unpack("<3f", data[mo + 64 * int(kv["model"][1:]) + 12:][:12])
            out.append([(a + b) / 2 for a, b in zip(mins, maxs)])
    return out

MAP = "lq_e0m6"
ad = LibreQuakeAdapter()
ad.launch(3, {"map": MAP})
data = bsp(MAP)
ev = collections.Counter()
def run(a, n):
    o = None
    for _ in range(n):
        o, evs = ad.step(a)
        for e in evs:
            ev[e["type"]] += 1
            print("  ", e["type"], e["tick"], e["source"], e["target"], e["amount"], e["detail"], flush=True) if e["type"] in ("death", "respawn", "objective", "round_end", "level_change") else None
    return o
o = ad.reset(3)
for t in range(400):
    o = run(Action(move=1, turn=3 if t % 30 < 6 else 0), 10)
    if not o["self"]["alive"]:
        break
print("dead?", not o["self"]["alive"], o["tick"], o["self"]["hp"])
run(Action(), 20)
o = run(Action(jump=1), 2); o = run(Action(), 2); o = run(Action(jump=1), 60)
print("after press: alive", o["self"]["alive"], "hp", o["self"]["hp"], "pos", o["self"]["pos"], dict(ev))

o = ad.reset(3)
ad._raw("C noclip"); ad._raw("C god"); ad._raw("C notarget")
secs = trigger_centres(data, "trigger_secret")
print("secrets", len(secs), secs[:3])
for c in secs[:1]:
    ad._raw(f"C setpos {c[0]} {c[1]} {c[2]}")
    ad._raw("C noclip"); o = run(Action(), 6); ad._raw("C noclip")
print("found", o["extra"]["found_secrets"], o["extra"]["total_secrets"])
ch = trigger_centres(data, "trigger_changelevel")
print("exits", ch)
if ch:
    c = ch[0]
    ad._raw(f"C setpos {c[0]} {c[1]} {c[2]}")
    ad._raw("C noclip"); o = run(Action(), 30)
    print("episode", o["episode"], o["extra"]["map"])
print(dict(ev))
ad.close()
