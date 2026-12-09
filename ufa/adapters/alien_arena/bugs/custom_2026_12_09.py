"""Alien Arena rebuild AA9 (bug worker, rebuild under D10, 2026-12-09): the Python gate tracker, the per cause gates and the
channel decoder.

ONE definition of every gate. The C evaluator in the patched game module (marked blocks AA9-* in game/ufa_hook.c) is a line by line
port of ``Tracker.step`` below. It runs once per control step inside the hook's UFA_SendState, before the step's state line is
printed, on the values that very line prints (positions and velocities through the same "%.3f" text, the integers as they are), and
only after the first state line with the agent spawned (the adapter's reset observation, step 0). If an armed cause's predicate holds
at step t, the hook appends ``"uc":[n,...]`` (the channel numbers of those causes, ascending) to that step's state line. The shipped
adapter drops the key; the bug harness copies it into obs extra.ufa_chan for the recorder. Nothing in the game, the coach,
reflex_v3, random, the human-like layer or the aim helper reads it.

Inputs: exactly the fields of the CORE clean hook's state line (hook/ufa_hook.c UFA_SendState) as the adapter maps them into the
observation (adapter.py _events, _to_canonical): self.alive, pos, vel, hp, armor, weapon, ammo_reserve; extra.onground,
server_frame; the step's events (weapon_fired amount = shots; hit amount = hits, detail.mod = last mod; damage_dealt; damage_taken
kind enemy / self / hazard; kill amount = d_kills, target = last victim; death amount = d_deaths; pickup detail = the space separated
classnames of the step); actors[] id, pos, alive. The hook keeps ONE mod per step (the last damage, kill or death of the step), so a
hit or kill is credited to a weapon only on a step with no damage taken and no death.

Reads authoritative telemetry only. Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

# ---------------------------------------------------------------- game tables
# weapon codes (classnames of g_items.c itemlist, the hook prints pers.weapon->classname)
WCODE = {"weapon_alienblaster": 1, "weapon_violator": 2, "weapon_chaingun": 3, "weapon_flamethrower": 4,
         "weapon_rocketlauncher": 5, "weapon_disruptor": 6, "weapon_beamgun": 7, "weapon_smartgun": 8, "weapon_vaporizer": 9}
SPAWN_KIT = (1, 2)            # InitClientPersistant (p_client.c 1173-1178 violator) and the alien blaster of the deathmatch spawn
PICKED = (3, 4, 5, 6, 7, 8, 9)
QUAD_TOKEN = "item_quad"      # double damage, used at once (DF_INSTANT_ITEMS in dmflags 2359312); Pickup_Powerup g_items.c 301
BLASTER_BOUND = 30            # Weapon_AlienBlaster_Fire damage = 30 (p_weapon.c 1295); is_quad doubles it (p_weapon.c 1188-1189)
RUN_HS2 = 102400.0            # 320 game units per second, squared, at both ends of the step: above the shipped ground run cap 300
                              # (pm_maxspeed qcommon/pmove.c 62, remoteserver_runspeed 300); audit finding 9 (250 was ordinary running)
REACT_STEPS = 8               # enemy damage in one of the 8 steps before (about 1.07 s)
BURST_STEPS = 10              # two earlier hit steps of the same weapon in the 10 steps before (about 1.33 s)
MULTI_STEPS = 30              # an earlier credited kill in the 30 steps before (4.0 s)
RESET_FRAME = 3000            # ResetLevel at the end of the 30 s warmup (g_save.c 250 warmuptime, tickrate 100): a life boundary
FAR = 1.0e18


# means of death each weapon emits on the paths the action contract reaches (g_local.h 584-619; g_weapon.c, p_weapon.c)
MODS = {1: (1, 16),           # alien blaster ball: direct MOD_BLASTER, splash MOD_PLASMA_SPLASH (g_weapon.c 278, 320, 336, 361, 377)
        2: (2,),              # violator (g_weapon.c 2088)
        3: (5, 3),            # chaingun (p_weapon.c 1530; 3 is its alternate fire)
        4: (6, 9),            # flamethrower: flame and afterburn MOD_FLAME (g_weapon.c 1875, 1931), fireball splash MOD_R_SPLASH (2012)
        5: (8, 9),            # rocket launcher: MOD_ROCKET, MOD_R_SPLASH (g_weapon.c 536, 541, 619, 637)
        6: (11, 16),          # alien disruptor: MOD_DISRUPTOR, its bomb MOD_PLASMA_SPLASH (g_weapon.c 989, 1022)
        7: (10, 1),           # beamgun: fire_blaster deals MOD_BLASTER then MOD_BEAMGUN (g_weapon.c 469, 494)
        8: (12, 9),           # alien smartgun: zap MOD_SMARTGUN, grenade MOD_R_SPLASH (g_weapon.c 1521, 1555-1645)
        9: (13, 14)}          # alien vaporizer (g_weapon.c 1063, 1067)


def mod_weapon(mod: int, held0: int, held1: int) -> int:
    """Weapon credited with a hit or kill: the weapon held at BOTH ends of the step, when the step's means of death is one that
    weapon emits (MODS); 0 = not credited (audit finding 5: shared means of death are mapped by the held weapon)."""
    if held0 == held1 and held0 in MODS and mod in MODS[held0]:
        return held0
    return 0


def _num(x, d=0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return d


def _d2(a, b) -> float:
    dx = a[0] - b[0]
    dy = a[1] - b[1]
    dz = a[2] - b[2]
    return dx * dx + dy * dy + dz * dz


def raw_of(obs: Mapping[str, Any]) -> dict:
    """The hook's raw state line values, as the observation carries them (adapter.py _events and _to_canonical)."""
    me = obs.get("self") or {}
    ex = obs.get("extra") or {}
    r = {"alive": 1 if me.get("alive") else 0, "f": int(_num(ex.get("server_frame"), -1)),
         "pos": [float(v) for v in (me.get("pos") or [0.0, 0.0, 0.0])],
         "vel": [float(v) for v in (me.get("vel") or [0.0, 0.0, 0.0])],
         "hp": int(_num(me.get("hp"))), "armor": int(_num(me.get("armor"))),
         "ammo_ok": 0 if me.get("ammo_reserve") is None else 1,
         "ammo": int(_num(me.get("ammo_reserve"))),
         "ground": 1 if ex.get("onground") else 0, "w": WCODE.get(str(me.get("weapon") or ""), 0),
         "shots": 0, "hits": 0, "dmg_out": 0, "dmg_in": 0, "dmg_self": 0, "dmg_world": 0, "d_kills": 0, "d_deaths": 0,
         "mod": -1, "victim": -1, "pick": "", "actors": []}
    for e in obs.get("events") or []:
        t = e.get("type")
        det = e.get("detail")
        amt = int(_num(e.get("amount")))
        if t in ("hit", "damage_dealt", "damage_taken", "kill", "death") and isinstance(det, dict) and det.get("mod") is not None:
            r["mod"] = int(det["mod"])
        if t == "weapon_fired":
            r["shots"] = amt
        elif t == "hit":
            r["hits"] = amt
        elif t == "damage_dealt":
            r["dmg_out"] = amt
        elif t == "damage_taken":
            k = (det or {}).get("kind")
            if k == "enemy":
                r["dmg_in"] = amt
            elif k == "self":
                r["dmg_self"] = amt
            elif k == "hazard":
                r["dmg_world"] = amt
        elif t == "kill":
            r["d_kills"] = amt
            r["victim"] = int(_num(e.get("target"), -1))
        elif t == "death":
            r["d_deaths"] = amt
        elif t == "pickup":
            r["pick"] = str(det or "")
    for a in obs.get("actors") or []:
        r["actors"].append((int(a["id"]), 1 if a.get("alive") else 0, [float(v) for v in a["pos"]]))
    return r


