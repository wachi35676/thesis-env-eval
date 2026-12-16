"""Warsow more-bugs set WS8 (bug worker, 2026-12-08): the Python gate tracker, the per cause gates and the channel oracle.

ONE definition of every gate. The C++ evaluator in the patched game module (guarded blocks WS8-* in game/ufa_hook.cpp) is a line by
line port of ``Tracker._eval`` below. It runs once per control step, in the hook's own step loop after the step's 8 game frames and
before the step's state line is written, on the same values that line prints and the same events it carries. A cause whose
predicate holds at step t sets its own bit in the step's code; the hook then prints every actor name as ``<name>#w8<12 hex digits>``
(``actors[].name`` of the observation). Nothing in the game's rules, the coach, reflex_v3, random, the layer or the aim helper
reads an actor name. On a step with no bit the names are the game's own.

Gate of a cause = the steps t at which its predicate holds (``gate_steps``). Oracle = the steps whose decoded code holds its bit
(``oracle_steps``). Equal by construction; the mirror check (bugs-work/more8/mirror8.py) compares them at every step of every run.
Reads authoritative telemetry only. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------- game tables (gameshared/gs_public.h, gs_items.c, gs_weapondefs.c)
WEAP = {"Gunblade": 1, "Machinegun": 2, "Riotgun": 3, "Grenade Launcher": 4, "Rocket Launcher": 5, "Plasmagun": 6, "Lasergun": 7,
        "Electrobolt": 8, "Instagun": 9}
PICK_CLASS = {"weapon_machinegun": 2, "weapon_riotgun": 3, "weapon_grenadelauncher": 4, "weapon_rocketlauncher": 5,
              "weapon_plasmagun": 6, "weapon_lasergun": 7, "weapon_electrobolt": 8, "weapon_instagun": 9}


def mod_weapon(mod: int) -> int:
    """Weapon tag of a means of death (gs_public.h mod_damage_t, grouped as g_awards.cpp G_AwardPlayerHit groups them); 0 = none."""
    if mod in (36, 37):
        return 1
    if mod in (38, 39):
        return 2
    if mod in (40, 41):
        return 3
    if mod in (42, 43, 54, 55):
        return 4
    if mod in (44, 45, 56, 57):
        return 5
    if mod in (46, 47, 58, 59):
        return 6
    if mod in (52, 53):
        return 7
    if mod in (48, 49):
        return 8
    if mod in (50, 51):
        return 9
    return 0


# ---------------------------------------------------------------- thresholds (game units, 1 step = 8 frames = 133.33 ms)
LONG_KILL = 500.0      # long kill
HIT_RANGE = 400.0      # hit at range
P_RANGE = 600.0        # picked weapon hit at range
KILLP_RANGE = 400.0    # picked weapon kill at range
KILL3_RANGE = 400.0    # third kill at range
AIR_VZ = 30.0          # own |vertical speed| at or above
RUN_HS = 300.0         # running fast
RUN_HS2 = 250.0        # running
TARGET_MOVE = 30.0     # victim horizontal displacement in the step before (t-2 to t-1)
TARGET_RISE = 8.0      # victim vertical displacement in the step before
BURST_W = 11           # two earlier hit steps of this life within the 11 steps before
REACT_W = 7            # damage from an enemy in this life within the 7 steps before
DOUBLE_W = 22          # an earlier kill of this life within the 22 steps before (g_awards.cpp MULTIKILL_INTERVAL 3000 ms)
LOOT_W = 75            # ammo pack pickup within 75 steps (10 s) of the kill
LOOT_R = 128.0         # and within 128 units of the victim's position at the kill step
NEVER = -100000
CAP_EV, CAP_PK, CAP_VI = 64, 16, 128   # per step kills, hits, shots; per step pickups; victims per life (as the C++ arrays)


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def _detail_int(detail, key: str, d=-1) -> int:
    s = str(detail or "")
    i = s.find(key + "=")
    if i < 0:
        return d
    j = i + len(key) + 1
    k = j
    while k < len(s) and (s[k].isdigit() or s[k] == "-"):
        k += 1
    try:
        return int(s[j:k])
    except ValueError:
        return d


def _detail_float(detail, key: str, d=0.0) -> float:
    s = str(detail or "")
    i = s.find(key + "=")
    if i < 0:
        return d
    j = i + len(key) + 1
    k = j
    while k < len(s) and (s[k].isdigit() or s[k] in "-."):
        k += 1
    try:
        return float(s[j:k])
    except ValueError:
        return d


def _tid(x) -> int:
    """event target: the integer id (hit, damage_dealt after the contract 1.4 wrapper) or 'client<n>' (kill)"""
    if isinstance(x, int):
        return x
    s = str(x or "")
    if s.startswith("client"):
        try:
            return int(s[6:])
        except ValueError:
            return -1
    try:
        return int(s)
    except ValueError:
        return -1


def _d3(a, b) -> float:
    dx, dy, dz = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _d2(a, b) -> float:
    dx, dy = a[0] - b[0], a[1] - b[1]
    return math.sqrt(dx * dx + dy * dy)


def _events(obs: Mapping[str, Any]) -> dict:
    """The agent's events of the step, in the form the C evaluator records them."""
    ev = {"kills": [], "hits": [], "dmg_enemy": False, "arsave": False, "picks": [], "fired": []}
    for e in obs.get("events") or ():
        t = e.get("type")
        d = e.get("detail")
        if t == "kill" and e.get("source") == "self":
            if len(ev["kills"]) < CAP_EV:
                ev["kills"].append((_tid(e.get("target")), _detail_int(d, "mod")))
        elif t == "hit" and e.get("source") == "self":
            if len(ev["hits"]) < CAP_EV:
                ev["hits"].append((_tid(e.get("target")), _detail_int(d, "mod")))
        elif t == "damage_taken":
            if str(d or "").startswith("enemy"):
                ev["dmg_enemy"] = True
                if _detail_float(d, "armor_saved") > 0.0:
                    ev["arsave"] = True
        elif t == "pickup":
            if len(ev["picks"]) < CAP_PK:
                ev["picks"].append(str(d or "")[:47])
        elif t == "weapon_fired":
            name = str(d or "")
            for wn, tag in WEAP.items():
                if (name == wn + " strong" or name == wn + " weak") and len(ev["fired"]) < CAP_EV:
                    ev["fired"].append(tag)
    return ev


