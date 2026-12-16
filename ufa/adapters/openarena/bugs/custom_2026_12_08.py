"""OpenArena more-bugs set OA8 (bug worker, 2026-12-08): the Python gate tracker, the per cause gates and the channel oracle.

ONE definition of every gate. The C evaluator in the patched game module (guarded blocks OA8-* in code/game/thesis_ctl.c) is a line
by line port of ``Tracker._eval`` below. It runs once per control step, in the hook's PostFrame after the step's 7 server frames and
before the step's state line is written, on the same values that line prints (read back through the same printf formats) and the
same per step records it carries (dmg_recs, kill_recs, pick_recs, shots, in_enemy, in_self). A cause whose predicate holds at step t
sets its own bit in the step's code; the hook then prints every player name as ``<name>#o8<12 hex digits>`` (``actors[].name`` of
the observation). Nothing in the game's rules, the coach, reflex_v3, random, the layer or the aim helper reads an actor name. On a
step with no bit the names are the game's own.

Step alignment. Step 0 is the reset observation: the adapter's reset returns the state of the first ACT step that is at least the
8th ACT after the last CMD line (bot_settle_steps 8) and has the agent alive (adapter.py _boot and reset). The C evaluator starts
its step counter at exactly that state (OA8 block START) and evaluates from step 1, as ``Tracker`` does.

Gate of a cause = the steps t at which its predicate holds (``gate_steps``). Oracle = the steps whose decoded code holds its bit
(``oracle_steps``). Equal by construction; the mirror check (bugs-work/oa8/mirror8.py) compares them at every step of every run.
Reads authoritative telemetry only. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------- game tables (code/game/bg_public.h weapon_t, meansOfDeath_t)
WEAP = {"none": 0, "gauntlet": 1, "machinegun": 2, "shotgun": 3, "grenade_launcher": 4, "rocket_launcher": 5, "lightning": 6,
        "railgun": 7, "plasmagun": 8, "bfg": 9, "grappling_hook": 10, "nailgun": 11, "prox_launcher": 12, "chaingun": 13}
MODS = {"unknown": 0, "shotgun": 1, "gauntlet": 2, "machinegun": 3, "grenade": 4, "grenade_splash": 5, "rocket": 6,
        "rocket_splash": 7, "plasma": 8, "plasma_splash": 9, "railgun": 10, "lightning": 11, "bfg": 12, "bfg_splash": 13,
        "water": 14, "slime": 15, "lava": 16, "crush": 17, "telefrag": 18, "falling": 19, "suicide": 20, "target_laser": 21,
        "trigger_hurt": 22, "nail": 23, "chaingun": 24, "proximity_mine": 25, "kamikaze": 26, "juiced": 27, "grapple": 28}
# listed item classes of oa_dm1 -> (kind, weapon tag): W weapon, A ammo, H health 25/50, R armour (bg_misc.c bg_itemlist)
ITEM = {"weapon_shotgun": ("W", 3), "weapon_grenadelauncher": ("W", 4), "weapon_rocketlauncher": ("W", 5),
        "weapon_lightning": ("W", 6), "weapon_railgun": ("W", 7), "weapon_plasmagun": ("W", 8), "weapon_bfg": ("W", 9),
        "ammo_bullets": ("A", 2), "ammo_shells": ("A", 3), "ammo_grenades": ("A", 4), "ammo_rockets": ("A", 5),
        "ammo_lightning": ("A", 6), "ammo_slugs": ("A", 7), "ammo_cells": ("A", 8), "ammo_bfg": ("A", 9),
        "item_health": ("H", 0), "item_health_large": ("H", 0),
        "item_armor_shard": ("R", 0), "item_armor_combat": ("R", 0), "item_armor_body": ("R", 0)}
PICKABLE = (3, 4, 5, 6, 8)   # weapons with an item on oa_dm1 (none is given at spawn: g_client.c:1815-1823 gives MG and gauntlet)


def mod_weapon(mod: int) -> int:
    """Weapon tag of a means of death (g_weapon.c, g_missile.c): 0 = none."""
    if mod == 1:
        return 3
    if mod == 2:
        return 1
    if mod == 3:
        return 2
    if mod in (4, 5):
        return 4
    if mod in (6, 7):
        return 5
    if mod in (8, 9):
        return 8
    if mod == 10:
        return 7
    if mod == 11:
        return 6
    if mod in (12, 13):
        return 9
    return 0


# ---------------------------------------------------------------- thresholds (game units, 1 step = 7 frames = 133 ms)
LONG_KILL = 500.0      # long MG kill
LONG_HIT = 800.0       # very long MG hit
HIT_RANGE = 400.0      # MG hit at range
P_RANGE = 600.0        # picked weapon hit at range
KILLP_RANGE = 400.0    # picked weapon kill at range
KILL2_RANGE = 400.0    # second kill of a life at range
RUN_HS = 300.0         # running fast
RUN_HS2 = 250.0        # running
TARGET_MOVE = 30.0     # victim horizontal displacement in the step before (t-2 to t-1)
BURST_W = 11           # two earlier hit steps of this life within the 11 steps before (1.47 s)
REACT_W = 7            # damage from an enemy in this life within the 7 steps before (0.93 s)
DOUBLE_W = 22          # an earlier kill of this life within the 22 steps before (2.93 s; CARNAGE_REWARD_TIME 3000 ms, g_local.h:40)
FRESH_W = 15           # a hit within 15 steps (2.0 s) of the pickup of that weapon
LOOT_W = 75            # dropped item pickup within 75 steps (10 s) of the kill
LOOT_FAST_W = 15       # ... within 15 steps (2.0 s)
LOOT_R = 128.0         # and within 128 units of the victim's position at the kill step
NEVER = -100000
CAP_VI = 64            # victims per life kept (as the C array)


def _num(x, d=0.0):
    try:
        return float(x) if x is not None else d
    except (TypeError, ValueError):
        return d


def _d3(a, b) -> float:
    dx, dy, dz = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _d2(a, b) -> float:
    dx, dy = a[0] - b[0], a[1] - b[1]
    return math.sqrt(dx * dx + dy * dy)


def _events(obs: Mapping[str, Any]) -> dict:
    """The agent's records of the step, in the form the C evaluator reads them (hook arrays tb_rd, tb_rk, tb_rp, counters)."""
    ev = {"kills": [], "dmg": [], "in_enemy": 0, "in_self": 0, "shots": 0, "picks": []}
    for e in obs.get("events") or ():
        if not isinstance(e, dict):
            continue
        t = e.get("type")
        d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        if t == "kill" and e.get("source") == "self":
            ev["kills"].append((int(e.get("target") if e.get("target") is not None else -1), MODS.get(str(d.get("mod")), -1)))
        elif t == "damage_dealt" and e.get("source") == "self" and d.get("kind") == "enemy":
            tg = e.get("target")
            ev["dmg"].append((int(tg) if tg is not None else -1, MODS.get(str(d.get("mod")), -1)))
        elif t == "damage_taken":
            if d.get("kind") == "enemy":
                ev["in_enemy"] += int(round(_num(e.get("amount"))))
            elif d.get("kind") == "self":
                ev["in_self"] += int(round(_num(e.get("amount"))))
        elif t == "weapon_fired" and e.get("source") == "self":
            ev["shots"] += int(round(_num(e.get("amount"))))
        elif t == "pickup" and e.get("source") == "self":
            kind = d.get("kind") if d.get("listed") else None
            ev["picks"].append(ITEM.get(str(kind), ("O", 0)) if kind is not None else ("D", 0))   # D = a dropped (unlisted) item
    return ev


