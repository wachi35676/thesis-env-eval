"""Cube (2005) more-bugs set CU9 (cube bug worker, 2026-12-09): the Python gate tracker, the per cause gates, the channel
simulation and the channel oracle. Rebuild under D10 of DECISIONS-LOG-2026-12-08.md; the 2026-12-03 set (custom_2026_12_03.py,
tag bugs-cube-freeze) is untouched.

ONE definition of every gate. The C evaluator in the patched hook (support blocks CU9-* and one block per cause in
src/ufa_hook.cpp) is a line by line port of ``Tracker.step`` below. It runs once per control step, at the end of do_step, right
before the observation of the step is printed, so it reads exactly the fields and the frame events that observation carries:
positions and speeds through the same "%.4f" text the hook prints (C: strtod of that text, Python: the JSON number, the same
double), weapon and ammunition as the same integers, and the hook's own event records of the step (type, tick, source, target,
amount, detail) that become the observation's events.

The channel. The cause blocks only mark causes in the evaluator's own variables; the hook adds ``"uc":[n,...]`` (the 1 based
numbers of the ARMED causes whose gate first passes in the current life at this step) to the observation of the SAME step, and
only when the list is not empty. The shipped adapter drops the key, so no body sees it; the bug harness copies it into
``extra.ufa_chan`` for the recorder only (cu9_harness.install_channel, every leg). Nothing in the game reads it. A cause fires
once per life (the first gate pass of the life). Disarmed (UFA_BUGS names no CU9 cause) the line printed is byte for byte the
hook only line.

Geometry. Distances are horizontal (x, y) from the agent's eye (extra.eye_pos_cube, the hook's raw p.o) to the target's position
at the step end (actor pos x and y; the adapter prints y negated, so dy = eye_y + actor_y, which is the same double as the C
eye_y - monster_y). Squared values are compared in both languages, no square root.
Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

# Cube guns (cube.h enum GUN_FIST = 0, GUN_SG, GUN_CG, GUN_RL, GUN_RIFLE); the agent's own weapons only
FI, SG, CG, RL, RI = 0, 1, 2, 3, 4
GUN = {"fist": FI, "shotgun": SG, "chaingun": CG, "rocketlauncher": RL, "rifle": RI}
NEVER = -100000
NW = 5

# thresholds (Cube units, horizontal; a control step is 133 or 134 ms of game time)
D40 = 40.0 * 40.0
D30 = 30.0 * 30.0
D25 = 25.0 * 25.0
D20 = 20.0 * 20.0
RUN2 = 0.9 * 0.9          # own horizontal speed (player1->vel, the hook's raw value) at or above 0.9; a full run reads 1.0
REACT_W = 8               # reaction: monster damage taken in this life in the 8 steps (1.07 s) before the step
# burst: an earlier hit step of the same weapon in this life within the window before the step (the weapon's own refire time:
# shotgun 1400 ms = 10.5 steps, rifle 1500 ms = 11.25 steps, rocket launcher 800 ms = 6 steps, fist 250 ms)
BURST_W = {FI: 3, SG: 12, CG: 2, RL: 7, RI: 13}


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def _midx(s) -> int:
    """The monster index of an actor or event id "m<i>" (-1 for anything else)."""
    s = str(s or "")
    if len(s) > 1 and s[0] == "m" and s[1:].isdigit():
        return int(s[1:])
    return -1


def step_events(obs: Mapping[str, Any]) -> dict:
    """The events of the step the gates use, as the hook printed them (C: the same records, cu9_rec in ev())."""
    fired: dict = {}    # tick -> gun of the agent's weapon_fired at that tick (one shot per engine frame at most)
    shots = [0] * NW
    for e in obs.get("events") or ():
        if e.get("type") == "weapon_fired" and e.get("source") == "self":
            g = GUN.get(str((e.get("detail") or {}).get("weapon")), -1)
            if g >= 0:
                fired[int(e.get("tick"))] = g
                shots[g] += 1
    hit: dict = {}      # gun -> distinct target indices hit (event order)
    kill: dict = {}
    tickhit: dict = {}  # (gun, tick) -> distinct targets hit at that tick
    pick: list = []
    dmgm: list = []     # monster indices that damaged the agent in the step
    selfs = False
    life = False
    for e in obs.get("events") or ():
        ty, det, src, tgt = e.get("type"), e.get("detail"), e.get("source"), e.get("target")
        if ty in ("hit", "kill") and src == "self":
            mi = _midx(tgt)
            if mi < 0:
                continue
            g = fired.get(int(e.get("tick")), RL)      # a hit in a frame without an own shot is the agent's rocket
            d = hit if ty == "hit" else kill
            lst = d.setdefault(g, [])
            if mi not in lst:
                lst.append(mi)
            if ty == "hit":
                th = tickhit.setdefault((g, int(e.get("tick"))), [])
                if mi not in th:
                    th.append(mi)
        elif ty == "damage_taken" and tgt == "self":
            if isinstance(det, dict) and det.get("self_damage") is True:
                selfs = True
            else:
                mi = _midx(src)
                if mi >= 0 and mi not in dmgm:
                    dmgm.append(mi)
        elif ty == "pickup" and src == "self":
            it = (det or {}).get("item_type") if isinstance(det, dict) else None
            if it is not None:
                pick.append(int(it))
        elif ty in ("death", "respawn", "level_change"):
            life = True
    hm = [0] * NW
    for (g, _tk), lst in tickhit.items():
        if len(lst) > hm[g]:
            hm[g] = len(lst)
    return {"shots": shots, "hit": hit, "kill": kill, "hm": hm, "pick": pick, "dmgm": dmgm, "selfs": selfs, "life": life}


def _actors(obs) -> dict:
    out = {}
    for a in obs.get("actors") or ():
        mi = _midx(a.get("id"))
        if mi >= 0:
            p = a.get("pos") or [0, 0, 0]
            out[mi] = (_num(p[0]), _num(p[1]))
    return out


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the list of cause ids whose gate FIRST passes in the current life at t (spec order)."""

    def __init__(self, spec=None) -> None:
        self.spec = list(spec if spec is not None else SPEC)
        self.t = -1
        self.prev = None
        self.L = 0
        self.h1 = [NEVER] * NW        # last hit step of the life per gun
        self.h2 = [NEVER] * NW        # the hit step before that
        self.dprev = NEVER            # last step of the life with monster damage taken
        self.dmon: dict = {}          # monster index -> last step of the life it damaged the agent
        self.emptied = [False] * NW   # the gun's ammunition went to 0 by firing in this life
        self.refilled = [False] * NW  # the gun's ammunition rose again from 0 after that, in this life
        self.latched: set = set()
        self.feat: dict = {}
        self.preds: set = set()

    def _life(self, t) -> None:
        self.L, self.latched = t, set()
        self.h1, self.h2 = [NEVER] * NW, [NEVER] * NW
        self.dprev = NEVER
        self.dmon = {}
        self.emptied = [False] * NW
        self.refilled = [False] * NW

    def step(self, obs: Mapping[str, Any]) -> list:
        self.t += 1
        t = self.t
        s = obs.get("self") or {}
        ex = obs.get("extra") or {}
        am = ex.get("ammo_all") or {}
        eye = ex.get("eye_pos_cube") or [0, 0, 0]
        vel = s.get("vel") or [0, 0, 0]
        cur = {"A": bool(s.get("alive")), "gun": GUN.get(str(s.get("weapon")), -1),
               "ammo": [int(_num(am.get(k))) for k in ("fist", "shotgun", "chaingun", "rocketlauncher", "rifle")],
               "floor": bool(ex.get("onfloor")), "ex": _num(eye[0]), "ey": _num(eye[1]),
               "vx": _num(vel[0]), "vy": _num(vel[1])}
        acts = _actors(obs)
        out: list = []
        self.feat, self.preds = {}, set()
        if self.prev is not None:
            ev = step_events(obs)
            if ev["life"]:
                self._life(t)
            p = self.prev
            if p["A"] and cur["A"] and not ev["life"]:
                f = self._feat(t, p, cur, ev, acts)
                self.feat = f
                for cid, _k, _ti, pred in self.spec:
                    if pred(f):
                        self.preds.add(cid)
                        if cid not in self.latched:
                            self.latched.add(cid)
                            out.append(cid)
                for g in range(NW):
                    if f["refill"][g]:
                        self.refilled[g] = True
                    if f["dry"][g]:
                        self.emptied[g] = True
                for g in range(NW):
                    if g in ev["hit"]:
                        self.h2[g] = self.h1[g]
                        self.h1[g] = t
                if ev["dmgm"]:
                    self.dprev = t
                for mi in ev["dmgm"]:
                    self.dmon[mi] = t
        self.prev = cur
        return out

    def _feat(self, t, p, c, ev, acts) -> dict:
        ex, ey = c["ex"], c["ey"]

        def dmax(lst):
            best = -1.0
            for mi in lst:
                q = acts.get(mi)
                if q is None:
                    continue
                dx = ex - q[0]
                dy = ey + q[1]
                d = dx * dx + dy * dy
                if d > best:
                    best = d
            return best
        L = self.L
        hn = [len(ev["hit"].get(g, ())) for g in range(NW)]
        kn = [len(ev["kill"].get(g, ())) for g in range(NW)]
        hd = [dmax(ev["hit"].get(g, ())) for g in range(NW)]
        kd = [dmax(ev["kill"].get(g, ())) for g in range(NW)]
        bu = [hn[g] > 0 and self.h1[g] >= max(L, t - BURST_W[g]) for g in range(NW)]
        bu2 = [hn[g] > 0 and self.h2[g] >= max(L, t - BURST_W[g]) for g in range(NW)]
        lo = max(L, t - REACT_W)
        rv = [False] * NW
        for g in range(NW):
            for mi in ev["kill"].get(g, ()):
                if self.dmon.get(mi, NEVER) >= lo:
                    rv[g] = True
        return {"t": t, "hn": hn, "kn": kn, "hd": hd, "kd": kd, "hm": list(ev["hm"]), "bu": bu, "bu2": bu2, "rv": rv,
                "shots": list(ev["shots"]), "hs2": c["vx"] * c["vx"] + c["vy"] * c["vy"],
                "air": (not p["floor"]) and (not c["floor"]), "react": self.dprev >= lo,
                "selfs": ev["selfs"], "pick": list(ev["pick"]),
                "dry": [p["ammo"][g] > 0 and c["ammo"][g] <= 0 for g in range(NW)],
                "refill": [self.emptied[g] and p["ammo"][g] <= 0 and c["ammo"][g] > 0 for g in range(NW)],
                "refilled": list(self.refilled), "ammo0": list(p["ammo"]), "ammo": list(c["ammo"])}


