"""nQuake more-bugs set NQ9 (nquake bug worker, 2026-12-09): the Python gate tracker, the per cause gates, the channel simulation
and the channel oracle. Rebuild under D10 of DECISIONS-LOG-2026-12-08.md; the 2026-12-03 set (custom_2026_12_03.py) is untouched.

ONE definition of every gate. The C evaluator in the patched KTX module (support blocks NQ9-* and one block per cause in
src/ufa_hook.c) is a line by line port of ``Tracker.step`` below. It runs once per control step, inside the hook's boundary, right
before the observation of the step is printed, so it reads exactly the fields and the frame events that observation carries:
positions and speeds through the same "%.3f" text the hook prints (C: strtod of that text, Python: the JSON number, the same
double), weapon, ammunition and item bits as the same integers, and the hook's own event records of the step (type, source,
target, detail) that become the observation's events.

The channel. The cause blocks only mark causes in the evaluator's own variables; the hook appends ``"uc":[n,...]`` (the 1 based
numbers of the ARMED causes whose gate first passes in the current life at this step) to the observation of the SAME step, and only
when the list is not empty. The shipped adapter drops the key, so no body sees it; the bug harness copies it into
``extra.ufa_chan`` for the recorder only (nq9_harness.install_channel, every leg). Nothing in the game reads it. A cause fires once
per life (the first gate pass of the life). Disarmed, the line printed is byte for byte the hook only line.
Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

# weapon item bits (KTX include/progdefs.h, IT_*), the agent's held weapon is one of them
SG, SSG, NG, SNG, GL, RL, LG, AXE = 1, 2, 4, 8, 16, 32, 64, 4096
WCODE = {"shotgun": SG, "super_shotgun": SSG, "nailgun": NG, "super_nailgun": SNG, "grenade_launcher": GL,
         "rocket_launcher": RL, "lightning": LG, "axe": AXE}
AMMO = ("shells", "nails", "rockets", "cells")
AMMO_OF = {SG: 0, SSG: 0, NG: 1, SNG: 1, GL: 2, RL: 2, LG: 3}   # the ammo kind each weapon spends
SHELLS, NAILS, ROCKETS, CELLS = 0, 1, 2, 3
# the agent's own weapon damage, by the deathtype the hook prints (KTX include/deathtype.h); telefrag and stomp are not weapons
DT = {"axe": AXE, "sg": SG, "ssg": SSG, "ng": NG, "sng": SNG, "gl": GL, "rl": RL, "lg_beam": LG}
NEVER = -100000
OWNS = (0, NG | SNG, GL | RL, LG)   # the weapons that spend each ammo kind (shells: the spawn shotgun is always owned, not used)

# thresholds (game units; control steps of 10 frames of 1/75 s = 2/15 s)
D500 = 500.0 * 500.0      # long range (squared, compared without a square root in both languages)
D400 = 400.0 * 400.0
D300 = 300.0 * 300.0
RUN2 = 250.0 * 250.0      # own horizontal speed at or above 250 (sv_maxspeed 320), squared
REACT_W = 8               # reaction: opponent damage taken in this life in the 8 steps (1.07 s) before
BURST_W = 11              # burst: two earlier hit steps of the same weapon in this life in the 11 steps (1.47 s) before


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def _dt(detail) -> str:
    """The deathtype field of a hit, kill or damage detail ("player:sg:take=..." -> "sg"); "" when absent."""
    p = str(detail or "").split(":")
    return p[1] if len(p) > 1 else ""


def _kind(detail) -> str:
    return str(detail or "").split(":")[0]


def step_events(obs: Mapping[str, Any]) -> dict:
    """The events of the step the gates use, as the hook printed them (C: the same records in U.ev)."""
    hit: dict = {}      # weapon bit -> list of target ids (in event order, no repeats)
    kill: dict = {}
    pick: list = []
    dmgo = resp = False
    dmgs_w = 0          # the agent's own weapon that damaged the agent itself in the step (rl or gl splash), 0 none
    for e in obs.get("events") or ():
        ty, det, src, tgt = e.get("type"), e.get("detail"), e.get("source"), e.get("target")
        if ty == "hit" and src == "self":
            w = DT.get(_dt(det))
            if w and _kind(det) == "player":
                lst = hit.setdefault(w, [])
                if tgt not in lst:
                    lst.append(tgt)
        elif ty == "kill" and src == "self":
            w = DT.get(_dt(det))
            if w and _kind(det) == "player":
                lst = kill.setdefault(w, [])
                if tgt not in lst:
                    lst.append(tgt)
        elif ty == "damage_taken" and tgt == "self":
            if _kind(det) == "player":
                dmgo = True
            elif _kind(det) == "self" and DT.get(_dt(det), 0) in (RL, GL):
                dmgs_w = DT.get(_dt(det))
        elif ty == "pickup" and src == "self":
            pick.append(str(det or ""))
        elif ty == "respawn":
            resp = True
    return {"hit": hit, "kill": kill, "pick": pick, "dmgo": dmgo, "dmgs_w": dmgs_w, "resp": resp}


def _actors(obs) -> dict:
    out = {}
    for a in obs.get("actors") or ():
        p = a.get("pos") or [0, 0, 0]
        out[str(a.get("id"))] = (tuple(_num(v) for v in p[:3]), bool(a.get("alive")))
    return out


def _d2(a, b) -> float:
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    dz = a[2] - b[2]
    return dx * dx + dy * dy + dz * dz


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the list of cause ids whose gate FIRST passes in the current life at t (spec order)."""

    def __init__(self, spec=None) -> None:
        self.spec = list(spec if spec is not None else SPEC)
        self.t = -1
        self.prev = None
        self.act1: dict = {}
        self.L = 0
        self.h1: dict = {}            # weapon bit -> last hit step of the life
        self.h2: dict = {}            # weapon bit -> the hit step before that
        self.dprev = NEVER            # last step of the life with opponent damage taken
        self.refilled = [False] * 4   # ammo kind refilled from empty in this life while its weapon was owned (P refire)
        self.bpw = 0                  # weapon bits this life gained from a backpack (P backpack weapon fired)
        self.latched: set = set()
        self.feat: dict = {}
        self.preds: set = set()

    def step(self, obs: Mapping[str, Any]) -> list:
        self.t += 1
        t = self.t
        s = obs.get("self") or {}
        ex = obs.get("extra") or {}
        am = ex.get("ammo") or {}
        A = bool(s.get("alive"))
        cur = {"A": A, "W": WCODE.get(s.get("weapon"), 0), "ammo": [int(_num(am.get(k))) for k in AMMO],
               "items": int(_num(ex.get("items"))), "ground": bool(ex.get("on_ground")),
               "pos": tuple(_num(v) for v in (s.get("pos") or [0, 0, 0])[:3]),
               "vel": tuple(_num(v) for v in (s.get("vel") or [0, 0, 0])[:3])}
        acts = _actors(obs)
        out: list = []
        self.feat, self.preds = {}, set()
        if self.prev is not None:
            ev = step_events(obs)
            # hits and kills only on opponents alive in the observation before (the hook also reports damage to a corpse)
            for key in ("hit", "kill"):
                ev[key] = {w: [tg for tg in tl if self.act1.get(str(tg), (None, False))[1]] for w, tl in ev[key].items()}
                ev[key] = {w: tl for w, tl in ev[key].items() if tl}
                # blind audit finding (projectiles outlive a life): a weapon counts only if the agent owned it at the step start
                ev[key] = {w: tl for w, tl in ev[key].items() if (self.prev["items"] & w)}
            if ev["resp"]:
                self.L, self.latched = t, set()
                self.h1, self.h2 = {}, {}
                self.dprev = NEVER
                self.refilled = [False] * 4
                self.bpw = 0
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
                for i in range(4):
                    if f["refill"][i] and (p["items"] & OWNS[i]):
                        self.refilled[i] = True
                if PICK(f, "backpack") and not any(x.startswith("weapon_") for x in f["pick"]):
                    self.bpw |= (cur["items"] & ~p["items"]) & (SNG | GL | RL | LG)
            if A:
                for w in ev["hit"]:
                    self.h2[w] = self.h1.get(w, NEVER)
                    self.h1[w] = t
                if ev["dmgo"]:
                    self.dprev = t
        self.act1 = acts
        self.prev = cur
        return out

    def _feat(self, t, p, c, ev, acts) -> dict:
        pos = c["pos"]
        hd: dict = {}      # weapon bit -> max squared distance to a target hit with it, at the step end
        for w, tl in ev["hit"].items():
            best = -1.0
            for tg in tl:
                q = acts.get(str(tg))
                if q is None:
                    continue
                d = _d2(pos, q[0])
                if d > best:
                    best = d
            hd[w] = best
        kd: dict = {}
        for w, tl in ev["kill"].items():
            best = -1.0
            for tg in tl:
                q = acts.get(str(tg))
                if q is not None:
                    d = _d2(pos, q[0])
                    if d > best:
                        best = d
            kd[w] = best
        L = self.L
        held = c["W"] if c["W"] == p["W"] else 0
        vx, vy = c["vel"][0], c["vel"][1]
        burst = {w: (self.h2.get(w, NEVER) >= max(L, t - BURST_W)) for w in ev["hit"]}
        return {"t": t, "W0": p["W"], "W": c["W"], "held": held, "own0": p["items"], "own": c["items"],
                "hit": {w: len(v) for w, v in ev["hit"].items()}, "kill": {w: len(v) for w, v in ev["kill"].items()},
                "hd": hd, "kd": kd, "burst": burst, "bpw": self.bpw,
                "hs2": vx * vx + vy * vy, "air": (not p["ground"]) and (not c["ground"]),
                "react": self.dprev >= max(L, t - REACT_W),
                "dmgs_w": ev["dmgs_w"], "pick": ev["pick"],
                "fire": [c["ammo"][i] < p["ammo"][i] for i in range(4)],
                "dry": [p["ammo"][i] > 0 and c["ammo"][i] <= 0 for i in range(4)],
                "refill": [p["ammo"][i] <= 0 and c["ammo"][i] > p["ammo"][i] for i in range(4)],
                "refilled": list(self.refilled)}


