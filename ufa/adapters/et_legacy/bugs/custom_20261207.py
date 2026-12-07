"""ET: Legacy gates and oracles of the more-bugs round, 2026-12-07 (bugs-et_legacy). Standard library only.

Every gate reads the canonical observation of the CLEAN hook (the CORE stream), never an observation addition or the armed list.
One gate type ETM_GATE (cfg {"id": <row id>}) evaluates the row of design_20261207.ROWS; one oracle type ETM_BIT (cfg {"id": ...})
decodes the row's effect channel and bit.

Stream readings (control step t, previous step t-1):
  mp40 both    self.weapon is mp40 at t-1 and at t
  HIT          a hit event (source self, kind enemy) at t, mp40 both, a weapon_fired event with detail mp40 at t; target = its target
  head         HIT with hit amount 1 and damage_dealt (enemy) in [40, 50] (an MP40 body hit is at most 18, a head hit 40 or 50
               inside 1500 units, g_combat.c 1706 to 1719)
  KILL         a kill event (source self) with detail.mod 8 (MOD_MP40); target = its target
  DEATH        a death event (target self)
  HURT         a damage_taken event with detail.kind enemy
  GAIN         alive at t-1 and t, mp40 both, ammo_reserve rises, no respawn or round_start event
  RLD          alive at t-1 and t, mp40 both, ammo_mag rises and ammo_reserve falls
  HEAL         alive at t-1 and t, hp rises by 5 or more, no pickup, respawn, round_start or kill event at t
               (medic regeneration gives at most 3 per second, g_active.c 921 to 935; a cabinet gives up to 20, g_trigger.c 771)
  dist         distance from self.pos to the target actor's pos at t
  speed        horizontal |self.vel| at t-1 AND at t
  air          extra.onground false at t-1 AND at t
  life         a life starts at the first observation or at a respawn event; SR0 = ammo_reserve 0 at the life's first observation
               (the medic spawns with an empty MP40 reserve, bg_classes.c 75); shots = mp40 weapon_fired amounts summed over the
               life's steps with mp40 both; RSP = the life began with a respawn after a death event in this episode
  windows      prevkill_s, hurt_s: an earlier step s < t with the event, time(t) - time(s) <= window
               hits [n, w], heads [n, w]: at least n qualifying steps s <= t with time(t) - time(s) <= w (t itself qualifying)
Oracle ETM_BIT: the per step change of the channel counter (D: extra.deaths, K: extra.kills), taken modulo 2^32, with the clean low
bits removed (D: bit 0, one own death per step; K: bits 0 and 1, up to three own kills per step); fires when the row's bit is set.
Steps with a round_start event, where the counter falls to exactly 0, or where it falls at all (change modulo 2^32 of 2^31 or more,
seen on clean random episodes, deaths 2 to 1) are skipped. A step adds less than 2^31 in total, so a fall cannot hide as an addition.
"""
from __future__ import annotations

import math
from typing import Any

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.gates import register_gate
from ufa.bugs.stream import Stream, dist

from ufa.adapters.et_legacy.bugs.design_20261207 import BY_ID

_CACHE: dict[int, dict] = {}


def _ev(o, typ):
    return [e for e in (o.get("events") or []) if e.get("type") == typ]