# ------------------------------------------------------------------ helpers for the predicates
def H(f, g) -> bool:
    return f["hn"][g] > 0


def K(f, g) -> bool:
    return f["kn"][g] > 0


def HD(f, g, d2) -> bool:
    return f["hd"][g] >= d2


def KD(f, g, d2) -> bool:
    return f["kd"][g] >= d2


def RUN(f) -> bool:
    return f["hs2"] >= RUN2


# ------------------------------------------------------------------ the candidate causes (draft id, kind, tier, predicate)
CAND: list[tuple[str, str, str, Any]] = [
    # R: the spawn shotgun (5 shells at every spawn, clientgame.cpp spawnstate 49 and 90), one event with reflex conditions
    ("R01", "R", "S", lambda f: HD(f, SG, D30)),
    ("R02", "R", "S", lambda f: H(f, SG) and RUN(f)),
    ("R03", "R", "S", lambda f: H(f, SG) and f["air"]),
    ("R04", "R", "S", lambda f: H(f, SG) and f["react"]),
    ("R05", "R", "S", lambda f: H(f, SG) and f["bu"][SG]),
    ("R06", "R", "S", lambda f: f["hm"][SG] >= 2),
    ("R07", "R", "S", lambda f: KD(f, SG, D25)),
    ("R08", "R", "S", lambda f: K(f, SG) and f["react"]),
    ("R09", "R", "S", lambda f: f["rv"][SG]),
    ("R10", "R", "S", lambda f: K(f, SG) and RUN(f)),
    ("R11", "R", "S", lambda f: f["kn"][SG] >= 2),
    ("R12", "R", "S", lambda f: HD(f, SG, D40)),
    ("R13", "R", "S", lambda f: K(f, SG) and f["air"]),
    ("R14", "R", "S", lambda f: K(f, SG) and f["bu"][SG]),
    ("R21", "R", "C", lambda f: HD(f, SG, D30) and RUN(f)),
    ("R22", "R", "C", lambda f: HD(f, SG, D25) and f["air"]),
    ("R23", "R", "C", lambda f: HD(f, SG, D30) and f["react"]),
    ("R24", "R", "C", lambda f: H(f, SG) and f["air"] and f["react"]),
    ("R25", "R", "C", lambda f: H(f, SG) and f["bu"][SG] and RUN(f)),
    ("R26", "R", "C", lambda f: H(f, SG) and f["bu"][SG] and f["react"]),
    ("R27", "R", "C", lambda f: H(f, SG) and f["air"] and RUN(f)),
    ("R28", "R", "C", lambda f: KD(f, SG, D25) and RUN(f)),
    ("R29", "R", "C", lambda f: KD(f, SG, D25) and f["react"]),
    ("R30", "R", "C", lambda f: HD(f, SG, D25) and f["bu"][SG]),
    ("R31", "R", "C", lambda f: f["hm"][SG] >= 2 and RUN(f)),
    ("R32", "R", "C", lambda f: f["hm"][SG] >= 2 and f["react"]),
    ("R33", "R", "C", lambda f: f["rv"][SG] and RUN(f)),
    ("R34", "R", "C", lambda f: HD(f, SG, D20) and RUN(f) and f["react"]),
    ("R35", "R", "C", lambda f: K(f, SG) and f["bu"][SG] and RUN(f)),
    ("R36", "R", "C", lambda f: HD(f, SG, D30) and f["bu"][SG]),
    # fist (always held, ammo[GUN_FIST] = 1 at spawn, never spent): the reach of a punch is 3 units (weapon.cpp shoot)
    ("R41", "R", "S", lambda f: K(f, FI) and f["react"]),
    ("R42", "R", "S", lambda f: f["rv"][FI]),
    ("R43", "R", "C", lambda f: K(f, FI) and RUN(f)),
    # P: an ammunition kind only from its map item in this life (spawnstate zeroes ammo[] 53, gives shells only 90; realpickup
    # entities.cpp 109-112), then the gun used; no reflex condition
    ("P01", "P", "S", lambda f: f["shots"][CG] > 0),
    ("P02", "P", "S", lambda f: H(f, CG)),
    ("P03", "P", "S", lambda f: K(f, CG)),
    ("P04", "P", "S", lambda f: f["dry"][CG]),
    ("P05", "P", "S", lambda f: f["shots"][RI] > 0),
    ("P06", "P", "S", lambda f: H(f, RI)),
    ("P07", "P", "S", lambda f: K(f, RI)),
    ("P08", "P", "S", lambda f: f["dry"][RI]),
    ("P09", "P", "S", lambda f: f["shots"][RL] > 0),
    ("P10", "P", "S", lambda f: H(f, RL)),
    ("P11", "P", "S", lambda f: K(f, RL)),
    ("P12", "P", "S", lambda f: f["dry"][RL]),
    ("P13", "P", "S", lambda f: f["selfs"]),
    ("P14", "P", "S", lambda f: f["refill"][SG]),
    ("P15", "P", "S", lambda f: 7 in f["pick"]),
    ("P21", "P", "C", lambda f: f["refilled"][SG] and f["shots"][SG] > 0),
    ("P22", "P", "C", lambda f: f["refilled"][SG] and H(f, SG)),
    ("P23", "P", "C", lambda f: f["refilled"][SG] and K(f, SG)),
    ("P24", "P", "C", lambda f: f["refill"][CG]),
    ("P25", "P", "C", lambda f: f["refilled"][CG] and f["shots"][CG] > 0),
    ("P26", "P", "C", lambda f: f["refill"][RI]),
    ("P27", "P", "C", lambda f: f["refilled"][RI] and f["shots"][RI] > 0),
    ("P28", "P", "C", lambda f: f["refill"][RL]),
    ("P29", "P", "C", lambda f: f["refilled"][RL] and f["shots"][RL] > 0),
    ("P30", "P", "C", lambda f: f["refilled"][SG] and f["dry"][SG]),
    # RP: the same ammunition prefix, the last step a hit or kill with that gun under reflex conditions
    ("RP01", "RP", "S", lambda f: HD(f, CG, D25)),
    ("RP02", "RP", "S", lambda f: H(f, CG) and RUN(f)),
    ("RP03", "RP", "S", lambda f: H(f, CG) and f["air"]),
    ("RP04", "RP", "S", lambda f: H(f, CG) and f["react"]),
    ("RP05", "RP", "S", lambda f: H(f, CG) and f["bu2"][CG]),
    ("RP06", "RP", "S", lambda f: f["hn"][CG] >= 2),
    ("RP07", "RP", "S", lambda f: KD(f, CG, D20)),
    ("RP08", "RP", "S", lambda f: f["rv"][CG]),
    ("RP09", "RP", "S", lambda f: HD(f, RI, D25)),
    ("RP10", "RP", "S", lambda f: H(f, RI) and RUN(f)),
    ("RP11", "RP", "S", lambda f: H(f, RI) and f["react"]),
    ("RP12", "RP", "S", lambda f: KD(f, RI, D20)),
    ("RP13", "RP", "S", lambda f: H(f, RI) and f["bu"][RI]),
    ("RP14", "RP", "S", lambda f: H(f, RI) and f["air"]),
    ("RP15", "RP", "S", lambda f: H(f, RL) and RUN(f)),
    ("RP16", "RP", "S", lambda f: H(f, RL) and f["react"]),
    ("RP17", "RP", "S", lambda f: f["hm"][RL] >= 2),
    ("RP18", "RP", "S", lambda f: HD(f, RL, D25)),
    ("RP19", "RP", "S", lambda f: K(f, CG) and f["react"]),
    ("RP20", "RP", "S", lambda f: K(f, RI) and f["react"]),
    ("RP21", "RP", "C", lambda f: HD(f, CG, D25) and RUN(f)),
    ("RP22", "RP", "C", lambda f: HD(f, CG, D25) and f["react"]),
    ("RP23", "RP", "C", lambda f: H(f, CG) and f["bu2"][CG] and RUN(f)),
    ("RP24", "RP", "C", lambda f: H(f, CG) and f["bu2"][CG] and f["react"]),
    ("RP25", "RP", "C", lambda f: HD(f, CG, D25) and f["bu2"][CG]),
    ("RP26", "RP", "C", lambda f: HD(f, RI, D25) and RUN(f)),
    ("RP27", "RP", "C", lambda f: HD(f, RI, D25) and f["react"]),
    ("RP28", "RP", "C", lambda f: H(f, RI) and RUN(f) and f["react"]),
    ("RP29", "RP", "C", lambda f: f["refilled"][SG] and HD(f, SG, D25)),
    ("RP30", "RP", "C", lambda f: f["refilled"][SG] and H(f, SG) and RUN(f)),
    ("RP31", "RP", "C", lambda f: f["refilled"][SG] and H(f, SG) and f["react"]),
    ("RP32", "RP", "C", lambda f: f["refilled"][SG] and H(f, SG) and f["air"]),
    ("RP33", "RP", "C", lambda f: f["refilled"][CG] and H(f, CG) and f["bu2"][CG]),
    ("RP34", "RP", "C", lambda f: f["refilled"][CG] and HD(f, CG, D20)),
    ("RP35", "RP", "C", lambda f: H(f, CG) and f["air"] and RUN(f)),
    ("RP36", "RP", "C", lambda f: f["hn"][CG] >= 2 and f["react"]),
    ("RP37", "RP", "C", lambda f: H(f, RL) and RUN(f) and f["react"]),
    ("RP38", "RP", "C", lambda f: KD(f, CG, D20) and RUN(f)),
]

