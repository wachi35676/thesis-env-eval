"""AudioQuake more-bugs set AQ8 (audioquake bug worker, 2026-12-08): the Python gate tracker, the per cause gates, the channel
simulation and the channel oracle.

ONE definition of every gate. The QuakeC evaluator in the patched progs (support blocks AQ8-* in qc/qw/defs.qc, world.qc and
client.qc, one block per cause in world.qc) is a line by line port of ``Tracker.step`` below. It runs once per control step, at
the start of the first server frame after the step's last frame (StartFrame, which in ZQuake runs before anything of that frame
changes the edicts, sv_main.c SV_Frame 1425-1450 and sv_phys.c SV_Physics 897-917), so it reads the same edict fields the hook
printed for that step. Step alignment: the evaluator counts server frames from the map load (the QuakeC globals are reloaded at
every map load, sv_init.c 275); the probe P8 (groups 531600..531601) measured the frame count at the reset sample as 74 in every
episode and launch, and 8 frames per step after it, with 0 exceptions.

Events. The hook derives its events per engine frame (ufa_hook.c 214-321). The QuakeC side recomputes the ones the gates use, per
server frame, from the same fields and the same rules: a hit on a player by the agent (health fell, it was above 0, its
dmg_inflictor is the agent or owned by the agent, not a teledeath box), a kill (the same with health now at or below 0, detail
victim_died), damage taken by the agent from an opponent (detail opponent) or from itself (self_damage), the agent's death and
respawn. Python reads those events from the stream.

The channel. Bits 13..23 of the agent edict's flags (no game code and no body reads them). At the evaluation of step t the
evaluator appends the causes whose gate first passes at t (cause list order) to a FIFO, pops at most one, and writes
    flags bits 13..17 = slot of the popped cause (1..24, 0 none), bits 18..23 = t mod 64
so the code is printed at step t + 1. ``channel_codes`` simulates that FIFO exactly; the mirror compares it with the recorded
``extra.ufa_chan`` at every step. A cause fires once per life (the first gate pass of the life).
Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

# weapon codes (qc/qw/defs.qc 311-318)
SG, SSG, NG, GL, LG, AXE = 1, 2, 4, 16, 64, 4096
WCODE = {"shotgun": SG, "super_shotgun": SSG, "nailgun": NG, "super_nailgun": 8, "grenade_launcher": GL,
         "rocket_launcher": 32, "lightning": LG, "axe": AXE}
SHELLS, NAILS, ROCKETS, CELLS = 0, 1, 2, 3
NEVER = -100000

# thresholds (game units, 1 m about 32 units by the 56 unit player hull; seconds as control steps of 8/60 s)
LONG = 400.0          # long range
MID = 300.0           # mid range
RUN = 250.0           # running: horizontal speed at or above (the walking player moves at 320 at most)
AIR = 30.0            # airborne: |vertical speed| at or above
MOVE = 30.0           # victim moving: horizontal displacement over the step before its death step
MELEE = 96.0          # axe reach bound (W_FireAxe traces 64 units from the eye; 96 covers the two hulls)
REACT_W = 8           # reaction: opponent damage taken in this life at most 8 steps (1.07 s) before
DOUBLE_W = 22         # double kill: previous kill of this life at most 22 steps (2.93 s) before
BURST_W = 11          # hit burst: two earlier hit steps of this life within the 11 steps before
QUIET_W = 20          # projectile quiet window (blind audit finding 7): no nail / rocket spent in the 20 steps (2.67 s) up to t

# ------------------------------------------------------------------ the candidate causes (id, kind, tier, predicate)
# Predicates read the feature dict f of Tracker._feat (steps alive at both ends, no respawn in the step).
CAND: list[tuple[str, str, str, Any]] = [
    # R: the spawn shotgun (or the axe) held through the step, one event with reflex conditions
    ("R01", "R", "S", lambda f: f["held"] == SG and f["nK"] and f["vdist"] >= LONG),
    ("R02", "R", "S", lambda f: f["held"] == SG and f["nK"] and f["hs"] >= RUN),
    ("R03", "R", "S", lambda f: f["held"] == SG and f["nH"] and f["vz"] >= AIR),
    ("R04", "R", "S", lambda f: f["held"] == SG and f["nK"] and f["react"]),
    ("R05", "R", "S", lambda f: f["held"] == SG and f["nK"] and f["dbl"]),
    ("R06", "R", "S", lambda f: f["held"] == SG and f["nH"] and f["burst"]),
    ("R07", "R", "S", lambda f: f["held"] == SG and f["nK"] and f["vmove"] >= MOVE),
    ("R08", "R", "S", lambda f: f["held"] == AXE and f["nK"] and 0 <= f["vdmin"] <= MELEE),
    ("R09", "R", "S", lambda f: f["held"] == SG and f["nH"] >= 2),
    ("R10", "R", "C", lambda f: f["held"] == SG and f["nK"] and f["vdist"] >= MID and f["hs"] >= RUN),
    ("R11", "R", "C", lambda f: f["held"] == SG and f["nH"] and f["vz"] >= AIR and f["react"]),
    ("R12", "R", "C", lambda f: f["held"] == SG and f["nK"] and f["react"] and f["vdist"] >= MID),
    ("R13", "R", "C", lambda f: f["held"] == SG and f["nH"] and f["burst"] and f["hs"] >= RUN),
    ("R14", "R", "C", lambda f: f["held"] == SG and f["nH"] and f["hdist"] >= LONG and f["hs"] >= RUN),
    ("R15", "R", "C", lambda f: f["held"] == SG and f["nK"] and f["vmove"] >= MOVE and f["hs"] >= RUN),
    ("R16", "R", "C", lambda f: f["held"] == SG and f["nH"] and f["react"] and f["hs"] >= RUN),
    ("R17", "R", "S", lambda f: f["held"] == SG and f["nH"] and f["hdist"] >= LONG),
    ("R18", "R", "S", lambda f: f["held"] == SG and f["nH"] and f["react"]),
    ("R19", "R", "S", lambda f: f["held"] == SG and f["nH"] and f["hs"] >= RUN),
    # P: a weapon of the map picked up (it is held only after its pickup, items.qc weapon_touch 560-685), then used
    ("P01", "P", "S", lambda f: f["held"] == SSG and f["nH"]),
    ("P02", "P", "S", lambda f: f["held"] == NG and f["nH"]),
    ("P03", "P", "S", lambda f: f["held"] == GL and f["fire"][ROCKETS]),
    ("P04", "P", "S", lambda f: f["held"] == LG and f["fire"][CELLS]),
    ("P05", "P", "S", lambda f: f["held"] == SSG and f["nK"]),
    ("P06", "P", "S", lambda f: f["held"] == NG and f["nK"]),
    ("P07", "P", "C", lambda f: f["W0"] == SSG and f["dry"][SHELLS]),
    ("P08", "P", "C", lambda f: f["W0"] == NG and f["dry"][NAILS]),
    ("P09", "P", "C", lambda f: f["held"] == GL and f["refill"][ROCKETS]),
    ("P10", "P", "C", lambda f: f["held"] == LG and f["refill"][CELLS]),
    ("P11", "P", "C", lambda f: f["held"] == NG and f["refill"][NAILS]),
    ("P12", "P", "C", lambda f: f["held"] == SSG and f["refill"][SHELLS]),
    ("P13", "P", "C", lambda f: f["held"] == GL and f["dmgs"]),
    ("P14", "P", "S", lambda f: f["held"] == GL and f["nH"]),
    ("P15", "P", "S", lambda f: f["held"] == LG and f["nH"]),
    ("P16", "P", "C", lambda f: f["W0"] == LG and f["dry"][CELLS]),
    ("P17", "P", "C", lambda f: f["W0"] == GL and f["dry"][ROCKETS]),
    ("P18", "P", "S", lambda f: f["held"] == SSG and f["fire"][SHELLS]),
    ("P19", "P", "S", lambda f: f["held"] == NG and f["fire"][NAILS]),
    # RP: the same prefix, the last step with reflex conditions
    ("RP01", "RP", "S", lambda f: f["held"] == SSG and f["nK"] and f["vdist"] >= MID),
    ("RP02", "RP", "S", lambda f: f["held"] == SSG and f["nH"] and f["hs"] >= RUN),
    ("RP03", "RP", "S", lambda f: f["held"] == NG and f["nH"] and f["burst"]),
    ("RP04", "RP", "S", lambda f: f["held"] == NG and f["nK"] and f["hs"] >= RUN),
    ("RP05", "RP", "S", lambda f: f["held"] == SSG and f["nK"] and f["react"]),
    ("RP06", "RP", "S", lambda f: f["held"] == NG and f["nH"] and f["hdist"] >= LONG),
    ("RP07", "RP", "S", lambda f: f["held"] == GL and f["nH"] and f["hdist"] >= MID),
    ("RP08", "RP", "S", lambda f: f["held"] == LG and f["nH"] and f["vz"] >= AIR),
    ("RP09", "RP", "S", lambda f: f["held"] == SSG and f["nH"] and f["vz"] >= AIR),
    ("RP10", "RP", "C", lambda f: f["held"] == SSG and f["nK"] and f["vdist"] >= MID and f["hs"] >= RUN),
    ("RP11", "RP", "C", lambda f: f["held"] == NG and f["nK"] and f["react"] and f["vdist"] >= MID),
    ("RP12", "RP", "C", lambda f: f["held"] == SSG and f["nK"] and f["dbl"]),
    ("RP13", "RP", "S", lambda f: f["held"] == NG and f["nH"] and f["hs"] >= RUN),
    ("RP14", "RP", "S", lambda f: f["held"] == NG and f["nH"] and f["react"]),
    ("RP15", "RP", "S", lambda f: f["held"] == SSG and f["nH"] and f["react"]),
    ("RP16", "RP", "S", lambda f: f["held"] == SSG and f["nH"] >= 2),
    ("RP17", "RP", "C", lambda f: f["held"] == SSG and f["nH"] and f["hs"] >= RUN and f["react"]),
    ("RP18", "RP", "C", lambda f: f["held"] == NG and f["nH"] and f["burst"] and f["hs"] >= RUN),
    ("RP19", "RP", "S", lambda f: f["held"] == SSG and f["nK"] and f["vmove"] >= MOVE),
    ("RP20", "RP", "S", lambda f: f["held"] == LG and f["nH"] and f["burst"]),
    ("RP21", "RP", "S", lambda f: f["held"] == SSG and f["nH"] and f["burst"]),
    # second round of candidates (complex tiers), census only
    ("R20", "R", "C", lambda f: f["held"] == SG and f["nH"] and f["hdist"] >= LONG and f["react"]),
    ("R21", "R", "C", lambda f: f["held"] == SG and f["nK"] and f["burst"] and f["vdist"] >= MID),
    ("R22", "R", "C", lambda f: f["held"] == SG and f["nH"] and f["burst"] and f["react"]),
    ("R23", "R", "C", lambda f: f["held"] == SG and f["nK"] and f["burst"] and f["react"]),
    ("R25", "R", "C", lambda f: f["held"] == SG and f["nH"] and f["hs"] >= RUN and f["hdist"] >= MID),
    ("R26", "R", "C", lambda f: f["held"] == SG and f["nH"] >= 2 and f["react"]),
    ("R27", "R", "C", lambda f: f["held"] == SG and f["nK"] and f["vdist"] >= LONG and f["burst"]),
    ("P20", "P", "C", lambda f: f["W"] == NG and f["W0"] != NG and f["own0"] & NG and f["z0"][NAILS] and f["refill"][NAILS]),
    ("P21", "P", "C", lambda f: f["W"] == LG and f["W0"] != LG and f["own0"] & LG and f["z0"][CELLS] and f["refill"][CELLS]),
    ("P22", "P", "C", lambda f: f["W"] == SSG and f["W0"] != SSG and f["own0"] & SSG and f["z0"][SHELLS] and f["refill"][SHELLS]),
    ("P23", "P", "C", lambda f: f["own0"] & NG and f["z0"][NAILS] and f["refill"][NAILS]),
    ("P24", "P", "C", lambda f: f["own0"] & LG and f["z0"][CELLS] and f["refill"][CELLS]),
    ("RP22", "RP", "C", lambda f: f["held"] == SSG and f["nH"] and f["hdist"] >= MID and f["react"]),
    ("RP23", "RP", "C", lambda f: f["held"] == NG and f["nH"] and f["hdist"] >= LONG and f["react"]),
    ("RP24", "RP", "C", lambda f: f["held"] == NG and f["nH"] and f["burst"] and f["react"]),
    ("RP25", "RP", "C", lambda f: f["held"] == SSG and f["nH"] and f["burst"] and f["react"]),
    ("RP26", "RP", "C", lambda f: f["held"] == LG and f["nH"] and f["burst"] and f["hs"] >= RUN),
    ("RP27", "RP", "C", lambda f: f["held"] == SSG and f["nK"] and f["burst"] and f["vdist"] >= MID),
    ("RP28", "RP", "C", lambda f: f["held"] == NG and f["nH"] and f["hdist"] >= LONG and f["hs"] >= RUN),
    ("RP29", "RP", "C", lambda f: f["held"] == LG and f["nH"] and f["react"]),
    ("RP30", "RP", "C", lambda f: f["held"] == NG and f["nK"] and f["burst"]),
    ("RP31", "RP", "C", lambda f: f["held"] == SSG and f["nH"] and f["hdist"] >= MID and f["hs"] >= RUN),
]

# ------------------------------------------------------------------ the AQ8 set (design table DESIGN-AQ8-2026-12-08.md)
# (id, draft id, kind, tier, QuakeC predicate). The Python predicate is the draft's lambda above; the QuakeC expression is its
# line by line port over the evaluator's globals (support block AQ8-FRAME). Guard bit = position in this list, channel slot =
# guard bit + 1.
FINAL: list[tuple[str, str, str, str, str]] = [
    ("AQ8-R01", "R01", "R", "simple", "ufa_held == 1 && ufa_nk > 0 && ufa_vd >= 400"),
    ("AQ8-R02", "R04", "R", "simple", "ufa_held == 1 && ufa_nk > 0 && ufa_react"),
    ("AQ8-R03", "R06", "R", "simple", "ufa_held == 1 && ufa_nh > 0 && ufa_burst"),
    ("AQ8-R04", "R12", "R", "complex", "ufa_held == 1 && ufa_nk > 0 && ufa_react && ufa_vd >= 300"),
    ("AQ8-R05", "R13", "R", "complex", "ufa_held == 1 && ufa_nh > 0 && ufa_burst && ufa_hs >= 250"),
    ("AQ8-R06", "R16", "R", "complex", "ufa_held == 1 && ufa_nh > 0 && ufa_react && ufa_hs >= 250"),
    ("AQ8-R07", "R21", "R", "complex", "ufa_held == 1 && ufa_nk > 0 && ufa_burst && ufa_vd >= 300"),
    ("AQ8-R08", "R25", "R", "complex", "ufa_held == 1 && ufa_nh > 0 && ufa_hs >= 250 && ufa_hd >= 300"),
    ("AQ8-P01", "P01", "P", "simple", "ufa_held == 2 && ufa_nh > 0"),
    ("AQ8-P02", "P02", "P", "simple", "ufa_held == 4 && ufa_nh > 0"),
    ("AQ8-P03", "P04", "P", "simple", "ufa_held == 64 && ufa_pl.ammo_cells < ufa_sc"),
    ("AQ8-P04", "P07", "P", "simple", "ufa_sW == 2 && ufa_ss > 0 && ufa_pl.ammo_shells <= 0"),
    ("AQ8-P05", "P08", "P", "simple", "ufa_sW == 4 && ufa_sn > 0 && ufa_pl.ammo_nails <= 0"),
    ("AQ8-P06", "P16", "P", "simple", "ufa_sW == 64 && ufa_sc > 0 && ufa_pl.ammo_cells <= 0"),
    ("AQ8-P07", "P23", "P", "complex", "(ufa_si & 4) && ufa_sn <= 0 && ufa_pl.ammo_nails > ufa_sn"),
    ("AQ8-P08", "P24", "P", "complex", "(ufa_si & 64) && ufa_sc <= 0 && ufa_pl.ammo_cells > ufa_sc"),
    ("AQ8-RP01", "RP01", "RP", "simple", "ufa_held == 2 && ufa_nk > 0 && ufa_vd >= 300"),
    ("AQ8-RP02", "RP15", "RP", "simple", "ufa_held == 2 && ufa_nh > 0 && ufa_react"),
    ("AQ8-RP03", "RP20", "RP", "simple", "ufa_held == 64 && ufa_nh > 0 && ufa_burst"),
    ("AQ8-RP04", "RP22", "RP", "complex", "ufa_held == 2 && ufa_nh > 0 && ufa_hd >= 300 && ufa_react"),
    ("AQ8-RP05", "RP24", "RP", "complex", "ufa_held == 4 && ufa_nh > 0 && ufa_burst && ufa_react"),
    ("AQ8-RP06", "RP27", "RP", "complex", "ufa_held == 2 && ufa_nk > 0 && ufa_burst && ufa_vd >= 300"),
    ("AQ8-RP07", "RP11", "RP", "complex", "ufa_held == 4 && ufa_nk > 0 && ufa_react && ufa_vd >= 300"),
    ("AQ8-RP08", "RP18", "RP", "complex", "ufa_held == 4 && ufa_nh > 0 && ufa_burst && ufa_hs >= 250"),
]
# Blind audit finding 7 (applied 2026-12-08 before any patched run): a hit or kill gate on a hitscan weapon (shotgun, super shotgun,
# lightning gun) also needs no nail and no rocket spent in the 20 steps up to the step ("qnr"), a nailgun gate no rocket ("qr"),
# so a nail or grenade fired before a switch cannot meet it.
QUIET = {"AQ8-R01": "qnr", "AQ8-R02": "qnr", "AQ8-R03": "qnr", "AQ8-R04": "qnr", "AQ8-R05": "qnr", "AQ8-R06": "qnr", "AQ8-R07": "qnr",
         "AQ8-R08": "qnr", "AQ8-P01": "qnr", "AQ8-P02": "qr", "AQ8-RP01": "qnr", "AQ8-RP02": "qnr", "AQ8-RP03": "qnr", "AQ8-RP04": "qnr",
         "AQ8-RP05": "qr", "AQ8-RP06": "qnr", "AQ8-RP07": "qr", "AQ8-RP08": "qr"}
QC_QUIET = {"qnr": "ufa_qnr", "qr": "ufa_qr"}
_PRED = {cid: pred for cid, _k, _t, pred in CAND}


def _with_quiet(cid, pred):
    q = QUIET.get(cid)
    return pred if q is None else (lambda f, _p=pred, _q=q: _p(f) and f[_q])


SPEC: list[tuple[str, str, str, Any]] = [(cid, kind, tier, _with_quiet(cid, _PRED[draft])) for cid, draft, kind, tier, _qc in FINAL]


def qc_expr(cid: str) -> str:
    e = {c: q for c, _d, _k, _t, q in FINAL}[cid]
    return e if cid not in QUIET else f"{e} && {QC_QUIET[QUIET[cid]]}"
CAUSES = [(cid, kind) for cid, kind, _t, _p in SPEC]
BIT = {cid: n for n, (cid, _k) in enumerate(CAUSES)}       # guard bit; channel slot = bit + 1
KIND = dict(CAUSES)
TIER = {cid: tier for cid, _k, tier, _p in SPEC}
CHAN_STEP_MOD = 64


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def step_events(obs: Mapping[str, Any]) -> dict:
    """The events the gates use, as the hook printed them for the step."""
    hit, kill = [], []
    dmgo = dmgs = death = resp = False
    for e in obs.get("events") or ():
        ty, det, src = e.get("type"), e.get("detail"), e.get("source")
        if ty == "hit" and src == "self" and det is None:
            if e.get("target") not in hit:
                hit.append(e.get("target"))
        elif ty == "kill" and src == "self" and det == "victim_died":
            kill.append(e.get("target"))
        elif ty == "damage_taken" and det == "opponent":
            dmgo = True
        elif ty == "damage_taken" and det == "self_damage":
            dmgs = True
        elif ty == "death":
            death = True
        elif ty == "respawn":
            resp = True
    return {"hit": hit, "kill": kill, "dmgo": dmgo, "dmgs": dmgs, "death": death, "resp": resp}


def _actors(obs) -> dict:
    out = {}
    for a in obs.get("actors") or ():
        p = a.get("pos") or [0, 0, 0]
        out[int(a.get("id"))] = tuple(_num(v) for v in p[:3])
    return out


def _d3(a, b) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the list of cause ids whose gate FIRST passes in the current life at t (SPEC order)."""

    def __init__(self, spec=None) -> None:
        self.spec = list(spec if spec is not None else SPEC)
        self.t = -1
        self.prev = None
        self.act1: dict = {}      # actor positions at t-1
        self.act2: dict = {}      # actor positions at t-2
        self.L = 0
        self.lifekills = 0
        self.k1 = self.h1 = self.h2 = self.dprev = NEVER
        self.latched: set = set()
        self.ln = self.lr = NEVER   # last step at which nails / rockets fell (any step t >= 1, alive or not)
        self.feat: dict = {}
        self.preds: set = set()   # causes whose predicate holds at t (latch ignored), analysis only

    def step(self, obs: Mapping[str, Any]) -> list:
        self.t += 1
        t = self.t
        s = obs.get("self") or {}
        A = bool(s.get("alive"))
        cur = {"A": A, "W": WCODE.get(s.get("weapon"), 0), "ammo": [int(_num(v)) for v in ((obs.get("extra") or {}).get("ammo") or [0, 0, 0, 0])],
               "pos": tuple(_num(v) for v in (s.get("pos") or [0, 0, 0])[:3]),
               "vel": tuple(_num(v) for v in (s.get("vel") or [0, 0, 0])[:3]),
               "items": int(_num((obs.get("extra") or {}).get("items", (obs.get("extra") or {}).get("item_bits"))))}
        acts = _actors(obs)
        out: list = []
        self.feat, self.preds = {}, set()
        if self.prev is not None:
            ev = step_events(obs)
            if cur["ammo"][NAILS] < self.prev["ammo"][NAILS]:
                self.ln = t
            if cur["ammo"][ROCKETS] < self.prev["ammo"][ROCKETS]:
                self.lr = t
            if ev["resp"]:
                self.L, self.lifekills, self.latched = t, 0, set()
                self.k1 = self.h1 = self.h2 = self.dprev = NEVER
            p = self.prev
            if p["A"] and A and not ev["resp"]:
                f = self._feat(t, p, cur, ev, acts)
                self.feat = f
                for cid, _k, _ti, pred in self.spec:
                    if pred(f):
                        self.preds.add(cid)
                        if cid not in self.latched:
                            self.latched.add(cid)
                            out.append(cid)
            if A:
                self.lifekills += len(ev["kill"])
                if ev["kill"]:
                    self.k1 = t
                if ev["hit"]:
                    self.h2, self.h1 = self.h1, t
                if ev["dmgo"]:
                    self.dprev = t
        self.act2, self.act1 = self.act1, acts
        self.prev = cur
        return out

    def _feat(self, t, p, c, ev, acts) -> dict:
        pos = c["pos"]
        vdist, vdmin, vmove, hdist = -1.0, -1.0, -1.0, -1.0
        for v in ev["kill"]:
            q = acts.get(int(v))
            if q is not None:
                d = _d3(pos, q)
                vdist = max(vdist, d)
                vdmin = d if vdmin < 0 else min(vdmin, d)
            a1, a2 = self.act1.get(int(v)), self.act2.get(int(v))
            if a1 is not None and a2 is not None:
                vmove = max(vmove, math.hypot(a1[0] - a2[0], a1[1] - a2[1]))
        for v in ev["hit"]:
            q = acts.get(int(v))
            if q is not None:
                hdist = max(hdist, _d3(pos, q))
        L = self.L
        held = c["W"] if c["W"] == p["W"] else 0
        return {"t": t, "W0": p["W"], "W": c["W"], "held": held, "nK": len(ev["kill"]), "nH": len(ev["hit"]),
                "vdist": vdist, "vdmin": vdmin, "vmove": vmove, "hdist": hdist,
                "hs": math.hypot(c["vel"][0], c["vel"][1]), "vz": abs(c["vel"][2]),
                "react": self.dprev >= max(L, t - REACT_W), "dbl": self.k1 >= max(L, t - DOUBLE_W),
                "burst": self.h2 >= max(L, t - BURST_W), "dmgs": ev["dmgs"],
                "fire": [c["ammo"][i] < p["ammo"][i] for i in range(4)],
                "dry": [p["ammo"][i] > 0 and c["ammo"][i] <= 0 for i in range(4)],
                "refill": [c["ammo"][i] > p["ammo"][i] for i in range(4)],
                "z0": [p["ammo"][i] <= 0 for i in range(4)], "own0": p["items"],
                "lifekills": self.lifekills,
                "qnr": self.ln < t - QUIET_W and self.lr < t - QUIET_W, "qr": self.lr < t - QUIET_W}