# ---------------------------------------------------------------- the causes: id, kind, predicate over the step features
# Feature names (all ints or floats): hn[w] credited hit of weapon w; kn[w] credited kill of w; fi[w] w fired, held at both ends,
# owned at the step start; dry[w] w's reserve went from above 0 to 0 in a step w was held at both ends and fired; bu[w] hn[w] and two
# earlier hn[w] steps in the 10 steps before; air off the ground at both ends; run horizontal speed^2 >= RUN_HS2 at both ends; react
# enemy damage in one of the 8 steps before; hmin2 the least squared distance to any opponent alive at t-1 (both ends); kd2 squared
# distance to the kill's victim at t-1; mk a credited kill with an earlier credited kill in the 30 steps before; qh a blaster hit
# dealing more than 30 per hit after a quad pickup in this life; spl own splash damage (MOD_R_SPLASH) while the rocket launcher or
# smartgun is owned; ra the reserve of a held picked weapon raised by an ammo pickup; rf any picked weapon fired after it had run dry
# in this life.
CAUSES: list = []          # (id, kind, predicate)


def _c(cid: str, kind: str, pred: str) -> None:
    CAUSES.append((cid, kind, pred))


# R: the spawn kit (alien blaster 1, violator 2) under reflex conditions
_c("AA9-R01", "R", "hn[1] and hmin2 >= 250000.0")
_c("AA9-R02", "R", "hn[1] and air")
_c("AA9-R03", "R", "hn[1] and run")
_c("AA9-R04", "R", "hn[1] and react")
_c("AA9-R05", "R", "bu[1]")
_c("AA9-R06", "R", "kn[1] and kd2 >= 160000.0")
_c("AA9-R07", "R", "kn[1] and air")
_c("AA9-R08", "R", "kn[1] and run")
_c("AA9-R09", "R", "kn[1] and react")
_c("AA9-R10", "R", "kn[1] and mk")
_c("AA9-R11", "R", "hn[2] and run")
_c("AA9-R12", "R", "hn[2] and air")
_c("AA9-R13", "R", "hn[2] and react")
_c("AA9-R14", "R", "hn[1] and hmin2 >= 160000.0 and air")
_c("AA9-R15", "R", "hn[1] and hmin2 >= 160000.0 and run")
_c("AA9-R16", "R", "hn[1] and hmin2 >= 160000.0 and react")
_c("AA9-R17", "R", "hn[1] and air and run")
_c("AA9-R18", "R", "hn[1] and air and react")
_c("AA9-R19", "R", "hn[1] and run and react")
_c("AA9-R20", "R", "bu[1] and run")
_c("AA9-R21", "R", "bu[1] and react")
_c("AA9-R22", "R", "bu[1] and air")
_c("AA9-R23", "R", "kn[1] and kd2 >= 90000.0 and run")
_c("AA9-R24", "R", "kn[1] and air and react")
_c("AA9-R25", "R", "hn[2] and run and react")
_c("AA9-R26", "R", "kn[2] and run")
# P: picked weapons (3 chaingun, 4 flamethrower, 5 rocket launcher, 6 disruptor, 7 beamgun, 8 smartgun, 9 vaporizer), quad, refills
_NAMES = {3: "chaingun", 4: "flamethrower", 5: "rocket launcher", 6: "disruptor", 7: "beamgun", 8: "smartgun", 9: "vaporizer"}
_n = 0
for _w in PICKED:
    _n += 1
    _c("AA9-P%02d" % _n, "P", "fi[%d]" % _w)
