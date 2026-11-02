"""List each shipped map's monsters near the spawn, to choose the default map. One game process."""
import json, math, struct, sys
from pathlib import Path
from ufa.adapters.librequake.adapter import LibreQuakeAdapter, DATA

def maps():
    out = []
    for pak in sorted((DATA / "id1").glob("pak*.pak")):
        b = pak.read_bytes()
        ofs, ln = struct.unpack("<ii", b[4:12])
        for i in range(ln // 64):
            name = b[ofs + i * 64: ofs + i * 64 + 56].split(b"\0")[0].decode("latin1")
            if name.startswith("maps/") and name.endswith(".bsp"):
                out.append(name[5:-4])
    return out

ad = LibreQuakeAdapter()
ad.launch(1, {})
rows = []
for m in maps():
    if m.startswith("b_") or m.startswith("lqdm") or m.startswith("dm"):
        continue
    ad.config["map"] = m
    try:
        o = ad.reset(1)
    except Exception as e:
        rows.append((m, "fail", str(e)[:60]))
        continue
    p = o["self"]["pos"]
    ds = sorted(math.dist(p, a["pos"]) for a in o["actors"])
    rows.append((m, len(o["actors"]), sum(bool(a["los"]) for a in o["actors"]), [round(d) for d in ds[:4]], o["extra"]["total_monsters"]))
    print(rows[-1], flush=True)
ad.close()
