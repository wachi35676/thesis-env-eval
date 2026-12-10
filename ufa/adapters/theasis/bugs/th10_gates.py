"""TH10 gates (theasis, 2026-12-10): the predicate of every built cause over the tracker's feature record F (th10_track.py).
The JS block TH10-GATES of the patched main.js holds the same predicates line by line. G0 (every cause): F['alive'] (health above 0
at the end of this step and of the step before). Distances are horizontal game units, squared (no root is taken anywhere).
Units: units_per_m 1.25 (ufa scale estimate). Weapon index: 0 pistol, 1 shotgun, 2 ak47, 3 rayGun, 4 lightingGun.
"""
from __future__ import annotations


def _anyhit(F, d2min=None, d2max=None, mv2min=None, grow_pos=False):
    for j in range(len(F["hits"])):
        ok = True
        if d2min is not None and F["hd2"][j] < d2min:
            ok = False
        if d2max is not None and F["hd2"][j] > d2max:
            ok = False
        if mv2min is not None and F["hmv2"][j] < mv2min:
            ok = False
        if grow_pos and not F["hgrow"][j] > 0:
            ok = False
        if ok:
            return True
    return False


def _anykill(F, d2min=None, d2max=None):
    for j in range(len(F["kills"])):
        ok = True
        if d2min is not None and F["kd2"][j] < d2min:
            ok = False
        if d2max is not None and F["kd2"][j] > d2max:
            ok = False
        if ok:
            return True
    return False


def _anykillmv(F, mv2min):
    for j in range(len(F["kills"])):
        i = F["kills"][j]
        for k in range(len(F["hits"])):
            if F["hits"][k] == i and F["hmv2"][k] >= mv2min:
                return True
    return False


def _start(F):
    return F["shots"] < F["start"]


def _refill(F):
    return F["shots"] >= F["start"]


ALL = {
    # R: one event with a reflex condition, no game enforced prerequisite (every condition can be met with the starting pistol)
    "R01": lambda F: F["alive"] and _anyhit(F, d2min=144.0),
    "R02": lambda F: F["alive"] and _anykill(F, d2min=100.0),
    "R03": lambda F: F["alive"] and F["own2"] >= 1.0 and _anyhit(F, d2min=64.0),
    "R04": lambda F: F["alive"] and F["own2"] >= 1.0 and _anykill(F, d2min=36.0),
    "R05": lambda F: F["alive"] and _anyhit(F, d2min=64.0, mv2min=0.36),
    "R06": lambda F: F["alive"] and _anykillmv(F, 0.36),
    "R07": lambda F: F["alive"] and F["t"] - F["lastKill"] <= 20 and _anykill(F),
    "R08": lambda F: F["alive"] and F["t"] - F["lastDmg"] <= 2 and _anyhit(F, d2min=36.0),
    "R09": lambda F: F["alive"] and F["t"] - F["lastDmg"] <= 5 and _anykill(F),
    "R10": lambda F: F["alive"] and F["own2"] >= 1.0 and _anyhit(F, grow_pos=True),
    "R11": lambda F: F["alive"] and F["otherHit2"],
    "R12": lambda F: F["alive"] and _anykill(F, d2max=25.0),
    "R13": lambda F: F["alive"] and F["hitsIn4"] >= 2 and _anyhit(F, d2min=64.0),
    # P: weapon selection (the game's own key 1 to 5 handler) then a hit with that weapon on its starting ammunition, or an ammo
    # pack of that weapon then a hit that the starting ammunition cannot give (the game damages only while ammo is above 0 after
    # the shot's decrement), or a health pack then a hit at health above 20
    "P01": lambda F: F["alive"] and F["w"] == 1 and _start(F) and len(F["hits"]) > 0,
    "P02": lambda F: F["alive"] and F["w"] == 2 and _start(F) and len(F["hits"]) > 0,
    "P03": lambda F: F["alive"] and F["w"] == 3 and _start(F) and len(F["hits"]) > 0,
    "P04": lambda F: F["alive"] and F["w"] == 4 and _start(F) and len(F["hits"]) > 0,
    "P05": lambda F: F["alive"] and F["w"] == 0 and _refill(F) and len(F["hits"]) > 0,
    "P06": lambda F: F["alive"] and F["w"] == 1 and _refill(F) and len(F["hits"]) > 0,
    "P07": lambda F: F["alive"] and F["w"] == 2 and _refill(F) and len(F["hits"]) > 0,
    "P08": lambda F: F["alive"] and F["w"] == 3 and _refill(F) and len(F["hits"]) > 0,
    "P09": lambda F: F["alive"] and F["w"] == 4 and _refill(F) and len(F["hits"]) > 0,
    "P10": lambda F: F["alive"] and F["hprev"] > 20 and len(F["hits"]) > 0,
    # RP: a P prefix whose last step is a reflex condition
    "RP01": lambda F: F["alive"] and F["w"] == 1 and _anyhit(F, d2min=144.0),
    "RP02": lambda F: F["alive"] and F["w"] == 2 and _anyhit(F, d2min=256.0),
    "RP03": lambda F: F["alive"] and F["w"] == 3 and _anyhit(F, d2min=256.0),
    "RP04": lambda F: F["alive"] and F["w"] == 1 and F["own2"] >= 1.0 and _anyhit(F, d2min=64.0),
    "RP05": lambda F: F["alive"] and F["w"] == 1 and F["t"] - F["lastDmg"] <= 2 and _anyhit(F, d2min=64.0),
    "RP06": lambda F: F["alive"] and F["w"] >= 2 and F["t"] - F["lastHit"] <= 3 and _anyhit(F, d2min=64.0),
    "RP07": lambda F: F["alive"] and F["w"] == 2 and F["own2"] >= 1.0 and _anyhit(F, d2min=64.0),
    "RP08": lambda F: F["alive"] and F["w"] == 1 and _anykill(F, d2min=100.0),
    "RP09": lambda F: F["alive"] and F["w"] == 0 and _refill(F) and _anyhit(F, d2min=64.0),
    "RP10": lambda F: F["alive"] and F["w"] == 2 and _refill(F) and _anyhit(F, d2min=144.0),
    "RP11": lambda F: F["alive"] and F["w"] >= 1 and _anyhit(F, d2min=64.0, mv2min=0.36),
    "RP12": lambda F: F["alive"] and F["w"] >= 1 and F["t"] - F["lastDmg"] <= 5 and _anykill(F),
    "RP13": lambda F: F["alive"] and F["w"] == 3 and F["own2"] >= 1.0 and _anyhit(F),
    "RP14": lambda F: F["alive"] and F["w"] >= 1 and F["t"] - F["lastKill"] <= 20 and _anykill(F),
}