# ------------------------------------------------------------------ helpers for the predicates
def H(f, w) -> bool:
    """A hit on an opponent with the agent's own weapon w in this step."""
    return f["hit"].get(w, 0) > 0


def K(f, w) -> bool:
    return f["kill"].get(w, 0) > 0


def HD(f, w, d2) -> bool:
    return f["hd"].get(w, -1.0) >= d2


def KD(f, w, d2) -> bool:
    return f["kd"].get(w, -1.0) >= d2


def BU(f, w) -> bool:
    return bool(f["burst"].get(w, False))


def RUN(f) -> bool:
    return f["hs2"] >= RUN2


def PICK(f, cls) -> bool:
    return cls in f["pick"]


# ------------------------------------------------------------------ the candidate causes (id, kind, tier, predicate)
CAND: list[tuple[str, str, str, Any]] = [
    # R: the spawn shotgun (given at every spawn, InGameParams client.c 308), one event with reflex conditions
    ("R01", "R", "S", lambda f: HD(f, SG, D500)),
    ("R03", "R", "S", lambda f: H(f, SG) and BU(f, SG)),
    ("R04", "R", "S", lambda f: H(f, SG) and f["react"]),
    ("R05", "R", "S", lambda f: H(f, SG) and RUN(f)),
    ("R07", "R", "S", lambda f: KD(f, SG, D300)),
    ("R09", "R", "S", lambda f: K(f, SG) and f["react"]),
    ("R10", "R", "S", lambda f: HD(f, SG, D400)),
    ("R02", "R", "S", lambda f: H(f, SG) and f["air"]),
    ("R11", "R", "C", lambda f: HD(f, SG, D400) and RUN(f)),
    ("R12", "R", "C", lambda f: HD(f, SG, D300) and f["air"]),
    ("R14", "R", "C", lambda f: HD(f, SG, D300) and f["react"]),
    ("R15", "R", "C", lambda f: H(f, SG) and f["air"] and f["react"]),
    ("R16", "R", "C", lambda f: H(f, SG) and BU(f, SG) and RUN(f)),
    ("R18", "R", "C", lambda f: K(f, SG) and BU(f, SG)),
    ("R20", "R", "C", lambda f: H(f, SG) and BU(f, SG) and f["react"]),
    ("R22", "R", "C", lambda f: HD(f, SG, D300) and BU(f, SG)),
    ("R23", "R", "C", lambda f: H(f, SG) and f["air"] and RUN(f)),
    ("R25", "R", "C", lambda f: KD(f, SG, D300) and RUN(f)),
    ("R26", "R", "C", lambda f: K(f, SG) and f["air"]),
    ("R28", "R", "C", lambda f: H(f, SG) and BU(f, SG) and f["air"]),
    # P: a map weapon owned (its items bit only from weapon_touch items.c 809-1000 or a backpack, BackpackTouch items.c 2373),
    # then used; no reflex condition
    ("P01", "P", "S", lambda f: f["held"] == LG and f["fire"][CELLS]),
    ("P03", "P", "S", lambda f: H(f, RL)),
    ("P04", "P", "S", lambda f: H(f, GL)),
    ("P05", "P", "S", lambda f: H(f, SNG)),
    ("P06", "P", "S", lambda f: f["held"] == GL and f["fire"][ROCKETS]),
    ("P07", "P", "S", lambda f: f["held"] == RL and f["fire"][ROCKETS]),
    ("P09", "P", "S", lambda f: f["W0"] == LG and f["dry"][CELLS]),
    ("P10", "P", "S", lambda f: f["W0"] == RL and f["dry"][ROCKETS]),
    ("P11", "P", "S", lambda f: f["W0"] == GL and f["dry"][ROCKETS]),
    ("P12", "P", "S", lambda f: f["W0"] == SNG and f["dry"][NAILS]),
    ("P13", "P", "C", lambda f: (f["own0"] & LG) and f["refill"][CELLS]),
    ("P14", "P", "C", lambda f: (f["own0"] & (RL | GL)) and f["refill"][ROCKETS]),
    ("P15", "P", "C", lambda f: (f["own0"] & SNG) and f["refill"][NAILS]),
    ("P16", "P", "C", lambda f: f["refilled"][CELLS] and f["held"] == LG and f["fire"][CELLS]),
    ("P17", "P", "C", lambda f: f["refilled"][ROCKETS] and f["held"] in (RL, GL) and f["fire"][ROCKETS]),
    ("P18", "P", "C", lambda f: f["refilled"][NAILS] and f["held"] == SNG and f["fire"][NAILS]),
    ("P19", "P", "S", lambda f: PICK(f, "backpack") and ((f["own"] & ~f["own0"]) & (SNG | GL | RL | LG)) != 0
                                and not any(x.startswith("weapon_") for x in f["pick"])),
    ("P20", "P", "S", lambda f: f["dmgs_w"] == RL),
    ("P21", "P", "S", lambda f: f["dmgs_w"] == GL),
    ("P24", "P", "C", lambda f: (f["held"] & f["bpw"]) != 0 and f["fire"][AMMO_OF.get(f["held"], 0)]),
    ("P02", "P", "S", lambda f: H(f, LG)),
    # RP: the same owned weapon prefix, the last step a hit or kill with it under reflex conditions
    ("RP01", "RP", "S", lambda f: H(f, LG) and BU(f, LG)),
    ("RP02", "RP", "S", lambda f: HD(f, LG, D400)),
    ("RP03", "RP", "S", lambda f: H(f, LG) and RUN(f)),
    ("RP04", "RP", "S", lambda f: H(f, LG) and f["react"]),
    ("RP06", "RP", "S", lambda f: HD(f, RL, D400)),
    ("RP07", "RP", "S", lambda f: H(f, RL) and RUN(f)),
    ("RP08", "RP", "S", lambda f: H(f, RL) and f["react"]),
    ("RP10", "RP", "S", lambda f: H(f, RL) and f["air"]),
    ("RP11", "RP", "S", lambda f: H(f, SNG) and BU(f, SNG)),
    ("RP12", "RP", "S", lambda f: HD(f, SNG, D400)),
    ("RP13", "RP", "S", lambda f: HD(f, GL, D300)),
    ("RP14", "RP", "S", lambda f: H(f, LG) and f["air"]),
    ("RP27", "RP", "S", lambda f: KD(f, LG, D300)),
    ("RP31", "RP", "S", lambda f: H(f, SNG) and RUN(f)),
    ("RP32", "RP", "S", lambda f: H(f, SNG) and f["react"]),
    ("RP33", "RP", "S", lambda f: H(f, GL) and RUN(f)),
    ("RP34", "RP", "S", lambda f: KD(f, RL, D300)),
    ("RP35", "RP", "S", lambda f: H(f, SNG) and f["air"]),
    ("RP36", "RP", "S", lambda f: H(f, GL) and f["react"]),
    ("RP16", "RP", "C", lambda f: H(f, LG) and BU(f, LG) and RUN(f)),
    ("RP17", "RP", "C", lambda f: HD(f, LG, D300) and f["react"]),
    ("RP19", "RP", "C", lambda f: HD(f, RL, D300) and RUN(f)),
    ("RP21", "RP", "C", lambda f: H(f, LG) and BU(f, LG) and f["react"]),
    ("RP22", "RP", "C", lambda f: HD(f, RL, D400) and f["air"]),
    ("RP23", "RP", "C", lambda f: H(f, SNG) and BU(f, SNG) and RUN(f)),
    ("RP24", "RP", "C", lambda f: f["refilled"][CELLS] and H(f, LG) and BU(f, LG)),
    ("RP26", "RP", "C", lambda f: H(f, LG) and RUN(f) and f["react"]),
    ("RP28", "RP", "C", lambda f: H(f, RL) and f["air"] and f["react"]),
    ("RP37", "RP", "C", lambda f: HD(f, LG, D300) and RUN(f)),
    ("RP38", "RP", "C", lambda f: HD(f, RL, D300) and f["react"]),
    ("RP39", "RP", "C", lambda f: H(f, RL) and RUN(f) and f["air"]),
    ("RP40", "RP", "C", lambda f: HD(f, SNG, D300) and f["react"]),
    ("RP41", "RP", "C", lambda f: H(f, LG) and f["air"] and f["react"]),
    ("RP42", "RP", "C", lambda f: HD(f, GL, D300) and RUN(f)),
]

