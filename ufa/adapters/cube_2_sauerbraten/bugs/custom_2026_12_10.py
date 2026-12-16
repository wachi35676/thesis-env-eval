"""Cube 2 Sauerbraten bug set SB10 (cube_2_sauerbraten bug worker, 2026-12-10): the Python gate tracker, the per cause gates, the
channel simulation and the channel oracle. First bug set of this game under the current rules (BUG-LABEL-RULE-2026-12-07.md,
RULINGS-2026-12-07-NIGHT.md, DECISIONS-LOG-2026-12-08.md D1 to D38). The November rollout files of this folder are untouched.

ONE definition of every gate. The C evaluator in the patched hook (support blocks SB10-* and one block per cause in
src/fpsgame/ufa_hook.cpp) is a line by line port of ``Tracker.step_in`` below. It runs once per control step, at the end of do_step,
after the step's 8 engine frames and right before state_json prints the observation of the step, so it reads exactly the values
that observation carries: positions and speeds through the same "%.4f" text the hook prints (C: strtod of that text; Python: the
JSON number, the same double), integers as the same integers, and the hook's own event records of the step (ev() hands its own
arguments to the evaluator). ``obs_in`` turns one observation into the evaluator's input record; ``Tracker.step_in`` is the
evaluator. The C file has the same two halves (sb_fill reads the game state, sb_core is the port of step_in), and a stand alone
build of sb_core with the cause lines of the patched file is checked against this file on recorded steps before any patched run.

The channel. The cause blocks only mark causes in the evaluator's own variables; the hook adds ``"sb":[n,...]`` (the 1 based numbers
of the ARMED causes whose gate first passes in the current life at this step) to the observation of the SAME step, only when the
list is not empty. The shipped adapter drops the key, so no body sees it; the bug harness copies it into ``extra.ufa_chan`` for the
recorder only (live_sb10.install_channel, every leg). Nothing in the game reads it. A cause fires once per life (the first gate pass
of the life). Disarmed (UFA_BUGS names no SB10 cause) the line printed is byte for byte the hook only line.

Geometry. Distances are horizontal (x, y), from the agent's eye (extra.eye_pos_sauer, the hook's raw p.o) to the target's position at
the step end (actor pos x, and the sauer y, which the adapter prints negated: ysauer = -pos[1], an exact negation). Squared values
are compared in both languages, no square root. Speeds: self.vel x and y (the adapter negates y; the square is the same double).
Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

# Sauerbraten guns (fpsgame/game.h 68: GUN_FIST = 0, GUN_SG, GUN_CG, GUN_RL, GUN_RIFLE, GUN_GL, GUN_PISTOL); the agent's own guns only
FI, SG, CG, RL, RI, GL, PI = 0, 1, 2, 3, 4, 5, 6
NW = 7
WNAME = {"fist": FI, "shotgun": SG, "chaingun": CG, "rocketlauncher": RL, "rifle": RI, "grenadelauncher": GL, "pistol": PI}
# item types (fpsgame/game.h 33-36, after the 8 engine entity types): I_SHELLS 8 .. I_CARTRIDGES 13, I_HEALTH 14, I_BOOST 15,
# I_GREENARMOUR 16, I_YELLOWARMOUR 17, I_QUAD 18; the ammunition item of gun g (SG..PI) is 7 + g
IT_H, IT_MH, IT_GA, IT_YA, IT_Q = 14, 15, 16, 17, 18
NEVER = -100000
PHYS_FALL = 1                 # shared/ents.h 62
A_GREEN, A_YELLOW = 1, 2      # fpsgame/game.h 69

# thresholds, fixed before any patched run (sauerbraten units, horizontal; a control step is 133 or 134 ms of game time)
RUN2 = 90.0 * 90.0            # own horizontal speed at or above 90 (a straight or diagonal run reads about 100)
MOVE2 = 8.0 * 8.0             # a target that moved 8 units or more in the step (a running bot covers about 13)
REACT_W = 8                   # reaction: bot damage taken in this life in the 8 steps (1.07 s) before the step
REVENGE_W = 16                # revenge: the victim damaged the agent in this life in the 16 steps (2.1 s) before the step
MULTI_W = 15                  # double kill: an earlier kill step of this life within 15 steps (2 s)
# burst: an earlier hit step of the same gun in this life within the gun's window before the step (pistol attackdelay 500 ms = 3.75
# steps, game.h 356; a window of 5 steps holds two consecutive pistol shots that both hit)
BURST_W = {FI: 3, SG: 12, CG: 2, RL: 7, RI: 13, GL: 6, PI: 5}


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def _cn(v) -> int:
    """An event source or target: "self" -> -1, a client number -> itself, anything else (null) -> -2."""
    if v == "self":
        return -1
    if isinstance(v, bool) or v is None:
        return -2
    try:
        return int(v)
    except (TypeError, ValueError):
        return -2


def obs_in(obs: Mapping[str, Any]) -> dict:
    """The evaluator's input record of one observation (C: sb_fill reads the same values from the game state and the event
    records of the step)."""
    s = obs.get("self") or {}
    ex = obs.get("extra") or {}
    am = list(ex.get("ammo_all") or [])
    am = [int(_num(am[i])) if i < len(am) else 0 for i in range(NW)]
    vel = s.get("vel") or [0, 0, 0]
    eye = ex.get("eye_pos_sauer") or [0, 0, 0]
    acts = []
    for a in obs.get("actors") or ():
        p = a.get("pos") or [0, 0, 0]
        acts.append((int(a.get("id")), bool(a.get("alive")), _num(p[0]), -_num(p[1])))
    evs = []
    for e in obs.get("events") or ():
        ty, src, tgt = e.get("type"), e.get("source"), e.get("target")
        det = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        if ty == "weapon_fired" and src == "self":
            evs.append((1, -1, -2, -1, 0, 0, -1, WNAME.get(str(det.get("weapon")), -1)))
        elif ty in ("hit", "kill") and src == "self":
            sg = det.get("sgun")
            sg = int(sg) if isinstance(sg, int) and not isinstance(sg, bool) else -1
            evs.append((2 if ty == "hit" else 3, -1, _cn(tgt), sg, 1 if det.get("quad") is True else 0, 0, -1, -1))
        elif ty == "damage_taken" and tgt == "self":
            evs.append((4, _cn(src), -1, -1, 0, 1 if det.get("self") is True else 0, -1, -1))
        elif ty == "pickup" and src == "self":
            it = det.get("item_type")
            evs.append((5, -1, -2, -1, 0, 0, int(it) if isinstance(it, int) and not isinstance(it, bool) else -1, -1))
        elif ty in ("death", "respawn"):
            evs.append((6, -2, -2, -1, 0, 0, -1, -1))
    return {"A": bool(s.get("alive")), "ps": int(_num(ex.get("physstate"))), "vx": _num(vel[0]), "vy": _num(vel[1]),
            "ex": _num(eye[0]), "ey": _num(eye[1]), "ammo": am, "at": int(_num(ex.get("armourtype"))),
            "ar": int(_num(s.get("armor"))), "mh": int(_num(s.get("hp_max"))), "acts": acts, "evs": evs}


def _d2(ax, ay, bx, by) -> float:
    dx = ax - bx
    dy = ay - by
    return dx * dx + dy * dy


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the list of cause ids whose gate FIRST passes in the current life at t (spec order)."""

    def __init__(self, spec=None) -> None:
        self.spec = list(spec if spec is not None else SPEC)
        self.t = -1
        self.prev = None
        self._life()
        self.feat: dict = {}
        self.preds: set = set()

    def _life(self) -> None:
        self.latched: set = set()
        self.pk = [0] * 19            # ammunition and item pickups of this life, by item type
        self.gls = 0                  # grenades fired in this life
        self.h1 = [NEVER] * NW        # last earlier hit step of this life per gun
        self.k1 = NEVER               # last earlier kill step of this life
        self.dprev = NEVER            # last earlier step of this life with bot damage taken
        self.dmon: dict = {}          # bot client number -> last earlier step of this life it damaged the agent

    def step(self, obs: Mapping[str, Any]) -> list:
        return self.step_in(obs_in(obs))

    def step_in(self, cur: dict) -> list:
        self.t += 1
        t = self.t
        out: list = []
        self.feat, self.preds = {}, set()
        if self.prev is not None:
            evs = cur["evs"]
            life = any(e[0] == 6 for e in evs)
            if life:
                self._life()
            p = self.prev
            if p["A"] and cur["A"] and not life:
                for e in evs:
                    if e[0] == 5 and 0 <= e[6] < 19:
                        self.pk[e[6]] = 1
                    if e[0] == 1 and e[7] == GL:
                        self.gls += 1
                f = self._feat(t, p, cur, evs)
                self.feat = f
                for cid, _k, _ti, pred in self.spec:
                    if pred(f):
                        self.preds.add(cid)
                        if cid not in self.latched:
                            self.latched.add(cid)
                            out.append(cid)
                # the life state after the predicates
                for g in range(NW):
                    if f["hn"][g] > 0:
                        self.h1[g] = t
                if f["kall"] > 0:
                    self.k1 = t
                for e in evs:
                    if e[0] == 4 and e[1] >= 0 and e[5] == 0:
                        self.dprev = t
                        self.dmon[e[1]] = t
        self.prev = cur
        return out

    def _feat(self, t, p, c, evs) -> dict:
        ex, ey = c["ex"], c["ey"]
        pos = {}
        for cn, _al, x, y in c["acts"]:
            pos[cn] = (x, y)
        ppos = {}
        for cn, _al, x, y in p["acts"]:
            ppos[cn] = (x, y)
        hit = [[] for _ in range(NW)]
        kill = [[] for _ in range(NW)]
        shots = [0] * NW
        hq = 0
        hqd = -1.0
        kall = 0
        for e in evs:
            ty, tgt, sg = e[0], e[2], e[3]
            if ty == 1 and 0 <= e[7] < NW:
                shots[e[7]] += 1
            elif ty in (2, 3) and 0 <= sg < NW and tgt >= 0:
                lst = hit[sg] if ty == 2 else kill[sg]
                if tgt not in lst:
                    lst.append(tgt)
                if ty == 3:
                    kall += 1
                if ty == 2 and e[4] == 1:
                    hq = 1
                    if tgt in pos:
                        d = _d2(ex, ey, pos[tgt][0], pos[tgt][1])
                        if d > hqd:
                            hqd = d
        hn = [len(hit[g]) for g in range(NW)]
        kn = [len(kill[g]) for g in range(NW)]
        hd = [-1.0] * NW
        kd = [-1.0] * NW
        hmv = [-1.0] * NW
        rv = [0] * NW
        bu = [0] * NW
        for g in range(NW):
            for cn in hit[g]:
                if cn in pos:
                    d = _d2(ex, ey, pos[cn][0], pos[cn][1])
                    if d > hd[g]:
                        hd[g] = d
                    if cn in ppos and _d2(pos[cn][0], pos[cn][1], ppos[cn][0], ppos[cn][1]) >= MOVE2 and d > hmv[g]:
                        hmv[g] = d
            for cn in kill[g]:
                if cn in pos:
                    d = _d2(ex, ey, pos[cn][0], pos[cn][1])
                    if d > kd[g]:
                        kd[g] = d
                if cn in self.dmon and t - self.dmon[cn] <= REVENGE_W:
                    rv[g] = 1
            if hn[g] > 0 and self.h1[g] != NEVER and t - self.h1[g] <= BURST_W[g]:
                bu[g] = 1
        dry = [0] * NW
        for g in range(1, NW):
            if p["ammo"][g] > 0 and c["ammo"][g] == 0 and shots[g] > 0:
                dry[g] = 1
        pickh = 0
        pickga = 0
        dmgbot = 0
        for e in evs:
            if e[0] == 5 and e[6] == IT_H:
                pickh = 1
            if e[0] == 5 and e[6] == IT_GA:
                pickga = 1
            if e[0] == 4 and e[1] >= 0 and e[5] == 0:
                dmgbot = 1
        f = {
            "hn": hn, "kn": kn, "hd": hd, "kd": kd, "hmv": hmv, "rv": rv, "bu": bu, "dry": dry, "shots": shots,
            "hq": hq, "hqd": hqd, "kall": kall,
            "mk": 1 if (kall > 0 and self.k1 != NEVER and t - self.k1 <= MULTI_W) else 0,
            "spd2": c["vx"] * c["vx"] + c["vy"] * c["vy"],
            "air": 1 if (p["ps"] == PHYS_FALL and c["ps"] == PHYS_FALL) else 0,
            "react": 1 if (self.dprev != NEVER and t - self.dprev <= REACT_W) else 0,
            "pk": list(self.pk), "gls": self.gls,
            "hboost": 1 if (pickh and c["mh"] > 100) else 0,
            "absg": 1 if (dmgbot and p["at"] == A_GREEN and c["at"] == A_GREEN and c["ar"] < p["ar"]) else 0,
            "absy": 1 if (dmgbot and p["at"] == A_YELLOW and c["at"] == A_YELLOW and c["ar"] < p["ar"]) else 0,
            "ya2ga": 1 if (pickga and p["at"] == A_YELLOW and c["at"] == A_GREEN) else 0,
        }
        return f


