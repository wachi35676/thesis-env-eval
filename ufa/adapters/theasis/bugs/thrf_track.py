"""THRF tracker and gates (theasis refill, 2026-12-15): the Python port of the blocks THRF-RF and THRF-GATES of the refill main.js
(bugs-work/refill/thrf_block.js). Design: bugs-work/refill/DESIGN-REFILL-2026-12-15.md.

The refill tracker RfTracker runs the FROZEN TH10 tracker (th10_track.Tracker, unchanged, imported) on the same snapshots S and adds,
per own hit of the step, three numbers taken from the snapshots P (end of the step before) and Q (end of the step before that), which
the frozen tracker already holds as p1 and p2 when the step starts:
    d2  = dx*dx + dz*dz           dx, dz = target centre at P minus own camera at P (the shot fires from P, frozen rule)
    dot = mx*dx + mz*dz           mx, mz = own displacement over the step before the shot, P minus Q (0, 0 when Q is missing)
    cr  = mx*dz - mz*dx           (dot: own motion along the line to the target; cr: across it; both times the line length)
and two life counters taken BEFORE the step: nk (own kills) and ks (own kills on a step with the shotgun, weapon index 1, selected).
Only +, -, * and comparisons on numbers are used, in the same order as the JS block, so both sides compute the same values (port proof
bugs-work/refill/jscheck_rf.py). Standard library only.
"""
from __future__ import annotations

from ufa.adapters.theasis.bugs import th10_track as T

BIT0 = 37
IDS = ["R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09", "RP01", "RP02", "RP03", "RP04", "RP05", "RP06", "RP07"]


class RfTracker:
    def __init__(self):
        self.tr = T.Tracker()
        self.nk = 0
        self.ks = 0

    def reset(self, S):
        self.tr.reset(S)
        self.nk = 0
        self.ks = 0

    def step(self, S):
        if self.tr.p1 is None:
            self.reset(S)
            return None
        P = self.tr.p1
        Q = self.tr.p2
        F = self.tr.step(S)
        mx = 0.0
        mz = 0.0
        if Q is not None:
            mx = P["x"] - Q["x"]
            mz = P["z"] - Q["z"]
        H = []
        for i in F["hits"]:
            dx = P["ex"][i] - P["x"]
            dz = P["ez"][i] - P["z"]
            H.append({"q": Q is not None, "d2": dx * dx + dz * dz, "dot": mx * dx + mz * dz, "cr": mx * dz - mz * dx})
        G = {"F": F, "nk": self.nk, "ks": self.ks, "H": H}
        self.nk = self.nk + len(F["kills"])
        if F["w"] == 1:
            self.ks = self.ks + len(F["kills"])
        return G


def run_rows(rows):
    """Records of a recorded episode (rows with 'obs'): a reset row (tick 0) starts a new life. Returns one G (or None) per row."""
    tr = RfTracker()
    out = []
    for r in rows:
        o = r.get("obs")
        if o is None:
            continue
        S = T.snap_from_obs(o)
        if int(o.get("tick", 1)) == 0:
            tr.reset(S)
            out.append(None)
            continue
        out.append(tr.step(S))
    return out


# ---------------------------------------------------------------- gates (the JS block THRF-GATES holds the same lines)
def adv(G, h):
    """own displacement over the step before the shot of 1.0 unit or more with a component TOWARD the target of 0.5 units or more"""
    return h["q"] and G["F"]["own2"] >= 1.0 and h["dot"] > 0 and h["dot"] * h["dot"] >= 0.25 * h["d2"]


def strafe(G, h, L):
    """own displacement over the step before the shot of 1.0 unit or more with a component ACROSS the line to the target of sqrt(L)
    units or more"""
    return h["q"] and G["F"]["own2"] >= 1.0 and h["cr"] * h["cr"] >= L * h["d2"]


def anyh(G, f):
    for h in G["H"]:
        if f(h):
            return True
    return False


def dmg2(G):
    return G["F"]["t"] - G["F"]["lastDmg"] <= 2


def hit3(G):
    return G["F"]["t"] - G["F"]["lastHit"] <= 3


def _r01(G):
    return dmg2(G) and anyh(G, lambda h: adv(G, h))


def _r02(G):
    return hit3(G) and anyh(G, lambda h: adv(G, h))


def _r03(G):
    return dmg2(G) and anyh(G, lambda h: adv(G, h) and h["d2"] >= 16.0)


def _r04(G):
    return anyh(G, lambda h: adv(G, h) and h["d2"] <= 16.0)


def _r05(G):
    return G["F"]["own2"] >= 1.0 and anyh(G, lambda h: h["d2"] <= 9.0)


def _r06(G):
    return dmg2(G) and anyh(G, lambda h: h["d2"] <= 9.0)


def _r07(G):
    return anyh(G, lambda h: strafe(G, h, 1.0))


def _r08(G):
    return anyh(G, lambda h: strafe(G, h, 0.5))


def _r09(G):
    return anyh(G, lambda h: strafe(G, h, 0.5) and h["d2"] >= 16.0)


def _al(G):
    return G["F"]["alive"]


ALL = {
    "R01": lambda G: _al(G) and _r01(G),
    "R02": lambda G: _al(G) and _r02(G),
    "R03": lambda G: _al(G) and _r03(G),
    "R04": lambda G: _al(G) and _r04(G),
    "R05": lambda G: _al(G) and _r05(G),
    "R06": lambda G: _al(G) and _r06(G),
    "R07": lambda G: _al(G) and _r07(G),
    "R08": lambda G: _al(G) and _r08(G),
    "R09": lambda G: _al(G) and _r09(G),
    "RP01": lambda G: _al(G) and G["ks"] >= 1 and _r01(G),
    "RP02": lambda G: _al(G) and G["ks"] >= 1 and _r05(G),
    "RP03": lambda G: _al(G) and G["ks"] >= 1 and _r07(G),
    "RP04": lambda G: _al(G) and G["ks"] >= 1 and _r03(G),
    "RP05": lambda G: _al(G) and G["nk"] >= 2 and _r02(G),
    "RP06": lambda G: _al(G) and G["nk"] >= 2 and _r08(G),
    "RP07": lambda G: _al(G) and G["nk"] >= 2 and _r04(G),
}
# P prefixes of the RP causes (the chain's first link): the life state the RP gate requires before its last, reflex, link
PFX = {
    "RP01": lambda G: _al(G) and G["ks"] >= 1,
    "RP02": lambda G: _al(G) and G["ks"] >= 1,
    "RP03": lambda G: _al(G) and G["ks"] >= 1,
    "RP04": lambda G: _al(G) and G["ks"] >= 1,
    "RP05": lambda G: _al(G) and G["nk"] >= 2,
    "RP06": lambda G: _al(G) and G["nk"] >= 2,
    "RP07": lambda G: _al(G) and G["nk"] >= 2,
}
assert list(ALL) == IDS