for _w in PICKED:
    _n += 1
    _c("AA9-P%02d" % _n, "P", "hn[%d]" % _w)
for _w in PICKED:
    _n += 1
    _c("AA9-P%02d" % _n, "P", "kn[%d]" % _w)
for _w in PICKED:
    _n += 1
    _c("AA9-P%02d" % _n, "P", "dry[%d]" % _w)
_c("AA9-P29", "P", "spl")
_c("AA9-P30", "P", "qh")
_c("AA9-P31", "P", "ra")
_c("AA9-P32", "P", "rf")
# added after the blind audit (2026-12-09, before any patched run): a picked weapon switched to BY HAND, then a hit with it
_n = 32
for _w in PICKED:
    _n += 1
    _c("AA9-P%02d" % _n, "P", "mh[%d]" % _w)
# RP: a picked weapon (or the quad) under reflex conditions
_n = 0
for _pred in ("hn[%d] and hmin2 >= 160000.0", "hn[%d] and air", "hn[%d] and run", "hn[%d] and react", "bu[%d]",
              "kn[%d] and kd2 >= 90000.0", "hn[%d] and run and react", "hn[%d] and air and run"):
    for _w in PICKED:
        _n += 1
        _c("AA9-RP%02d" % _n, "RP", _pred % _w)