def _sq(v: float) -> float:
    return v * v


# ------------------------------------------------------------------ the causes: (id, kind, tier, family, C predicate, Python predicate)
# C names: sb_hn[g] sb_kn[g] sb_hd[g] sb_kd[g] sb_hmv[g] sb_rv[g] sb_bu[g] sb_dry[g] sb_hq sb_hqd sb_mk sb_spd2 sb_air sb_react
# sb_pk[item] sb_gls sb_hboost sb_absg sb_absy sb_ya2ga (the feature names of Tracker._feat with the prefix sb_)
def _r(cid, tier, fam, c, py):
    return (cid, "R", tier, fam, c, py)


def _p(cid, tier, fam, c, py):
    return (cid, "P", tier, fam, c, py)


def _rp(cid, tier, fam, c, py):
    return (cid, "RP", tier, fam, c, py)


R250, R200, R150, R300, R120 = 250.0 * 250.0, 200.0 * 200.0, 150.0 * 150.0, 300.0 * 300.0, 120.0 * 120.0
DGUN = {SG: 120.0 * 120.0, CG: 150.0 * 150.0, RL: 120.0 * 120.0, RI: 200.0 * 200.0}
DGUN_C = {SG: "14400.0", CG: "22500.0", RL: "14400.0", RI: "40000.0"}
GSHORT = {SG: "SG", CG: "CG", RL: "RL", RI: "RI"}
GITEM = {SG: 8, CG: 9, RL: 10, RI: 11, GL: 12}

