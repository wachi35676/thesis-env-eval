"""ChaosEsque Anthology more-bugs set CE8 (bug worker, 2026-12-08): the Python gate tracker, the per cause gates and the
channel oracle. Design follows the Xonotic set XN8 and the Rexuiz set RX8 (same engine family and QuakeC lineage).

ONE definition of every gate. The QuakeC evaluator in the patched progs (support blocks in qcsrc/server/g_world.qc, inside the
shipped EndFrame, one cause block per id) is a line by line port of ``Tracker.step`` below. It runs at the end of every server frame
(EndFrame) to collect the hook's own per frame hit and kill rule, and evaluates the gates once per control step, at the end of the
last of the step's 8 server frames, on the same fields the hook prints for that step. A cause whose predicate holds at step t sets
its own bit in the step's code; the code is written into the netname of every bot (``<name>#<a>.<b>``, a and b two decimal
integers of 24 bits each), which the engine copies into the client name the hook prints as ``actors[].name``. Nothing in the game's
rules, the coach, reflex_v3, random, the layer or the aim helper reads a bot's name. On a step with no bit the names are the game's
own.

The shipped QuakeC uses 65530 of the 65535 globals a progs file can address, so the port keeps every persistent value in ONE
string buffer (buf_create, one global) and lives inside the shipped EndFrame (no new function, field or constant).

Gate of a cause = the steps t at which its predicate holds (``gate_steps``). Oracle = the steps whose decoded code holds its bit
(``oracle_steps``). Equal by construction; the mirror check (bugs-work/more8/mirror8.py) compares them at every step of every run.
Read authoritative telemetry only. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

# thresholds (Quake units of the hook; time as control steps of 8/60 s = 0.1333 s)
LONG_KILL = 640.0        # long kill
MID_RANGE = 500.0        # mid range kill
AIR_VZ = 30.0            # airborne: |vertical speed| at or above
RUN_HS = 300.0           # running fast: horizontal speed at or above
RUN_HS2 = 250.0          # running
DOUBLE_W = 22            # double kill: previous kill step of this life at most 22 steps (2.93 s) before
BURST_W = 11             # hit burst: two earlier hit steps of this life within the 11 steps before
REACT_W = 7              # reaction: damage taken in this life at most 7 steps (0.93 s) before
RELOAD_W = 7             # reaction after a reload: a reload of this life completed at most 7 steps before (not this step)
TARGET_MOVE = 30.0       # victim's horizontal displacement in the step before its death step
HIT_RANGE = 400.0        # nearest bot hit by the agent this step at or beyond
DMG_DROP_C = 300         # damage taken: health plus armour fell by more than 3.00 (300 hundredths) in one step
START_WID = 19           # the pistol, the only shipped start weapon (weapon id 19)
NEVER = -100000

# ---------------------------------------------------------------- the causes (id, kind, tier, predicate). Bits are fixed by this list:
# bit n-1 for the id ending in the two digit number n (CE8-<kind><nn>), so the QuakeC reads the bit from the id alone.
# Predicates read the per step feature dict f of Tracker._eval (alive steps only). "C" = complex, "S" = simple (design tiers).
SPEC: list[tuple[str, str, str, Any]] = [
    ("CE8-R01", "R", "S", lambda f: f["K"] and f["vdist"] >= LONG_KILL),
    ("CE8-R02", "R", "S", lambda f: f["K"] and f["vz"] >= AIR_VZ),
    ("CE8-R03", "R", "S", lambda f: f["K"] and f["hs"] >= RUN_HS),
    ("CE8-R04", "R", "S", lambda f: f["K"] and f["dbl"]),
    ("CE8-R05", "R", "S", lambda f: f["H"] and f["burst"]),
    ("CE8-R06", "R", "S", lambda f: f["K"] and f["react"]),
    ("CE8-R07", "R", "S", lambda f: f["K"] and f["vmove"] >= TARGET_MOVE),
    ("CE8-R08", "R", "C", lambda f: f["H"] and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    ("CE8-R09", "R", "C", lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["react"]),
    ("CE8-R10", "R", "C", lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["vmove"] >= TARGET_MOVE),
    ("CE8-R11", "R", "C", lambda f: f["H"] and f["burst"] and f["hs"] >= RUN_HS2),
    ("CE8-R12", "R", "C", lambda f: f["H"] and f["hs"] >= RUN_HS2 and f["hdmin"] >= HIT_RANGE),
    ("CE8-R13", "R", "C", lambda f: f["H"] and f["react"] and f["hdmin"] >= HIT_RANGE),
    ("CE8-R14", "R", "C", lambda f: f["H"] and f["burst"] and f["vz"] >= AIR_VZ),
    ("CE8-P15", "P", "C", lambda f: f["K"] and f["lifekills"] >= 3),
    ("CE8-P17", "P", "C", lambda f: f["K"] and f["magR"]),
    ("CE8-P18", "P", "C", lambda f: f["H"] and f["magR"]),
    ("CE8-P20", "P", "C", lambda f: f["fire"] and f["inP"]),
    ("CE8-P21", "P", "S", lambda f: f["armabs"]),
    ("CE8-RP22", "RP", "C", lambda f: f["K"] and f["lifekills"] >= 3 and f["vdist"] >= MID_RANGE),
    ("CE8-RP23", "RP", "C", lambda f: f["K"] and f["lifekills"] >= 3 and f["hs"] >= RUN_HS2),
    ("CE8-RP24", "RP", "C", lambda f: f["K"] and f["magR"] and f["vdist"] >= MID_RANGE),
    ("CE8-RP25", "RP", "C", lambda f: f["H"] and f["magR"] and f["vz"] >= AIR_VZ),
    ("CE8-RP26", "RP", "C", lambda f: f["H"] and f["magR"] and f["hs"] >= RUN_HS2),
    ("CE8-RP27", "RP", "C", lambda f: f["H"] and f["rlrecent"]),
    ("CE8-RP28", "RP", "C", lambda f: f["H"] and f["magR"] and f["hdmin"] >= HIT_RANGE),
    ("CE8-RP29", "RP", "C", lambda f: f["K"] and f["magR"] and f["react"]),
    ("CE8-RP30", "RP", "C", lambda f: f["H"] and f["inP"] and f["hdmin"] >= HIT_RANGE),
    ("CE8-P31", "P", "C", lambda f: f["H"] and f["inP"]),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
KIND = dict(CAUSES)


def _bitno(cid: str) -> int:
    return int(cid[-2:]) - 1


BIT = {cid: _bitno(cid) for cid, _k in CAUSES}
assert len(set(BIT.values())) == len(BIT) and max(BIT.values()) < 48


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def _c(x) -> int:
    """hundredths, as the hook prints health and armour (%.2f); the QuakeC side uses rint(x * 100)"""
    return int(round(_num(x) * 100))


def _bots(obs: Mapping[str, Any]) -> dict:
    out = {}
    for a in obs.get("actors") or ():
        p = a.get("pos") or [0, 0, 0]
        out[a.get("id")] = (tuple(_num(v) for v in p[:3]), bool(a.get("alive")))
    return out


def _d3(a, b) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _hit_targets(obs: Mapping[str, Any]) -> set:
    """ids of the bots the hook reports hit by the agent in this step (its per frame rule, ufa_hook.c UFA_ServerFrameDone: a bot
    alive in the frame before whose health plus armour fell, with pusher = the agent and a pushltime stamped in this frame).
    Hits the hook could not tie to a bot (victim_not_resolved, target null) are not taken."""
    out = set()
    for e in obs.get("events") or ():
        if e.get("type") == "hit" and e.get("source") == "self" and isinstance(e.get("target"), int):
            out.add(e["target"])
    return out


def _direct_victims(obs: Mapping[str, Any]) -> set:
    """ids of the bots the hook names as the agent's kill victims in this step (its per frame rule: a hit as above on a bot that
    is dead after that frame, while the agent's kill counter rose in that frame). Credit with no hit in the frame
    (frag_credit_no_hit_this_frame, target null) is not taken: the gates' kill event K is always an aimed, stamped hit."""
    out = set()
    for e in obs.get("events") or ():
        if (e.get("type") == "kill" and e.get("source") == "self" and e.get("detail") == "victim_died"
                and isinstance(e.get("target"), int)):
            out.add(e["target"])
    return out


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the set of cause ids whose predicate holds at t. The QuakeC evaluator is a port of this method."""

    def __init__(self) -> None:
        self.t = -1
        self.prev = None          # (A, pos, vel, hp, ar, wid, mag, res, frags)
        self.bots1 = {}           # bots at t-1
        self.bots2 = {}           # bots at t-2
        self.L = 0                # first step of the current life
        self.lifekills = 0        # steps of this life at which the kill counter rose
        self.rlwid = 0            # weapon id of the last reload completed in this life (0: none)
        self.rlstep = NEVER       # step of the last reload completed in this life, before t
        self.k1 = NEVER           # last kill step before t
        self.h1 = self.h2 = NEVER  # last two hit steps before t
        self.dprev = NEVER        # last damage step before t
        self.feat = {}

    def step(self, obs: Mapping[str, Any]) -> set:
        self.t += 1
        t = self.t
        s = obs.get("self") or {}
        x = obs.get("extra") or {}
        mag = s.get("ammo_mag")
        res = s.get("ammo_reserve")
        cur = (bool(s.get("alive")), tuple(_num(v) for v in (s.get("pos") or [0, 0, 0])[:3]),
               tuple(_num(v) for v in (s.get("vel") or [0, 0, 0])[:3]), _c(s.get("hp")), _c(s.get("armor")),
               int(_num(x.get("weapon_id"))), None if mag is None else int(_num(mag)), None if res is None else int(_num(res)),
               _num(x.get("frags")))
        bots = _bots(obs)
        hits = _hit_targets(obs)
        vict = _direct_victims(obs)
        fired: set = set()
        self.feat = {}
        if self.prev is not None:
            fired = self._eval(t, self.prev, cur, bots, hits, vict)
        else:
            self.L = 0
        self.bots2, self.bots1 = self.bots1, bots
        self.prev = cur
        return fired

    def _eval(self, t, p, c, bots, hits, vict) -> set:
        A0, pos0, vel0, hp0, ar0, wid0, mag0, res0, fr0 = p
        A, pos, vel, hp, ar, wid, mag, res, fr = c
        out: set = set()
        respawn = (not A0) and A
        if respawn:
            self.L, self.lifekills, self.rlwid, self.rlstep = t, 0, 0, NEVER
        if not A:
            return out
        both = A0 and A
        Kany = fr > fr0           # the game's kill counter rose (any credited kill): counts the kills of this life
        K = len(vict) > 0         # an aimed, stamped kill by the agent this step (the gates' kill event)
        H = len(hits) > 0
        D = both and (hp + ar) < (hp0 + ar0) - DMG_DROP_C
        if Kany:
            self.lifekills += 1
        vdist, vmove, hdmin = -1.0, -1.0, -1.0
        for bid, (bp, _balive) in bots.items():
            if bid in vict:
                vdist = max(vdist, _d3(pos, bp))
                q, r = self.bots1.get(bid), self.bots2.get(bid)
                if q is not None and r is not None:
                    vmove = max(vmove, math.hypot(q[0][0] - r[0][0], q[0][1] - r[0][1]))
            if bid in hits:
                d = _d3(pos, bp)
                hdmin = d if hdmin < 0 or d < hdmin else hdmin
        hs = math.hypot(vel[0], vel[1])
        vz = abs(vel[2])
        same = both and wid == wid0
        magv, magv0, resv, resv0 = mag is not None, mag0 is not None, res is not None, res0 is not None
        RL = same and magv and magv0 and resv and resv0 and mag > mag0 and res < res0
        fire = same and ((magv and magv0 and mag < mag0) or (resv and resv0 and res < res0 and not RL))
        resout = same and resv and resv0 and res0 > 0 and res <= 0
        armabs = D and ar < ar0
        inP = wid != 0 and wid != START_WID
        rlrecent = self.rlwid == wid and self.rlstep >= max(self.L, t - RELOAD_W)
        if RL:
            self.rlwid = wid
        magR = self.rlwid != 0 and self.rlwid == wid
        L = self.L
        f = {"K": K, "Kany": Kany, "H": H, "D": D, "vdist": vdist, "vmove": vmove, "hdmin": hdmin, "hs": hs, "vz": vz,
             "RL": RL, "fire": fire, "resout": resout, "armabs": armabs, "inP": inP, "magR": magR, "rlrecent": rlrecent,
             "L": L, "lifekills": self.lifekills,
             "burst": self.h2 >= max(L, t - BURST_W), "react": self.dprev >= max(L, t - REACT_W),
             "dbl": self.k1 >= max(L, t - DOUBLE_W), "wid": wid, "t": t}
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
        if RL:
            self.rlstep = t
        return out


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{cause id: [steps where its predicate holds]} for one episode's observations (index = control step)."""
    tr = Tracker()
    out = {cid: [] for cid, _k in CAUSES}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


