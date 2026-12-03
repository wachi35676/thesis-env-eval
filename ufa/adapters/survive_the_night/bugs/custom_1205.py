"""Third batch of gates and oracles for Survive The Night (2026-12-03 afternoon, student ruling: a firm 5 R, 5 P and 5 RP).
Written from the game's mechanics and the old development streams (core-verify-2026-12-01, bugs-work runs), NOT from the
confirm or confirm_fresh episodes. Committed, with its hash named in state.json, BEFORE the confirm_fresh2 block runs.
Never edits custom_1203.py or custom_1203b.py."""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num, vec3
from ufa.adapters.survive_the_night.bugs import custom_1203 as base


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def gate_hit3(s: Stream, P: Params, cfg: dict) -> list[int]:
    """An own ranged hit with: leg (True), head, special, ztype, min_dist, max_dist (agent to target at the start of the step),
    me_hp_below (the agent's health at the start of the step is below this)."""
    out = []
    for t in range(1, len(s)):
        if cfg.get("me_hp_below") is not None:
            h = num(s.me(t - 1).get("hp"))
            if h is None or h >= float(cfg["me_hp_below"]):
                continue
        for e in base._own_hits(s, t):
            d = e.get("detail") or {}
            if d.get("melee") or d.get("fire"):
                continue
            if cfg.get("leg") is not None and bool(d.get("leg")) != bool(cfg["leg"]):
                continue
            if cfg.get("head") is not None and bool(d.get("headshot")) != bool(cfg["head"]):
                continue
            if cfg.get("special") and not base._special(e):
                continue
            if cfg.get("ztype") is not None and d.get("ztype") != cfg["ztype"]:
                continue
            if "min_dist" in cfg or "max_dist" in cfg:
                dd = base._hit_dist(s, t, e)
                if dd is None or dd < float(cfg.get("min_dist", 0)) or dd > float(cfg.get("max_dist", 1e9)):
                    continue
            out.append(t)
            break
    return out


def gate_ereload(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The nth reload of the life that starts with the magazine at 0 (extra.reloading rises, ammo_mag was 0 at the end of
    the step before, reserve above 0). Passes at every step from that reload on in the life."""
    need = int(cfg.get("nth", 1))
    out, n, last = [], 0, None
    for t in range(1, len(s)):
        life = s.life_id(t)
        if life != last:
            n, last = 0, life
        if s.extra(t, "reloading") and not s.extra(t - 1, "reloading"):
            m0, res = s.me(t - 1).get("ammo_mag"), s.me(t - 1).get("ammo_reserve")
            if m0 == 0 and isinstance(res, (int, float)) and res > 0:
                n += 1
        if n >= need:
            out.append(t)
    return out


def gate_pickup(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent picks something up (a pickup event on the step)."""
    return [t for t in range(1, len(s)) if s.events(t, "pickup") and not base._restart(s, t)]


register_gate("STN_HIT3", gate_hit3, replace=True)
register_gate("STN_EREL", gate_ereload, replace=True)
register_gate("STN_PICKUP", gate_pickup, replace=True)


def oracle_overkill(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """An own ranged hit that is the only hit on its target this step, after which the target (still alive) has lost more than
    1.6 times the amount the hit reports plus one."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t):
            continue
        hits = base._own_hits(s, t)
        for e in hits:
            d = e.get("detail") or {}
            if d.get("fire") or d.get("melee") or sum(1 for x in hits if x.get("target") == e.get("target")) != 1:
                continue
            a0, a1 = s.actor(t - 1, e.get("target")), s.actor(t, e.get("target"))
            h0, h1 = (num(a0.get("hp")) if a0 else None), (num(a1.get("hp")) if a1 else None)
            amt = num(e.get("amount"))
            if None in (h0, h1, amt) or h1 <= 0 or amt <= 0:
                continue
            if h0 - h1 > 1.6 * amt + 1.0:
                out.append(_f(s, t, "target_lost_too_much", target=e.get("target"), amount=amt, lost=round(h0 - h1, 2)))
    return out


def oracle_hpmax(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The agent's maximum health changed (dir 'down' or 'up') while alive at both ends, in one life, no restart."""
    up = cfg.get("dir", "down") == "up"
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not (s.alive(t - 1) and s.alive(t)) or s.life_id(t - 1) != s.life_id(t):
            continue
        m0, m1 = num(s.me(t - 1).get("hp_max")), num(s.me(t).get("hp_max"))
        if m0 is None or m1 is None:
            continue
        if (up and m1 > m0 + 0.5) or (not up and m1 < m0 - 0.5):
            out.append(_f(s, t, "max_health_changed", before=m0, after=m1))
    return out


def oracle_vlift(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The agent's height rose by more than 2 m in one control step (a jump is about 1 m), alive at both ends, no restart."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not (s.alive(t - 1) and s.alive(t)):
            continue
        p0, p1 = s.pos(t - 1), s.pos(t)
        if p0 is not None and p1 is not None and p1[2] - p0[2] > 2.0:
            out.append(_f(s, t, "lifted_off", metres=round(p1[2] - p0[2], 2)))
    return out


register_oracle("STN_OVERKILL", oracle_overkill, replace=True)
register_oracle("STN_HPMAX", oracle_hpmax, replace=True)
register_oracle("STN_VLIFT", oracle_vlift, replace=True)