CAUSES_ALL: list = [
    _r("SB-R01", "complex", "run", "sb_hd[6] >= 62500.0 && sb_spd2 >= 8100.0", lambda f: f["hd"][PI] >= R250 and f["spd2"] >= RUN2),
    _r("SB-R02", "complex", "air", "sb_hd[6] >= 62500.0 && sb_air", lambda f: f["hd"][PI] >= R250 and f["air"] == 1),
    _r("SB-R03", "complex", "react", "sb_hd[6] >= 62500.0 && sb_react", lambda f: f["hd"][PI] >= R250 and f["react"] == 1),
    _r("SB-R04", "complex", "run", "sb_kd[6] >= 40000.0 && sb_spd2 >= 8100.0", lambda f: f["kd"][PI] >= R200 and f["spd2"] >= RUN2),
    _r("SB-R05", "complex", "air", "sb_kd[6] >= 22500.0 && sb_air", lambda f: f["kd"][PI] >= R150 and f["air"] == 1),
    _r("SB-R06", "complex", "react", "sb_kd[6] >= 40000.0 && sb_react", lambda f: f["kd"][PI] >= R200 and f["react"] == 1),
    _r("SB-R07", "complex", "revenge", "sb_rv[6] && sb_spd2 >= 8100.0", lambda f: f["rv"][PI] == 1 and f["spd2"] >= RUN2),
    _r("SB-R08", "complex", "burst", "sb_bu[6] && sb_hd[6] >= 40000.0", lambda f: f["bu"][PI] == 1 and f["hd"][PI] >= R200),
    _r("SB-R09", "simple", "moving target", "sb_hmv[6] >= 90000.0", lambda f: f["hmv"][PI] >= R300),
    _r("SB-R10", "complex", "double kill", "sb_mk && sb_kd[6] >= 22500.0", lambda f: f["mk"] == 1 and f["kd"][PI] >= R150),
    _r("SB-R11", "simple", "fist", "sb_hn[0] > 0 && sb_spd2 >= 8100.0", lambda f: f["hn"][FI] > 0 and f["spd2"] >= RUN2),
    _r("SB-R12", "simple", "spawn grenade", "sb_hd[5] >= 14400.0 && !sb_pk[12]", lambda f: f["hd"][GL] >= R120 and f["pk"][12] == 0),
    _r("SB-R13", "complex", "moving target", "sb_hmv[6] >= 40000.0 && sb_spd2 >= 8100.0",
       lambda f: f["hmv"][PI] >= R200 and f["spd2"] >= RUN2),
    _r("SB-R14", "simple", "long range", "sb_kd[6] >= 90000.0", lambda f: f["kd"][PI] >= R300),
    _r("SB-R15", "complex", "run", "sb_hd[6] >= 40000.0 && sb_spd2 >= 8100.0 && sb_air",
       lambda f: f["hd"][PI] >= R200 and f["spd2"] >= RUN2 and f["air"] == 1),
]


