"""gates_rf.py: the UN8-RF refill causes of Unvanquished (2026-12-14, brief BRIEF-NEWCAUSES-2026-12-14.md, D164, D167(d), D169).

Written BEFORE any build or run of these causes. No draft predicate of this file was evaluated on any stream (RL1, RLP, spent or other)
before the design commit. The frozen tracker (bugs-work/more8/un8.py) and the frozen gate table (gates8.py) are imported unchanged; this
file only ADDS four features and six causes on bits 37..42 of the same code word (the frozen bits 0..36 are unchanged; bit 43 would
overflow the signed 64 bit channel score + code * 2^20, so six is the channel's limit).

New features (False on every step where the frozen F has neither H nor HB, i.e. not alive, the first alive step of a life, or no rifle or
blaster hit on an enemy player this step). "Nearest hit body" = the body of this step's hit events with the smallest squared 3D distance
(own pos 1/100 unit, body pos 1/10 unit read as 1/100, as the frozen d2min), the first one in event order on a tie, bodies absent from
obs["actors"] skipped (the frozen rule).
  dband  480 <= distance to the nearest hit body < 960 units (12 to 24 m at 40 units per metre, 10 to 20 m at 48)
  near   distance to the nearest hit body < 960 units
  lat    own horizontal velocity across the horizontal line to the nearest hit body >= 200 units per second
         (cross^2 >= 20000^2 * h2, cross = vx*dy - vy*dx in 1/100 units, h2 = dx^2 + dy^2 > 0; exact integers, __int128 in C++)
  close  own horizontal velocity toward the nearest hit body >= 200 units per second (dot > 0 and dot^2 >= 20000^2 * h2,
         dot = vx*dx + vy*dy)
"""
from __future__ import annotations

import sys
from pathlib import Path

_M8 = str(Path(__file__).resolve().parents[1] / "more8")
if _M8 not in sys.path:
    sys.path.insert(0, _M8)
import gates8 as G8  # noqa: E402
from un8 import MOD_BLASTER as G8_MOD_BLASTER, MOD_RIFLE as G8_MOD_RIFLE, Tracker, q100  # noqa: E402

RF_CAUSES = [
    # id, kind, tier, gate, family, bit
    ("UN8-RF-R01", "R", "complex", "H && run && dband", "own speed at range", 37),
    ("UN8-RF-R02", "R", "complex", "H && lat && mid && near", "strafe across the line of fire", 38),
    ("UN8-RF-R03", "R", "complex", "H && close && mid && near", "advance on the target", 39),
    ("UN8-RF-RP01", "RP", "complex", "H && fresh && lat && mid && near", "reload, strafe", 40),
    ("UN8-RF-RP02", "RP", "complex", "H && fresh && run && dband", "reload, own speed at range", 41),
    ("UN8-RF-RP03", "RP", "complex", "H && fresh && close && mid && near", "reload, advance", 42),
]
RF_IDS = [c[0] for c in RF_CAUSES]
KIND = {c[0]: c[1] for c in RF_CAUSES}
TIER = {c[0]: c[2] for c in RF_CAUSES}
GATE = {c[0]: c[3] for c in RF_CAUSES}
FAMILY = {c[0]: c[4] for c in RF_CAUSES}
BIT = {c[0]: c[5] for c in RF_CAUSES}
NEWF = ("dband", "near", "lat", "close")
# prefix (analysis only): the gate without its reflex terms; the frozen list (custom_2026_12_08.PREFIX_DROP) plus the new features
PREFIX_DROP = ("far", "mid", "run", "jog", "air", "burst", "react", "tmove", "fresh") + NEWF
D_LO2, D_HI2 = 48000 * 48000, 96000 * 96000
V2 = 20000 * 20000
assert set(BIT.values()) == set(range(37, 43)) and not set(RF_IDS) & set(G8.IDS)
assert max(G8.BIT.values()) == 36


def py_expr(g):
    return g.replace("&&", " and ").replace("||", " or ")


def c_expr(g):
    import re
    return re.sub(r"[A-Za-z_][A-Za-z_0-9]*", lambda m: ("ufa8rf." if m.group(0) in NEWF else "ufa8.") + m.group(0), g)


def prefix_expr(cid):
    return " && ".join(x.strip() for x in GATE[cid].split("&&") if x.strip() not in PREFIX_DROP)


def rf_features(obs, F):
    """The four new features of one step, from the observation and the frozen F of the same step."""
    R = {k: False for k in NEWF}
    if not (F["H"] or F["HB"]):
        return R
    me = obs["self"]
    acts = {a["id"]: a for a in obs["actors"] if a.get("kind") == "bot"}
    tg = []
    for e in obs["events"]:
        d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        if e.get("type") == "hit" and d.get("target_kind") == "client" and d.get("mod") in (G8_MOD_RIFLE, G8_MOD_BLASTER):
            tg.append(e.get("target"))
    mx = [q100(v) for v in me["pos"]]
    vx = [q100(v) for v in (me.get("vel") or [0.0, 0.0, 0.0])]
    d2min, nx = -1, None
    for tid in tg:
        a = acts.get(tid)
        if a is None:
            continue
        ax = [q100(v) for v in a["pos"]]
        d2 = (mx[0] - ax[0]) ** 2 + (mx[1] - ax[1]) ** 2 + (mx[2] - ax[2]) ** 2
        if d2min < 0 or d2 < d2min:
            d2min, nx = d2, ax
    if d2min < 0:
        return R
    R["dband"] = D_LO2 <= d2min < D_HI2
    R["near"] = d2min < D_HI2
    dx, dy = nx[0] - mx[0], nx[1] - mx[1]
    h2 = dx * dx + dy * dy
    if h2 > 0:
        cr = vx[0] * dy - vx[1] * dx
        dt = vx[0] * dx + vx[1] * dy
        R["lat"] = cr * cr >= V2 * h2
        R["close"] = dt > 0 and dt * dt >= V2 * h2
    return R



class RFTracker(Tracker):
    """The frozen Tracker, unchanged, then the four refill features of the same step."""

    def step(self, obs):
        F = super().step(obs)
        F.update(rf_features(obs, F))
        return F


_code = {i: compile(py_expr(g), i, "eval") for i, g in GATE.items()}
_pcode = {i: compile(py_expr(prefix_expr(i)), i + "-prefix", "eval") for i in RF_IDS}


def gates_of(F, ids=None):
    return [i for i in (ids or RF_IDS) if eval(_code[i], {}, F)]


def prefix_of(F, ids=None):
    return [i for i in (ids or RF_IDS) if eval(_pcode[i], {}, F)]