SPEC = CAND   # replaced by the final selection below once the design table is written


def gate_steps(observations: Sequence[Mapping[str, Any]], spec=None) -> dict:
    """{cause id: [steps where its gate first passes in a life]} for one episode (index = control step)."""
    tr = Tracker(spec)
    out = {cid: [] for cid, *_ in tr.spec}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


# ------------------------------------------------------------------ the NQ9 set (design table DESIGN-NQ9-2026-12-09.md)
# (final id, draft id, kind, tier, C predicate). The Python predicate is the draft's lambda above; the C expression is its line by
# line port over the evaluator's variables (support block NQ9-EVAL in src/ufa_hook.c). Channel number = position in this list + 1.
# Weapon index in the C arrays: SG 0, SSG 1, NG 2, SNG 3, GL 4, RL 5, LG 6, AXE 7. Squared thresholds: 500^2 250000, 400^2 160000,
# 300^2 90000, 250^2 62500.
FINAL: list[tuple[str, str, str, str, str]] = [
    ("NQ9-R01", "R01", "R", "simple", "nq_hd[0] >= 250000.0"),
    ("NQ9-R02", "R03", "R", "simple", "nq_hn[0] > 0 && nq_bu[0]"),
    ("NQ9-R03", "R04", "R", "simple", "nq_hn[0] > 0 && nq_react"),
    ("NQ9-R04", "R05", "R", "simple", "nq_hn[0] > 0 && nq_hs2 >= 62500.0"),
    ("NQ9-R05", "R07", "R", "simple", "nq_kd[0] >= 90000.0"),
    ("NQ9-R06", "R09", "R", "simple", "nq_kn[0] > 0 && nq_react"),
    ("NQ9-R07", "R11", "R", "complex", "nq_hd[0] >= 160000.0 && nq_hs2 >= 62500.0"),
    ("NQ9-R08", "R12", "R", "complex", "nq_hd[0] >= 90000.0 && nq_air"),
    ("NQ9-R09", "R14", "R", "complex", "nq_hd[0] >= 90000.0 && nq_react"),
    ("NQ9-R10", "R15", "R", "complex", "nq_hn[0] > 0 && nq_air && nq_react"),
    ("NQ9-R11", "R16", "R", "complex", "nq_hn[0] > 0 && nq_bu[0] && nq_hs2 >= 62500.0"),
    ("NQ9-R12", "R18", "R", "simple", "nq_kn[0] > 0 && nq_bu[0]"),
    ("NQ9-R13", "R20", "R", "complex", "nq_hn[0] > 0 && nq_bu[0] && nq_react"),
    ("NQ9-R14", "R22", "R", "complex", "nq_hd[0] >= 90000.0 && nq_bu[0]"),
    ("NQ9-R15", "R23", "R", "complex", "nq_hn[0] > 0 && nq_air && nq_hs2 >= 62500.0"),
    ("NQ9-R16", "R25", "R", "complex", "nq_kd[0] >= 90000.0 && nq_hs2 >= 62500.0"),
    ("NQ9-R17", "R26", "R", "simple", "nq_kn[0] > 0 && nq_air"),
    ("NQ9-R18", "R28", "R", "complex", "nq_hn[0] > 0 && nq_bu[0] && nq_air"),
    ("NQ9-P01", "P01", "P", "simple", "nq_held == 64 && nq_fire[3]"),
    ("NQ9-P02", "P02", "P", "simple", "nq_hn[6] > 0"),
    ("NQ9-P03", "P03", "P", "simple", "nq_hn[5] > 0"),
    ("NQ9-P04", "P04", "P", "simple", "nq_hn[4] > 0"),
    ("NQ9-P05", "P05", "P", "simple", "nq_hn[3] > 0"),
    ("NQ9-P06", "P06", "P", "simple", "nq_held == 16 && nq_fire[2]"),
    ("NQ9-P07", "P07", "P", "simple", "nq_held == 32 && nq_fire[2]"),
    ("NQ9-P08", "P09", "P", "simple", "nq_W0 == 64 && nq_dry[3]"),
    ("NQ9-P09", "P10", "P", "simple", "nq_W0 == 32 && nq_dry[2]"),
    ("NQ9-P10", "P11", "P", "simple", "nq_W0 == 16 && nq_dry[2]"),
    ("NQ9-P11", "P12", "P", "simple", "nq_W0 == 8 && nq_dry[1]"),
    ("NQ9-P12", "P19", "P", "simple", "nq_pkbp && ((nq_own & ~nq_own0) & (8 | 16 | 32 | 64)) != 0 && !nq_pkw"),
    ("NQ9-P13", "P21", "P", "simple", "nq_dmgsw == 16"),
    ("NQ9-P14", "P13", "P", "complex", "(nq_own0 & 64) && nq_refill[3]"),
    ("NQ9-P15", "P14", "P", "complex", "(nq_own0 & (32 | 16)) && nq_refill[2]"),
    ("NQ9-P16", "P15", "P", "complex", "(nq_own0 & 8) && nq_refill[1]"),
    ("NQ9-P17", "P16", "P", "complex", "nq_refilled[3] && nq_held == 64 && nq_fire[3]"),
    ("NQ9-P18", "P17", "P", "complex", "nq_refilled[2] && (nq_held == 32 || nq_held == 16) && nq_fire[2]"),
    ("NQ9-P19", "P18", "P", "complex", "nq_refilled[1] && nq_held == 8 && nq_fire[1]"),
    ("NQ9-P20", "P24", "P", "simple", "(nq_held & nq_bpw) != 0 && nq_fire[ufa_nq9_ammo_of(nq_held)]"),
    ("NQ9-RP01", "RP01", "RP", "simple", "nq_hn[6] > 0 && nq_bu[6]"),
    ("NQ9-RP02", "RP02", "RP", "simple", "nq_hd[6] >= 160000.0"),
    ("NQ9-RP03", "RP03", "RP", "simple", "nq_hn[6] > 0 && nq_hs2 >= 62500.0"),
    ("NQ9-RP04", "RP04", "RP", "simple", "nq_hn[6] > 0 && nq_react"),
    ("NQ9-RP05", "RP14", "RP", "simple", "nq_hn[6] > 0 && nq_air"),
    ("NQ9-RP06", "RP27", "RP", "simple", "nq_kd[6] >= 90000.0"),
    ("NQ9-RP07", "RP06", "RP", "simple", "nq_hd[5] >= 160000.0"),
    ("NQ9-RP08", "RP07", "RP", "simple", "nq_hn[5] > 0 && nq_hs2 >= 62500.0"),
    ("NQ9-RP09", "RP08", "RP", "simple", "nq_hn[5] > 0 && nq_react"),
    ("NQ9-RP10", "RP10", "RP", "simple", "nq_hn[5] > 0 && nq_air"),
    ("NQ9-RP11", "RP34", "RP", "simple", "nq_kd[5] >= 90000.0"),
    ("NQ9-RP12", "RP12", "RP", "simple", "nq_hd[3] >= 160000.0"),
    ("NQ9-RP13", "RP31", "RP", "simple", "nq_hn[3] > 0 && nq_hs2 >= 62500.0"),
    ("NQ9-RP14", "RP32", "RP", "simple", "nq_hn[3] > 0 && nq_react"),
    ("NQ9-RP15", "RP35", "RP", "simple", "nq_hn[3] > 0 && nq_air"),
    ("NQ9-RP16", "RP13", "RP", "simple", "nq_hd[4] >= 90000.0"),
    ("NQ9-RP17", "RP33", "RP", "simple", "nq_hn[4] > 0 && nq_hs2 >= 62500.0"),
    ("NQ9-RP18", "RP16", "RP", "complex", "nq_hn[6] > 0 && nq_bu[6] && nq_hs2 >= 62500.0"),
    ("NQ9-RP19", "RP17", "RP", "complex", "nq_hd[6] >= 90000.0 && nq_react"),
    ("NQ9-RP20", "RP37", "RP", "complex", "nq_hd[6] >= 90000.0 && nq_hs2 >= 62500.0"),
    ("NQ9-RP21", "RP19", "RP", "complex", "nq_hd[5] >= 90000.0 && nq_hs2 >= 62500.0"),
    ("NQ9-RP22", "RP28", "RP", "complex", "nq_hn[5] > 0 && nq_air && nq_react"),
    ("NQ9-RP23", "RP38", "RP", "complex", "nq_hd[5] >= 90000.0 && nq_react"),
    ("NQ9-RP24", "RP39", "RP", "complex", "nq_hn[5] > 0 && nq_hs2 >= 62500.0 && nq_air"),
    ("NQ9-RP25", "RP42", "RP", "complex", "nq_hd[4] >= 90000.0 && nq_hs2 >= 62500.0"),
    ("NQ9-RP26", "RP24", "RP", "complex", "nq_refilled[3] && nq_hn[6] > 0 && nq_bu[6]"),
]
# struck by the applied blind audit (AUDIT-APPLIED-NQ9-2026-12-09.md), built but never counted
STRUCK = {"NQ9-P02": "near exact subset of NQ9-P01 (an LG hit step is an LG fire step)",
          "NQ9-P12": "a single agent act (touching a backpack); any mover meets it, A under the strict reading"}