def _gun_p(g, n0):
    s, it = GSHORT[g], GITEM[g]
    return [
        _p(f"SB-P{n0:02d}", "simple", s, f"sb_pk[{it}] && sb_hn[{g}] > 0", lambda f, g=g, it=it: f["pk"][it] == 1 and f["hn"][g] > 0),
        _p(f"SB-P{n0 + 1:02d}", "simple", s, f"sb_pk[{it}] && sb_kn[{g}] > 0", lambda f, g=g, it=it: f["pk"][it] == 1 and f["kn"][g] > 0),
        _p(f"SB-P{n0 + 2:02d}", "simple", s, f"sb_pk[{it}] && sb_dry[{g}]", lambda f, g=g, it=it: f["pk"][it] == 1 and f["dry"][g] == 1),
    ]


def _gun_rp(g, n0):
    s, it, dc, dp = GSHORT[g], GITEM[g], DGUN_C[g], DGUN[g]
    return [
        _rp(f"SB-RP{n0:02d}", "complex", s, f"sb_pk[{it}] && sb_hd[{g}] >= {dc} && sb_spd2 >= 8100.0",
            lambda f, g=g, it=it, dp=dp: f["pk"][it] == 1 and f["hd"][g] >= dp and f["spd2"] >= RUN2),
        _rp(f"SB-RP{n0 + 1:02d}", "complex", s, f"sb_pk[{it}] && sb_hd[{g}] >= {dc} && sb_react",
            lambda f, g=g, it=it, dp=dp: f["pk"][it] == 1 and f["hd"][g] >= dp and f["react"] == 1),
        _rp(f"SB-RP{n0 + 2:02d}", "simple", s, f"sb_pk[{it}] && sb_kd[{g}] >= {dc}",
            lambda f, g=g, it=it, dp=dp: f["pk"][it] == 1 and f["kd"][g] >= dp),
        _rp(f"SB-RP{n0 + 3:02d}", "complex", s, f"sb_pk[{it}] && sb_hmv[{g}] >= {dc}",
            lambda f, g=g, it=it, dp=dp: f["pk"][it] == 1 and f["hmv"][g] >= dp),
    ]


