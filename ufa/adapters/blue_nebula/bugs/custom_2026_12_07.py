"""Blue Nebula gates and oracles, bug round of 2026-12-07 (more bugs, labels by structure). bugs-blue_nebula. Version 2 (step quantised).

Version 2 of 2026-12-07 evening replaces version 1 (kept as bugs-work/more/custom_2026_12_07.v1.py.txt) after the student ruling of
2026-12-07 night that no bug may act before its trigger: the patch is no longer wider than the gate, gate and patch evaluate the SAME facts
on the SAME step grid. One gate type BN7 and one oracle type BN7BIT. The server patch of each cause is generated from the same config by
bugs-work/more/gen_spec_more.py.

Step grid. Record t of the stream is the state at the end of control step t; every event the server processes during that step's frames
belongs to step t (the patch reads it as ufa_step_index + 1). Gate and patch both use:
  * life counters committed from steps strictly before t (the patch keeps the current step's counts pending and commits them when the
    step changes, with the same exclusions as here: a switch or an emptied reload in a step with a pickup is not counted);
  * windows in whole steps (hurt, retaliation, multikill), the reference step being the latest step strictly before t (hurt) or the
    kill steps of the agent in this episode, earlier kills of step t included (multikill);
  * positions and velocity of the end of step t-1 (the record the observation emitted; the patch reads the same floats from a snapshot
    the hook support block takes when it emits that record);
  * the agent alive at the end of step t-1 and not dead when the event happens (no self death event before it in step t).

Facts (stream side, server side):
  kill   agent kill event of a non friendly, non self body          / dodamage HIT_KILL, v the agent, m an enemy, before N_DIED
  hit    agent hit event of a non friendly body, damage > 0          / dodamage realdamage > 0, v the agent, m an enemy
  shot   weapon_fired event of the agent                             / shotevent::process after takeammo
  state  (RP prefix link only) the need counters hold before t       / the same committed counters
  sw[w]  held weapon changed to w, alive and same life, no pickup     / switchevent after weapswitch, dropped in a step with a pickup
  rel0[w] magazine of w rose from 0, same weapon, no pickup           / reloadevent with oldammo 0, dropped in a step with a pickup
  pk[w]  pickup event, w the weapon held after it                    / useevent after useitem of a WEAPON item, attr
  shot[w] weapon_fired events with w                                 / shotevent count for w
  hurt   damage_taken from a non self, non friendly source           / dodamage realdamage > 0, m the agent, v an enemy

Oracle BN7BIT: the cause's own bit in the rise of extra.frags or extra.points, decoded modulo 2**32. Clean rises: frags 0 to 2, points
-6 to 7 on 252 design episodes, so frags bits start at 2**2 and points bits at 2**4. Steps with a map or match reset are skipped.
"""
from __future__ import annotations

import math

from ufa.bugs import AGENT, Firing, register_gate, register_oracle

HIT_HEAD = 1 << 4          # game/weapons.h enum HIT_HEAD (the kill event's flags are the server's realflags)
M32 = 1 << 32
CLEAN_LOW = {"frags": 0, "points": 8}      # offset that maps the clean rise into [0, 2**low_bits)
LOW_BITS = {"frags": 2, "points": 4}
EXPLOSIVE = {"grenade", "mine", "rocket"}

_CACHE: dict[int, dict] = {}


