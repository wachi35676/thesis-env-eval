"""nQuake gates and oracles for the bug round of 2026-12-03 (bug worker, Sonnet). New file, the November custom.py is untouched.

Gates (authoritative observation only, game time only, never the armed list):
  NQ_PICK     the agent's own ``pickup`` events whose detail (the item classname the KTX hook reports) is in cfg ``kinds``.
              cfg ``min_count`` within ``window_s`` and/or ``same_life`` as the shared event gates.
  NQ_VICTIM   events of cfg ``types`` (``damage_taken``, ``death``) whose target is the agent. cfg ``detail_has`` (substring of the
              event detail), ``min_amount`` (event amount at least this), ``min_count``, ``window_s``, ``same_life``.
  NQ_HEALTH_LOW  steps where the agent is alive with hp at or below cfg ``hp`` at the start of the step.
Oracles are added further down as each bug is written.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _count_passes
from ufa.bugs.stream import Stream, num


def _kind(e: dict) -> str:
    d = e.get("detail")
    return str(d) if d is not None else ""


def gate_pick(s: Stream, P, cfg: dict) -> list[int]:
    kinds = {str(k) for k in cfg["kinds"]}
    hits = []
    for t in range(1, len(s)):
        for e in s.events(t, "pickup", source=AGENT):
            if _kind(e) in kinds:
                hits.append(t)
    return _count_passes(s, hits, cfg)


def gate_victim(s: Stream, P, cfg: dict) -> list[int]:
    types = cfg.get("types") or ["damage_taken"]
    has = cfg.get("detail_has")
    mn = cfg.get("min_amount")
    hits = []
    for t in range(1, len(s)):
        for e in s.events(t, types, target=AGENT):
            if has is not None and str(has) not in _kind(e):
                continue
            a = num(e.get("amount"))
            if mn is not None and (a is None or a < float(mn)):
                continue
            hits.append(t)
    return _count_passes(s, hits, cfg)


def gate_health_low(s: Stream, P, cfg: dict) -> list[int]:
    hp = float(cfg["hp"])
    out = []
    for t in range(1, len(s)):
        h = num(s.me(t - 1).get("hp"))
        if s.alive(t - 1) and h is not None and h <= hp:
            out.append(t)
    return out


def _move_parts(s: Stream, t: int):
    """(forward, side, speed) of the agent's velocity at the observation of step t, forward and side taken against its own view yaw."""
    import math
    me = s.me(t)
    v = me.get("vel")
    y = num(me.get("yaw_deg"))
    if not (isinstance(v, (list, tuple)) and len(v) == 3) or y is None:
        return None
    vx, vy = float(v[0]), float(v[1])
    r = math.radians(y)
    fwd = vx * math.cos(r) + vy * math.sin(r)
    side = vx * math.sin(r) - vy * math.cos(r)
    return fwd, side, math.hypot(vx, vy)


def gate_hit_move(s: Stream, P, cfg: dict) -> list[int]:
    """Agent shotgun-class hits (shared DMG filters ``weapons``, ``min_dist``, ``max_dist``) with a movement condition read from the
    state at the START of the step (the previous observation): ``min_side`` (absolute sideways speed against the view, units per second at
    least), ``max_fwd`` (forward speed at most, negative means moving backwards), ``air`` (True: not on the ground).
    cfg ``min_count`` within ``window_s`` and/or ``same_life`` as the shared event gates."""
    from ufa.bugs.gates import _agent_event_steps
    base = {k: v for k, v in cfg.items() if k in ("weapons", "min_dist", "max_dist", "min_count", "window_s", "same_life")}
    base.pop("min_count", None); base.pop("window_s", None); base.pop("same_life", None)
    steps = _agent_event_steps(s, "damage_dealt", base, need_live_target=True)
    keep = []
    for t in steps:
        mp = _move_parts(s, t - 1)
        if mp is None:
            continue
        fwd, side, sp = mp
        if cfg.get("min_side") is not None and abs(side) < float(cfg["min_side"]):
            continue
        if cfg.get("max_fwd") is not None and fwd > float(cfg["max_fwd"]):
            continue
        if cfg.get("air") is not None and bool(s.extra(t - 1, "on_ground")) == bool(cfg["air"]):
            continue
        keep.append(t)
    return _count_passes(s, keep, cfg)