CAUSES_ALL += _gun_p(SG, 1) + _gun_p(CG, 4) + _gun_p(RL, 7) + _gun_p(RI, 10)
CAUSES_ALL += [
    _p("SB-P13", "simple", "GL", "sb_pk[12] && sb_gls >= 2 && sb_hn[5] > 0", lambda f: f["pk"][12] == 1 and f["gls"] >= 2 and f["hn"][GL] > 0),
    _p("SB-P14", "simple", "GL", "sb_pk[12] && sb_dry[5]", lambda f: f["pk"][12] == 1 and f["dry"][GL] == 1),
    _p("SB-P15", "simple", "quad", "sb_pk[18] && sb_hq", lambda f: f["pk"][18] == 1 and f["hq"] == 1),
    _p("SB-P16", "simple", "boost", "sb_pk[15] && sb_hboost", lambda f: f["pk"][15] == 1 and f["hboost"] == 1),
    _p("SB-P17", "simple", "green armour", "sb_pk[16] && sb_absg", lambda f: f["pk"][16] == 1 and f["absg"] == 1),
    _p("SB-P18", "simple", "yellow armour", "sb_pk[17] && sb_absy", lambda f: f["pk"][17] == 1 and f["absy"] == 1),
    _p("SB-P19", "complex", "yellow armour", "sb_pk[17] && sb_ya2ga", lambda f: f["pk"][17] == 1 and f["ya2ga"] == 1),
]
CAUSES_ALL += _gun_rp(SG, 1) + _gun_rp(CG, 5) + _gun_rp(RL, 9) + _gun_rp(RI, 13)
CAUSES_ALL += [
    _rp("SB-RP17", "simple", "quad", "sb_pk[18] && sb_hqd >= 22500.0", lambda f: f["pk"][18] == 1 and f["hqd"] >= R150),
]