SPEC = CAND   # replaced by the final selection once the design table is written


# ------------------------------------------------------------------ the CU9 set (design table DESIGN-CU9-2026-12-09.md)
# (final id, draft id, kind, tier, C predicate). The Python predicate is the draft's lambda above; the C expression is its line by
# line port over the evaluator's variables (support block CU9-EVAL in src/ufa_hook.cpp). Channel number = position in this list + 1.
# Gun index in the C arrays: FI 0, SG 1, CG 2, RL 3, RI 4. Squared thresholds: 40^2 1600, 30^2 900, 25^2 625, 20^2 400; RUN2 0.9 * 0.9.
# Not built: R12 (the 40 unit threshold variant of R01), R41 (fist kill under fire: random reached it in 71 of 92 spent episodes),
# P02, P06 and P22 (a hit of a hitscan gun is a step of a shot of that gun: near exact subsets of P01, P05 and P21), P15 (a health
# pickup needs the agent's health under 100, entities.cpp additem 126: a health state, the D18 precedent form, not a strict chain step).
FINAL: list[tuple[str, str, str, str, str]] = [
    ("CU9-R01", "R01", "R", "simple", "cu_hd[1] >= 900.0"),
    ("CU9-R02", "R02", "R", "simple", "cu_hn[1] > 0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R03", "R03", "R", "simple", "cu_hn[1] > 0 && cu_air"),
    ("CU9-R04", "R04", "R", "simple", "cu_hn[1] > 0 && cu_react"),
    ("CU9-R05", "R05", "R", "simple", "cu_hn[1] > 0 && cu_bu[1]"),
    ("CU9-R06", "R06", "R", "simple", "cu_hm[1] >= 2"),
    ("CU9-R07", "R07", "R", "simple", "cu_kd[1] >= 625.0"),
    ("CU9-R08", "R08", "R", "simple", "cu_kn[1] > 0 && cu_react"),
    ("CU9-R09", "R09", "R", "simple", "cu_rv[1]"),
    ("CU9-R10", "R10", "R", "simple", "cu_kn[1] > 0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R11", "R11", "R", "simple", "cu_kn[1] >= 2"),
    ("CU9-R12", "R13", "R", "simple", "cu_kn[1] > 0 && cu_air"),
    ("CU9-R13", "R14", "R", "simple", "cu_kn[1] > 0 && cu_bu[1]"),
    ("CU9-R14", "R21", "R", "complex", "cu_hd[1] >= 900.0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R15", "R22", "R", "complex", "cu_hd[1] >= 625.0 && cu_air"),
    ("CU9-R16", "R23", "R", "complex", "cu_hd[1] >= 900.0 && cu_react"),
    ("CU9-R17", "R24", "R", "complex", "cu_hn[1] > 0 && cu_air && cu_react"),
    ("CU9-R18", "R25", "R", "complex", "cu_hn[1] > 0 && cu_bu[1] && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R19", "R26", "R", "complex", "cu_hn[1] > 0 && cu_bu[1] && cu_react"),
    ("CU9-R20", "R27", "R", "complex", "cu_hn[1] > 0 && cu_air && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R21", "R28", "R", "complex", "cu_kd[1] >= 625.0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R22", "R29", "R", "complex", "cu_kd[1] >= 625.0 && cu_react"),
    ("CU9-R23", "R30", "R", "complex", "cu_hd[1] >= 625.0 && cu_bu[1]"),
    ("CU9-R24", "R31", "R", "complex", "cu_hm[1] >= 2 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R25", "R32", "R", "complex", "cu_hm[1] >= 2 && cu_react"),
    ("CU9-R26", "R33", "R", "complex", "cu_rv[1] && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R27", "R34", "R", "complex", "cu_hd[1] >= 400.0 && cu_hs2 >= 0.9 * 0.9 && cu_react"),
    ("CU9-R28", "R35", "R", "complex", "cu_kn[1] > 0 && cu_bu[1] && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-R29", "R36", "R", "complex", "cu_hd[1] >= 900.0 && cu_bu[1]"),
    ("CU9-R30", "R42", "R", "simple", "cu_rv[0]"),
    ("CU9-R31", "R43", "R", "simple", "cu_kn[0] > 0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-P01", "P01", "P", "simple", "cu_shots[2] > 0"),
    ("CU9-P02", "P03", "P", "simple", "cu_kn[2] > 0"),
    ("CU9-P03", "P04", "P", "simple", "cu_dry[2]"),
    ("CU9-P04", "P05", "P", "simple", "cu_shots[4] > 0"),
    ("CU9-P05", "P07", "P", "simple", "cu_kn[4] > 0"),
    ("CU9-P06", "P08", "P", "simple", "cu_dry[4]"),
    ("CU9-P07", "P09", "P", "simple", "cu_shots[3] > 0"),
    ("CU9-P08", "P10", "P", "simple", "cu_hn[3] > 0"),
    ("CU9-P09", "P11", "P", "simple", "cu_kn[3] > 0"),
    ("CU9-P10", "P12", "P", "simple", "cu_dry[3]"),
    ("CU9-P11", "P13", "P", "simple", "cu_selfs"),
    ("CU9-P12", "P14", "P", "simple", "cu_refill[1]"),
    ("CU9-P13", "P21", "P", "simple", "cu_refilled[1] && cu_shots[1] > 0"),
    ("CU9-P14", "P23", "P", "simple", "cu_refilled[1] && cu_kn[1] > 0"),
    ("CU9-P15", "P24", "P", "simple", "cu_refill[2]"),
    ("CU9-P16", "P25", "P", "simple", "cu_refilled[2] && cu_shots[2] > 0"),
    ("CU9-P17", "P26", "P", "simple", "cu_refill[4]"),
    ("CU9-P18", "P27", "P", "simple", "cu_refilled[4] && cu_shots[4] > 0"),
    ("CU9-P19", "P28", "P", "simple", "cu_refill[3]"),
    ("CU9-P20", "P29", "P", "simple", "cu_refilled[3] && cu_shots[3] > 0"),
    ("CU9-P21", "P30", "P", "simple", "cu_refilled[1] && cu_dry[1]"),
    ("CU9-RP01", "RP01", "RP", "simple", "cu_hd[2] >= 625.0"),
    ("CU9-RP02", "RP02", "RP", "simple", "cu_hn[2] > 0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-RP03", "RP03", "RP", "simple", "cu_hn[2] > 0 && cu_air"),
    ("CU9-RP04", "RP04", "RP", "simple", "cu_hn[2] > 0 && cu_react"),
    ("CU9-RP05", "RP05", "RP", "simple", "cu_hn[2] > 0 && cu_bu2[2]"),
    ("CU9-RP06", "RP06", "RP", "simple", "cu_hn[2] >= 2"),
    ("CU9-RP07", "RP07", "RP", "simple", "cu_kd[2] >= 400.0"),
    ("CU9-RP08", "RP08", "RP", "simple", "cu_rv[2]"),
    ("CU9-RP09", "RP09", "RP", "simple", "cu_hd[4] >= 625.0"),
    ("CU9-RP10", "RP10", "RP", "simple", "cu_hn[4] > 0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-RP11", "RP11", "RP", "simple", "cu_hn[4] > 0 && cu_react"),
    ("CU9-RP12", "RP12", "RP", "simple", "cu_kd[4] >= 400.0"),
    ("CU9-RP13", "RP13", "RP", "simple", "cu_hn[4] > 0 && cu_bu[4]"),
    ("CU9-RP14", "RP14", "RP", "simple", "cu_hn[4] > 0 && cu_air"),
    ("CU9-RP15", "RP15", "RP", "simple", "cu_hn[3] > 0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-RP16", "RP16", "RP", "simple", "cu_hn[3] > 0 && cu_react"),
    ("CU9-RP17", "RP17", "RP", "simple", "cu_hm[3] >= 2"),
    ("CU9-RP18", "RP18", "RP", "simple", "cu_hd[3] >= 625.0"),
    ("CU9-RP19", "RP19", "RP", "simple", "cu_kn[2] > 0 && cu_react"),
    ("CU9-RP20", "RP20", "RP", "simple", "cu_kn[4] > 0 && cu_react"),
    ("CU9-RP21", "RP21", "RP", "complex", "cu_hd[2] >= 625.0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-RP22", "RP22", "RP", "complex", "cu_hd[2] >= 625.0 && cu_react"),
    ("CU9-RP23", "RP23", "RP", "complex", "cu_hn[2] > 0 && cu_bu2[2] && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-RP24", "RP24", "RP", "complex", "cu_hn[2] > 0 && cu_bu2[2] && cu_react"),
    ("CU9-RP25", "RP25", "RP", "complex", "cu_hd[2] >= 625.0 && cu_bu2[2]"),
    ("CU9-RP26", "RP26", "RP", "complex", "cu_hd[4] >= 625.0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-RP27", "RP27", "RP", "complex", "cu_hd[4] >= 625.0 && cu_react"),
    ("CU9-RP28", "RP28", "RP", "complex", "cu_hn[4] > 0 && cu_hs2 >= 0.9 * 0.9 && cu_react"),
    ("CU9-RP29", "RP29", "RP", "complex", "cu_refilled[1] && cu_hd[1] >= 625.0"),
    ("CU9-RP30", "RP30", "RP", "complex", "cu_refilled[1] && cu_hn[1] > 0 && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-RP31", "RP31", "RP", "complex", "cu_refilled[1] && cu_hn[1] > 0 && cu_react"),
    ("CU9-RP32", "RP32", "RP", "complex", "cu_refilled[1] && cu_hn[1] > 0 && cu_air"),
    ("CU9-RP33", "RP33", "RP", "simple", "cu_refilled[2] && cu_hn[2] > 0 && cu_bu2[2]"),
    ("CU9-RP34", "RP34", "RP", "simple", "cu_refilled[2] && cu_hd[2] >= 400.0"),
    ("CU9-RP35", "RP35", "RP", "complex", "cu_hn[2] > 0 && cu_air && cu_hs2 >= 0.9 * 0.9"),
    ("CU9-RP36", "RP36", "RP", "complex", "cu_hn[2] >= 2 && cu_react"),
    ("CU9-RP37", "RP37", "RP", "complex", "cu_hn[3] > 0 && cu_hs2 >= 0.9 * 0.9 && cu_react"),
    ("CU9-RP38", "RP38", "RP", "complex", "cu_kd[2] >= 400.0 && cu_hs2 >= 0.9 * 0.9"),
]
_PRED = {cid: pred for cid, _k, _t, pred in CAND}
SPEC: list[tuple[str, str, str, Any]] = [(cid, kind, tier, _PRED[draft]) for cid, draft, kind, tier, _c in FINAL]
CAUSES = [(cid, kind) for cid, kind, _t, _p in SPEC]
NUM = {cid: n + 1 for n, (cid, _k) in enumerate(CAUSES)}      # channel number
KIND = dict(CAUSES)
TIER = {cid: tier for cid, _k, tier, _p in SPEC}
C_EXPR = {cid: c for cid, _d, _k, _t, c in FINAL}
DRAFT = {cid: d for cid, d, _k, _t, _c in FINAL}
# struck by the applied blind audit (AUDIT-APPLIED-CU9-2026-12-09.md, applied before any patched run): built, never armed in a counted
# set, never counted
_FIRE = "one press of fire after the pickup (blind audit: a single act after a pickup; not one of the two precedent forms)"
_SGR = "the shotgun is stocked with 5 shells in every life, so the refill history is imposed by the predicate only (no enforced step)"
_REF = "spending to 0 then gaining at 0 is an order only the predicate checks; the enforced chain is the same as the dry cause's"
STRUCK: dict = {
    "CU9-P01": _FIRE, "CU9-P04": _FIRE, "CU9-P07": _FIRE,
    "CU9-P11": "own rocket splash: any burst near the agent, no aim (weak, A under the strict reading)",
    "CU9-P12": _SGR, "CU9-P13": _SGR, "CU9-P14": _SGR, "CU9-P21": _SGR,
    "CU9-P15": _REF + " (CU9-P03)", "CU9-P17": _REF + " (CU9-P06)", "CU9-P19": _REF + " (CU9-P10)",
    "CU9-P16": "near exact subset of CU9-P15 (one step later for a body holding fire)",
    "CU9-P18": "near exact subset of CU9-P17", "CU9-P20": "near exact subset of CU9-P19",
    "CU9-RP29": _SGR + "; R, a near duplicate of a shotgun R cause", "CU9-RP30": _SGR + "; R, a near duplicate of a shotgun R cause",
    "CU9-RP31": _SGR + "; R, a near duplicate of a shotgun R cause", "CU9-RP32": _SGR + "; R, a near duplicate of a shotgun R cause",
    "CU9-RP33": _REF + "; the auditor keeps it as a simple RP, struck here as a near duplicate of CU9-RP05 with a predicate only history",
    "CU9-RP34": _REF + "; the auditor keeps it as a simple RP, struck here as a near duplicate of CU9-RP07 with a predicate only history",
}