def gate_steps(observations: Sequence[Mapping[str, Any]], spec=None) -> dict:
    """{cause id: [steps where its gate first passes in a life]} for one episode (index = control step)."""
    tr = Tracker(spec)
    out = {cid: [] for cid, *_ in tr.spec}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


# The two parts of every RP gate, measured standalone (Addendum M): the P prefix is the held picked weapon at the step, the R link
# is the last event with its reflex terms and any weapon. Analysis only; the patch evaluates the whole gate.
_HELD = {"SSG": lambda f: f["held"] == SSG, "NG": lambda f: f["held"] == NG, "LG": lambda f: f["held"] == LG}
PARTS: dict = {
    "AQ8-RP01": (_HELD["SSG"], lambda f: f["nK"] and f["vdist"] >= MID),
    "AQ8-RP02": (_HELD["SSG"], lambda f: f["nH"] and f["react"]),
    "AQ8-RP03": (_HELD["LG"], lambda f: f["nH"] and f["burst"]),
    "AQ8-RP04": (_HELD["SSG"], lambda f: f["nH"] and f["hdist"] >= MID and f["react"]),
    "AQ8-RP05": (_HELD["NG"], lambda f: f["nH"] and f["burst"] and f["react"]),
    "AQ8-RP06": (_HELD["SSG"], lambda f: f["nK"] and f["burst"] and f["vdist"] >= MID),
    "AQ8-RP07": (_HELD["NG"], lambda f: f["nK"] and f["react"] and f["vdist"] >= MID),
    "AQ8-RP08": (_HELD["NG"], lambda f: f["nH"] and f["burst"] and f["hs"] >= RUN),
}


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{(rp id, "prefix"|"link"): [steps where the part holds]} for one episode (no once per life latch)."""
    tr = Tracker()
    out = {(cid, part): [] for cid in PARTS for part in ("prefix", "link")}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f:
            continue
        for cid, (pre, lnk) in PARTS.items():
            q = QUIET.get(cid)
            if q and not f[q]:
                continue
            if pre(f):
                out[(cid, "prefix")].append(t)
            if lnk(f):
                out[(cid, "link")].append(t)
    return out


# ------------------------------------------------------------------ the channel
def channel_codes(observations: Sequence[Mapping[str, Any]], armed=None, spec=None) -> list:
    """Expected extra.ufa_chan at every step (index = control step) under the QuakeC evaluator: at the evaluation of step t the
    first passes of the ARMED causes go into a pending set, the lowest guard bit is popped and written with t mod 64, and the
    value is printed at step t + 1. Step 0 prints what the evaluator wrote before the episode (None: not predicted)."""
    sp = list(spec if spec is not None else SPEC)
    bit = {cid: n for n, (cid, *_r) in enumerate(sp)}
    arm = set(bit) if armed is None else set(armed)
    tr = Tracker(sp)
    pend: set = set()
    out: list = [None]
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            if cid in arm:
                pend.add(bit[cid])
        code = 0
        if pend:
            b = min(pend)
            pend.discard(b)
            code = b + 1
        out.append(code + 32 * (t % CHAN_STEP_MOD))
    return out[:len(observations)]


def decode(value) -> tuple:
    """(cause slot 0..31, step index mod 64) of a recorded extra.ufa_chan value; (None, None) when absent."""
    if value is None:
        return None, None
    v = int(value)
    return v & 31, (v >> 5) & 63


def oracle_steps(observations: Sequence[Mapping[str, Any]], spec=None) -> dict:
    """{cause id: [steps whose recorded channel names it]}."""
    sp = list(spec if spec is not None else SPEC)
    slot = {n + 1: cid for n, (cid, *_r) in enumerate(sp)}
    out = {cid: [] for cid, *_r in sp}
    for t, o in enumerate(observations):
        s, _m = decode((o.get("extra") or {}).get("ufa_chan"))
        if s:
            out.setdefault(slot.get(s, f"slot{s}"), []).append(t)
    return out


def mirror(observations: Sequence[Mapping[str, Any]], armed=None, spec=None) -> dict:
    """Compare the recorded channel with the simulated one at every step t >= 1. Returns counts and the first differences.
    A difference in the step field is an alignment fault; a difference in the slot is an act off gate (recorded slot not
    predicted) or a silent gate pass (predicted slot not recorded)."""
    exp = channel_codes(observations, armed, spec)
    sp = list(spec if spec is not None else SPEC)
    slot = {n + 1: cid for n, (cid, *_r) in enumerate(sp)}
    res = {"steps": 0, "align_bad": 0, "acts": 0, "off_gate": 0, "silent": 0, "missing": 0, "diffs": []}
    for t in range(1, len(observations)):
        rv = (observations[t].get("extra") or {}).get("ufa_chan")
        if rv is None:
            res["missing"] += 1
            continue
        res["steps"] += 1
        rs, rm = decode(rv)
        es, em = decode(exp[t])
        if rm != em:
            res["align_bad"] += 1
        if rs:
            res["acts"] += 1
        if rs != es:
            if rs:
                res["off_gate"] += 1
            if es:
                res["silent"] += 1
            if len(res["diffs"]) < 10:
                res["diffs"].append({"t": t, "recorded": slot.get(rs, rs), "expected": slot.get(es, es), "rec_step": rm, "exp_step": em})
    return res


# ------------------------------------------------------------------ ufa.bugs registration (gate AQ8, oracle AQ8_CHAN)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_aq8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_aq8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="aq8_chan", detail={"id": cfg["id"], "slot": BIT[cfg["id"]] + 1})
                for t in oracle_steps(obs).get(cfg["id"], [])]

    def gate_aq8_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("AQ8", gate_aq8, replace=True)
    register_gate("AQ8_PART", gate_aq8_part, replace=True)
    register_oracle("AQ8_CHAN", oracle_aq8, replace=True)


_register()