# ---------------------------------------------------------------- the causes (id, kind, tier, predicate). Bits are fixed by this list.
# R gates read gunblade events only (mod 36 or 37): the gunblade is given at every respawn (dm.as GT_PlayerRespawn, lines 324-325),
# so no pickup chain can stand behind an R event. P and RP gates read events of a weapon picked up in this life, or the kill
# counter of this life. Blind audit 2026-12-08 (bugs-work/more8/blind_audit_findings.md), applied before any patched run:
# R08, R14, RP09 and RP10 dropped (exact or near conjunctions of other gates; the blade fires by itself). "C" = complex tier by BUG-LABEL-RULE-2026-12-07, as designed (the blind audit may change tiers).
SPEC: list[tuple[str, str, str, Any]] = [
    ("WS8-R01", "R", "S", lambda f: f["Kg"] and f["kdg"] >= LONG_KILL),
    ("WS8-R02", "R", "S", lambda f: f["Kg"] and f["vz"] >= AIR_VZ),
    ("WS8-R03", "R", "S", lambda f: f["Kg"] and f["hs"] >= RUN_HS),
    ("WS8-R04", "R", "S", lambda f: f["Kg"] and f["dbl"]),
    ("WS8-R05", "R", "S", lambda f: f["Hg"] and f["burstg"]),
    ("WS8-R06", "R", "S", lambda f: f["Kg"] and f["react"]),
    ("WS8-R07", "R", "S", lambda f: f["Kg"] and f["vmoveg"] >= TARGET_MOVE),
    ("WS8-R09", "R", "C", lambda f: f["Kg"] and f["hs"] >= RUN_HS2 and f["react"]),
    ("WS8-R10", "R", "C", lambda f: f["Kg"] and f["hs"] >= RUN_HS2 and f["vmoveg"] >= TARGET_MOVE),
    ("WS8-R11", "R", "C", lambda f: f["Hg"] and f["burstg"] and f["hs"] >= RUN_HS2),
    ("WS8-R12", "R", "C", lambda f: f["Hg"] and f["react"] and f["hdg"] >= HIT_RANGE),
    ("WS8-R13", "R", "C", lambda f: f["Hg"] and f["hs"] >= RUN_HS2 and f["hdg"] >= HIT_RANGE),
    ("WS8-R15", "R", "S", lambda f: f["Kg"] and f["vriseg"] >= TARGET_RISE),
    ("WS8-P01", "P", "C", lambda f: f["HP"]),
    ("WS8-P02", "P", "C", lambda f: f["KP"]),
    ("WS8-P03", "P", "C", lambda f: f["K"] and f["lifekills"] >= 3),
    ("WS8-P04", "P", "C", lambda f: f["empty"]),
    ("WS8-P05", "P", "C", lambda f: f["respawn"] and f["prevheld"]),
    ("WS8-P06", "P", "C", lambda f: f["loot"]),
    ("WS8-P07", "P", "C", lambda f: f["repick"]),
    ("WS8-P08", "P", "C", lambda f: f["refill"]),
    ("WS8-P09", "P", "S", lambda f: f["arsave"]),
    ("WS8-P10", "P", "S", lambda f: f["arstack"]),
    ("WS8-RP01", "RP", "C", lambda f: f["HP"] and f["hdP"] >= P_RANGE),
    ("WS8-RP02", "RP", "C", lambda f: f["HP"] and f["hs"] >= RUN_HS2),
    ("WS8-RP03", "RP", "C", lambda f: f["HP"] and f["vz"] >= AIR_VZ),
    ("WS8-RP04", "RP", "C", lambda f: f["KP"] and f["kdP"] >= KILLP_RANGE),
    ("WS8-RP05", "RP", "C", lambda f: f["HP"] and f["burstP"]),
    ("WS8-RP06", "RP", "C", lambda f: f["K"] and f["lifekills"] >= 3 and f["kd"] >= KILL3_RANGE),
    ("WS8-RP07", "RP", "C", lambda f: f["K"] and f["lifekills"] >= 3 and f["hs"] >= RUN_HS2),
    ("WS8-RP08", "RP", "C", lambda f: f["HP"] and f["react"]),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
BIT = {cid: n for n, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)


def _bots(obs: Mapping[str, Any]) -> dict:
    out = {}
    for a in obs.get("actors") or ():
        p = a.get("pos") or [0, 0, 0]
        out[_tid(a.get("id"))] = (tuple(_num(v) for v in p[:3]), bool(a.get("alive")))
    return out


def _isP(w: int, picked: int) -> bool:
    return w >= 2 and (picked >> (w - 1)) & 1 == 1


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the set of cause ids whose predicate holds at t. The C++ evaluator is a port of ``_eval``."""

    def __init__(self) -> None:
        self.t = -1
        self.prev = None          # (A, pos, vel, wid, ammo, armor10)
        self.bots1 = {}           # actors at t-1
        self.bots2 = {}           # actors at t-2
        self.L = 0                # first step of the current life
        self.lifekills = 0
        self.picked = 0           # bit (tag-1): weapon picked up in this life
        self.heldpicked = False   # the life that just ended ended holding a weapon picked up in it
        self.k1 = NEVER           # last kill step before t
        self.g1 = self.g2 = NEVER  # last two gunblade hit steps before t
        self.p1 = self.p2 = NEVER  # last two picked-weapon hit steps before t
        self.a1 = self.a2 = NEVER  # last two hit steps (any weapon) before t, analysis only (PARTS)
        self.dprev = NEVER        # last step with damage from an enemy
        self.vict = []            # (step, pos) of the agent's kill victims in this life
        self.feat = {}

    def step(self, obs: Mapping[str, Any]) -> set:
        self.t += 1
        t = self.t
        s = obs.get("self") or {}
        am = s.get("ammo_mag")
        cur = (bool(s.get("alive")), tuple(_num(v) for v in (s.get("pos") or [0, 0, 0])[:3]),
               tuple(_num(v) for v in (s.get("vel") or [0, 0, 0])[:3]), WEAP.get(str(s.get("weapon") or ""), 0),
               -1 if am is None else int(am), int(round(_num(s.get("armor")) * 10)))
        bots = _bots(obs)
        fired: set = set()
        if self.prev is not None:
            fired = self._eval(t, self.prev, cur, bots, _events(obs))
        else:
            self.L = 0
        self.bots2, self.bots1 = self.bots1, bots
        self.prev = cur
        return fired

    def _eval(self, t, p, c, bots, ev) -> set:
        A0, pos0, vel0, wid0, am0, ar0 = p
        A, pos, vel, wid, am, ar = c
        out: set = set()
        respawn = (not A0) and A
        prevheld = False
        if A0 and not A:
            self.heldpicked = _isP(wid0, self.picked)
        if respawn:
            prevheld = self.heldpicked
            self.L, self.lifekills, self.picked, self.vict = t, 0, 0, []
        if not A:
            self.feat = {}
            return out
        L = self.L
        # pickups of this step, in event order (weapons enter the inventory of this life)
        repick = loot = ammo_pick = arpick = wpick_held = False
        for cls in ev["picks"]:
            tag = PICK_CLASS.get(cls, 0)
            if tag:
                if A0 and wid0 == tag and _isP(tag, self.picked):
                    repick = True
                if tag == wid:
                    wpick_held = True
                self.picked |= 1 << (tag - 1)
            if cls == "item_ammopack" or cls.startswith("ammo_"):
                ammo_pick = True
            if cls.startswith("item_armor_"):
                arpick = True
            if cls == "item_ammopack":
                for (vs, vp) in self.vict:
                    if vs >= max(L, t - LOOT_W) and _d3(pos, vp) <= LOOT_R:
                        loot = True
        K = len(ev["kills"]) > 0
        Kg = KP = False
        kd = kdg = kdP = vmoveg = vriseg = -1.0
        for (vid, mod) in ev["kills"]:
            self.lifekills += 1
            w = mod_weapon(mod)
            isP = _isP(w, self.picked)
            KP = KP or isP
            g = w == 1
            Kg = Kg or g
            b = bots.get(vid)
            if b is not None:
                d = _d3(pos, b[0])
                kd = max(kd, d)
                if g:
                    kdg = max(kdg, d)
                if isP:
                    kdP = max(kdP, d)
            q = self.bots1.get(vid)
            r = self.bots2.get(vid)
            if g and q is not None and r is not None:
                vmoveg = max(vmoveg, _d2(q[0], r[0]))
                vriseg = max(vriseg, abs(q[0][2] - r[0][2]))
        Hg = HP = Hblade = False
        hdg = hdP = -1.0
        for (vid, mod) in ev["hits"]:
            w = mod_weapon(mod)
            isP = _isP(w, self.picked)
            HP = HP or isP
            g = w == 1
            Hg = Hg or g
            if mod == 36:
                Hblade = True
            b = bots.get(vid)
            if b is not None:
                d = _d3(pos, b[0])
                if g:
                    hdg = d if hdg < 0 or d < hdg else hdg
                if isP:
                    hdP = d if hdP < 0 or d < hdP else hdP
        # analysis only (PARTS, not ported): any hit this step, its nearest victim, and a hit window over all hits
        Hany = len(ev["hits"]) > 0
        hdany = -1.0
        for (vid, _m) in ev["hits"]:
            b = bots.get(vid)
            if b is not None:
                d = _d3(pos, b[0])
                hdany = d if hdany < 0 or d < hdany else hdany
        burstany = self.a2 >= max(L, t - BURST_W)
        hs = math.sqrt(vel[0] * vel[0] + vel[1] * vel[1])
        vz = abs(vel[2])
        heldP = _isP(wid, self.picked)
        firedheld = wid in ev["fired"]
        empty = A0 and heldP and wid == wid0 and firedheld and am0 > 0 and am == 0
        refill = A0 and heldP and wid == wid0 and am0 >= 0 and am > am0 and ammo_pick and not wpick_held
        arstack = A0 and arpick and ar0 > 0 and ar > ar0
        burstg = self.g2 >= max(L, t - BURST_W)
        burstP = self.p2 >= max(L, t - BURST_W)
        react = self.dprev >= max(L, t - REACT_W)
        dbl = self.k1 >= max(L, t - DOUBLE_W)
        f = {"K": K, "Kg": Kg, "KP": KP, "Hg": Hg, "HP": HP, "Hblade": Hblade, "kd": kd, "kdg": kdg, "kdP": kdP, "hdg": hdg,
             "hdP": hdP, "vmoveg": vmoveg, "vriseg": vriseg, "hs": hs, "vz": vz, "burstg": burstg, "burstP": burstP,
             "react": react, "dbl": dbl, "lifekills": self.lifekills, "respawn": respawn, "prevheld": prevheld, "empty": empty,
             "loot": loot, "repick": repick, "refill": refill, "arsave": ev["arsave"], "arstack": arstack, "t": t, "L": L,
             "picked": self.picked, "wid": wid, "am": am, "Hany": Hany, "hdany": hdany, "burstany": burstany}
        for cid, _k, _t, pred in SPEC:
            if pred(f):
                out.add(cid)
        self.feat = f
        # state updates after the predicates (the C++ order is the same)
        if K:
            self.k1 = t
            for (vid, _m) in ev["kills"]:
                b = bots.get(vid)
                if b is not None and len(self.vict) < CAP_VI:
                    self.vict.append((t, b[0]))
        if Hany:
            self.a2, self.a1 = self.a1, t
        if Hg:
            self.g2, self.g1 = self.g1, t
        if HP:
            self.p2, self.p1 = self.p1, t
        if ev["dmg_enemy"]:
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
    "WS8-RP01": (lambda f: f["HP"], lambda f: f["Hany"] and f["hdany"] >= P_RANGE),
    "WS8-RP02": (lambda f: f["HP"], lambda f: f["Hany"] and f["hs"] >= RUN_HS2),
    "WS8-RP03": (lambda f: f["HP"], lambda f: f["Hany"] and f["vz"] >= AIR_VZ),
    "WS8-RP04": (lambda f: f["KP"], lambda f: f["K"] and f["kd"] >= KILLP_RANGE),
    "WS8-RP05": (lambda f: f["HP"], lambda f: f["Hany"] and f["burstany"]),
    "WS8-RP06": (lambda f: f["K"] and f["lifekills"] >= 3, lambda f: f["K"] and f["kd"] >= KILL3_RANGE),
    "WS8-RP07": (lambda f: f["K"] and f["lifekills"] >= 3, lambda f: f["K"] and f["hs"] >= RUN_HS2),
    "WS8-RP08": (lambda f: f["HP"], lambda f: f["Hany"] and f["react"]),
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
    """The step's code from the actor names: 0 when no listed actor carries a suffix, None when no actor is listed. Raises when
    two listed actors disagree (a channel fault, never silent)."""
    acts = obs.get("actors") or []
    if not acts:
        return None
    codes = set()
    for a in acts:
        n = str(a.get("name") or "")
        i = n.rfind("#")
        if i >= 0 and len(n) - i - 1 == 14 and n[i + 1] == "w" and n[i + 2] == "8" and all(ch in "0123456789abcdef" for ch in n[i + 3:]):
            codes.add(int(n[i + 3:], 16))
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


# ---------------------------------------------------------------- ufa.bugs registration (gate WS8, oracle WS8_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_ws8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_ws8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="ws8_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_ws8_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("WS8", gate_ws8, replace=True)
    register_gate("WS8_PART", gate_ws8_part, replace=True)
    register_oracle("WS8_BIT", oracle_ws8, replace=True)


_register()
