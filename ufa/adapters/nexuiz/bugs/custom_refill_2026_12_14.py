"""Nexuiz 2.5.2 refill set NX10-RF (refill engineer, 2026-12-15): the Python gate tracker, the per cause gates and the channel oracle of
the NEW causes added by refill (BRIEF-NEWCAUSES-2026-12-14, D164, D167(d), D169). Design: bugs-work/rf/DESIGN-NX10-RF-2026-12-14.md.
Form of the Rexuiz refill module custom_refill_2026_12_14 (RX8-RF; the NX10 gates are the RX8 gates ported, same hook family).

The frozen module custom_2026_12_10 (set NX10, tag bugs-nexuiz-freeze1) is imported UNCHANGED and is the source of every feature but
seven. ``RFTracker`` runs the frozen ``Tracker`` step for step and adds:
  fr    the agent's frag counter of the MATCH at step t (obs extra.frags, the game's totalfrags: GiveFrags adds 1 for a kill of another
        player, qcsrc/server/g_damage.qc:179 and 438, and SUBTRACTS 1 for a suicide or a death by the world, g_damage.qc:286, 319,
        336; never reset at death). The C evaluator reads the frozen c->fr (totalfrags, printed %.0f);
  fr0   the same counter at step t-1 (the frozen p->fr): the kill credits held BEFORE this step;
  lk0   the kills of this life before this step (frozen lifekills minus 1 when the counter rose this step);
  hpg   in this life a step (agent alive at t-1 and t) on which health rose by 5.00 or more (500 hundredths): a health item;
  arg   the same for armour: an armour item;
  hlat  the agent's horizontal speed ACROSS the bearing to the nearest (3D distance) bot the agent hit on this step (the frozen hit
        targets, as hdmin), -1 when none; a bot at the agent's own horizontal position is skipped;
  klat  the same across the bearing to the nearest DIRECT kill victim of this step (the frozen victims, as vdist), -1 when none.
Lateral speed = |vel_x * u_y - vel_y * u_x| with u the unit horizontal vector from the agent to that bot (positions of step t, the
agent's own velocity of step t, as printed). 250 units/s (the frozen RUN_HS2) across the target's bearing is a strafe.

ONE definition of every refill gate. The C evaluator in the refill engine (guarded blocks UFA-BUG NX10RF inside the frozen NX10 block of
sv_main.c, compiled only with -DUFA_NX10RF, written by bugs-work/rf/apply_rf.py) is a line by line port of ``RFTracker`` and ``SPEC``
below; it runs inside the frozen evaluator's nx10_eval on the frozen features and ORs the refill bits (28 and up) into the frozen step
code (the 48 bit channel). The channel, its print format (``#`` and 12 hex digits) and its decode are the frozen ones. Gate of a cause =
the steps t at which its predicate holds; oracle = the steps whose decoded code holds its bit. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from . import custom_2026_12_10 as XC

FIRST_BIT = 28                  # the frozen set uses bits 0..27 (28 causes); the channel carries 48 bits
LAT = XC.RUN_HS2                # 250 units/s (frozen constant), here as speed across the target bearing
AIR_VZ = XC.AIR_VZ              # 30 (frozen constant)
HIT_RANGE = XC.HIT_RANGE        # 400 (frozen constant)
TARGET_MOVE = XC.TARGET_MOVE    # 30 (frozen constant)
GAIN_C = 500                    # NEW: an item gain, health or armour up by 5.00 (500 hundredths) or more in one step


def F1H0(f) -> bool:
    """a hit with at least one kill credit of the match held before this step (a kill, then a later hit)"""
    return bool(f["H"]) and f["fr0"] >= 1


def F1K0(f) -> bool:
    """a direct kill with at least one kill credit of the match held before this step (a kill, then a later second kill)"""
    return bool(f["K"]) and f["fr0"] >= 1


def FR2H(f) -> bool:
    """a hit with the match frag counter at 2 or more at this step (two kill credits net of suicides, the hit on or after the second)"""
    return bool(f["H"]) and f["fr"] >= 2


def L1H0(f) -> bool:
    """a hit with a kill of this life before this step (a kill, then a later hit in the same life)"""
    return bool(f["H"]) and f["lk0"] >= 1


def HL1(f) -> bool:
    """a hit with the kills of this life at 1 or more (a kill credit of this life, the hit on that step or later)"""
    return bool(f["H"]) and f["lifekills"] >= 1


def HANY(f) -> bool:
    """a hit in a life in which an item was taken (health, armour, or a non start weapon)"""
    return bool(f["H"]) and bool(f["hpg"] or f["arg"] or f["picked"] != 0)


def HIT(f) -> bool:
    """a hit in a life in which a health or armour item was taken"""
    return bool(f["H"]) and bool(f["hpg"] or f["arg"])


def kl(f) -> bool:
    return f["klat"] >= LAT


def hl(f) -> bool:
    return f["hlat"] >= LAT


# (id, kind, tier, predicate). Bits are FIRST_BIT + position in this list, fixed by this list.
SPEC: list[tuple[str, str, str, Any]] = [
    ("NX10-RF-R01", "R", "S", lambda f: f["K"] and kl(f)),
    ("NX10-RF-R02", "R", "C", lambda f: f["H"] and hl(f) and f["burst"]),
    ("NX10-RF-P01", "P", "S", lambda f: F1H0(f)),
    ("NX10-RF-P02", "P", "S", lambda f: F1K0(f)),
    ("NX10-RF-P03", "P", "S", lambda f: FR2H(f)),
    ("NX10-RF-P04", "P", "S", lambda f: L1H0(f)),
    ("NX10-RF-P05", "P", "S", lambda f: HL1(f)),
    ("NX10-RF-P06", "P", "S", lambda f: HANY(f)),
    ("NX10-RF-P07", "P", "S", lambda f: HIT(f)),
    ("NX10-RF-RP01", "RP", "C", lambda f: F1K0(f) and kl(f) and f["react"] and f["vz"] >= AIR_VZ),
    ("NX10-RF-RP02", "RP", "C", lambda f: F1K0(f) and kl(f) and f["vz"] >= AIR_VZ and f["vmove"] >= TARGET_MOVE),
    ("NX10-RF-RP03", "RP", "C", lambda f: FR2H(f) and hl(f) and f["react"] and f["vz"] >= AIR_VZ),
    ("NX10-RF-RP04", "RP", "C", lambda f: FR2H(f) and hl(f) and f["react"] and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    ("NX10-RF-RP05", "RP", "C", lambda f: FR2H(f) and hl(f) and f["burst"] and f["react"]),
    ("NX10-RF-RP06", "RP", "C", lambda f: HANY(f) and hl(f) and f["burst"] and f["react"]),
    ("NX10-RF-RP07", "RP", "C", lambda f: HANY(f) and hl(f) and f["react"] and f["vz"] >= AIR_VZ),
    ("NX10-RF-RP08", "RP", "C", lambda f: HANY(f) and hl(f) and f["burst"] and f["vz"] >= AIR_VZ),
    ("NX10-RF-RP09", "RP", "C", lambda f: HANY(f) and hl(f) and f["react"] and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    ("NX10-RF-RP10", "RP", "C", lambda f: L1H0(f) and hl(f) and f["burst"] and f["react"]),
    ("NX10-RF-RP11", "RP", "C", lambda f: L1H0(f) and hl(f) and f["burst"] and f["vz"] >= AIR_VZ),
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
    "NX10-RF-RP01": (F1K0, lambda f: f["K"] and kl(f) and f["react"] and f["vz"] >= AIR_VZ),
    "NX10-RF-RP02": (F1K0, lambda f: f["K"] and kl(f) and f["vz"] >= AIR_VZ and f["vmove"] >= TARGET_MOVE),
    "NX10-RF-RP03": (FR2H, lambda f: f["H"] and hl(f) and f["react"] and f["vz"] >= AIR_VZ),
    "NX10-RF-RP04": (FR2H, lambda f: f["H"] and hl(f) and f["react"] and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    "NX10-RF-RP05": (FR2H, lambda f: f["H"] and hl(f) and f["burst"] and f["react"]),
    "NX10-RF-RP06": (HANY, lambda f: f["H"] and hl(f) and f["burst"] and f["react"]),
    "NX10-RF-RP07": (HANY, lambda f: f["H"] and hl(f) and f["react"] and f["vz"] >= AIR_VZ),
    "NX10-RF-RP08": (HANY, lambda f: f["H"] and hl(f) and f["burst"] and f["vz"] >= AIR_VZ),
    "NX10-RF-RP09": (HANY, lambda f: f["H"] and hl(f) and f["react"] and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    "NX10-RF-RP10": (L1H0, lambda f: f["H"] and hl(f) and f["burst"] and f["react"]),
    "NX10-RF-RP11": (L1H0, lambda f: f["H"] and hl(f) and f["burst"] and f["vz"] >= AIR_VZ),
}


def lateral(pos, vel, bots, ids) -> float:
    """Port target of nx10rf_lat (C): among the bots listed at t whose id is in ``ids`` (the step's hit targets, or its direct kill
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
    """The frozen Tracker, unchanged, plus fr, fr0, lk0, hpg, arg, hlat and klat. ``step(obs)`` returns the set of REFILL cause ids whose
    predicate holds at step t (the frozen ids are not returned). ``feat`` = the frozen features of the step plus the seven (empty when the
    frozen tracker did not evaluate the step: reset step, or the agent dead). The life flags hpg and arg: cleared at the reset step and at a
    respawn, set on a step with the agent alive at t-1 and t and health (armour) up by 500 hundredths or more."""

    def __init__(self) -> None:
        self.tr = XC.Tracker()
        self.feat: dict = {}
        self.prev = None          # (alive, hp hundredths, armour hundredths, frags) at t-1
        self.hpg = False
        self.arg = False

    def step(self, obs: Mapping[str, Any]) -> set:
        self.tr.step(obs)
        s = obs.get("self") or {}
        x = obs.get("extra") or {}
        A = bool(s.get("alive"))
        hp, ar = XC._c(s.get("hp")), XC._c(s.get("armor"))
        fr = XC._num(x.get("frags"))
        fr0 = None
        if self.prev is None:
            self.hpg = self.arg = False
        else:
            A0, hp0, ar0, fr0 = self.prev
            if not A0 and A:
                self.hpg = self.arg = False
            if A0 and A:
                if hp - hp0 >= GAIN_C:
                    self.hpg = True
                if ar - ar0 >= GAIN_C:
                    self.arg = True
        self.prev = (A, hp, ar, fr)
        f = self.tr.feat
        self.feat = {}
        if not f:
            return set()
        pos = tuple(XC._num(v) for v in (s.get("pos") or [0, 0, 0])[:3])
        vel = tuple(XC._num(v) for v in (s.get("vel") or [0, 0, 0])[:3])
        bots = XC._bots(obs)
        f = dict(f)
        f["fr"] = fr
        f["fr0"] = fr0
        f["lk0"] = f["lifekills"] - (1 if f["Kany"] else 0)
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


# ---------------------------------------------------------------- ufa.bugs registration (gate NX10RF, NX10RF_PART, oracle NX10RF_BIT)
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
        return [Firing(step=t, time=s.time(t), body=AGENT, check="nx10rf_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_rf_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("NX10RF", gate_rf, replace=True)
    register_gate("NX10RF_PART", gate_rf_part, replace=True)
    register_oracle("NX10RF_BIT", oracle_rf, replace=True)


_register()
