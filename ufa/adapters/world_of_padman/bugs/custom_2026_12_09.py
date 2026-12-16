"""World of Padman more-bugs set W9 (bug worker, rebuild under D10, 2026-12-09): the Python gate tracker, the per cause gates and the
channel decoder.

ONE definition of every gate. The C evaluator in the patched game module (guarded blocks W9-* in code/game/thesis_ctl.c) is a line by
line port of ``Tracker._eval`` below. It runs once per control step, in the hook's PostFrame after the step's 7 server frames and
before the step's state line is written, on the values that very line prints, read back through the same printf formats (%.2f own
position and velocity, %.1f player positions, the integers). If an armed cause's predicate holds at step t, the hook prints every
player name of that step's state line as ``<name>#w9<12 hex digits>``, bit n being cause n of SPEC (``actors[].name`` of the
observation). The game's own netname is never written; nothing in the game, the coach, reflex_v3, random, the layer or the aim
helper reads an actor name. On a step with no bit the names are the game's own.

Inputs, exactly the fields of the CORE clean hook's state line (ufa/adapters/world_of_padman/hook/thesis_ctl.c TB_BuildState) as the
adapter maps them into the observation: self.alive, pos, vel, weapon, ammo_reserve, armor; extra.onground, weapons_mask; the step's
events (hit: amount = hits, target = hit_target, detail.mod = hit_mod; kill: amount = d_kills, target = last_victim, mod =
last_mod; death; damage_taken: source = dmg_from (``self``, a client number, or None), detail.mod = dmg_mod, detail.self_amount =
dmg_self; weapon_fired: amount = shots; pickup: amount = d_pickups); actors[] id, pos, alive. The hook keeps only the LAST hit
target and mod, and the LAST kill victim and mod of a step; the gates use exactly that.

Step alignment. Step 0 is the reset observation: the state of the first ACT step that is at least the 8th ACT after the last CMD
line (bot_settle_steps 8) with the agent alive (adapter.py _boot and reset). The C evaluator starts at exactly that state and
evaluates from step 1, as ``Tracker`` does.

Reads authoritative telemetry only. Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------- game tables (code/game/bg_public.h weapon_t 385-405, meansOfDeath_t 678-712)
WEAP = {"none": 0, "punchy": 1, "nipper": 2, "pumper": 3, "balloony": 4, "betty": 5, "boaster": 6, "splasher": 7, "bubbleg": 8,
        "imperius": 9, "kma97": 10, "grappling_hook": 11, "spraypistol": 12}
NIPPER = 2
NIPPER_MOD = 3
PICKED = (3, 4, 5, 6, 7, 8, 9, 10)        # weapons never given at a free for all spawn (g_client.c:1261-1269 gives nipper and punchy)
SPLASH_MODS = (1, 5, 7, 9, 13)           # pumper (G_RadiusDamage g_weapon.c:172), balloony, betty, bubbleg, imperius splash


def mod_weapon(mod: int) -> int:
    """Weapon of a means of death (g_weapon.c, g_missile.c): 0 = none."""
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
    if mod == 14:
        return 10
    return 0


# ---------------------------------------------------------------- thresholds (game units, 1 step = 7 frames = 133 ms)
LONG_KILL = 500.0
LONG_HIT = 800.0
HIT_RANGE = 400.0
KILL_RANGE = 300.0
P_RANGE = 600.0
KILLP_RANGE = 400.0
RUN_HS = 300.0
RUN_HS2 = 250.0
TARGET_MOVE = 30.0
BURST_W = 11      # two earlier hit steps of this life within the 11 steps before (1.47 s)
REACT_W = 7       # damage from an enemy in this life within the 7 steps before (0.93 s)
DOUBLE_W = 22     # an earlier kill of this life within the 22 steps before (2.93 s; CARNAGE_REWARD_TIME 3000 ms, g_local.h:42)
FRESH_W = 15      # a hit within 15 steps (2.0 s) of the step that weapon entered the inventory
NEVER = -100000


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


def _isP(w: int, wmask: int) -> bool:
    return w in PICKED and (wmask >> w) & 1 == 1


def _events(obs: Mapping[str, Any]) -> dict:
    """The hook's per step aggregates, read back from the observation's events (adapter.py _events)."""
    ev = {"hits": 0, "hmod": -1, "htgt": -1, "kills": 0, "kmod": -1, "kvic": -1, "deaths": 0, "din": 0, "dfrom_enemy": False,
          "dmod": -1, "dself": 0, "shots": 0, "picks": 0}
    for e in obs.get("events") or ():
        if not isinstance(e, dict):
            continue
        t = e.get("type")
        d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        if t == "hit":
            ev["hits"] = int(round(_num(e.get("amount"))))
            ev["hmod"] = int(d.get("mod")) if d.get("mod") is not None else -1
            ev["htgt"] = int(e.get("target")) if e.get("target") is not None else -1
        elif t == "kill":
            ev["kills"] = int(round(_num(e.get("amount"))))
            ev["kmod"] = int(d.get("mod")) if d.get("mod") is not None else -1
            ev["kvic"] = int(e.get("target")) if e.get("target") is not None else -1
        elif t == "death":
            ev["deaths"] = int(round(_num(e.get("amount"))))
        elif t == "damage_taken":
            ev["din"] = int(round(_num(e.get("amount"))))
            src = e.get("source")
            ev["dfrom_enemy"] = isinstance(src, int) and not isinstance(src, bool)
            ev["dmod"] = int(d.get("mod")) if d.get("mod") is not None else -1
            ev["dself"] = int(round(_num(d.get("self_amount"))))
        elif t == "weapon_fired":
            ev["shots"] = int(round(_num(e.get("amount"))))
        elif t == "pickup":
            ev["picks"] = int(round(_num(e.get("amount"))))
    return ev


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


# ---------------------------------------------------------------- the causes (id, kind, tier, predicate). Bits are fixed by this list.
# R gates read Nipper events only (mod 3): the Nipper is given at every free for all spawn (g_client.c:1261-1265) and needs no
# pickup, so no game enforced chain stands behind an R event. P and RP gates read a weapon that entered the inventory in this life
# (STAT_WEAPONS is set to nipper only at every spawn, g_client.c:1261, and a bit is added only by Pickup_Weapon g_items.c:306), the
# held weapon (a switch needs the bit, bg_pmove.c:1410 and 1437), or the armour state. "C" = complex tier as designed.
SPEC: list[tuple[str, str, str, Any]] = [
    ("W9-R01", "R", "S", lambda f: f["Kn"] and f["dk"] >= LONG_KILL),
    ("W9-R02", "R", "S", lambda f: f["Kn"] and f["air"]),
    ("W9-R03", "R", "S", lambda f: f["Kn"] and f["hs"] >= RUN_HS),
    ("W9-R04", "R", "S", lambda f: f["Hn"] and f["air"]),
    ("W9-R05", "R", "S", lambda f: f["Hn"] and f["burstn"]),
    ("W9-R06", "R", "S", lambda f: f["Kn"] and f["react"]),
    ("W9-R07", "R", "S", lambda f: f["Kn"] and f["vmk"] >= TARGET_MOVE),
    ("W9-R08", "R", "S", lambda f: f["Hn"] and f["dh"] >= LONG_HIT),
    ("W9-R09", "R", "C", lambda f: f["Kn"] and f["hs"] >= RUN_HS2 and f["react"]),
    ("W9-R10", "R", "C", lambda f: f["Kn"] and f["hs"] >= RUN_HS2 and f["vmk"] >= TARGET_MOVE),
    ("W9-R11", "R", "C", lambda f: f["Hn"] and f["burstn"] and f["hs"] >= RUN_HS2),
    ("W9-R12", "R", "C", lambda f: f["Hn"] and f["react"] and f["dh"] >= HIT_RANGE),
    ("W9-R13", "R", "C", lambda f: f["Hn"] and f["hs"] >= RUN_HS2 and f["dh"] >= HIT_RANGE),
    ("W9-R14", "R", "C", lambda f: f["Hn"] and f["air"] and f["dh"] >= HIT_RANGE),
    ("W9-R15", "R", "C", lambda f: f["Kn"] and f["vmk"] >= TARGET_MOVE and f["dk"] >= KILL_RANGE),
    ("W9-R16", "R", "S", lambda f: f["Kn"] and f["dbln"]),
    ("W9-R17", "R", "C", lambda f: f["Hn"] and f["vmh"] >= TARGET_MOVE and f["dh"] >= HIT_RANGE),
    ("W9-P01", "P", "C", lambda f: f["HP"]),
    ("W9-P02", "P", "C", lambda f: f["KP"]),
    ("W9-P03", "P", "C", lambda f: f["emptyP"]),
    ("W9-P04", "P", "S", lambda f: f["refillP"]),
    ("W9-P05", "P", "S", lambda f: f["switchP"]),
    ("W9-P06", "P", "C", lambda f: f["selfP"]),
    ("W9-P07", "P", "S", lambda f: f["arstack"]),
    ("W9-P08", "P", "C", lambda f: f["fireP"]),
    ("W9-P09", "P", "C", lambda f: f["swapP"]),
    ("W9-P10", "P", "C", lambda f: f["switchoff"]),
    ("W9-RP01", "RP", "C", lambda f: f["HP"] and f["dh"] >= P_RANGE),
    ("W9-RP02", "RP", "C", lambda f: f["HP"] and f["hs"] >= RUN_HS2),
    ("W9-RP03", "RP", "C", lambda f: f["HP"] and f["air"]),
    ("W9-RP04", "RP", "C", lambda f: f["KP"] and f["dk"] >= KILLP_RANGE),
    ("W9-RP05", "RP", "C", lambda f: f["HP"] and f["burstP"]),
    ("W9-RP06", "RP", "C", lambda f: f["HP"] and f["react"]),
    ("W9-RP07", "RP", "C", lambda f: f["KP"] and f["vmk"] >= TARGET_MOVE),
    ("W9-RP08", "RP", "C", lambda f: f["HP"] and f["freshP"]),
    ("W9-RP09", "RP", "C", lambda f: f["KP"] and f["dbl"]),
    ("W9-RP10", "RP", "C", lambda f: f["HP"] and f["vmh"] >= TARGET_MOVE),
    ("W9-RP11", "RP", "C", lambda f: f["fireP"] and f["react"]),
    ("W9-RP12", "RP", "S", lambda f: f["switchP"] and f["react"]),
    ("W9-RP13", "RP", "C", lambda f: f["KP"] and f["react"]),
]
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
BIT = {cid: n for n, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)
assert len(SPEC) <= 48


class Tracker:
    """Step by step state machine over one episode's observations. ``step(obs)`` takes step t's obs (t = 0 is the reset obs) and
    returns the set of cause ids whose predicate holds at t. The C evaluator (thesis_ctl.c block W9-EVAL) is a port of ``_eval``."""

    def __init__(self) -> None:
        self.t = -1
        self.prev = None          # (alive, pos, vel, ground, wid, ammo, wmask, armor)
        self.bots1 = {}           # actors at t-1
        self.bots2 = {}           # actors at t-2
        self.L = 0                # first step of the current life
        self.n1 = self.n2 = NEVER  # last two Nipper hit steps of this life before t
        self.p1 = self.p2 = NEVER  # last two picked weapon hit steps of this life before t
        self.kn1 = NEVER          # last Nipper kill step of this life before t
        self.k1 = NEVER           # last kill step (any weapon) of this life before t
        self.dprev = NEVER        # last step of this life with damage from an enemy
        self.gain = {}            # weapon -> step of this life at which its bit entered the inventory
        self.a1 = self.a2 = NEVER  # last two hit steps (any weapon) of this life before t, analysis only (PARTS)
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
               int(round(_num(s.get("armor")))))
        bots = _bots(obs)
        fired: set = set()
        if self.prev is not None:
            fired = self._eval(t, self.prev, cur, bots, _events(obs))
        else:
            self.L = 0
            self.feat = {}
        self.bots2, self.bots1 = self.bots1, bots
        self.prev = cur
        return fired

    def _eval(self, t, p, c, bots, ev) -> set:
        A0, pos0, vel0, gr0, wid0, am0, wm0, ar0 = p
        A, pos, vel, gr, wid, am, wm, ar = c
        out: set = set()
        if (not A0) and A:                      # a new life starts at t
            self.L = t
            self.n1 = self.n2 = self.p1 = self.p2 = self.kn1 = self.k1 = self.dprev = NEVER
            self.gain = {}
            self.a1 = self.a2 = NEVER
        ok = A0 and A and ev["deaths"] == 0     # alive at both ends of the step, no own death inside it
        if not ok:
            self.feat = {}
            return out
        L = self.L
        for w in PICKED:                        # inventory bits that entered at this step (Pickup_Weapon g_items.c:306)
            if (wm >> w) & 1 and not (wm0 >> w) & 1:
                self.gain[w] = t
        hs0 = math.sqrt(vel0[0] * vel0[0] + vel0[1] * vel0[1])
        hs1 = math.sqrt(vel[0] * vel[0] + vel[1] * vel[1])
        hs = hs0 if hs0 < hs1 else hs1          # running at both ends of the step
        air = not gr
        # the step's last hit (hook: hit_mod, hit_target), on a target alive at t-1
        Hn = HP = freshP = False
        dh = vmh = -1.0
        if ev["hits"] > 0:
            q = self.bots1.get(ev["htgt"])
            if q is not None and q[1]:
                w = mod_weapon(ev["hmod"])
                Hn = ev["hmod"] == NIPPER_MOD
                HP = _isP(w, wm)
                dh = _d3(pos0, q[0])
                r = self.bots2.get(ev["htgt"])
                if t >= 2 and r is not None:
                    vmh = _d2(q[0], r[0])
                if HP and self.gain.get(w, NEVER) >= max(L, t - FRESH_W):
                    freshP = True
        # the step's last kill (hook: last_victim, last_mod)
        Kn = KP = False
        dk = vmk = -1.0
        if ev["kills"] > 0:
            w = mod_weapon(ev["kmod"])
            Kn = ev["kmod"] == NIPPER_MOD
            KP = _isP(w, wm)
            q = self.bots1.get(ev["kvic"])
            if q is not None:
                dk = _d3(pos0, q[0])
                r = self.bots2.get(ev["kvic"])
                if t >= 2 and r is not None:
                    vmk = _d2(q[0], r[0])
        heldP0 = _isP(wid0, wm0)
        heldP = _isP(wid, wm)
        fireP = heldP and wid == wid0 and ev["shots"] > 0
        emptyP = fireP and am0 > 0 and am == 0
        refillP = heldP and wid == wid0 and ev["picks"] > 0 and am > am0
        switchP = heldP and wid != wid0
        switchoff = heldP0 and wid != wid0
        swapP = heldP0 and heldP and wid != wid0
        selfP = ev["dself"] > 0 and ev["dmod"] in SPLASH_MODS and _isP(mod_weapon(ev["dmod"]), wm)
        arstack = ev["picks"] > 0 and ar0 > 0 and ar > ar0
        burstn = self.n2 >= max(L, t - BURST_W)
        burstP = self.p2 >= max(L, t - BURST_W)
        react = self.dprev >= max(L, t - REACT_W)
        dbln = self.kn1 >= max(L, t - DOUBLE_W)
        dbl = self.k1 >= max(L, t - DOUBLE_W)
        f = {"Hn": Hn, "HP": HP, "Kn": Kn, "KP": KP, "dh": dh, "dk": dk, "vmh": vmh, "vmk": vmk, "hs": hs, "air": air,
             "burstn": burstn, "burstP": burstP, "react": react, "dbln": dbln, "dbl": dbl, "freshP": freshP, "fireP": fireP,
             "emptyP": emptyP, "refillP": refillP, "switchP": switchP, "switchoff": switchoff, "swapP": swapP, "selfP": selfP,
             "arstack": arstack, "t": t, "L": L, "wid": wid, "am": am, "wm": wm,
             # analysis only (PARTS: the R link of an RP measured without its prefix; not ported to C, never part of a gate)
             "Hany": dh >= 0.0, "Kany": ev["kills"] > 0, "fireany": ev["shots"] > 0, "switchany": wid != wid0,
             "burstany": self.a2 >= max(L, t - BURST_W),
             "freshany": (dh >= 0.0) and max(self.gain.values(), default=NEVER) >= max(L, t - FRESH_W)}
        for cid, _k, _t, pred in SPEC:
            if pred(f):
                out.add(cid)
        self.feat = f
        # state updates after the predicates (the C order is the same)
        if Hn:
            self.n2, self.n1 = self.n1, t
        if HP:
            self.p2, self.p1 = self.p1, t
        if Kn:
            self.kn1 = t
        if ev["kills"] > 0:
            self.k1 = t
        if ev["din"] > 0 and ev["dfrom_enemy"]:
            self.dprev = t
        if dh >= 0.0:
            self.a2, self.a1 = self.a1, t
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
    tr = Tracker()
    out = []
    for o in observations:
        tr.step(o)
        out.append(dict(tr.feat))
    return out


# The two parts of every RP gate, measured standalone (Addendum M): the P prefix is the predicate without its reflex terms, the
# R link is the last event with its reflex terms and without the prefix terms. Analysis only; the patch evaluates the whole gate.
PARTS: dict = {
    "W9-RP01": (lambda f: f["HP"], lambda f: f["Hany"] and f["dh"] >= P_RANGE),
    "W9-RP02": (lambda f: f["HP"], lambda f: f["Hany"] and f["hs"] >= RUN_HS2),
    "W9-RP03": (lambda f: f["HP"], lambda f: f["Hany"] and f["air"]),
    "W9-RP04": (lambda f: f["KP"], lambda f: f["Kany"] and f["dk"] >= KILLP_RANGE),
    "W9-RP05": (lambda f: f["HP"], lambda f: f["Hany"] and f["burstany"]),
    "W9-RP06": (lambda f: f["HP"], lambda f: f["Hany"] and f["react"]),
    "W9-RP07": (lambda f: f["KP"], lambda f: f["Kany"] and f["vmk"] >= TARGET_MOVE),
    "W9-RP08": (lambda f: f["HP"], lambda f: f["freshany"]),
    "W9-RP09": (lambda f: f["KP"], lambda f: f["Kany"] and f["dbl"]),
    "W9-RP10": (lambda f: f["HP"], lambda f: f["Hany"] and f["vmh"] >= TARGET_MOVE),
    "W9-RP11": (lambda f: f["fireP"], lambda f: f["fireany"] and f["react"]),
    "W9-RP12": (lambda f: f["switchP"], lambda f: f["switchany"] and f["react"]),
    "W9-RP13": (lambda f: f["KP"], lambda f: f["Kany"] and f["react"]),
}
assert set(PARTS) == {c for c, k in CAUSES if k == "RP"}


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
SUFFIX = "#w9"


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
        if i >= 0 and len(n) - i - 1 == 14 and n[i + 1] == "w" and n[i + 2] == "9" and all(ch in "0123456789abcdef" for ch in n[i + 3:]):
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


# ---------------------------------------------------------------- ufa.bugs registration (gate W9, oracle W9_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_w9(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_w9(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="w9_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_w9_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("W9", gate_w9, replace=True)
    register_gate("W9_PART", gate_w9_part, replace=True)
    register_oracle("W9_BIT", oracle_w9, replace=True)


_register()
