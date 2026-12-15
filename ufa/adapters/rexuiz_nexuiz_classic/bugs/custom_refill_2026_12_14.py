"""Rexuiz (Nexuiz Classic) refill set RX8-RF (refill engineer, 2026-12-15): the Python gate tracker, the per cause gates and the channel
oracle of the NEW causes added by refill (BRIEF-NEWCAUSES-2026-12-14, D164, D167(d), D169, D172). Design:
bugs-work/rf/DESIGN-RX8-RF-2026-12-14.md. Form of the Xonotic refill module custom_refill_2026_12_14 (same engine family).

The frozen module custom_2026_12_08 (set RX8, tag bugs-rexuiz_nexuiz_classic-freeze1) is imported UNCHANGED and is the source of every
feature but five. ``RFTracker`` runs the frozen ``Tracker`` step for step and adds:
  fr    the agent's kill counter of the MATCH at the step (obs extra.frags, the game's scorekeeper SP_KILLS; never reset at death, a
        suicide does not lower it; the QuakeC reads the frozen rx8_fr);
  hpg   in this life a step (agent alive at t-1 and t) on which health rose by 5.00 or more (500 hundredths): a health item
        (spawn health is 150 and rots down; regeneration and rot move it by less than 5 a step);
  arg   in this life a step (alive at t-1 and t) on which armour rose by 5.00 or more: an armour item;
  hlat  the agent's horizontal speed ACROSS the bearing to the nearest (3D distance) bot the agent hit on this step (the frozen hit
        targets, as hdmin), -1 when none; bots at the agent's own horizontal position skipped;
  klat  the same across the bearing to the nearest DIRECT kill victim of this step (the frozen victims, as vdist), -1 when none.
Lateral speed = |vel_x * u_y - vel_y * u_x| with u the unit horizontal vector from the agent to that bot (positions of step t, the
agent's own velocity of step t). The coach's engage rung holds still or backs straight away from its enemy (radial); a speed of 250
units/s (the frozen RUN_HS2) across the target's bearing is a strafe.

ONE definition of every refill gate. The QuakeC evaluator in the refill patched progs (support blocks RXRF-DECL and RXRF-STEP and one
cause block per id in qcsrc/server/world.qc, written by bugs-work/rf/make_rf.py) is a line by line port of ``RFTracker`` and ``SPEC``
below; it runs inside the frozen evaluator's step (after rx8_pre, before rx8_post) on the frozen rx8_* features and ORs the refill bits
(28 and up) into the frozen step code word rx8_code2 (bits 24..47). The channel, its print format (``#`` and 12 hex digits) and its
decode are the frozen ones. Gate of a cause = the steps t at which its predicate holds; oracle = the steps whose decoded code holds its
bit. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from . import custom_2026_12_08 as XC

FIRST_BIT = 28                  # the frozen set uses bits 0..27 (28 causes); the channel carries 48 bits (two words of 24)
LAT = XC.RUN_HS2                # 250 units/s (frozen constant), here as speed across the target bearing
AIR_VZ = XC.AIR_VZ              # 30 (frozen constant)
HIT_RANGE = XC.HIT_RANGE        # 400 (frozen constant)
TARGET_MOVE = XC.TARGET_MOVE    # 30 (frozen constant)
GAIN_C = 500                    # NEW: an item gain, health or armour up by 5.00 (500 hundredths) or more in one step


def FR2H(f) -> bool:
    """a hit with the match kill counter at 2 or more (two kill credits, then a hit)"""
    return bool(f["H"]) and f["fr"] >= 2


def FR2K(f) -> bool:
    """a direct kill with the match kill counter at 2 or more (a kill credit, then a second kill)"""
    return bool(f["K"]) and f["fr"] >= 2


def KIT(f) -> bool:
    """a direct kill in a life in which a health or armour item was taken"""
    return bool(f["K"]) and bool(f["hpg"] or f["arg"])


def KWP(f) -> bool:
    """a direct kill in a life in which a weapon was picked up (frozen picked: a non start weapon gained between two alive steps)"""
    return bool(f["K"]) and f["picked"] != 0


def KHP(f) -> bool:
    """a direct kill in a life in which a health item was taken"""
    return bool(f["K"]) and bool(f["hpg"])


def KANY(f) -> bool:
    """a direct kill in a life in which any item was taken (health, armour or a weapon)"""
    return bool(f["K"]) and bool(f["hpg"] or f["arg"] or f["picked"] != 0)


def KL2(f) -> bool:
    """a direct kill with the kills of this life at 2 or more (frozen lifekills, the game's killcount of a life)"""
    return bool(f["K"]) and f["lifekills"] >= 2


# (id, kind, tier, predicate). Bits are FIRST_BIT + position in this list, fixed by this list.
SPEC: list[tuple[str, str, str, Any]] = [
    ("RX8-RF-R01", "R", "S", lambda f: f["K"] and f["klat"] >= LAT),
    ("RX8-RF-R02", "R", "C", lambda f: f["H"] and f["hlat"] >= LAT and f["react"]),
    ("RX8-RF-R03", "R", "C", lambda f: f["H"] and f["hlat"] >= LAT and f["burst"]),
    ("RX8-RF-R04", "R", "C", lambda f: f["H"] and f["hlat"] >= LAT and f["hdmin"] >= HIT_RANGE),
    ("RX8-RF-R05", "R", "C", lambda f: f["K"] and f["klat"] >= LAT and f["vmove"] >= TARGET_MOVE),
    ("RX8-RF-P01", "P", "S", lambda f: FR2H(f)),
    ("RX8-RF-P02", "P", "S", lambda f: FR2K(f)),
    ("RX8-RF-P03", "P", "S", lambda f: KIT(f)),
    ("RX8-RF-P04", "P", "S", lambda f: KWP(f)),
    ("RX8-RF-P05", "P", "S", lambda f: KHP(f)),
    ("RX8-RF-P06", "P", "S", lambda f: KL2(f)),
    ("RX8-RF-P07", "P", "S", lambda f: KANY(f)),
    ("RX8-RF-RP01", "RP", "C", lambda f: FR2K(f) and f["klat"] >= LAT and f["react"]),
    ("RX8-RF-RP02", "RP", "C", lambda f: FR2K(f) and f["klat"] >= LAT and f["vz"] >= AIR_VZ),
    ("RX8-RF-RP03", "RP", "C", lambda f: FR2H(f) and f["hlat"] >= LAT and f["react"] and f["hdmin"] >= HIT_RANGE),
    ("RX8-RF-RP04", "RP", "C", lambda f: FR2H(f) and f["hlat"] >= LAT and f["burst"] and f["react"]),
    ("RX8-RF-RP05", "RP", "C", lambda f: FR2H(f) and f["hlat"] >= LAT and f["react"] and f["vz"] >= AIR_VZ),
    ("RX8-RF-RP06", "RP", "C", lambda f: FR2H(f) and f["hlat"] >= LAT and f["burst"] and f["hdmin"] >= HIT_RANGE),
    ("RX8-RF-RP07", "RP", "C", lambda f: KIT(f) and f["klat"] >= LAT and f["react"]),
    ("RX8-RF-RP08", "RP", "C", lambda f: KWP(f) and f["klat"] >= LAT and f["react"]),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
BIT = {cid: FIRST_BIT + n for n, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)
assert max(BIT.values()) < 48 and min(BIT.values()) == len(XC.CAUSES) == 28

# The two parts of every RP gate, measured standalone (Addendum M), as the frozen PARTS: the P prefix is the gate without its reflex
# terms; the R link is the last event with its reflex terms and without the prefix terms. The spec's chain uses the prefix and the WHOLE
# gate as its two links (the frozen house style), so the evaluated R link equals the whole gate; "link" is analysis only.
PARTS: dict = {
    "RX8-RF-RP01": (FR2K, lambda f: f["K"] and f["klat"] >= LAT and f["react"]),
    "RX8-RF-RP02": (FR2K, lambda f: f["K"] and f["klat"] >= LAT and f["vz"] >= AIR_VZ),
    "RX8-RF-RP03": (FR2H, lambda f: f["H"] and f["hlat"] >= LAT and f["react"] and f["hdmin"] >= HIT_RANGE),
    "RX8-RF-RP04": (FR2H, lambda f: f["H"] and f["hlat"] >= LAT and f["burst"] and f["react"]),
    "RX8-RF-RP05": (FR2H, lambda f: f["H"] and f["hlat"] >= LAT and f["react"] and f["vz"] >= AIR_VZ),
    "RX8-RF-RP06": (FR2H, lambda f: f["H"] and f["hlat"] >= LAT and f["burst"] and f["hdmin"] >= HIT_RANGE),
    "RX8-RF-RP07": (KIT, lambda f: f["K"] and f["klat"] >= LAT and f["react"]),
    "RX8-RF-RP08": (KWP, lambda f: f["K"] and f["klat"] >= LAT and f["react"]),
}


def lateral(pos, vel, bots, ids) -> float:
    """Port target of rxrf_lat (QuakeC): among the bots listed at t whose id is in ``ids`` (the step's hit targets, or its direct kill
    victims), skip a bot at the agent's own horizontal position, take the nearest by 3D distance (first in list order on a tie) and
    return the agent's horizontal speed across its bearing; -1 when no bot qualifies."""
    best, lat = None, -1.0
    for bid, (bp, _alive) in bots.items():
        if bid not in ids:
            continue
        dx, dy = bp[0] - pos[0], bp[1] - pos[1]
        n = math.hypot(dx, dy)
        if n <= 1e-6:
            continue
        d = XC._d3(pos, bp)
        if best is None or d < best:
            best = d
            lat = abs(vel[0] * (dy / n) - vel[1] * (dx / n))
    return lat


class RFTracker:
    """The frozen Tracker, unchanged, plus fr, hpg, arg, hlat and klat. ``step(obs)`` returns the set of REFILL cause ids whose predicate
    holds at step t (the frozen ids are not returned). ``feat`` = the frozen features of the step plus the five (empty when the frozen
    tracker did not evaluate the step: reset step, or the agent dead). The life flags hpg and arg are kept as the QuakeC rxrf_step keeps
    them: cleared at the reset step and at a respawn, set on a step with the agent alive at t-1 and t and health (armour) up by 500
    hundredths or more."""

    def __init__(self) -> None:
        self.tr = XC.Tracker()
        self.feat: dict = {}
        self.prev = None          # (alive, hp hundredths, armour hundredths) at t-1
        self.hpg = False
        self.arg = False

    def step(self, obs: Mapping[str, Any]) -> set:
        self.tr.step(obs)
        s = obs.get("self") or {}
        x = obs.get("extra") or {}
        A = bool(s.get("alive"))
        hp, ar = XC._c(s.get("hp")), XC._c(s.get("armor"))
        if self.prev is None:
            self.hpg = self.arg = False
        else:
            A0, hp0, ar0 = self.prev
            if not A0 and A:
                self.hpg = self.arg = False
            if A0 and A:
                if hp - hp0 >= GAIN_C:
                    self.hpg = True
                if ar - ar0 >= GAIN_C:
                    self.arg = True
        self.prev = (A, hp, ar)
        f = self.tr.feat
        self.feat = {}
        if not f:
            return set()
        pos = tuple(XC._num(v) for v in (s.get("pos") or [0, 0, 0])[:3])
        vel = tuple(XC._num(v) for v in (s.get("vel") or [0, 0, 0])[:3])
        bots = XC._bots(obs)
        f = dict(f)
        f["fr"] = XC._num(x.get("frags"))
        f["hpg"], f["arg"] = self.hpg, self.arg
        f["hlat"] = lateral(pos, vel, bots, XC._hit_targets(obs))
        f["klat"] = lateral(pos, vel, bots, XC._direct_victims(obs))
        self.feat = f
        return rf_eval(f)


def rf_eval(f) -> set:
    return {cid for cid, _k, _t, pred in SPEC if pred(f)}


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    tr = RFTracker()
    out = {cid: [] for cid, _k in CAUSES}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


def feature_trace(observations: Sequence[Mapping[str, Any]]) -> list:
    tr = RFTracker()
    out = []
    for o in observations:
        tr.step(o)
        out.append(dict(tr.feat))
    return out


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    tr = RFTracker()
    out = {(cid, part): [] for cid in PARTS for part in ("prefix", "link")}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f:
            continue
        for cid, (pre, lnk) in PARTS.items():
            if pre(f):
                out[(cid, "prefix")].append(t)
            if lnk(f):
                out[(cid, "link")].append(t)
    return out


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {cid: [] for cid, _k in CAUSES}
    for t, o in enumerate(observations):
        c = XC.decode(o)                 # the frozen channel decode (raises when listed actors disagree)
        if not c:
            continue
        for cid, _k in CAUSES:
            if c >> BIT[cid] & 1:
                out[cid].append(t)
    return out


# ---------------------------------------------------------------- ufa.bugs registration (gate RX8RF, RX8RF_PART, oracle RX8RF_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_rf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_rf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="rx8rf_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_rf_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("RX8RF", gate_rf, replace=True)
    register_gate("RX8RF_PART", gate_rf_part, replace=True)
    register_oracle("RX8RF_BIT", oracle_rf, replace=True)


_register()