def _tab(s):
    key = id(s)
    if key in _CACHE and _CACHE[key]["s"] is s:
        return _CACHE[key]
    n = len(s)
    life = [s.life_id(t) for t in range(n)]
    alive = [s.alive(t) for t in range(n)]
    W = [s.me(t).get("weapon") for t in range(n)]
    A = [s.me(t).get("ammo_mag") for t in range(n)]
    ev = []
    for t in range(n):
        e = {"nf": {}, "shots": [], "kills": [], "hits": [], "hurtby": set(), "pick": False, "sw": None, "rel0": None, "deaths": []}
        if t > 0:
            for i, x in enumerate(s.events(t)):
                ty = x.get("type")
                d = x.get("detail") or {}
                tk = x.get("tick")
                if ty == "weapon_fired" and x.get("source") == AGENT:
                    e["shots"].append((d.get("weapon"), tk, i))
                    e["nf"][d.get("weapon")] = e["nf"].get(d.get("weapon"), 0) + 1
                elif ty == "kill" and x.get("source") == AGENT and not d.get("friendly") and not d.get("self"):
                    e["kills"].append((x.get("target"), d.get("weapon"), int(d.get("flags") or 0), tk, i))
                elif ty == "hit" and x.get("source") == AGENT and not d.get("friendly") and not d.get("self") \
                        and (x.get("amount") or 0) > 0:
                    e["hits"].append((x.get("target"), d.get("weapon"), tk, i))
                elif ty == "damage_taken" and x.get("source") not in (None, AGENT) and not d.get("friendly") \
                        and not d.get("self") and (x.get("amount") or 0) > 0:
                    e["hurtby"].add(x.get("source"))
                elif ty == "pickup":
                    e["pick"] = True
                elif ty == "death" and x.get("target") == AGENT:
                    e["deaths"].append((tk, i))
            # a server shot (takeammo, where the patch sits) is a weapon_fired event of the weapon held at the end of step t-1 in a step
            # where that weapon's magazine drops; a weapon_fired event without a drop is a press the server did not turn into a shot
            # (a grenade cooked and then switched away, or a shot at an empty magazine). Adjustment of 2026-12-07 19:40, at most one
            # shot per step is counted.
            fired = [x for x in e["shots"] if x[0] is not None and x[0] == W[t - 1]]
            if fired and W[t] == W[t - 1] and (A[t] or 0) < (A[t - 1] or 0):
                e["shots"] = [fired[-1]]
            else:
                e["shots"] = []
            same = alive[t] and alive[t - 1] and life[t] is not None and life[t] == life[t - 1]
            if same and not e["pick"] and W[t] != W[t - 1] and W[t] is not None:
                e["sw"] = W[t]
            # reload from an empty magazine (the server's oldammo == 0, server.cpp 4717-4726): the magazine rises in step t and the
            # shots of step t had emptied what was left at the end of step t-1 (adjustment of 2026-12-08 03:20: an automatic reload
            # right after the last round inside one step is never observed at 0)
            if same and not e["pick"] and W[t] == W[t - 1] and W[t] is not None and isinstance(A[t - 1], int) and isinstance(A[t], int) and A[t] > A[t - 1] and A[t - 1] - e["nf"].get(W[t], 0) <= 0:
                e["rel0"] = W[t]
        ev.append(e)
    # cnt[t]: counters of the life alive at the end of step t-1, from its steps up to t-1 (strictly before t)
    cnt = [None] * n
    c = None
    cur = None
    for t in range(1, n):
        lp = life[t - 1]
        if lp is None:
            cur, c = None, None
        else:
            if lp != cur:
                cur = lp
                c = {"sw": {}, "shot": {}, "rel0": {}, "pk": {}, "hurt": None, "hurtby": {}}
            _count(c, ev[t - 1], W[t - 1], t - 1)
        cnt[t] = None if c is None else {"sw": dict(c["sw"]), "shot": dict(c["shot"]), "rel0": dict(c["rel0"]),
                                         "pk": dict(c["pk"]), "hurt": c["hurt"], "hurtby": dict(c["hurtby"])}
    kt = []                     # every agent kill of the episode: (step, kill)
    for t in range(n):
        for k in ev[t]["kills"]:
            kt.append((t, k))
    T = {"s": s, "n": n, "life": life, "alive": alive, "W": W, "A": A, "ev": ev, "cnt": cnt, "kt": kt}
    _CACHE.clear()
    _CACHE[key] = T
    return T


def _count(c, e, w_after, u):
    if e["sw"]:
        c["sw"][e["sw"]] = c["sw"].get(e["sw"], 0) + 1
    if e["rel0"]:
        c["rel0"][e["rel0"]] = c["rel0"].get(e["rel0"], 0) + 1
    for (w, _tk, _i) in e["shots"]:
        c["shot"][w] = c["shot"].get(w, 0) + 1
    if e["pick"]:
        c["pk"][w_after] = c["pk"].get(w_after, 0) + 1
    if e["hurtby"]:
        c["hurt"] = u
        for b in e["hurtby"]:
            c["hurtby"][b] = u


def _hdist(s, t, tgt):
    me = s.me(t).get("pos")
    a = s.actor(t, tgt)
    if not me or not a or not a.get("pos"):
        return None
    return math.hypot(me[0] - a["pos"][0], me[1] - a["pos"][1])


def _hspeed(s, t):
    v = s.me(t).get("vel")
    return math.hypot(v[0], v[1]) if v else None


def _vz(s, t):
    v = s.me(t).get("vel")
    return abs(v[2]) if v else None


def _need_ok(c, need):
    if c is None:
        return False
    for key in ("sw", "shot", "pk", "rel0"):
        for w, n in (need.get(key) or {}).items():
            if c[key].get(w, 0) < n:
                return False
    return True


def _alive_at(T, t, tick, idx, weapon):
    """Agent alive at the end of step t-1 and not dead when the event (tick, list index) happened in step t."""
    if t < 1 or not T["alive"][t - 1] or T["life"][t - 1] is None:
        return False
    for (dt, di) in T["ev"][t]["deaths"]:
        if dt is None or tick is None:
            return False
        if dt < tick or (dt == tick and (weapon in EXPLOSIVE or di < idx)):
            return False
    return True