for _pred in ("qh and air", "qh and run", "qh and hmin2 >= 160000.0", "qh and react", "qh and run and react"):
    _n += 1
    _c("AA9-RP%02d" % _n, "RP", _pred)
# added after the blind audit: a picked weapon switched to by hand, then a hit with it under one reflex condition
for _pred in ("mh[%d] and hmin2 >= 160000.0", "mh[%d] and react"):
    for _w in (3, 5, 6, 7, 9):
        _n += 1
        _c("AA9-RP%02d" % _n, "RP", _pred % _w)

NUM = {cid: i + 1 for i, (cid, _k, _p) in enumerate(CAUSES)}      # channel number of a cause
KIND = {cid: k for cid, k, _p in CAUSES}
PRED = {cid: p for cid, _k, p in CAUSES}
_CODE = {cid: compile(p, cid, "eval") for cid, _k, p in CAUSES}


def to_c(pred: str) -> str:
    """The C text of a predicate (the same tokens; and/or/not become &&, ||, !)."""
    return pred.replace(" and ", " && ").replace(" or ", " || ").replace("not ", "!")


# ---------------------------------------------------------------- the tracker (the C evaluator is a line by line port)
class Tracker:
    """Feed the observations of one episode in order (index 0 = the reset observation)."""

    def __init__(self) -> None:
        self.t = -1
        self.prev = None
        self._life()
        self.feat: dict = {}

    def _life(self) -> None:
        self.own = 1 << 1 | 1 << 2           # bit w: weapon w owned in this life (spawn kit)
        self.quad = 0
        self.dried = 0                       # bit w: w ran dry in this life
        self.last_din = -100000              # step of the last enemy damage in this life
        self.h1 = [-100000] * 10             # last and second last credited hit step per weapon
        self.h2 = [-100000] * 10
        self.lk = -100000                    # step of the last credited kill in this life
        self.ms = 0                          # picked weapon switched to by hand and held since (0 = none)
        self.fs = 0                          # held weapon that has fired since it became held (0 = none); audit 2 finding 2
        self.lastdmg = -100000               # step of the last damage of any kind taken in this life; audit 2 finding 5

    def step(self, obs: Mapping[str, Any]) -> list:
        """The cause ids whose predicate holds at this step (ascending channel number)."""
        self.t += 1
        c = raw_of(obs)
        p = self.prev
        self.prev = c
        self.feat = {}
        if p is None:
            return []
        t = self.t
        ev = p["alive"] == 1 and c["alive"] == 1 and c["d_deaths"] == 0 and not (p["f"] < RESET_FRAME <= c["f"])
        if not ev:
            self._life()
        own0 = self.own
        out = []
        if ev:
            f = self._feat(t, p, c, own0)
            self.feat = f
            g = {"hn": f["hn"], "kn": f["kn"], "fi": f["fi"], "dry": f["dry"], "bu": f["bu"], "air": f["air"], "run": f["run"],
                 "react": f["react"], "hmin2": f["hmin2"], "kd2": f["kd2"], "mk": f["mk"], "qh": f["qh"], "spl": f["spl"],
                 "ra": f["ra"], "rf": f["rf"], "mh": f["mh"]}
            for cid, _k, _p in CAUSES:
                if eval(_CODE[cid], {}, g):
                    out.append(cid)
            # history, after the evaluation (this step is 'before' only for the next steps)
            if c["dmg_in"] > 0:
                self.last_din = t
            for w in range(1, 10):
                if f["hn"][w]:
                    self.h2[w] = self.h1[w]
                    self.h1[w] = t
                if f["dry"][w]:
                    self.dried |= 1 << w
            if sum(f["kn"]) > 0:
                self.lk = t
            self.fs = c["w"] if (p["w"] == c["w"] and f["fsnow"]) else 0
            if c["dmg_in"] + c["dmg_self"] + c["dmg_world"] > 0:
                self.lastdmg = t
            if f["sw"]:
                self.ms = c["w"]
            elif c["w"] != self.ms:
                self.ms = 0
        if c["alive"] == 1 and c["pick"]:
            for tok in c["pick"].split(" "):
                w = WCODE.get(tok, 0)
                if w:
                    self.own |= 1 << w
                if tok == QUAD_TOKEN:
                    self.quad = 1
        return out

    def _feat(self, t: int, p: dict, c: dict, own0: int) -> dict:
        held0, held1 = p["w"], c["w"]
        clean = c["dmg_in"] == 0 and c["dmg_self"] == 0 and c["dmg_world"] == 0
        # a hit or kill is credited to the held weapon only if that weapon has fired since it became held (audit 2 finding 2: a
        # projectile of the weapon held before can land after a switch); fired = a counted shot, and for a weapon with
        # ammunition also its own debit
        fire_now = 1 if (held0 == held1 and held0 and c["shots"] > 0
                         and (held0 in (1, 2) or (p["ammo_ok"] and c["ammo_ok"] and c["ammo"] < p["ammo"]))) else 0
        fsnow = 1 if ((held0 == held1 and held0 and self.fs == held0) or fire_now) else 0
        wc = mod_weapon(c["mod"], held0, held1) if (c["hits"] > 0 or c["d_kills"] > 0) else 0
        if not fsnow:
            wc = 0
        if wc and not (own0 >> wc) & 1:
            wc = 0
        hn = [0] * 10
        kn = [0] * 10
        fi = [0] * 10
        dry = [0] * 10
        bu = [0] * 10
        if clean and wc and c["hits"] > 0:
            hn[wc] = 1
        if clean and wc and c["d_kills"] > 0:
            kn[wc] = 1
        # fired = a shot counted AND the held weapon's own ammunition debited (audit finding 6: the shot counter also counts smart
        # grenade zaps); held at both ends, owned, no pickup in the step
        if (c["shots"] > 0 and held0 == held1 and held0 and (own0 >> held0) & 1 and p["ammo_ok"] and c["ammo_ok"]
                and c["ammo"] < p["ammo"] and not c["pick"]):
            fi[held0] = 1
        if (fi[held0] if held0 else 0) and p["ammo"] > 0 and c["ammo"] == 0:
            dry[held0] = 1
        for w in range(1, 10):
            if hn[w] and self.h2[w] >= t - BURST_STEPS:
                bu[w] = 1
        air = 1 if (p["ground"] == 0 and c["ground"] == 0) else 0
        s0 = p["vel"][0] * p["vel"][0] + p["vel"][1] * p["vel"][1]
        s1 = c["vel"][0] * c["vel"][0] + c["vel"][1] * c["vel"][1]
        # no damage of any kind in this step or the 3 before (audit 2 finding 5: knockback is not own motion)
        run = 1 if (s0 >= RUN_HS2 and s1 >= RUN_HS2 and c["dmg_in"] + c["dmg_self"] + c["dmg_world"] == 0
                    and self.lastdmg < t - 3) else 0
        react = 1 if self.last_din >= t - REACT_STEPS else 0
        cur = {cn: pos for cn, _al, pos in c["actors"]}
        hmin2 = FAR
        kd2 = -1.0
        for cn, al, pos in p["actors"]:
            if not al:
                continue
            if cn in cur:
                d = _d2(p["pos"], pos)
                if d < hmin2:
                    hmin2 = d
                d = _d2(c["pos"], cur[cn])
                if d < hmin2:
                    hmin2 = d
            if cn == c["victim"]:
                kd2 = _d2(p["pos"], pos)
        mk = 1 if (sum(kn) > 0 and self.lk >= t - MULTI_STEPS) else 0
        # a single direct bolt (MOD_BLASTER, one hit) dealing more than 30: only the double damage timer doubles it (audit finding 7)
        qh = 1 if (self.quad and hn[1] and c["mod"] == 1 and c["hits"] == 1 and c["dmg_out"] > BLASTER_BOUND) else 0
        spl = 1 if (c["dmg_self"] > 0 and c["mod"] == 9 and ((own0 >> 5) & 1 or (own0 >> 8) & 1)
                    and held0 == held1 and held0 in (5, 8)) else 0
        ra = 1 if (held0 == held1 and held0 >= 3 and (own0 >> held0) & 1 and p["ammo_ok"] and c["ammo_ok"]
                   and c["ammo"] > p["ammo"] and "ammo_" in c["pick"]) else 0
        rf = 1 if (held0 and fi[held0] and (self.dried >> held0) & 1) else 0
        # a switch by hand: the held weapon became a picked, owned weapon on a step with no pickup and no shot, while the weapon held
        # before had ammunition left or was the spawn kit (so neither the pickup switch, p_weapon.c 190-197, nor the out of
        # ammunition switch, p_weapon.c 353-395, nor the failed switch retry, g_items.c 494-498, made it: next_weapon did)
        sw = 1 if (held1 != held0 and held1 >= 3 and (own0 >> held1) & 1 and not c["pick"] and c["shots"] == 0
                   and (held0 in (1, 2) or (p["ammo_ok"] and p["ammo"] > 0))) else 0
        mh = [0] * 10
        for w in range(3, 10):
            if hn[w] and self.ms == w:
                mh[w] = 1
        return {"hn": hn, "kn": kn, "fi": fi, "dry": dry, "bu": bu, "air": air, "run": run, "react": react, "hmin2": hmin2,
                "kd2": kd2, "mk": mk, "qh": qh, "spl": spl, "ra": ra, "rf": rf, "wc": wc, "own0": own0, "sw": sw, "mh": mh,
                "fsnow": fsnow}


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{cause id: [steps where its predicate holds]} for one episode's observations (index = control step)."""
    tr = Tracker()
    out = {cid: [] for cid, _k, _p in CAUSES}
    for o in observations:
        for cid in tr.step(o):
            out[cid].append(tr.t)
    return out


