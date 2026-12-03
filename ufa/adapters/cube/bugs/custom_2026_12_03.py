"""Cube (2005) gates and oracles for the bug round of 2026-12-03 (bug worker, Sonnet). New file, the November custom.py is untouched.

Everything reads the authoritative observation of the CLEAN hook only (no hook addition): pickup events carry detail.item_type and detail.ent,
hit/damage_dealt/kill events carry the target actor id and an amount, self.weapon, extra.ammo_all, extra.armourtype, extra.frags,
extra.numkilled, extra.onfloor.

Gates
  CU_PICK     own pickup events with detail.item_type in cfg ``types``. cfg ``min_count``, ``window_s``, ``same_life`` as the shared event gates.
  CU_HITX     the shared DMG (cfg event damage_dealt) or KIL (cfg ``kill`` true) gate with two extra placement filters read from the observation:
              ``airborne`` True (extra.onfloor false at the start AND the end of the step) and ``max_hp`` (self.hp at the start of the step at or below).
              All shared filters (weapons, min_dist, max_dist, min_count, window_s, same_life) work as in gates.py.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _agent_event_steps, _count_passes
from ufa.bugs.stream import Stream, num

_SHARED = ("weapons", "min_dist", "max_dist", "min_self_speed", "crouched")


def _item(e: dict) -> int | None:
    d = e.get("detail")
    return int(d["item_type"]) if isinstance(d, dict) and d.get("item_type") is not None else None


def gate_pick(s: Stream, P, cfg: dict) -> list[int]:
    types = {int(x) for x in cfg["types"]}
    hits = [t for t in range(1, len(s)) for e in s.events(t, "pickup", source=AGENT) if _item(e) in types]
    return _count_passes(s, hits, cfg)


def gate_hitx(s: Stream, P, cfg: dict) -> list[int]:
    base = {k: v for k, v in cfg.items() if k in _SHARED}
    kill = bool(cfg.get("kill"))
    steps = _agent_event_steps(s, "kill" if kill else "damage_dealt", base, need_live_target=not kill)
    keep = []
    for t in steps:
        if cfg.get("airborne"):
            if s.extra(t - 1, "onfloor") is not False or s.extra(t, "onfloor") is not False:
                continue
        if cfg.get("max_hp") is not None:
            h = num(s.me(t - 1).get("hp"))
            if h is None or h > float(cfg["max_hp"]):
                continue
        keep.append(t)
    keep = sorted(set(keep))
    sub = {k: v for k, v in cfg.items() if k in ("min_count", "window_s", "same_life")}
    return _count_passes(s, keep, sub)


register_gate("CU_PICK", gate_pick, replace=True)
register_gate("CU_HITX", gate_hitx, replace=True)