def ctx(s: Stream) -> dict:
    key = id(s)
    c = _CACHE.get(key)
    if c is not None and c["n"] == len(s):
        return c
    n = len(s)
    obs = [s.obs(t) for t in range(n)]
    me = [o.get("self") or {} for o in obs]
    ex = [o.get("extra") or {} for o in obs]
    tm = [s.time(t) for t in range(n)]
    life = [0] * n; life_start = {0: 0}; life_rsp = {0: False}; life_rsp2 = {0: False}; sr0 = {}
    died = False; ndied = 0; L = 0
    shots = [0] * n
    st = [dict() for _ in range(n)]
    for t in range(n):
        o = obs[t]
        if t > 0 and _ev(o, "round_start"):   # the patch tracker forgets everything at a new round (level.startTime): so does the gate
            died = False; ndied = 0
        if t > 0 and (_ev(o, "respawn") or _ev(o, "round_start")):
            L += 1; life_start[L] = t; life_rsp[L] = died; life_rsp2[L] = ndied >= 2
        life[t] = L
        if L not in sr0:
            sr0[L] = (me[t].get("ammo_reserve") == 0)
        if _ev(o, "death"):
            died = True; ndied += 1
    for t in range(1, n):
        o, a, b = obs[t], me[t - 1], me[t]
        d = st[t]
        both = a.get("weapon") == "mp40" and b.get("weapon") == "mp40"
        alive2 = bool(a.get("alive")) and bool(b.get("alive"))
        fired = sum(float(e.get("amount") or 0) for e in _ev(o, "weapon_fired") if e.get("source") == "self" and e.get("detail") == "mp40")
        shots[t] = (shots[t - 1] if life[t - 1] == life[t] else 0) + (int(fired) if both else 0)
        d["fire"] = both and fired > 0 and bool(b.get("alive"))
        hits = [e for e in _ev(o, "hit") if e.get("source") == "self" and (e.get("detail") or {}).get("kind") == "enemy"]
        dmg = sum(float(e.get("amount") or 0) for e in _ev(o, "damage_dealt") if e.get("source") == "self" and (e.get("detail") or {}).get("kind") == "enemy")
        alive_t = bool(b.get("alive"))   # on a death step the observation can carry another client's state: no event of it is used
        if hits and both and fired > 0 and alive_t:
            d["hit"] = hits[0].get("target")
            nh = sum(float(e.get("amount") or 0) for e in hits)
            d["head"] = (nh == 1 and 40.0 <= dmg <= 50.0)
        ks = [e for e in _ev(o, "kill") if e.get("source") == "self" and (e.get("detail") or {}).get("mod") == 8]
        if ks and alive_t:
            d["kill"] = ks[0].get("target")
            nh = sum(float(e.get("amount") or 0) for e in hits)
            d["killhead"] = (nh == 1 and 40.0 <= dmg <= 50.0 and both and fired > 0)
        d["death"] = bool([e for e in _ev(o, "death") if e.get("target") == "self"])
        d["hurt"] = bool([e for e in _ev(o, "damage_taken") if (e.get("detail") or {}).get("kind") == "enemy"])
        bad = bool(_ev(o, "respawn") or _ev(o, "round_start"))
        r0, r1, c0, c1 = a.get("ammo_reserve"), b.get("ammo_reserve"), a.get("ammo_mag"), b.get("ammo_mag")
        if alive2 and both and not bad and None not in (r0, r1, c0, c1):
            if r1 > r0:
                d["gain"] = r1
            if c1 > c0 and r1 < r0:
                d["rld"] = r1
        h0, h1 = a.get("hp"), b.get("hp")
        if alive2 and h0 is not None and h1 is not None and h1 - h0 >= 8 and not (bad or _ev(o, "pickup") or _ev(o, "kill")):
            d["heal"] = True
        v0, v1 = a.get("vel") or [0, 0, 0], b.get("vel") or [0, 0, 0]
        d["speed"] = min(math.hypot(v0[0], v0[1]), math.hypot(v1[0], v1[1]))
        d["air"] = (ex[t - 1].get("onground") is False or ex[t - 1].get("onground") == 0) and (ex[t].get("onground") is False or ex[t].get("onground") == 0)             and abs(float(v1[2] if len(v1) > 2 else 0.0)) >= 100.0   # a real jump or fall, not stair stepping (the server sees ground there)
    c = dict(n=n, tm=tm, life=life, life_rsp=life_rsp, life_rsp2=life_rsp2, sr0=sr0, shots=shots, st=st, ex=ex)
    _CACHE.clear(); _CACHE[key] = c
    return c


def _dist_to(s: Stream, t: int, target: Any) -> float | None:
    # a target killed in this step can already show its limbo or respawn position at t: use both positions at t-1 then
    killed = any(e.get("target") == target for e in _ev(s.obs(t), "kill")) and t >= 1
    u = t - 1 if killed else t
    a = s.actor(u, target)
    me = s.pos(u)
    if a is None or me is None or not a.get("pos"):
        return None
    return dist(me, a["pos"])


def _earlier(c, t, key, w):
    tm = c["tm"]
    s = t - 1
    while s >= 1 and tm[t] - tm[s] <= w + 1e-9:
        if c["st"][s].get(key) is not None and c["st"][s].get(key) is not False:   # a target id 0 counts (0 == False in Python)
            return True
        s -= 1
    return False


def _count(c, t, key, w):
    tm = c["tm"]; k = 0; s = t
    while s >= 1 and tm[t] - tm[s] <= w + 1e-9:
        if c["st"][s].get(key) is not None and c["st"][s].get(key) is not False:   # a target id 0 counts (0 == False in Python)
            k += 1
        s -= 1
    return k


