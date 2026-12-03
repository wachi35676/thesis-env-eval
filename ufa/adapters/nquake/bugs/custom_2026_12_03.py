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


register_gate("NQ_PICK", gate_pick)
register_gate("NQ_VICTIM", gate_victim)
register_gate("NQ_HEALTH_LOW", gate_health_low)