_PRED = {cid: pred for cid, _k, _t, pred in CAND}
SPEC: list[tuple[str, str, str, Any]] = [(cid, kind, tier, _PRED[draft]) for cid, draft, kind, tier, _c in FINAL]
CAUSES = [(cid, kind) for cid, kind, _t, _p in SPEC]
NUM = {cid: n + 1 for n, (cid, _k) in enumerate(CAUSES)}      # channel number
KIND = dict(CAUSES)
TIER = {cid: tier for cid, _k, tier, _p in SPEC}
C_EXPR = {cid: c for cid, _d, _k, _t, c in FINAL}
DRAFT = {cid: d for cid, d, _k, _t, _c in FINAL}


# ------------------------------------------------------------------ the channel
def channel_lists(observations: Sequence[Mapping[str, Any]], armed=None, spec=None) -> list:
    """Expected extra.ufa_chan (a list of channel numbers) at every step under the C evaluator: the ARMED causes whose gate first
    passes in the current life at step t, in spec order, printed in the observation of the same step t. Step 0: []."""
    sp = list(spec if spec is not None else SPEC)
    num = {cid: n + 1 for n, (cid, *_r) in enumerate(sp)}
    arm = set(num) if armed is None else set(armed)
    tr = Tracker(sp)
    out = []
    for o in observations:
        out.append([num[c] for c in tr.step(o) if c in arm])
    return out