def row_passes(s: Stream, c: dict, row: dict, t: int) -> bool:
    d = c["st"][t]
    ev = row["ev"]
    L = c["life"][t]
    for p in row["pre"]:
        if p == "SR0" and not c["sr0"].get(L):
            return False
        if p == "S30" and not (c["sr0"].get(L) and c["shots"][t] > 30):
            return False
        if p == "S60" and not (c["sr0"].get(L) and c["shots"][t] > 60):
            return False
        if p == "RSP" and not c["life_rsp"].get(L):
            return False
        if p == "RSP2" and not c["life_rsp2"].get(L):
            return False
        if p == "R0G":
            ok = False
            for u in range(t - 1, 0, -1):
                if c["life"][u] != L:
                    break
                if c["st"][u].get("rld") == 0:
                    ok = True; break
            if not ok:
                return False
    target = None
    if ev == "ANY":
        return True
    if ev == "HIT":
        if "hit" not in d:
            return False
        target = d["hit"]
    elif ev == "KILL":
        if "kill" not in d:
            return False
        target = d["kill"]
    elif ev == "GAIN":
        if "gain" not in d:
            return False
    elif ev == "RLD":
        if "rld" not in d:
            return False
    elif ev == "HEAL":
        if not d.get("heal"):
            return False
    elif ev == "FIRE":
        if not d.get("fire"):
            return False
    elif ev == "DEATH":
        if not d.get("death"):
            return False
    cd = row["cond"]
    if "head" in cd:
        if ev == "HIT" and not d.get("head"):
            return False
        if ev == "KILL" and not d.get("killhead"):
            return False
    if "dist_min" in cd or "dist_max" in cd:
        x = _dist_to(s, t, target)
        if x is None:
            return False
        if "dist_min" in cd and x < cd["dist_min"]:
            return False
        if "dist_max" in cd and x > cd["dist_max"]:
            return False
    if "speed_min" in cd and d.get("speed", 0.0) < cd["speed_min"]:
        return False
    if cd.get("hurt_life"):   # enemy damage taken at an earlier step of this life
        ok = False
        for u in range(t - 1, 0, -1):
            if c["life"][u] != L:
                break
            if c["st"][u].get("hurt"):
                ok = True; break
        if not ok:
            return False
    if cd.get("air") and not d.get("air"):
        return False
    if "prevkill_s" in cd and not _earlier(c, t, "kill", cd["prevkill_s"]):
        return False
    if "hurt_s" in cd and not _earlier(c, t, "hurt", cd["hurt_s"]):
        return False
    if "hits" in cd and _count(c, t, "hit", cd["hits"][1]) < cd["hits"][0]:
        return False
    if "heads" in cd and _count(c, t, "head", cd["heads"][1]) < cd["heads"][0]:
        return False
    if "res_min" in cd and not (d.get("gain") is not None and d["gain"] >= cd["res_min"]):
        return False
    if "res_after" in cd and d.get("rld") != cd["res_after"]:
        return False
    return True


def gate_etm(s: Stream, P, cfg: dict) -> list[int]:
    """cfg: id, and optional part: "prefix" (the enforced life prefix of an RP row only, its pre list) or
    "rlink" (the final reflex event only, the pre list dropped). An RP gate is written as the chain
    [prefix, rlink], same_life only for rows with S30 (the shot count resets per life); RSP is monotone
    across lives, so its chain needs no life test (the stream's life index is None on a step where the
    agent hits and dies, which would drop real passes). The chain equals the whole row on every DEV stream."""
    row = BY_ID[cfg["id"]]
    part = cfg.get("part")
    if part == "prefix":
        row = dict(row, ev="ANY", cond={})
    elif part == "rlink":
        row = dict(row, pre=[])
    c = ctx(s)
    return [t for t in range(1, len(s)) if row_passes(s, c, row, t)]


def decode(s: Stream, t: int, ch: str) -> int:
    key = "deaths" if ch == "D" else "kills"
    if s.events(t, "round_start"):
        return 0

    def trusted(u):   # the agent alive at the step boundary: on a death step and in limbo the observation can carry another
        return s.alive(u) or bool(s.events(u, "round_start"))   # client's state; a bump made on the death frame decodes at the respawn step
    if not trusted(t):
        return 0
    u = t - 1
    while u >= 0 and not trusted(u):
        u -= 1
    if u < 0:
        return 0
    a, b = s.extra(u, key), s.extra(t, key)
    if a is None or b is None:
        return 0
    if b == 0 and a != 0 and (int(a) % (1 << 32)) < (1 << 16):
        return 0   # a counter reset (small count back to 0); a bit coded counter can also wrap to exactly 0, which is decoded
    dlt = (int(b) - int(a)) % (1 << 32)
    if dlt >= (1 << 31):
        return 0   # the counter fell (seen on clean random episodes, deaths 2 -> 1): not an addition
    low = 1 if ch == "D" else 2
    return dlt >> low << low


def oracle_etm(s: Stream, P, cfg: dict) -> list[Firing]:
    row = BY_ID[cfg["id"]]
    out = []
    for t in range(1, len(s)):
        v = decode(s, t, row["ch"])
        if v and (v >> row["bit"]) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="counter_bit", detail={"ch": row["ch"], "bit": row["bit"], "delta": v}))
    return out


register_gate("ETM_GATE", gate_etm)
register_oracle("ETM_BIT", oracle_etm)