# ---------------------------------------------------------------- the causes (id, kind, tier, predicate). Bits are fixed by this list.
# R gates read machinegun events only (mod 3): the machinegun and its ammo are given at every spawn (g_client.c:1815-1819) and
# oa_dm1 places no machinegun item, so no pickup chain can stand behind an R event. P and RP gates read events of a weapon picked
# up in this life (bit of STAT_WEAPONS, reset at every spawn), pickups, armour and health states, or the kill streak of this life.
# "C" = complex tier by BUG-LABEL-RULE-2026-12-07, as designed (the blind audit may change tiers).
SPEC: list[tuple[str, str, str, Any]] = [
    ("OA8-R01", "R", "S", lambda f: f["Km"] and f["kdm"] >= LONG_KILL),
    ("OA8-R02", "R", "S", lambda f: f["Km"] and f["air"]),
    ("OA8-R03", "R", "S", lambda f: f["Km"] and f["hs"] >= RUN_HS),
    ("OA8-R04", "R", "S", lambda f: f["Hm"] and f["air"]),
    ("OA8-R05", "R", "S", lambda f: f["Hm"] and f["burstm"]),
    ("OA8-R06", "R", "S", lambda f: f["Km"] and f["react"]),
    ("OA8-R07", "R", "S", lambda f: f["Km"] and f["vmovem"] >= TARGET_MOVE),
    ("OA8-R08", "R", "S", lambda f: f["Hm"] and f["hdm"] >= LONG_HIT),
    ("OA8-R09", "R", "C", lambda f: f["Km"] and f["hs"] >= RUN_HS2 and f["react"]),
    ("OA8-R10", "R", "C", lambda f: f["Km"] and f["hs"] >= RUN_HS2 and f["vmovem"] >= TARGET_MOVE),
    ("OA8-R11", "R", "C", lambda f: f["Hm"] and f["burstm"] and f["hs"] >= RUN_HS2),
    ("OA8-R12", "R", "C", lambda f: f["Hm"] and f["react"] and f["hdm"] >= HIT_RANGE),
    ("OA8-R13", "R", "C", lambda f: f["Hm"] and f["hs"] >= RUN_HS2 and f["hdm"] >= HIT_RANGE),
    ("OA8-R14", "R", "C", lambda f: f["Hm"] and f["air"] and f["hdm"] >= HIT_RANGE),
    ("OA8-R15", "R", "C", lambda f: f["Km"] and f["vmovem"] >= TARGET_MOVE and f["kdm"] >= 300.0),
    ("OA8-P01", "P", "C", lambda f: f["HP"]),
    ("OA8-P02", "P", "C", lambda f: f["KP"]),
    ("OA8-P03", "P", "C", lambda f: f["empty"]),
    ("OA8-P04", "P", "C", lambda f: f["repick"]),
    ("OA8-P05", "P", "C", lambda f: f["refill"]),
    ("OA8-P06", "P", "S", lambda f: f["switchP"]),
    ("OA8-P07", "P", "C", lambda f: f["selfsplash"]),
    ("OA8-P08", "P", "S", lambda f: f["K"] and f["lifekills"] >= 2),
    ("OA8-P09", "P", "S", lambda f: f["loot"]),
    ("OA8-P10", "P", "S", lambda f: f["arsave"]),
    ("OA8-P11", "P", "S", lambda f: f["hpick"]),
    ("OA8-P12", "P", "S", lambda f: f["arstack"]),
    ("OA8-P13", "P", "C", lambda f: f["fireP"]),
    ("OA8-RP01", "RP", "C", lambda f: f["HP"] and f["hdP"] >= P_RANGE),
    ("OA8-RP02", "RP", "C", lambda f: f["HP"] and f["hs"] >= RUN_HS2),
    ("OA8-RP03", "RP", "C", lambda f: f["HP"] and f["air"]),
    ("OA8-RP04", "RP", "C", lambda f: f["KP"] and f["kdP"] >= KILLP_RANGE),
    ("OA8-RP05", "RP", "C", lambda f: f["HP"] and f["burstP"]),
    ("OA8-RP06", "RP", "C", lambda f: f["HP"] and f["react"]),
    ("OA8-RP07", "RP", "C", lambda f: f["KP"] and f["vmoveP"] >= TARGET_MOVE),
    ("OA8-RP08", "RP", "S", lambda f: f["K"] and f["lifekills"] >= 2 and f["kd"] >= KILL2_RANGE),
    ("OA8-RP09", "RP", "S", lambda f: f["K"] and f["lifekills"] >= 2 and f["hs"] >= RUN_HS2),
    ("OA8-RP10", "RP", "C", lambda f: f["HP"] and f["freshP"]),
    ("OA8-RP11", "RP", "S", lambda f: f["hpick"] and f["react"]),
    ("OA8-RP12", "RP", "C", lambda f: f["lootfast"]),
    ("OA8-RP13", "RP", "C", lambda f: f["KP"] and f["dbl"]),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
BIT = {cid: n for n, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)


def _bots(obs: Mapping[str, Any]) -> dict:
    out = {}
    for a in obs.get("actors") or ():
        p = a.get("pos") or [0, 0, 0]
        try:
            i = int(a.get("id"))
        except (TypeError, ValueError):
            continue
        out[i] = (tuple(_num(v) for v in p[:3]), bool(a.get("alive")))
    return out


def _isP(w: int, wmask: int) -> bool:
    """w is a weapon with an item on the map and it is in the inventory of this life (STAT_WEAPONS is reset at spawn)."""
    return w in PICKABLE and (wmask >> w) & 1 == 1


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the set of cause ids whose predicate holds at t. The C evaluator is a port of ``_eval``."""

    def __init__(self) -> None:
        self.t = -1
        self.prev = None          # (A, pos, vel, ground, wid, ammo, wmask, armor, hp)
        self.bots1 = {}           # actors at t-1
        self.bots2 = {}           # actors at t-2
        self.L = 0                # first step of the current life
        self.lifekills = 0
        self.k1 = NEVER           # last kill step before t
        self.m1 = self.m2 = NEVER  # last two MG hit steps before t
        self.p1 = self.p2 = NEVER  # last two picked-weapon hit steps before t
        self.dprev = NEVER        # last step with damage from an enemy
        self.a1 = self.a2 = NEVER  # last two hit steps (any weapon) before t, analysis only (PARTS)
        self.wany = NEVER         # last listed weapon pickup step of this life, analysis only (PARTS)
        self.wpick = {}           # weapon tag -> last step of this life with an agent pickup of its listed item
        self.vict = []            # (step, pos) of the agent's kill victims in this life
        self.feat = {}

    def step(self, obs: Mapping[str, Any]) -> set:
        self.t += 1
        t = self.t
        s = obs.get("self") or {}
        x = obs.get("extra") or {}
        am = s.get("ammo_reserve")
        cur = (bool(s.get("alive")), tuple(_num(v) for v in (s.get("pos") or [0, 0, 0])[:3]),
               tuple(_num(v) for v in (s.get("vel") or [0, 0, 0])[:3]), bool(x.get("onground")),
               WEAP.get(str(s.get("weapon") or "none"), 0), 0 if am is None else int(am), int(x.get("weapons_mask") or 0),
               int(round(_num(s.get("armor")))), int(round(_num(s.get("hp")))))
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
        A0, pos0, vel0, gr0, wid0, am0, wm0, ar0, hp0 = p
        A, pos, vel, gr, wid, am, wm, ar, hp = c
        out: set = set()
        respawn = (not A0) and A
        if respawn:
            self.L, self.lifekills, self.vict, self.wpick = t, 0, [], {}
            self.wany = NEVER
        if not A:
            self.feat = {}
            return out
        L = self.L
        # pickups of this step, in record order
        repick = loot = lootfast = ammo_held = wpick_held = arpick = hpick = False
        for (kd_, tag) in ev["picks"]:
            if kd_ == "W":
                if A0 and wid0 == tag and _isP(wid0, wm0):
                    repick = True
                if tag == wid:
                    wpick_held = True
                self.wpick[tag] = t
            elif kd_ == "A":
                if tag == wid:
                    ammo_held = True
            elif kd_ == "H":
                hpick = True
            elif kd_ == "R":
                arpick = True
            elif kd_ == "D":
                for (vs, vp) in self.vict:
                    if _d3(pos, vp) <= LOOT_R:
                        if vs >= max(L, t - LOOT_W):
                            loot = True
                        if vs >= max(L, t - LOOT_FAST_W):
                            lootfast = True
        K = len(ev["kills"]) > 0
        Km = KP = False
        kd = kdm = kdP = vmovem = vmoveP = -1.0
        for (vid, mod) in ev["kills"]:
            self.lifekills += 1
            w = mod_weapon(mod)
            isP = _isP(w, wm)
            KP = KP or isP
            m = w == 2
            Km = Km or m
            b = bots.get(vid)
            if b is not None:
                d = _d3(pos, b[0])
                kd = max(kd, d)
                if m:
                    kdm = max(kdm, d)
                if isP:
                    kdP = max(kdP, d)
            q = self.bots1.get(vid)
            r = self.bots2.get(vid)
            if t >= 2 and q is not None and r is not None:
                v = _d2(q[0], r[0])
                if m:
                    vmovem = max(vmovem, v)
                if isP:
                    vmoveP = max(vmoveP, v)
        Hm = HP = freshP = False
        hdm = hdP = -1.0
        for (vid, mod) in ev["dmg"]:
            w = mod_weapon(mod)
            isP = _isP(w, wm)
            HP = HP or isP
            m = w == 2
            Hm = Hm or m
            if isP and self.wpick.get(w, NEVER) >= max(L, t - FRESH_W):
                freshP = True
            b = bots.get(vid)
            if b is not None:
                d = _d3(pos, b[0])
                if m:
                    hdm = d if hdm < 0 or d < hdm else hdm
                if isP:
                    hdP = d if hdP < 0 or d < hdP else hdP
        hs = math.sqrt(vel[0] * vel[0] + vel[1] * vel[1])
        air = not gr
        # analysis only (PARTS, not ported to C, never part of a gate)
        Hany = len(ev["dmg"]) > 0
        hdany = vmoveany = -1.0
        for (vid, _m) in ev["dmg"]:
            b = bots.get(vid)
            if b is not None:
                d = _d3(pos, b[0])
                hdany = d if hdany < 0 or d < hdany else hdany
        for (vid, _m) in ev["kills"]:
            q = self.bots1.get(vid)
            r = self.bots2.get(vid)
            if t >= 2 and q is not None and r is not None:
                vmoveany = max(vmoveany, _d2(q[0], r[0]))
        burstany = self.a2 >= max(L, t - BURST_W)
        wfresh = self.wany >= max(L, t - FRESH_W)
        pickany = len(ev["picks"]) > 0
        dpickk = any(k_ == "D" for k_, _g in ev["picks"]) and self.k1 >= max(L, t - LOOT_FAST_W)
        heldP = _isP(wid, wm)
        empty = A0 and heldP and wid == wid0 and ev["shots"] > 0 and am0 > 0 and am == 0
        refill = A0 and heldP and wid == wid0 and am > am0 and ammo_held and not wpick_held
        switchP = A0 and heldP and wid != wid0
        fireP = heldP and ev["shots"] > 0
        selfsplash = ev["in_self"] > 0
        arsave = A0 and ev["in_enemy"] > 0 and 0 < ar0 <= 100 and ar < ar0
        arstack = A0 and arpick and ar0 > 0 and ar > ar0
        burstm = self.m2 >= max(L, t - BURST_W)
        burstP = self.p2 >= max(L, t - BURST_W)
        react = self.dprev >= max(L, t - REACT_W)
        dbl = self.k1 >= max(L, t - DOUBLE_W)
        f = {"K": K, "Km": Km, "KP": KP, "Hm": Hm, "HP": HP, "kd": kd, "kdm": kdm, "kdP": kdP, "hdm": hdm, "hdP": hdP,
             "vmovem": vmovem, "vmoveP": vmoveP, "hs": hs, "air": air, "burstm": burstm, "burstP": burstP, "react": react,
             "dbl": dbl, "lifekills": self.lifekills, "empty": empty, "loot": loot, "lootfast": lootfast, "repick": repick,
             "refill": refill, "switchP": switchP, "fireP": fireP, "selfsplash": selfsplash, "arsave": arsave, "arstack": arstack,
             "hpick": hpick, "freshP": freshP, "t": t, "L": L, "wid": wid, "am": am, "wm": wm,
             "Hany": Hany, "hdany": hdany, "vmoveany": vmoveany, "burstany": burstany, "wfresh": wfresh, "pickany": pickany,
             "dpickk": dpickk}
        for cid, _k, _t, pred in SPEC:
            if pred(f):
                out.add(cid)
        self.feat = f
        # state updates after the predicates (the C order is the same)
        if K:
            self.k1 = t
            for (vid, _m) in ev["kills"]:
                b = bots.get(vid)
                if b is not None and len(self.vict) < CAP_VI:
                    self.vict.append((t, b[0]))
        if Hm:
            self.m2, self.m1 = self.m1, t
        if Hany:
            self.a2, self.a1 = self.a1, t
        if any(k_ == "W" for k_, _g in ev["picks"]):
            self.wany = t
        if HP:
            self.p2, self.p1 = self.p1, t
        if ev["in_enemy"] > 0:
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


def features(observations: Sequence[Mapping[str, Any]]) -> list:
    """per step feature dicts (analysis only)"""
    tr = Tracker()
    out = []
    for o in observations:
        tr.step(o)
        out.append(dict(tr.feat))
    return out


# The two parts of every RP gate, measured standalone (Addendum M): the P prefix is the predicate without its reflex terms, the
# R link is the last event with its reflex terms and without the prefix terms. Analysis only; the patch evaluates the whole gate.
def _HP(f):
    return f["HP"]


def _KP(f):
    return f["KP"]


def _K2(f):
    return f["K"] and f["lifekills"] >= 2


PARTS: dict = {
    "OA8-RP01": (_HP, lambda f: f["Hany"] and f["hdany"] >= P_RANGE),
    "OA8-RP02": (_HP, lambda f: f["Hany"] and f["hs"] >= RUN_HS2),
    "OA8-RP03": (_HP, lambda f: f["Hany"] and f["air"]),
    "OA8-RP04": (_KP, lambda f: f["K"] and f["kd"] >= KILLP_RANGE),
    "OA8-RP05": (_HP, lambda f: f["Hany"] and f["burstany"]),
    "OA8-RP06": (_HP, lambda f: f["Hany"] and f["react"]),
    "OA8-RP07": (_KP, lambda f: f["K"] and f["vmoveany"] >= TARGET_MOVE),
    "OA8-RP08": (_K2, lambda f: f["K"] and f["kd"] >= KILL2_RANGE),
    "OA8-RP09": (_K2, lambda f: f["K"] and f["hs"] >= RUN_HS2),
    "OA8-RP10": (_HP, lambda f: f["Hany"] and f["wfresh"]),
    "OA8-RP11": (lambda f: f["hpick"], lambda f: f["pickany"] and f["react"]),
    "OA8-RP12": (lambda f: f["loot"], lambda f: f["dpickk"]),
    "OA8-RP13": (_KP, lambda f: f["K"] and f["dbl"]),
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
SUFFIX = "#o8"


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
        if i >= 0 and len(n) - i - 1 == 14 and n[i + 1] == "o" and n[i + 2] == "8" and all(ch in "0123456789abcdef" for ch in n[i + 3:]):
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


# ---------------------------------------------------------------- ufa.bugs registration (gate OA8, oracle OA8_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_oa8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_oa8(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="oa8_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_oa8_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("OA8", gate_oa8, replace=True)
    register_gate("OA8_PART", gate_oa8_part, replace=True)
    register_oracle("OA8_BIT", oracle_oa8, replace=True)


_register()