def chan_of(obs: Mapping[str, Any]):
    """The recorded channel of one observation: a list of ints, or None when the key is absent (channel copy not installed)."""
    v = (obs.get("extra") or {}).get("ufa_chan")
    if v is None:
        return None
    return [int(x) for x in v]


def oracle_steps(observations: Sequence[Mapping[str, Any]], spec=None) -> dict:
    """{cause id: [steps whose recorded channel names it]} (the act of the cause, decoded at every step)."""
    sp = list(spec if spec is not None else SPEC)
    name = {n + 1: cid for n, (cid, *_r) in enumerate(sp)}
    out = {cid: [] for cid, *_r in sp}
    for t, o in enumerate(observations):
        for n in chan_of(o) or ():
            out.setdefault(name.get(n, f"num{n}"), []).append(t)
    return out


def mirror(observations: Sequence[Mapping[str, Any]], armed=None, spec=None) -> dict:
    """Compare the recorded channel with the simulated one at EVERY step. Per cause: gate first passes (armed causes only), acts,
    acts off gate (an act at a step where the gate did not first pass), silent gate passes (a first pass with no act at that step);
    plus steps whose channel key is missing and malformed values."""
    sp = list(spec if spec is not None else SPEC)
    num = {cid: n + 1 for n, (cid, *_r) in enumerate(sp)}
    name = {v: k for k, v in num.items()}
    arm = set(num) if armed is None else set(armed)
    tr = Tracker(sp)
    res = {cid: {"gate": 0, "acts": 0, "off": 0, "silent": 0, "off_steps": [], "silent_steps": []} for cid in arm if cid in num}
    missing = bad = 0
    for t, o in enumerate(observations):
        first = [c for c in tr.step(o) if c in arm]
        rec = chan_of(o)
        if rec is None:
            missing += 1
            rec = []
        recn = set()
        for n in rec:
            if n not in name:
                bad += 1
                continue
            recn.add(name[n])
        for c in first:
            res[c]["gate"] += 1
            if c not in recn:
                res[c]["silent"] += 1
                res[c]["silent_steps"].append(t)
        for c in recn:
            if c not in res:
                bad += 1
                continue
            res[c]["acts"] += 1
            if c not in first:
                res[c]["off"] += 1
                res[c]["off_steps"].append(t)
    return {"per_cause": res, "missing": missing, "bad": bad, "steps": len(observations)}


