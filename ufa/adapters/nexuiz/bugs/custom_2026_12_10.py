"""Nexuiz 2.5.2 more-bugs set NX10 (bug worker, 2026-12-10): the Python gate tracker, the per cause gates and the channel
oracle. Gates, thresholds and features are ported UNCHANGED from the Rexuiz (Nexuiz Classic) set RX8
(ufa/adapters/rexuiz_nexuiz_classic/bugs/custom_2026_12_08.py, frozen as bugs-rexuiz_nexuiz_classic-freeze1), ids renamed RX8 -> NX10.

ONE definition of every gate. Nexuiz differs from Rexuiz in WHERE the patch lives: the shipped progs.dat of data20091001.pk3 is
not reproduced by any compiler on this machine (COMPILERS.md section 3, rechecked 2026-12-10), so a QuakeC patch cannot be shown a
no op against the shipped game. The evaluator is therefore C code in the DarkPlaces engine the game runs on (engine source
sv_main.c, guarded block NX10), a line by line port of ``Tracker.step`` below. It runs once per control step, at the step
boundary of the engine's lockstep hook (after the step's 8 server frames, before the step's reply is written), on the same
edict fields the hook prints for that step (rounded the same way), and on the hook's own per frame hit and direct kill rule
(collected during the step's frames). A cause whose predicate holds at step t sets its own bit in the step's code; the code is
written into the netname of every bot (``<name>#<12 hex digits>``), which the engine copies into the client name the hook prints
as ``actors[].name``. Nothing in the game's rules, the coach, reflex_v3, random, the layer or the aim helper reads a bot's name.
On a step with no bit the names are the game's own. The shipped progs.dat is played unchanged.

Gate of a cause = the steps t at which its predicate holds (``gate_steps``). Oracle = the steps whose decoded code holds its bit
(``oracle_steps``). Equal by construction; the mirror check (bugs-work/more10/mirror10.py) compares them at every step of every run.
Read authoritative telemetry only. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

# thresholds (Quake units of the hook; seconds as control steps of 4/30 s)
LONG_KILL = 640.0        # long kill
MID_RANGE = 500.0        # mid range kill
AIR_VZ = 30.0            # airborne: |vertical speed| at or above
RUN_HS = 300.0           # running fast: horizontal speed at or above
RUN_HS2 = 250.0          # running
DOUBLE_W = 22            # double kill: previous kill of this life at most 22 steps (2.93 s) before
BURST_W = 11             # hit burst: two earlier hit steps of this life within the 11 steps before
REACT_W = 7              # reaction: damage taken in this life at most 7 steps (0.93 s) before
TARGET_MOVE = 30.0       # victim's horizontal displacement in the step before its death step
HIT_RANGE = 400.0        # nearest bot hit by the agent this step at or beyond
DMG_DROP_C = 300         # damage taken: health plus armour fell by more than 3.00 (300 hundredths) in one step
FIRST_PICK_ID, LAST_PICK_ID = 3, 24   # weapon ids that are not start weapons (1 laser, 2 shotgun)
NEVER = -100000

# ---------------------------------------------------------------- the causes (id, kind, tier, predicate). Bits are fixed by this list.
# Predicates read the per step feature dict f of Tracker._eval (alive steps only). K is a DIRECT kill by the agent (audit 2026-12-08). "C" = complex, "S" = simple (design tiers).
SPEC: list[tuple[str, str, str, Any]] = [
    ("NX10-R01", "R", "S", lambda f: f["K"] and f["vdist"] >= LONG_KILL),
    ("NX10-R02", "R", "S", lambda f: f["K"] and f["vz"] >= AIR_VZ),
    ("NX10-R03", "R", "S", lambda f: f["K"] and f["hs"] >= RUN_HS),
    ("NX10-R04", "R", "S", lambda f: f["K"] and f["dbl"]),
    ("NX10-R05", "R", "S", lambda f: f["H"] and f["burst"]),
    ("NX10-R06", "R", "S", lambda f: f["K"] and f["react"]),
    ("NX10-R07", "R", "S", lambda f: f["K"] and f["vmove"] >= TARGET_MOVE),
    ("NX10-R08", "R", "C", lambda f: f["H"] and f["vz"] >= AIR_VZ and f["hdmin"] >= HIT_RANGE),
    ("NX10-R09", "R", "C", lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["react"]),
    ("NX10-R10", "R", "C", lambda f: f["K"] and f["hs"] >= RUN_HS2 and f["vmove"] >= TARGET_MOVE),
    ("NX10-R11", "R", "C", lambda f: f["H"] and f["burst"] and f["hs"] >= RUN_HS2),
    ("NX10-R13", "R", "C", lambda f: f["H"] and f["hs"] >= RUN_HS2 and f["hdmin"] >= HIT_RANGE),
    ("NX10-R14", "R", "C", lambda f: f["H"] and f["react"] and f["hdmin"] >= HIT_RANGE),
    ("NX10-R16", "R", "C", lambda f: f["H"] and f["burst"] and f["vz"] >= AIR_VZ),
    ("NX10-P01", "P", "S", lambda f: f["K"] and f["inP"]),
    ("NX10-P03", "P", "C", lambda f: f["K"] and f["lifekills"] >= 3),
    ("NX10-P04", "P", "S", lambda f: f["fire"] and f["inP"] and f["res0"] > 0 and f["res"] <= 0),
    ("NX10-P05", "P", "C", lambda f: f["respawn"] and f["prevheld"]),
    ("NX10-P08", "P", "S", lambda f: f["refill"] and f["inP"]),
    ("NX10-P11", "P", "S", lambda f: f["H"] and f["inP"]),
    ("NX10-RP02", "RP", "S", lambda f: f["K"] and f["inP"] and f["vdist"] >= MID_RANGE),
    ("NX10-RP04", "RP", "S", lambda f: f["H"] and f["inP"] and f["vz"] >= AIR_VZ),
    ("NX10-RP06", "RP", "S", lambda f: f["K"] and f["inP"] and f["hs"] >= RUN_HS2),
    ("NX10-RP07", "RP", "C", lambda f: f["K"] and f["lifekills"] >= 3 and f["vdist"] >= MID_RANGE),
    ("NX10-RP10", "RP", "C", lambda f: f["K"] and f["lifekills"] >= 3 and f["hs"] >= RUN_HS2),
    ("NX10-RP11", "RP", "S", lambda f: f["H"] and f["inP"] and f["hdmin"] >= HIT_RANGE),
    ("NX10-RP13", "RP", "S", lambda f: f["H"] and f["inP"] and f["react"]),
    ("NX10-RP15", "RP", "S", lambda f: f["H"] and f["inP"] and f["hs"] >= RUN_HS2),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
BIT = {cid: n for n, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)

WEAPON_IDS = {"laser": 1, "shotgun": 2, "uzi": 3, "grenade_launcher": 4, "electro": 5, "crylink": 6, "nex": 7, "hagar": 8,
              "rocket_launcher": 9, "porto": 10, "minstanex": 11, "hook": 12, "hlac": 13, "tuba": 14, "camping_rifle": 15,
              "fireball": 16, "supershotgun": 17, "zapper": 18, "melee": 19}   # the adapter's WEAPONS map, inverted


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def _wid(name) -> int:
    """the edict's weapon number from the adapter's weapon name (None -> 0, "weapon_N" -> N)"""
    if not name:
        return 0
    if name in WEAPON_IDS:
        return WEAPON_IDS[name]
    if str(name).startswith("weapon_"):
        return int(str(name)[7:])
    return 0


def _c(x) -> int:
    """hundredths, as the hook prints health and armour (%.2f); the engine side parses the same printed text"""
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
    """ids of the bots the hook reports hit by the agent in this step (its per frame rule: a fresh pushltime with pusher = the
    agent and a fall in health plus armour, ufa_hook.c UFA_ServerFrameDone)"""
    out = set()
    for e in obs.get("events") or ():
        if e.get("type") == "hit" and e.get("source") == "self" and isinstance(e.get("target"), int):
            out.add(e["target"])
    return out


def _direct_victims(obs: Mapping[str, Any]) -> set:
    """ids of the bots the hook names as the agent's victims of a DIRECT kill in this step (its per frame rule: the game's kill
    counter rose and the matched victim, dead this frame with pusher = the agent, carried a fresh pushltime stamp; kill credit for
    a bot that died later of a hazard or a fall is tagged pushed_into_hazard and is not taken). Audit finding 1 and 3, 2026-12-08."""
    out = set()
    for e in obs.get("events") or ():
        if (e.get("type") == "kill" and e.get("source") == "self" and e.get("detail") == "direct"
                and isinstance(e.get("target"), int)):
            out.add(e["target"])
    return out


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the set of cause ids whose predicate holds at t. The engine evaluator (sv_main.c, block NX10) is a port of this method."""

    def __init__(self) -> None:
        self.t = -1
        self.prev = None          # (A, pos, vel, hp, ar, wid, res, mask, frags)
        self.bots1 = {}           # bots at t-1
        self.bots2 = {}           # bots at t-2
        self.L = 0                # first step of the current life
        self.lifekills = 0
        self.picked = 0           # bit (id-1) set: weapon id gained by pickup in this life
        self.heldpicked = False   # the last life ended (alive at t-1, dead at t) while holding a weapon picked up in it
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
               _wid(s.get("weapon")), None if res is None else int(_num(res)), int(_num(x.get("weapons_mask"))),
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
        A0, pos0, vel0, hp0, ar0, wid0, res0, mask0, fr0 = p
        A, pos, vel, hp, ar, wid, res, mask, fr = c
        out: set = set()
        respawn = (not A0) and A
        prevheld = False
        if A0 and not A:
            self.heldpicked = FIRST_PICK_ID <= wid0 <= LAST_PICK_ID and (self.picked >> (wid0 - 1)) & 1 == 1
        if respawn:
            prevheld = self.heldpicked
            self.L, self.lifekills, self.picked = t, 0, 0
        if not A:
            return out
        both = A0 and A
        if both:
            for w in range(FIRST_PICK_ID, LAST_PICK_ID + 1):
                if (mask >> (w - 1)) & 1 and not (mask0 >> (w - 1)) & 1:
                    self.picked |= 1 << (w - 1)
        Kany = fr > fr0           # the game's kill counter rose (any credited kill): counts the kills of this life
        K = len(vict) > 0         # a DIRECT kill by the agent this step (the gates' kill event)
        H = len(hits) > 0
        D = both and (hp + ar) < (hp0 + ar0) - DMG_DROP_C
        if Kany:
            self.lifekills += 1
        vdist, vmove, hdmin = -1.0, -1.0, -1.0
        for bid, (bp, balive) in bots.items():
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
        resv, resv0 = res is not None, res0 is not None
        fire = both and wid == wid0 and resv and resv0 and res < res0
        refill = both and wid == wid0 and resv and resv0 and res > res0
        swP = (both and wid != wid0 and FIRST_PICK_ID <= wid <= LAST_PICK_ID and (mask0 >> (wid - 1)) & 1 == 1
               and (self.picked >> (wid - 1)) & 1 == 1)
        inP = FIRST_PICK_ID <= wid <= LAST_PICK_ID and (self.picked >> (wid - 1)) & 1 == 1
        L = self.L
        f = {"K": K, "Kany": Kany, "H": H, "D": D, "vdist": vdist, "vmove": vmove, "hdmin": hdmin, "hs": hs, "vz": vz,
             "fire": fire, "refill": refill, "swP": swP, "inP": inP, "L": L, "lifekills": self.lifekills, "picked": self.picked,
             "respawn": respawn, "prevheld": prevheld,
             "burst": self.h2 >= max(L, t - BURST_W), "react": self.dprev >= max(L, t - REACT_W),
             "dbl": self.k1 >= max(L, t - DOUBLE_W),
             "res0": res0 if resv0 else 0, "res": res if resv else 0, "ar0": ar0, "ar": ar, "hp": hp, "t": t}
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
    "NX10-RP02": (lambda f: f["K"] and f["inP"], lambda f: f["K"] and f["vdist"] >= MID_RANGE),
    "NX10-RP04": (lambda f: f["H"] and f["inP"], lambda f: f["H"] and f["vz"] >= AIR_VZ),
    "NX10-RP06": (lambda f: f["K"] and f["inP"], lambda f: f["K"] and f["hs"] >= RUN_HS2),
    "NX10-RP07": (lambda f: f["K"] and f["lifekills"] >= 3, lambda f: f["K"] and f["vdist"] >= MID_RANGE),
    "NX10-RP10": (lambda f: f["K"] and f["lifekills"] >= 3, lambda f: f["K"] and f["hs"] >= RUN_HS2),
    "NX10-RP11": (lambda f: f["H"] and f["inP"], lambda f: f["H"] and f["hdmin"] >= HIT_RANGE),
    "NX10-RP13": (lambda f: f["H"] and f["inP"], lambda f: f["H"] and f["react"]),
    "NX10-RP15": (lambda f: f["H"] and f["inP"], lambda f: f["H"] and f["hs"] >= RUN_HS2),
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
        if i >= 0 and len(n) - i - 1 == 12 and all(ch in "0123456789abcdef" for ch in n[i + 1:]):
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


# ---------------------------------------------------------------- ufa.bugs registration (gate NX10, oracle NX10_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_nx10(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_nx10(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="nx10_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_nx10_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("NX10", gate_nx10, replace=True)
    register_gate("NX10_PART", gate_nx10_part, replace=True)
    register_oracle("NX10_BIT", oracle_nx10, replace=True)


_register()
