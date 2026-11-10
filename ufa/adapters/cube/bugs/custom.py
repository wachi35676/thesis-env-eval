"""Cube custom oracle for the rollout of 2026-11-08 (team C).

``CU_KIL`` keeps the shared ``KIL`` oracle's firings except on steps where some other body also
killed a monster. The shipped game sets the agent's frags to ``numkilled`` (monster.cpp
``monsterpain``, a shipped defect recorded as C14 in INJECTION.md), so a monster killed by another
monster in the same step also moves the agent's frag counter. Skipping those steps only removes
firings, it never adds one.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.oracles import evaluate_oracle


def oracle_kil(s, P, cfg: dict) -> list[Firing]:
    out = []
    for f in evaluate_oracle({**cfg, "type": "KIL"}, s, P):
        if any(e.get("source") != AGENT for e in s.events(f.step, "kill")):
            continue
        out.append(f)
    return out


register_oracle("CU_KIL", oracle_kil, replace=True)