# ------------------------------------------------------------------ the parts of every RP gate (analysis only)
# prefix: the RP's weapon owned at the start or the end of the step (for NQ9-RP26 the cells refilled from empty earlier in the life);
# link: the RP's reflex conditions on a hit or kill of ANY of the agent's weapons. The patch evaluates only the whole gate.
_RPW = {"NQ9-RP01": LG, "NQ9-RP02": LG, "NQ9-RP03": LG, "NQ9-RP04": LG, "NQ9-RP05": LG, "NQ9-RP06": LG, "NQ9-RP07": RL,
        "NQ9-RP08": RL, "NQ9-RP09": RL, "NQ9-RP10": RL, "NQ9-RP11": RL, "NQ9-RP12": SNG, "NQ9-RP13": SNG, "NQ9-RP14": SNG,
        "NQ9-RP15": SNG, "NQ9-RP16": GL, "NQ9-RP17": GL, "NQ9-RP18": LG, "NQ9-RP19": LG, "NQ9-RP20": LG, "NQ9-RP21": RL,
        "NQ9-RP22": RL, "NQ9-RP23": RL, "NQ9-RP24": RL, "NQ9-RP25": GL, "NQ9-RP26": LG}


def _any_w(f, key):
    """A merged view of a per weapon feature over all weapons (link analysis)."""
    if key in ("hit", "kill"):
        return sum(f[key].values())
    vals = list(f[key].values())
    if key in ("hd", "kd"):
        return max(vals) if vals else -1.0
    return any(vals)


