"""Repair round r9 of Survive The Night (2026-12-08): the private marker oracle.

Every r9 cause evaluates its own (unchanged) gate inside the game at the end of each control step (the UFA9 engine block in
server/game.js, a port of the frozen Python gates proven equal offline on recorded streams) and, on a pass, raises the
count of a private pack entry named after the cause, stored beyond the pack's capacity (index INVENTORY_MAX + k). No
capacity check, pickup, sort, send or policy reads those slots. The hook lists every non empty pack slot as
extra.inventory [name, count], so the entry shows there and nowhere else.

STN_MARK9 fires at step t when the entry named cfg["id"] has a count above zero that differs from the count at t - 1.
A bump is at most one per step, so a firing is exactly a gate pass of that cause. Never edits an earlier module.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream


def _mark(s: Stream, t: int, name: str) -> float:
    inv = s.extra(t, "inventory")
    if not isinstance(inv, list):
        return 0.0
    return float(sum(x[1] for x in inv if isinstance(x, list) and len(x) == 2 and x[0] == name and isinstance(x[1], (int, float))))


def oracle_mark9(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    name = cfg["id"]
    out = []
    for t in range(1, len(s)):
        c0, c1 = _mark(s, t - 1, name), _mark(s, t, name)
        if c1 > 0 and c1 != c0:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="marker_raised", detail={"id": name, "before": c0, "after": c1}))
    return out


register_oracle("STN_MARK9", oracle_mark9, replace=True)
