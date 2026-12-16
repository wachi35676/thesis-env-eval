"""Xonotic refill set XN8-RF (refill engineer, 2026-12-15): the Python gate tracker, the per cause gates and the channel oracle of the
NEW causes added by refill (BRIEF-NEWCAUSES-2026-12-14, D164, D167(d), D169, D172). Design: bugs-work/rf/DESIGN-XN8-RF-2026-12-14.md.

The frozen module custom_2026_12_08 (set XN8, tag bugs-xonotic-freeze1) is imported UNCHANGED and is the source of every feature but
three. ``RFTracker`` runs the frozen ``Tracker`` step for step and adds:
  dmg   the agent's damage dealt total of the match at the step (the frozen tuple's hit value = obs extra.hit_total = the game's own
        STAT(HITSOUND_DAMAGE_DEALT_TOTAL), qcsrc/server/world.qc EndFrame; never reset in a match; the QuakeC reads ufa8_hit);
  hlat  the agent's horizontal speed ACROSS the bearing to the nearest (3D distance) bot whose health plus armour fell on this step
        (the frozen hdmin bot; bearing in the horizontal plane; bots at the agent's own horizontal position skipped), -1 when none;
  klat  the same across the bearing to the nearest bot that died on this step (the frozen vdist bots), -1 when none.
Lateral speed = |vel_x * u_y - vel_y * u_x| with u the unit horizontal vector from the agent to that bot (both positions of step t,
the agent's own velocity of step t). The frozen engage rung of the coach holds still or backs straight away (radial); a lateral
speed of 250 units/s (the frozen RUN_HS2) across the target's bearing is a strafe.

ONE definition of every refill gate. The QuakeC evaluator in the refill patched progs (support block XN8RF-DECL and one cause block
per id in qcsrc/server/world.qc, written by bugs-work/rf/make_rf.py) is a line by line port of ``rf_eval`` below; it runs inside
the frozen evaluator's step (after ufa8_pre, before ufa8_post) on the frozen ufa8_* features and ORs the refill bits (22 and up)
into the frozen step code (ufa8_code for bits 22 and 23, ufa8_code2 for bits 24 and up). The channel, its print format
(``#`` and 12 hex digits) and its decode are the frozen ones. Gate of a cause = the steps t at which its predicate holds; oracle = the
steps whose decoded code holds its bit. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from . import custom_2026_12_08 as XC

FIRST_BIT = 22                  # the frozen set uses bits 0..21 (22 causes); the channel carries 48 bits (two words of 24)
LAT = XC.RUN_HS2                # 250 units/s (frozen constant), here as speed across the target bearing
AIR_VZ = XC.AIR_VZ              # 30 (frozen constant)
TARGET_MOVE = XC.TARGET_MOVE    # 30 (frozen constant)
HIT_RANGE = XC.HIT_RANGE        # 400 (frozen constant)
RUN_HS2 = XC.RUN_HS2            # 250 (frozen constant)
DMG2 = 200                      # NEW: damage dealt in the match of two full health bars (g_balance_health_start 100)


def D2(f) -> bool:
    """a damage dealt step with the match's damage dealt total at 200 or more (two full health bars dealt, in order)"""
    return bool(f["H"]) and f["dmg"] >= DMG2


def HL1(f) -> bool:
    """a damage dealt step at or after the first kill of this life (frozen lifekills, the game's killcount of a life)"""
    return bool(f["H"]) and f["lifekills"] >= 1


def KHP(f) -> bool:
    """a kill step in a life in which a health pickup raised health above 100 (frozen hpgain)"""
    return bool(f["K"]) and bool(f["hpgain"])


def HAG(f) -> bool:
    """a damage dealt step in a life in which an armour pickup raised armour by 5 or more in one step (frozen armgain)"""
    return bool(f["H"]) and bool(f["armgain"])


