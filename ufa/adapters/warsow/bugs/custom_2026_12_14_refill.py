"""Warsow refill set WS8-RF (refill engineer, 2026-12-14): the Python gate tracker, the per cause gates and the channel oracle of the
NEW causes added by refill (BRIEF-NEWCAUSES-2026-12-14, D164, D167(d), D169). Design: bugs-work/rf/DESIGN-WS8-RF-2026-12-14.md.

The frozen module custom_2026_12_08 (set WS8, tag bugs-warsow-freeze1) is imported UNCHANGED and is the source of every feature but one.
``RFTracker`` runs the frozen ``Tracker`` step for step and adds ONE feature, ``score``: the agent's match score at the step (the hook's
state line field self.score = ps.stats[STAT_SCORE] = level.stats.score, game/p_hud.cpp:423; obs extra.score through the adapter), which
the game sets to frags minus suicides at every death (progs/gametypes/dm.as GT_PlayerKilled lines 41-45; frags++ at
game/g_combat.cpp:194). It is not reset at death or respawn.

ONE definition of every refill gate. The C++ evaluator in the refill patched game module (guarded blocks WS8RF-* in game/ufa_hook.cpp,
written by bugs-work/rf/make_rf.py) is a line by line port of ``rf_eval`` below: it runs inside ws8_end_step after the frozen
evaluator, on the frozen feature struct and the same score the state line prints, and ORs the refill bits (31 and up) into the frozen
step code ws8_code. The channel, its print format (``#w8`` and 12 hex digits, 48 bits) and its decode are the frozen ones.
Gate of a cause = the steps t at which its predicate holds; oracle = the steps whose decoded code holds its bit. Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from . import custom_2026_12_08 as XC

FIRST_BIT = 31                  # the frozen set uses bits 0..30 (31 causes); the channel carries 48 bits
RUN_HS = XC.RUN_HS              # 300 (frozen constant)
RUN_HS2 = XC.RUN_HS2            # 250 (frozen constant)
AIR_VZ = XC.AIR_VZ              # 30 (frozen constant)
TARGET_MOVE = XC.TARGET_MOVE    # 30 (frozen constant)
KILL_RANGE = XC.KILL3_RANGE     # 400 (frozen constant)


def S2(f) -> bool:
    """a kill step with the match score at 2 or more (second frag of the match or later)"""
    return bool(f["K"]) and f["score"] >= 2


def S3(f) -> bool:
    return bool(f["K"]) and f["score"] >= 3


def K2(f) -> bool:
    """a kill step that is at least the second kill of this life (frozen lifekills, the game's frag_count of a life)"""
    return bool(f["K"]) and f["lifekills"] >= 2


# (id, kind, tier, predicate). Bits are FIRST_BIT + position in this list, fixed by this list.
SPEC: list[tuple[str, str, str, Any]] = [
    ("WS8-RF-P01", "P", "S", lambda f: S2(f)),
    ("WS8-RF-P02", "P", "S", lambda f: K2(f)),
    ("WS8-RF-P03", "P", "C", lambda f: S3(f)),
    ("WS8-RF-RP01", "RP", "S", lambda f: S2(f) and f["hs"] >= RUN_HS and f["react"]),
    ("WS8-RF-RP02", "RP", "S", lambda f: S2(f) and f["hs"] >= RUN_HS2 and f["vz"] >= AIR_VZ),
    ("WS8-RF-RP03", "RP", "S", lambda f: S2(f) and f["hs"] >= RUN_HS2 and f["kd"] >= KILL_RANGE),
    ("WS8-RF-RP04", "RP", "S", lambda f: S2(f) and f["Kg"] and f["react"] and f["vmoveg"] >= TARGET_MOVE),
    ("WS8-RF-RP05", "RP", "S", lambda f: S2(f) and f["vz"] >= AIR_VZ),
    ("WS8-RF-RP06", "RP", "S", lambda f: K2(f) and f["hs"] >= RUN_HS2 and f["vz"] >= AIR_VZ),
    ("WS8-RF-RP07", "RP", "S", lambda f: K2(f) and f["Kg"] and f["hs"] >= RUN_HS and f["vmoveg"] >= TARGET_MOVE),
    ("WS8-RF-RP08", "RP", "S", lambda f: K2(f) and f["Kg"] and f["react"] and f["vmoveg"] >= TARGET_MOVE),
    ("WS8-RF-RP09", "RP", "C", lambda f: S3(f) and f["hs"] >= RUN_HS2 and f["vz"] >= AIR_VZ),
    ("WS8-RF-RP10", "RP", "S", lambda f: S2(f) and f["hs"] >= RUN_HS2 and f["react"]),
    ("WS8-RF-RP11", "RP", "S", lambda f: S2(f) and f["hs"] >= RUN_HS and f["kd"] >= KILL_RANGE),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
BIT = {cid: FIRST_BIT + n for n, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)
assert max(BIT.values()) < 48 and min(BIT.values()) == len(XC.CAUSES) == 31

# The two parts of every RP gate, measured standalone (Addendum M), as the frozen PARTS: the P prefix is the gate without its reflex
# terms; the R link is the last event (any kill) with its reflex terms and without the prefix terms. The spec's chain uses the prefix and
# the WHOLE gate as its two links (the frozen house style), so the evaluated R link equals the whole gate; "link" is analysis only.
PARTS: dict = {
    "WS8-RF-RP01": (S2, lambda f: f["K"] and f["hs"] >= RUN_HS and f["react"]),
    "WS8-RF-RP02": (S2, lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["vz"] >= AIR_VZ),
    "WS8-RF-RP03": (S2, lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["kd"] >= KILL_RANGE),
    "WS8-RF-RP04": (S2, lambda f: f["Kg"] and f["react"] and f["vmoveg"] >= TARGET_MOVE),
    "WS8-RF-RP05": (S2, lambda f: f["K"] and f["vz"] >= AIR_VZ),
    "WS8-RF-RP06": (K2, lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["vz"] >= AIR_VZ),
    "WS8-RF-RP07": (K2, lambda f: f["Kg"] and f["hs"] >= RUN_HS and f["vmoveg"] >= TARGET_MOVE),
    "WS8-RF-RP08": (K2, lambda f: f["Kg"] and f["react"] and f["vmoveg"] >= TARGET_MOVE),
    "WS8-RF-RP09": (S3, lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["vz"] >= AIR_VZ),
    "WS8-RF-RP10": (S2, lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["react"]),
    "WS8-RF-RP11": (S2, lambda f: f["K"] and f["hs"] >= RUN_HS and f["kd"] >= KILL_RANGE),
}


def _score(obs: Mapping[str, Any]) -> int:
    v = (obs.get("extra") or {}).get("score")
    try:
        return int(v) if v is not None else 0
    except (TypeError, ValueError):
        return 0


class RFTracker:
    """The frozen Tracker, unchanged, plus the step's score. ``step(obs)`` returns the set of REFILL cause ids whose predicate holds at
    step t (the frozen ids are not returned). ``feat`` = the frozen features of the step plus ``score`` (empty when the frozen tracker
    did not evaluate the step: reset step, or the agent dead)."""

    def __init__(self) -> None:
        self.tr = XC.Tracker()
        self.feat: dict = {}

    def step(self, obs: Mapping[str, Any]) -> set:
        self.tr.step(obs)
        f = self.tr.feat
        self.feat = {}
        if not f:
            return set()
        f = dict(f)
        f["score"] = _score(obs)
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


# ---------------------------------------------------------------- ufa.bugs registration (gate WS8RF, WS8RF_PART, oracle WS8RF_BIT)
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
        return [Firing(step=t, time=s.time(t), body=AGENT, check="ws8rf_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_rf_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("WS8RF", gate_rf, replace=True)
    register_gate("WS8RF_PART", gate_rf_part, replace=True)
    register_oracle("WS8RF_BIT", oracle_rf, replace=True)


_register()