def feature_trace(observations: Sequence[Mapping[str, Any]]) -> list:
    """[feature dict or {} per step] (probe comparison)"""
    tr = Tracker()
    out = []
    for o in observations:
        tr.step(o)
        out.append(dict(tr.feat))
    return out


# The two parts of every RP gate, measured standalone (Addendum M): the P prefix is the predicate without its reflex terms, the
# R link is the last event with its reflex terms and without the prefix terms. Analysis only; the patch evaluates the whole gate.
PARTS: dict = {
    "CE8-RP22": (lambda f: f["K"] and f["lifekills"] >= 3, lambda f: f["K"] and f["vdist"] >= MID_RANGE),
    "CE8-RP23": (lambda f: f["K"] and f["lifekills"] >= 3, lambda f: f["K"] and f["hs"] >= RUN_HS2),
    "CE8-RP24": (lambda f: f["K"] and f["magR"], lambda f: f["K"] and f["vdist"] >= MID_RANGE),
    "CE8-RP25": (lambda f: f["H"] and f["magR"], lambda f: f["H"] and f["vz"] >= AIR_VZ),
    "CE8-RP26": (lambda f: f["H"] and f["magR"], lambda f: f["H"] and f["hs"] >= RUN_HS2),
    "CE8-RP27": (lambda f: f["H"] and f["magR"], lambda f: f["H"] and f["rlrecent"]),
    "CE8-RP28": (lambda f: f["H"] and f["magR"], lambda f: f["H"] and f["hdmin"] >= HIT_RANGE),
    "CE8-RP29": (lambda f: f["K"] and f["magR"], lambda f: f["K"] and f["react"]),
    "CE8-RP30": (lambda f: f["H"] and f["inP"], lambda f: f["H"] and f["hdmin"] >= HIT_RANGE),
}


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{(rp id, "prefix"|"link"): [steps]} for one episode."""
    tr = Tracker()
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


# ---------------------------------------------------------------- the channel
def _parse_suffix(n: str):
    """'<name>#<a>.<b>' -> (a, b) or None"""
    i = n.rfind("#")
    if i < 0:
        return None
    s = n[i + 1:]
    j = s.find(".")
    if j <= 0 or j == len(s) - 1 or not s[:j].isdigit() or not s[j + 1:].isdigit():
        return None
    return int(s[:j]), int(s[j + 1:])


def decode(obs: Mapping[str, Any]) -> int | None:
    """The step's code from the bots' names (b holds bits 0..23, a bits 24..47): 0 when no listed actor carries a suffix, None
    when no actor is listed. Raises when two listed actors disagree (a channel fault, never silent)."""
    acts = obs.get("actors") or []
    if not acts:
        return None
    codes = set()
    for a in acts:
        ab = _parse_suffix(str(a.get("name") or ""))
        codes.add(0 if ab is None else (ab[0] << 24) | ab[1])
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


# ---------------------------------------------------------------- ufa.bugs registration (gate CE8, oracle CE8_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_ce8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_ce8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="ce8_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_ce8_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("CE8", gate_ce8, replace=True)
    register_gate("CE8_PART", gate_ce8_part, replace=True)
    register_oracle("CE8_BIT", oracle_ce8, replace=True)


_register()
