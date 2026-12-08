"""Xonotic more-bugs set XN8 (bug worker, 2026-12-08): the Python gate tracker, the per cause gates and the channel oracle.

ONE definition of every gate. The QuakeC evaluator in the patched progs (support block XN8-EVAL in qcsrc/server/world.qc, one cause
block per id) is a line by line port of ``Tracker.step`` below and runs once per control step, in EndFrame of the last of the step's
8 server frames, on the same fields the hook prints for that step. A cause whose predicate holds at step t sets its own bit in the
step's code; the code is written into the netname of every bot (``<name>#<6 hex digits>``), which the engine copies into the client
name the hook prints as ``actors[].name``. Nothing in the game's rules, the coach, reflex_v3, random, the layer or the aim helper
reads a bot's name. On a step with no bit the names are the game's own.

Gate of a cause = the steps t at which its predicate holds (``gates``). Oracle = the steps whose decoded code holds its bit
(``decode``). Equal by construction; the mirror check (bugs-work/more8/mirror8.py) compares them at every step of every run.
Read authoritative telemetry only. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------- the causes (id, kind, tier, predicate). Bits are fixed by this list.
# Predicates read the per step feature dict f of Tracker._eval (alive steps only). "C" = complex tier by BUG-LABEL-RULE-2026-12-07.
SPEC: list[tuple[str, str, str, Any]] = [
    ("XN8-R01", "R", "S", lambda f: f["K"] and f["vdist"] >= LONG_KILL),
    ("XN8-R02", "R", "S", lambda f: f["K"] and f["vz"] >= AIR_VZ),
    ("XN8-R03", "R", "S", lambda f: f["K"] and f["hs"] >= RUN_HS),
    ("XN8-R04", "R", "S", lambda f: f["K"] and f["dbl"]),
    ("XN8-R05", "R", "S", lambda f: f["H"] and f["burst"]),
    ("XN8-R06", "R", "S", lambda f: f["K"] and f["react"]),
    ("XN8-R07", "R", "S", lambda f: f["K"] and f["vmove"] >= TARGET_MOVE),
    ("XN8-R08", "R", "C", lambda f: f["H"] and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    ("XN8-R09", "R", "C", lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["react"]),
    ("XN8-R10", "R", "C", lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["vmove"] >= TARGET_MOVE),
    ("XN8-R11", "R", "C", lambda f: f["H"] and f["burst"] and f["hs"] >= RUN_HS2),
    ("XN8-R12", "R", "C", lambda f: f["K"] and f["vmove"] >= TARGET_MOVE and f["vdist"] >= MID_RANGE),
    ("XN8-R13", "R", "C", lambda f: f["H"] and f["hs"] >= RUN_HS2 and f["hdmin"] >= HIT_RANGE),
    ("XN8-P01", "P", "S", lambda f: f["K"] and f["inP"]),
    ("XN8-P03", "P", "C", lambda f: f["K"] and f["lifekills"] >= 3),
    ("XN8-P04", "P", "S", lambda f: f["fire"] and f["inP"] and f["res0"] > 0 and f["res"] <= 0),
    ("XN8-P05", "P", "C", lambda f: f["respawn"] and f["prevheld"]),
    ("XN8-P11", "P", "S", lambda f: f["H"] and f["inP"]),
    ("XN8-RP02", "RP", "S", lambda f: f["K"] and f["inP"] and f["vdist"] >= MID_RANGE),
    ("XN8-RP03", "RP", "S", lambda f: f["H"] and f["inP"] and f["burst"]),
    ("XN8-RP04", "RP", "S", lambda f: f["H"] and f["inP"] and f["vz"] >= AIR_VZ),
    ("XN8-RP05", "RP", "S", lambda f: f["K"] and f["inP"] and f["react"]),
    ("XN8-RP06", "RP", "S", lambda f: f["K"] and f["inP"] and f["hs"] >= RUN_HS2),
    ("XN8-RP07", "RP", "C", lambda f: f["K"] and f["lifekills"] >= 3 and f["vdist"] >= MID_RANGE),
    ("XN8-RP10", "RP", "C", lambda f: f["K"] and f["lifekills"] >= 3 and f["hs"] >= RUN_HS2),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
BIT = {cid: n for n, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)

# thresholds (game units of the hook, 1 m = 38.3 units by the shipped player box; seconds as control steps of 8/60 s)
LONG_KILL = 640.0        # long kill
MID_RANGE = 500.0        # mid range kill
AIR_VZ = 30.0            # airborne: |vertical speed| at or above
RUN_HS = 300.0           # running fast: horizontal speed at or above
RUN_HS2 = 250.0          # running
DOUBLE_W = 22            # double kill: previous kill of this life at most 22 steps (2.93 s) before
BURST_W = 11             # hit burst: two earlier hit steps of this life within the 11 steps before
REACT_W = 7              # reaction: damage taken in this life at most 7 steps (0.93 s) before
TARGET_MOVE = 30.0       # victim's horizontal displacement in the step before its death step
HIT_RANGE = 400.0        # nearest damaged bot at or beyond
RESP_KILL_W = 30         # RP01: kill at most 30 steps (4 s) after the respawn step
GAIN_C = 500             # an armour or health pickup: the value rose by at least 5.00 in one step (both steps alive)
OVERHEAL_C = 10000       # health above 100.00 (the shipped g_balance_health_start; up to g_balance_health_limit 200)
DMG_DROP_C = 300         # damage taken: health plus armour fell by more than 3.00 (300 hundredths) in one step
FIRST_PICK_ID, LAST_PICK_ID = 3, 24   # weapon ids that are not start weapons (1 blaster, 2 shotgun) in the first WepSet word
NEVER = -100000


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def _bit(mask: Sequence[Any] | None, wid: int) -> bool:
    if not mask or wid < 1:
        return False
    i, b = (wid - 1) // 24, (wid - 1) % 24
    return i < len(mask) and (int(_num(mask[i])) >> b) & 1 == 1


def _c(x) -> int:
    """hundredths, as the hook prints health and armour (%.2f); the QuakeC side uses rint(x * 100)"""
    return int(round(_num(x) * 100))


def _bots(obs: Mapping[str, Any]) -> dict:
    out = {}
    for a in obs.get("actors") or ():
        p = a.get("pos") or [0, 0, 0]
        out[a.get("id")] = (tuple(_num(v) for v in p[:3]), bool(a.get("alive")), _c(a.get("hp")) + _c(a.get("armor")))
    return out


def _d3(a, b) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the set of cause ids whose predicate holds at t. The QuakeC evaluator is a port of this method."""

    def __init__(self) -> None:
        self.t = -1
        self.prev = None          # (A, pos, vel, hp, ar, wid, res, mask, frags, hit)
        self.bots1 = {}           # bots at t-1
        self.bots2 = {}           # bots at t-2
        self.L = 0                # first step of the current life
        self.resp = False         # the current life began with a respawn
        self.lifekills = 0
        self.picked = 0           # bit (id-1) set: weapon id gained by pickup in this life
        self.heldpicked = False   # the last life ended (alive at t-1, dead at t) while holding a weapon picked up in it
        self.pak = 0              # bit (id-1) set: weapon id gained by pickup in this life AFTER the life's first kill
        self.armgain = False      # armour rose by GAIN_C in one step in this life (both steps alive)
        self.hpgain = False       # health rose by GAIN_C in one step to above OVERHEAL_C in this life (both steps alive)
        self.k1 = NEVER           # last kill step before t
        self.h1 = self.h2 = NEVER  # last two hit steps before t
        self.dprev = NEVER        # last damage step before t
        self.feat = {}

    def step(self, obs: Mapping[str, Any]) -> set:
        self.t += 1
        t = self.t
        s = obs.get("self") or {}
        x = obs.get("extra") or {}
        res = s.get("ammo_reserve")
        cur = (bool(s.get("alive")), tuple(_num(v) for v in (s.get("pos") or [0, 0, 0])[:3]),
               tuple(_num(v) for v in (s.get("vel") or [0, 0, 0])[:3]), _c(s.get("hp")), _c(s.get("armor")),
               int(_num(x.get("weapon_id"))), None if res is None else _num(res), list(x.get("weapons_mask") or [0, 0, 0]),
               _num(x.get("frags")), _num(x.get("hit_total")))
        bots = _bots(obs)
        fired: set = set()
        if self.prev is not None:
            fired = self._eval(t, self.prev, cur, bots)
        else:
            self.L, self.resp = 0, False
        self.bots2, self.bots1 = self.bots1, bots
        self.prev = cur
        return fired

    def _eval(self, t, p, c, bots) -> set:
        A0, pos0, vel0, hp0, ar0, wid0, res0, mask0, fr0, hit0 = p
        A, pos, vel, hp, ar, wid, res, mask, fr, hit = c
        out: set = set()
        respawn = (not A0) and A
        prevheld = False
        if A0 and not A:
            self.heldpicked = FIRST_PICK_ID <= wid0 <= LAST_PICK_ID and (self.picked >> (wid0 - 1)) & 1 == 1
        if respawn:
            prevheld = self.heldpicked
            self.L, self.resp, self.lifekills, self.picked, self.pak, self.armgain, self.hpgain = t, True, 0, 0, 0, False, False
        if not A:
            self.feat = {}
            return out
        both = A0 and A
        if both:
            for w in range(FIRST_PICK_ID, LAST_PICK_ID + 1):
                if _bit(mask, w) and not _bit(mask0, w):
                    self.picked |= 1 << (w - 1)
                    if self.lifekills >= 1:
                        self.pak |= 1 << (w - 1)
            if ar >= ar0 + GAIN_C:
                self.armgain = True
            if hp >= hp0 + GAIN_C and hp > OVERHEAL_C:
                self.hpgain = True
        K = fr > fr0
        H = hit > hit0
        D = both and (hp + ar) < (hp0 + ar0) - DMG_DROP_C
        if K:
            self.lifekills += 1
        vdist, vmove = -1.0, -1.0
        hdmin = None
        for bid, (bp, balive, bhp) in bots.items():
            q = self.bots1.get(bid)
            if q is None:
                continue
            qp, qalive, qhp = q
            if qalive and not balive:
                vdist = max(vdist, _d3(pos, bp))
                r = self.bots2.get(bid)
                if r is not None:
                    vmove = max(vmove, math.hypot(qp[0] - r[0][0], qp[1] - r[0][1]))
            if qalive and bhp < qhp:
                d = _d3(pos, bp)
                hdmin = d if hdmin is None or d < hdmin else hdmin
        hs = math.hypot(vel[0], vel[1])
        vz = abs(vel[2])
        fire = both and wid == wid0 and res is not None and res0 is not None and res < res0
        inP = FIRST_PICK_ID <= wid <= LAST_PICK_ID and (self.picked >> (wid - 1)) & 1 == 1
        L = self.L
        burst = self.h2 >= max(L, t - BURST_W)
        react = self.dprev >= max(L, t - REACT_W)
        f = {"K": K, "H": H, "D": D, "vdist": vdist, "vmove": vmove, "hdmin": -1.0 if hdmin is None else hdmin, "hs": hs, "vz": vz,
             "fire": fire, "inP": inP, "L": L, "resp": self.resp, "lifekills": self.lifekills, "picked": self.picked,
             "respawn": respawn, "prevheld": prevheld, "burst": burst, "react": react,
             "res0": 0 if res0 is None else res0, "res": 0 if res is None else res,
             "empty": (res0 or 0) > 0 and (res or 0) <= 0,      # probe bit only, as the QuakeC holds 0 for no reserve
             "dbl": self.k1 >= max(L, t - DOUBLE_W), "t": t, "npicked": bin(self.picked).count("1"),
             "inPak": FIRST_PICK_ID <= wid <= LAST_PICK_ID and (self.pak >> (wid - 1)) & 1 == 1,
             "armgain": self.armgain, "hpgain": self.hpgain, "ar": ar, "hp": hp}
        for cid, _k, _t, pred in SPEC:
            if pred(f):
                out.add(cid)
        self.feat = f
        if K:
            self.k1 = t
        if H:
            self.h2, self.h1 = self.h1, t
        if D:
            self.dprev = t
        return out


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{cause id: [steps where its predicate holds]} for one episode's observations (index = control step)."""
    tr = Tracker()
    out = {cid: [] for cid, _k in CAUSES}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