register_gate("NQ_HIT_MOVE", gate_hit_move)
register_gate("NQ_PICK", gate_pick)
register_gate("NQ_VICTIM", gate_victim)
register_gate("NQ_HEALTH_LOW", gate_health_low)


# ================================================================== oracles

import re as _re

_TAKE = _re.compile(r"take=(-?\d+)")
_SAVE = _re.compile(r"save=(-?\d+)")


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def oracle_dmg_add(s: Stream, P, cfg: dict) -> list[Firing]:
    """An agent shotgun hit (detail deathtype ``sg``) whose amount is cfg ``add`` above a legal shotgun amount (params weapons.shotgun.damage, each
    legal value is the 4 per pellet times the pellets that hit). Legal amounts are never flagged, the amounts one add above them are never legal."""
    add = float(cfg["add"])
    legal = [float(v) for v in P.weapon("shotgun").get("damage")]
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "damage_dealt", source=AGENT):
            d = str(e.get("detail") or "").split(":")
            if len(d) < 2 or d[1] != "sg":
                continue
            a = num(e.get("amount"))
            if a is None or a in legal:
                continue
            if (a - add) in legal:
                out.append(_f(s, t, "dmg_add", amount=a, add=add))
    return out


_AMMO_FIRE = {"shells": ("shotgun",), "cells": ("lightning",), "nails": ("nailgun", "super_nailgun"),
              "rockets": ("rocket_launcher", "grenade_launcher")}


def oracle_rise(s: Stream, P, cfg: dict) -> list[Firing]:
    """The agent's own value of cfg ``channel`` is cfg ``k`` above what the step's authoritative events explain, with the agent alive at both ends of
    the step, no pickup, respawn or death in the step. hp: previous minus the take of every damage_taken. armor: previous minus the save of every
    damage_taken. frags: previous plus the agent's kills. shells: previous minus the agent's shotgun shots. cells, nails, rockets: previous, and the
    step is skipped when the agent fired a weapon that spends that ammunition."""
    ch = str(cfg["channel"])
    k = float(cfg["k"])
    out = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        evs = s.obs(t).get("events") or []
        if any(isinstance(e, dict) and (e.get("type") in ("respawn", "death") or (e.get("type") == "pickup" and e.get("source") == AGENT)) for e in evs):
            continue
        if ch == "hp":
            a, b = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
            exp = None if a is None else a - sum(int(_TAKE.search(str(e.get("detail"))).group(1)) for e in s.events(t, "damage_taken", target=AGENT)
                                                  if _TAKE.search(str(e.get("detail"))))
        elif ch == "armor":
            a, b = num(s.me(t - 1).get("armor")), num(s.me(t).get("armor"))
            exp = None if a is None else a - sum(int(_SAVE.search(str(e.get("detail"))).group(1)) for e in s.events(t, "damage_taken", target=AGENT)
                                                  if _SAVE.search(str(e.get("detail"))))
        elif ch == "frags":
            a, b = num(s.extra(t - 1, "frags")), num(s.extra(t, "frags"))
            exp = None if a is None else a + len(s.events(t, "kill", source=AGENT))
        elif ch in _AMMO_FIRE:
            ammo0 = (s.obs(t - 1).get("extra") or {}).get("ammo") or {}
            ammo1 = (s.obs(t).get("extra") or {}).get("ammo") or {}
            a, b = num(ammo0.get(ch)), num(ammo1.get(ch))
            fired = [str(e.get("detail")) for e in s.events(t, "weapon_fired", source=AGENT)]
            if ch == "shells":
                exp = None if a is None else a - sum(1 for w in fired if w == "shotgun")
            else:
                if any(w in _AMMO_FIRE[ch] for w in fired):
                    continue
                exp = a
        else:
            raise ValueError(f"unknown channel {ch!r}")
        if a is None or b is None or exp is None:
            continue
        if abs((b - exp) - k) < 1e-6:
            out.append(_f(s, t, "rise_" + ch, channel=ch, prev=a, now=b, expected=exp, k=k))
    return out


