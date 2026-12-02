"""ET: Legacy per-game gates and oracles, bug phase 2026-12-03 (bugs-et_legacy). Standard library only.

Everything here reads the canonical observation of the CLEAN hook (the stream CORE records), never an observation addition and never the armed list.
Gates are evaluated on the saved clean streams for class confirmation. Where the game side guard reads a quantity the stream does not carry (the target's
velocity), the gate uses the stream's displacement of the target over the step as the proxy, and says so in the results.

  ET_HIT_PERP    gate    the agent's own hit on a hostile whose speed across the agent's horizontal view direction is at least ``min_perp`` (default dmg.perp_min).
  ET_DMG_RANGE   oracle  a damage_dealt event of the agent's MP40 whose per hit amount is not a legal MP40 amount:
                         legal = at most dmg.mp40_body, or between dmg.head_min and dmg.head_max. Hits beyond dmg.falloff_start are skipped.
"""
from __future__ import annotations

import math
from typing import Any

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.gates import register_gate
from ufa.bugs.stream import Stream, dist, num


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _perp(s: Stream, t: int, target: Any) -> float | None:
    """Speed of ``target`` across the agent's horizontal view direction, from the target's displacement over step t (units per game second)."""
    if t <= 0:
        return None
    a1, a0 = s.actor(t, target), s.actor(t - 1, target)
    if not a1 or not a0:
        return None
    p1, p0 = a1.get("pos"), a0.get("pos")
    dt = s.time(t) - s.time(t - 1)
    if not p1 or not p0 or dt <= 0:
        return None
    vx, vy = (p1[0] - p0[0]) / dt, (p1[1] - p0[1]) / dt
    yaw = math.radians(num(s.me(t).get("yaw_deg")) or 0.0)
    fx, fy = math.cos(yaw), math.sin(yaw)
    return abs(-fy * vx + fx * vy)


def _agent_hits(s: Stream, t: int) -> list[dict[str, Any]]:
    return [e for e in s.events(t, "damage_dealt", source="self") if (e.get("detail") or {}).get("kind") == "enemy"]


def gate_hit_perp(s: Stream, P, cfg: dict) -> list[int]:
    lo = float(cfg.get("min_perp") or P.need("dmg.perp_min"))
    out = []
    for t in range(1, len(s)):
        for e in _agent_hits(s, t):
            v = _perp(s, t, e.get("target"))
            if v is not None and v >= lo:
                out.append(t)
                break
    return out


def oracle_dmg_range(s: Stream, P, cfg: dict) -> list[Firing]:
    body_max = float(P.need("dmg.mp40_body")); hmin = float(P.need("dmg.head_min")); hmax = float(P.need("dmg.head_max"))
    far = float(P.need("dmg.falloff_start"))
    out = []
    for t in range(1, len(s)):
        if s.weapon_at_start(t) != "mp40":
            continue
        hits = _agent_hits(s, t)
        if not hits:
            continue
        nhit = sum(float(e.get("amount") or 0) for e in s.events(t, "hit", source="self")) or float(len(hits))
        tot = sum(float(e.get("amount") or 0) for e in hits)
        per = tot / max(nhit, 1.0)
        far_hit = False
        me = s.pos(t)
        for e in hits:
            a = s.actor(t, e.get("target"))
            if a and me is not None and a.get("pos") and dist(me, a["pos"]) > far:
                far_hit = True
        if far_hit:
            continue
        if per <= body_max + 1e-6 or (hmin - 1e-6 <= per <= hmax + 1e-6):
            continue
        out.append(_f(s, t, AGENT, "damage_amount", per_hit=per, hits=nhit, total=tot))
    return out


def _life_ok(s: Stream, t: int) -> bool:
    return s.alive(t - 1) and s.alive(t)


def gate_amm_cab(s: Stream, P, cfg: dict) -> list[int]:
    """The agent's reserve ammunition of the same weapon rises on a step with no respawn, pickup or round event: a cabinet resupply."""
    out = []
    for t in range(1, len(s)):
        if not _life_ok(s, t) or s.events(t, ("respawn", "pickup", "round_start", "death")):
            continue
        a, b = s.me(t - 1), s.me(t)
        if a.get("weapon") != b.get("weapon"):
            continue
        r0, r1 = num(a.get("ammo_reserve")), num(b.get("ammo_reserve"))
        if r0 is not None and r1 is not None and r1 > r0:
            out.append(t)
    return out


def gate_hit_far(s: Stream, P, cfg: dict) -> list[int]:
    lo = float(cfg.get("min_dist") or P.need("rp.far_dist"))
    out = []
    for t in range(1, len(s)):
        me = s.pos(t)
        for e in _agent_hits(s, t):
            a = s.actor(t, e.get("target"))
            if a and me is not None and a.get("pos") and dist(me, a["pos"]) >= lo:
                out.append(t); break
    return out


def gate_kill2(s: Stream, P, cfg: dict) -> list[int]:
    """The agent's kill whose previous agent kill was at most ``window_s`` plus one control step earlier (pilot rule R-a)."""
    win = float(cfg.get("window_s") or P.need("rp.kill_window_s")) + 1.0 / 7.5
    last = None
    out = []
    for t in range(1, len(s)):
        if s.events(t, "kill", source="self"):
            if last is not None and s.time(t) - s.time(last) <= win + 1e-9:
                out.append(t)
            last = t
    return out


def oracle_amm_gain(s: Stream, P, cfg: dict) -> list[Firing]:
    cap = float(P.need("weapons.mp40.clip_per_cabinet_touch"))
    out = []
    for t in range(1, len(s)):
        if not _life_ok(s, t) or s.events(t, ("respawn", "pickup", "round_start", "death")):
            continue
        a, b = s.me(t - 1), s.me(t)
        if a.get("weapon") != b.get("weapon"):
            continue
        r0, r1 = num(a.get("ammo_reserve")), num(b.get("ammo_reserve"))
        if r0 is not None and r1 is not None and r1 - r0 > cap + 1e-9:
            out.append(_f(s, t, AGENT, "reserve_gain", before=r0, after=r1, per_touch=cap))
    return out


def oracle_kill_hp(s: Stream, P, cfg: dict) -> list[Firing]:
    mx = float(P.need("regen.lo_per_tick"))
    out = []
    for t in range(1, len(s)):
        if not _life_ok(s, t) or not s.events(t, "kill", source="self") or s.events(t, ("respawn", "pickup", "round_start")):
            continue
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is not None and h1 is not None and h1 - h0 > mx + 1e-9:
            out.append(_f(s, t, AGENT, "kill_heal", before=h0, after=h1, max_regen=mx))
    return out


register_gate("ET_HIT_PERP", gate_hit_perp)
register_gate("ET_AMM_CAB", gate_amm_cab)
register_gate("ET_HIT_FAR", gate_hit_far)
register_gate("ET_KILL2", gate_kill2)
register_oracle("ET_AMM_GAIN", oracle_amm_gain)
register_oracle("ET_KILL_HP", oracle_kill_hp)
register_oracle("ET_DMG_RANGE", oracle_dmg_range)
