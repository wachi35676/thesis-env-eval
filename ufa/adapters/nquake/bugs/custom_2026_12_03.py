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