def _link(cid, f) -> bool:
    w = _RPW[cid]
    g = dict(f)
    g["hit"] = {w: _any_w(f, "hit")} if _any_w(f, "hit") else {}
    g["kill"] = {w: _any_w(f, "kill")} if _any_w(f, "kill") else {}
    g["hd"] = {w: _any_w(f, "hd")}
    g["kd"] = {w: _any_w(f, "kd")}
    g["burst"] = {w: _any_w(f, "burst")}
    g["refilled"] = [True] * 4
    return bool(_PRED[DRAFT[cid]](g))


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{(rp id, "prefix"|"link"): [steps where the part holds]} for one episode (no once per life latch)."""
    tr = Tracker()
    out = {(cid, part): [] for cid in _RPW for part in ("prefix", "link")}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f:
            continue
        for cid, w in _RPW.items():
            pre = f["refilled"][CELLS] if cid == "NQ9-RP26" else bool((f["own0"] | f["own"]) & w)
            if pre or cid in tr.preds:
                out[(cid, "prefix")].append(t)
            if _link(cid, f):
                out[(cid, "link")].append(t)
    return out


# ------------------------------------------------------------------ ufa.bugs registration (gate NQ9, NQ9_PART, oracle NQ9_CHAN)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_nq9(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def gate_nq9_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    def oracle_nq9(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="nq9_chan", detail={"id": cfg["id"], "num": NUM[cfg["id"]]})
                for t in oracle_steps(obs).get(cfg["id"], [])]

    register_gate("NQ9", gate_nq9, replace=True)
    register_gate("NQ9_PART", gate_nq9_part, replace=True)
    register_oracle("NQ9_CHAN", oracle_nq9, replace=True)


_register()