def feature_word(f: dict) -> str:
    """The probe word: the step's features as the C probe prints them (P9 port check)."""
    if not f:
        return ""
    bits = 0
    for i, w in enumerate(range(1, 10)):
        bits |= (f["hn"][w] << i) | (f["kn"][w] << (9 + i)) | (f["fi"][w] << (18 + i)) | (f["dry"][w] << (27 + i)) \
            | (f["bu"][w] << (36 + i))
    bits |= (f["air"] << 45) | (f["run"] << 46) | (f["react"] << 47) | (f["mk"] << 48) | (f["qh"] << 49) | (f["spl"] << 50) \
        | (f["ra"] << 51) | (f["rf"] << 52) | (f["sw"] << 53) | (f["fsnow"] << 61)
    for i, w in enumerate(range(3, 10)):
        bits |= f["mh"][w] << (54 + i)
    h = -1 if f["hmin2"] >= FAR else int(f["hmin2"])
    k = int(f["kd2"]) if f["kd2"] >= 0 else -1
    return "%x:%d:%d:%x:%d" % (bits, h, k, f["own0"], f["wc"])


# ---------------------------------------------------------------- the channel
def chan(obs: Mapping[str, Any]) -> list:
    return list((obs.get("extra") or {}).get("ufa_chan") or [])