SPEC: list = [(cid, kind, tier, py) for cid, kind, tier, _fam, _c, py in CAUSES_ALL]
CAUSES = [(cid, kind) for cid, kind, _t, _p in SPEC]
NUM = {cid: n + 1 for n, (cid, _k) in enumerate(CAUSES)}      # channel number
KIND = dict(CAUSES)
TIER = {cid: tier for cid, _k, tier, _p in SPEC}
FAMILY = {cid: fam for cid, _k, _t, fam, _c, _p in CAUSES_ALL}
C_EXPR = {cid: c for cid, _k, _t, _f, c, _p in CAUSES_ALL}
# struck by the applied blind audit (LABEL-AUDIT-SB10-2026-12-10.md, applied before any patched run, AUDIT-APPLIED-SB10-2026-12-10.md):
# built, never armed in a counted set, never counted
STRUCK: dict = {
    "SB-P14": "the spawn grenade (game.h 517) already takes the launcher from 1 to 0 with one shot, so the pickup before the dry event "
              "is an order only the predicate checks; no aim (blind audit X36: strike)",
    "SB-P17": "the second step is being shot by a bot, no act of the agent; the green armour pickup only changes how damage is absorbed "
              "(blind audit X01: relabel A)",
    "SB-P18": "the second step is being shot by a bot, no act of the agent; the yellow armour pickup only changes how damage is absorbed "
              "(blind audit X33: relabel A)",
}
# the strict reading (D18, D30, D36) where it differs from the frozen label, per the blind audit
STRICT: dict = {"SB-P15": "A", "SB-P16": "A", "SB-RP17": "R", "SB-P19": "P simple"}
WEAK: dict = {"SB-P03": "dry: held fire, no aim", "SB-P06": "dry: held fire, no aim", "SB-P09": "dry: held fire, no aim",
              "SB-P12": "dry: held fire, no aim", "SB-R11": "only own speed, met by any run (A if passive conditions are set aside)"}


def gate_steps(observations: Sequence[Mapping[str, Any]], spec=None) -> dict:
    """{cause id: [steps where its gate first passes in a life]} for one episode (index = control step)."""
    tr = Tracker(spec)
    out = {cid: [] for cid, *_ in tr.spec}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


# ------------------------------------------------------------------ the channel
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


# ------------------------------------------------------------------ the prefix of every RP gate (analysis and the spec chain form)
def rp_item(cid) -> int:
    """The pickup item of an RP gate's prefix (the sb_pk[...] term of its C predicate)."""
    c = C_EXPR[cid]
    i = c.index("sb_pk[") + 6
    return int(c[i:c.index("]", i)])


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{(rp id, "prefix"): [evaluated steps at which the prefix holds: the RP's item was picked up in this life]} for one episode
    (no once per life latch). The patch evaluates only the whole gate; the chain's last link is the whole gate."""
    rps = [cid for cid, k in CAUSES if k == "RP"]
    tr = Tracker()
    out = {(cid, "prefix"): [] for cid in rps}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f:
            continue
        for cid in rps:
            if f["pk"][rp_item(cid)] == 1:
                out[(cid, "prefix")].append(t)
    return out


# ------------------------------------------------------------------ ufa.bugs registration (gates SB10 and SB10_PART, oracle SB10_CHAN)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_sb10(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_sb10(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="sb10_chan", detail={"id": cfg["id"], "num": NUM[cfg["id"]]})
                for t in oracle_steps(obs).get(cfg["id"], [])]

    def gate_sb10_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("SB10", gate_sb10, replace=True)
    register_gate("SB10_PART", gate_sb10_part, replace=True)
    register_oracle("SB10_CHAN", oracle_sb10, replace=True)


_register()
