"""Red Eclipse custom gate for freeze 3 (rework, 2026-12-03). RE_LATE_KILL: the agent lands a kill (filters of the shared KIL gate) in a life after its first life
of the episode, that is after it has died and respawned at least once. Authoritative state only (the agent's own kill events and its life index from alive flags)."""
from __future__ import annotations
from ufa.bugs import register_gate
from ufa.bugs.gates import gate_kil


def gate_late_kill(s, P, cfg: dict) -> list[int]:
    return [t for t in gate_kil(s, P, cfg) if (s.life_id(t) or 0) >= 1]


register_gate("RE_LATE_KILL", gate_late_kill, replace=True)