def gate_steps(observations: Sequence[Mapping[str, Any]], spec=None) -> dict:
    """{cause id: [steps where its gate first passes in a life]} for one episode (index = control step)."""
    tr = Tracker(spec)
    out = {cid: [] for cid, *_ in tr.spec}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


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
    plus steps whose channel key is missing and malformed values (a number no armed cause owns counts as malformed)."""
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
# prefix: the RP's gun had ammunition at the start or the end of the step (for the after a refill RPs: the gun refilled from empty
# earlier in the life); link: the RP's reflex conditions on a hit or kill of ANY of the agent's guns. The patch evaluates only the
# whole gate.
def _rp_gun(cid) -> int:
    c = C_EXPR[cid]
    for g in (CG, RI, RL, SG):
        if f"[{g}]" in c:
            return g
    raise ValueError(cid)


def _merge(f, key):
    v = f[key]
    if key in ("hn", "kn", "hm"):
        return max(v)
    if key in ("hd", "kd"):
        return max(v)
    return any(v)


def _link(cid, f) -> bool:
    g = _rp_gun(cid)
    h = dict(f)
    for key in ("hn", "kn", "hm", "hd", "kd", "bu", "bu2", "rv"):
        m = _merge(f, key)
        arr = list(f[key])
        arr[g] = m
        h[key] = arr
    h["hn"] = list(h["hn"])
    h["hn"][g] = sum(f["hn"])
    h["kn"] = list(h["kn"])
    h["kn"][g] = sum(f["kn"])
    h["refilled"] = [True] * NW
    return bool(_PRED[DRAFT[cid]](h))


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{(rp id, "prefix"|"link"): [steps where the part holds]} for one episode (no once per life latch)."""
    rps = [cid for cid, k in CAUSES if k == "RP"]
    tr = Tracker()
    out = {(cid, part): [] for cid in rps for part in ("prefix", "link")}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f:
            continue
        for cid in rps:
            g = _rp_gun(cid)
            pre = f["refilled"][g] if "refilled" in C_EXPR[cid] else (f["ammo0"][g] > 0 or f["ammo"][g] > 0)
            if pre or cid in tr.preds:
                out[(cid, "prefix")].append(t)
            if _link(cid, f):
                out[(cid, "link")].append(t)
    return out


# ------------------------------------------------------------------ ufa.bugs registration (gate CU9, oracle CU9_CHAN)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_cu9(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def gate_cu9_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    def oracle_cu9(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="cu9_chan", detail={"id": cfg["id"], "num": NUM[cfg["id"]]})
                for t in oracle_steps(obs).get(cfg["id"], [])]

    register_gate("CU9", gate_cu9, replace=True)
    register_gate("CU9_PART", gate_cu9_part, replace=True)
    register_oracle("CU9_CHAN", oracle_cu9, replace=True)


_register()