register_oracle("NQ_DMG_ADD", oracle_dmg_add)
register_oracle("NQ_RISE", oracle_rise)

def _plain_step(s: Stream, t: int) -> bool:
    """The agent is alive at both ends of step t and the step holds no respawn, death or pickup event of the agent."""
    if not (s.alive(t - 1) and s.alive(t)):
        return False
    for e in s.obs(t).get("events") or []:
        if isinstance(e, dict) and (e.get("type") in ("respawn", "death") or (e.get("type") == "pickup" and e.get("source") == AGENT)):
            return False
    return True


def _expected_rise(s: Stream, t: int, ch: str):
    """(previous, now, expected now) of one counter channel at step t (see oracle_rise), or None when the step cannot be judged."""
    if ch == "frags":
        a, b = num(s.extra(t - 1, "frags")), num(s.extra(t, "frags"))
        exp = None if a is None else a + len(s.events(t, "kill", source=AGENT))
    else:
        ammo0 = (s.obs(t - 1).get("extra") or {}).get("ammo") or {}
        ammo1 = (s.obs(t).get("extra") or {}).get("ammo") or {}
        a, b = num(ammo0.get(ch)), num(ammo1.get(ch))
        fired = [str(e.get("detail")) for e in s.events(t, "weapon_fired", source=AGENT)]
        if ch == "shells":
            exp = None if a is None else a - sum(1 for w in fired if w == "shotgun")
        else:
            if any(w in _AMMO_FIRE[ch] for w in fired):
                return None
            exp = a
    if a is None or b is None or exp is None:
        return None
    return a, b, exp


def oracle_rise_sub(s: Stream, P, cfg: dict) -> list[Firing]:
    """As NQ_RISE but decoding: cfg ``all`` lists every amount any cause adds to the channel, and the oracle fires when the unexplained rise is the sum of a subset of
    ``all`` that contains cfg ``k``, so a second cause adding its own amount in the same step does not hide this one."""
    import itertools
    ch, k = str(cfg["channel"]), float(cfg["k"])
    allk = [float(x) for x in cfg["all"]]
    sums = set()
    for n in range(1, len(allk) + 1):
        for sub in itertools.combinations(allk, n):
            if k in sub:
                sums.add(round(sum(sub), 6))
    out = []
    for t in range(1, len(s)):
        if not _plain_step(s, t):
            continue
        r = _expected_rise(s, t, ch)
        if r is None:
            continue
        a, b, exp = r
        if round(b - exp, 6) in sums:
            out.append(_f(s, t, "rise_sub_" + ch, channel=ch, prev=a, now=b, expected=exp, k=k))
    return out


def oracle_bit(s: Stream, P, cfg: dict) -> list[Firing]:
    """The agent's items field gains cfg ``bit`` (a flag no pickup of this map grants) in a step with no pickup, respawn or death."""
    bit = int(cfg["bit"])
    out = []
    for t in range(1, len(s)):
        if not _plain_step(s, t):
            continue
        a, b = num(s.extra(t - 1, "items")), num(s.extra(t, "items"))
        if a is None or b is None:
            continue
        if (int(b) & bit) and not (int(a) & bit):
            out.append(_f(s, t, "bit_gain", bit=bit, prev=int(a), now=int(b)))
    return out


register_oracle("NQ_RISE_SUB", oracle_rise_sub)
register_oracle("NQ_BIT", oracle_bit)