def _common_ok(s, T, t, cfg, tgt):
    """The reflex filters shared by every terminal. tgt is the victim id or None."""
    c = T["cnt"][t]
    if c is None:
        return False
    if "hurt_steps" in cfg:
        if c["hurt"] is None or t - c["hurt"] > cfg["hurt_steps"]:
            return False
    if "retal_steps" in cfg:
        h = c["hurtby"].get(tgt)
        if h is None or t - h > cfg["retal_steps"]:
            return False
    if "far" in cfg:
        d = _hdist(s, t - 1, tgt)
        if d is None or d < cfg["far"]:
            return False
    if "speed" in cfg:
        v = _hspeed(s, t - 1)
        if v is None or v < cfg["speed"]:
            return False
    if "air" in cfg:
        v = _vz(s, t - 1)
        if v is None or v < cfg["air"]:
            return False
    return True


def gate_bn7(s, P, cfg):
    T = _tab(s)
    term = cfg["term"]
    weaps = set(cfg.get("weap") or [])
    need = cfg.get("need") or {}
    out = []
    if term == "kill":
        kt = T["kt"]
        for i, (t, k) in enumerate(kt):
            if out and out[-1] == t:
                continue
            if weaps and k[1] not in weaps:
                continue
            if not _alive_at(T, t, k[3], k[4], k[1]):
                continue
            if cfg.get("head") and not (k[2] & HIT_HEAD):
                continue
            if "mk" in cfg:
                prior = sum(1 for j in range(i) if t - kt[j][0] <= cfg["mk"]["steps"])
                if prior + 1 < cfg["mk"]["n"]:
                    continue
            if not _need_ok(T["cnt"][t], need) or not _common_ok(s, T, t, cfg, k[0]):
                continue
            out.append(t)
        return out
    for t in range(1, T["n"]):
        e = T["ev"][t]
        if term == "state":        # the P prefix of an RP chain: the committed life counters already satisfy need. The chain is written
            # {"type": "chain", "within_s": 0, ...} (adjustment of 2026-12-07 18:25): the prefix must pass at the gated step itself, so
            # the life is the one the event happened in (alive at t-1), not the life observed at the end of step t (a kill followed
            # by the agent's own death later in the same step belongs to the life it was made in, as the patch sees it)
            if T["alive"][t - 1] and _need_ok(T["cnt"][t], need):
                out.append(t)
            continue
        if term == "shot":
            if not any(w in weaps and _alive_at(T, t, tk, i, w) for (w, tk, i) in e["shots"]):
                continue
            tgt = None
        elif term == "hit":
            hs = [h for h in e["hits"] if (not weaps or h[1] in weaps) and _alive_at(T, t, h[2], h[3], h[1])]
            if not hs:
                continue
            if cfg.get("blast_first"):      # first hit step of a blast: no hit of these weapons in the three previous steps
                if any((not weaps or h[1] in weaps) for u in range(max(1, t - 3), t) for h in T["ev"][u]["hits"]):
                    continue
            if cfg.get("tgt2") and len({h[0] for h in hs}) < 2:
                continue
            ok = [h for h in hs if _common_ok(s, T, t, cfg, h[0])]
            if not ok:
                continue
            tgt = ok[0][0]
        else:
            raise ValueError(f"unknown term {term!r}")
        if not _need_ok(T["cnt"][t], need) or not _common_ok(s, T, t, cfg, tgt):
            continue
        out.append(t)
    return out


def _reset(s, t):
    if s.events(t, "round_start"):
        return True
    d0, d1 = s.extra(t - 1, "deaths"), s.extra(t, "deaths")
    if isinstance(d0, int) and isinstance(d1, int) and d1 < d0:
        return True
    r0, r1 = s.extra(t - 1, "timeremaining_s"), s.extra(t, "timeremaining_s")
    if isinstance(r0, (int, float)) and isinstance(r1, (int, float)) and r1 > r0 + 2:
        return True
    if s.extra(t, "gamestate") != s.extra(t - 1, "gamestate"):
        return True
    return False


def decode(s, t, channel):
    """The sum of bug bits in the rise of extra.<channel> at step t (an int below 2**32), or None."""
    v0, v1 = s.extra(t - 1, channel), s.extra(t, channel)
    if not isinstance(v0, int) or not isinstance(v1, int) or _reset(s, t):
        return None
    r = (v1 - v0 + CLEAN_LOW[channel]) % M32
    return r & ~((1 << LOW_BITS[channel]) - 1)


def oracle_bn7bit(s, P, cfg):
    ch = cfg["channel"]
    bit = int(cfg["bit"])
    width = int(cfg.get("width", 1))
    out = []
    for t in range(1, len(s)):
        S = decode(s, t, ch)
        if not S:
            continue
        f = (S >> bit) & ((1 << width) - 1)
        if f:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="bn7_bit",
                              detail={"channel": ch, "bit": bit, "field": f, "sum": S}))
    return out


register_gate("BN7", gate_bn7, replace=True)
register_oracle("BN7BIT", oracle_bn7bit, replace=True)