BY_NUM = {n: cid for cid, n in NUM.items()}


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {cid: [] for cid, _k, _p in CAUSES}
    for t, o in enumerate(observations):
        for n in chan(o):
            out[BY_NUM[int(n)]].append(t)
    return out


# ---------------------------------------------------------------- ufa.bugs registration (gate AA9, oracle AA9_CHAN)
_CACHE: dict = {}


def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def _obs(s):
        key = id(s)
        if key not in _CACHE:
            _CACHE.clear()
            obs = [s.obs(t) for t in range(len(s))]
            _CACHE[key] = (gate_steps(obs), oracle_steps(obs))
        return _CACHE[key]

    def gate_aa9(s, P, cfg):
        return sorted(_obs(s)[0][cfg["id"]])

    def oracle_aa9(s, P, cfg):
        return [Firing(step=t, time=s.time(t), body=AGENT, check="aa9_chan", detail={"id": cfg["id"], "n": NUM[cfg["id"]]})
                for t in _obs(s)[1][cfg["id"]]]

    try:
        register_gate("AA9", gate_aa9, replace=True)
        register_oracle("AA9_CHAN", oracle_aa9, replace=True)
    except TypeError:
        register_gate("AA9", gate_aa9)
        register_oracle("AA9_CHAN", oracle_aa9)


_register()