# (id, kind, tier, predicate). Bits are FIRST_BIT + position in this list, fixed by this list.
SPEC: list[tuple[str, str, str, Any]] = [
    ("XN8-RF-R01", "R", "S", lambda f: f["K"] and f["klat"] >= LAT),
    ("XN8-RF-R02", "R", "C", lambda f: f["K"] and f["klat"] >= LAT and f["vmove"] >= TARGET_MOVE),
    ("XN8-RF-R03", "R", "C", lambda f: f["H"] and f["hlat"] >= LAT and f["react"]),
    ("XN8-RF-R04", "R", "C", lambda f: f["H"] and f["hlat"] >= LAT and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    ("XN8-RF-P01", "P", "S", lambda f: D2(f)),
    ("XN8-RF-P02", "P", "S", lambda f: HL1(f)),
    ("XN8-RF-P03", "P", "S", lambda f: KHP(f)),
    ("XN8-RF-P04", "P", "S", lambda f: HAG(f)),
    ("XN8-RF-RP01", "RP", "C", lambda f: D2(f) and f["hlat"] >= LAT and f["vz"] >= AIR_VZ),
    ("XN8-RF-RP02", "RP", "C", lambda f: D2(f) and f["hlat"] >= LAT and f["react"]),
    ("XN8-RF-RP03", "RP", "C", lambda f: D2(f) and f["hs"] >= RUN_HS2 and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    ("XN8-RF-RP04", "RP", "C", lambda f: HL1(f) and f["hlat"] >= LAT and f["react"]),
    ("XN8-RF-RP05", "RP", "C", lambda f: HAG(f) and f["hlat"] >= LAT and f["vz"] >= AIR_VZ),
    ("XN8-RF-RP06", "RP", "C", lambda f: KHP(f) and f["klat"] >= LAT and f["react"]),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
BIT = {cid: FIRST_BIT + n for n, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)
assert max(BIT.values()) < 48 and min(BIT.values()) == len(XC.CAUSES) == 22

# The two parts of every RP gate, measured standalone (Addendum M), as the frozen PARTS: the P prefix is the gate without its reflex
# terms; the R link is the last event with its reflex terms and without the prefix terms. The spec's chain uses the prefix and the WHOLE
# gate as its two links (the frozen house style), so the evaluated R link equals the whole gate; "link" is analysis only.
PARTS: dict = {
    "XN8-RF-RP01": (D2, lambda f: f["H"] and f["hlat"] >= LAT and f["vz"] >= AIR_VZ),
    "XN8-RF-RP02": (D2, lambda f: f["H"] and f["hlat"] >= LAT and f["react"]),
    "XN8-RF-RP03": (D2, lambda f: f["H"] and f["hs"] >= RUN_HS2 and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    "XN8-RF-RP04": (HL1, lambda f: f["H"] and f["hlat"] >= LAT and f["react"]),
    "XN8-RF-RP05": (HAG, lambda f: f["H"] and f["hlat"] >= LAT and f["vz"] >= AIR_VZ),
    "XN8-RF-RP06": (KHP, lambda f: f["K"] and f["klat"] >= LAT and f["react"]),
}


def lateral(pos, vel, bots, prev, kill: bool) -> float:
    """Port target of ufa8rf_lat (QuakeC): among bots listed at t-1 (``prev``) and at t that qualify (killed on this step when
    ``kill``, else health plus armour fell on this step, each from alive at t-1), skip a bot at the agent's own horizontal position,
    take the nearest by 3D distance (first in list order on a tie) and return the agent's horizontal speed across its bearing;
    -1 when no bot qualifies."""
    best, lat = None, -1.0
    for bid, (bp, balive, bhp) in bots.items():
        q = prev.get(bid)
        if q is None:
            continue
        qp, qalive, qhp = q
        ok = (qalive and not balive) if kill else (qalive and bhp < qhp)
        if not ok:
            continue
        dx, dy = bp[0] - pos[0], bp[1] - pos[1]
        n = math.hypot(dx, dy)
        if n <= 1e-6:
            continue
        d = XC._d3(pos, bp)
        if best is None or d < best:
            best = d
            ux, uy = dx / n, dy / n
            lat = abs(vel[0] * uy - vel[1] * ux)
    return lat


class RFTracker:
    """The frozen Tracker, unchanged, plus dmg, hlat and klat. ``step(obs)`` returns the set of REFILL cause ids whose predicate
    holds at step t (the frozen ids are not returned). ``feat`` = the frozen features of the step plus the three (empty when the
    frozen tracker did not evaluate the step: reset step, or the agent dead)."""

    def __init__(self) -> None:
        self.tr = XC.Tracker()
        self.feat: dict = {}

    def step(self, obs: Mapping[str, Any]) -> set:
        prev = dict(self.tr.bots1)            # the bots at t-1, as the frozen tracker holds them before its step
        self.tr.step(obs)
        f = self.tr.feat
        self.feat = {}
        if not f:
            return set()
        s = obs.get("self") or {}
        x = obs.get("extra") or {}
        pos = tuple(XC._num(v) for v in (s.get("pos") or [0, 0, 0])[:3])
        vel = tuple(XC._num(v) for v in (s.get("vel") or [0, 0, 0])[:3])
        bots = XC._bots(obs)
        f = dict(f)
        f["dmg"] = XC._num(x.get("hit_total"))
        f["hlat"] = lateral(pos, vel, bots, prev, kill=False)
        f["klat"] = lateral(pos, vel, bots, prev, kill=True)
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


# ---------------------------------------------------------------- ufa.bugs registration (gate XN8RF, XN8RF_PART, oracle XN8RF_BIT)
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
        return [Firing(step=t, time=s.time(t), body=AGENT, check="xn8rf_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_rf_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("XN8RF", gate_rf, replace=True)
    register_gate("XN8RF_PART", gate_rf_part, replace=True)
    register_oracle("XN8RF_BIT", oracle_rf, replace=True)


_register()