# The two parts of every RP gate, measured standalone (Addendum M): the P prefix is the predicate without its reflex terms, the
# R link is the last event with its reflex terms and without the prefix terms. Analysis only; the patch evaluates the whole gate.
PARTS: dict = {
    "XN8-RP02": (lambda f: f["K"] and f["inP"], lambda f: f["K"] and f["vdist"] >= MID_RANGE),
    "XN8-RP03": (lambda f: f["H"] and f["inP"], lambda f: f["H"] and f["burst"]),
    "XN8-RP04": (lambda f: f["H"] and f["inP"], lambda f: f["H"] and f["vz"] >= AIR_VZ),
    "XN8-RP05": (lambda f: f["K"] and f["inP"], lambda f: f["K"] and f["react"]),
    "XN8-RP06": (lambda f: f["K"] and f["inP"], lambda f: f["K"] and f["hs"] >= RUN_HS2),
    "XN8-RP07": (lambda f: f["K"] and f["lifekills"] >= 3, lambda f: f["K"] and f["vdist"] >= MID_RANGE),
    "XN8-RP10": (lambda f: f["K"] and f["lifekills"] >= 3, lambda f: f["K"] and f["hs"] >= RUN_HS2),
}


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{(rp id, "prefix"|"link"): [steps]} for one episode."""
    tr = Tracker()
    out = {(cid, part): [] for cid in PARTS for part in ("prefix", "link")}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f or not o.get("self", {}).get("alive") or t == 0:
            continue
        for cid, (pre, lnk) in PARTS.items():
            if pre(f):
                out[(cid, "prefix")].append(t)
            if lnk(f):
                out[(cid, "link")].append(t)
    return out


# ---------------------------------------------------------------- the channel
def decode(obs: Mapping[str, Any]) -> int | None:
    """The step's code from the bots' names: 0 when no listed actor carries a suffix, None when no actor is listed. Raises when
    two listed actors disagree (a channel fault, never silent)."""
    acts = obs.get("actors") or []
    if not acts:
        return None
    codes = set()
    for a in acts:
        n = str(a.get("name") or "")
        i = n.rfind("#")
        if i >= 0 and len(n) - i - 1 in (6, 12) and all(ch in "0123456789abcdef" for ch in n[i + 1:]):
            codes.add(int(n[i + 1:], 16))
        else:
            codes.add(0)
    if len(codes) != 1:
        raise ValueError(f"actors disagree on the code: {sorted(codes)}")
    return codes.pop()


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {cid: [] for cid, _k in CAUSES}
    for t, o in enumerate(observations):
        c = decode(o)
        if not c:
            continue
        for cid, _k in CAUSES:
            if c >> BIT[cid] & 1:
                out[cid].append(t)
    return out


# ---------------------------------------------------------------- ufa.bugs registration (gate XN8, oracle XN8_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_xn8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_xn8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="xn8_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_xn8_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("XN8", gate_xn8, replace=True)
    register_gate("XN8_PART", gate_xn8_part, replace=True)
    register_oracle("XN8_BIT", oracle_xn8, replace=True)


_register()
