"""ET: Legacy MP40 rows, gate version 2 (trigger adjustment A4, 2026-12-07 night, bugs-et_legacy). Standard library only.

Why: the life index of custom_20261207.ctx changes only at a respawn or round_start event. A gib death can go to limbo and respawn
inside one control step (g_active.c:1611, 1820-1836; label audit 3), so no respawn event is seen and the MP40 shot count and the
"reserve empty at spawn" flag carry over into the new body. The new body spawns with a full clip (bg_classes.c:75), so round 31 of
the old count could pass with no reserve gain and no reload: the gate would be wider than the enforced chain. Seen on DEV in 3 of
219 own deaths (coach g505126 e2 step 567, random g505129 e0 step 613, random g475145 e1 step 75).

Fix (narrowing only): after an own death event in a life, the prefixes SR0, S30 and S60 fail for the rest of that life index (the
next respawn or round_start starts a new life as before). Mirrored in the C tracker by clearing ufa_b.sr0 on a step with an own
death event. Every other reading is custom_20261207.ctx and row_passes, unchanged (that file and design_20261207.py are not edited).
"""
from __future__ import annotations

from ufa.bugs.gates import register_gate
from ufa.bugs.stream import Stream

from ufa.adapters.et_legacy.bugs import custom_20261207 as C
from ufa.adapters.et_legacy.bugs.design_20261207 import BY_ID

_DL: dict[int, tuple[int, list]] = {}


def died_in_life(s: Stream) -> list[bool]:
    key = id(s)
    v = _DL.get(key)
    if v is not None and v[0] == len(s):
        return v[1]
    c = C.ctx(s)
    n = len(s); dl = [False] * n
    for t in range(1, n):
        dl[t] = (dl[t - 1] if c["life"][t - 1] == c["life"][t] else False) or bool(c["st"][t].get("death"))
    _DL.clear(); _DL[key] = (n, dl)
    return dl


def row_passes2(s: Stream, c: dict, dl: list, row: dict, t: int) -> bool:
    if dl[t] and any(p in ("SR0", "S30", "S60") for p in row["pre"]):
        return False
    return C.row_passes(s, c, row, t)


def gate_etm2(s: Stream, P, cfg: dict) -> list[int]:
    """As custom_20261207.gate_etm (cfg id and optional part prefix or rlink), with the A4 death rule."""
    row = BY_ID[cfg["id"]]
    part = cfg.get("part")
    if part == "prefix":
        row = dict(row, ev="ANY", cond={})
    elif part == "rlink":
        row = dict(row, pre=[])
    c = C.ctx(s); dl = died_in_life(s)
    return [t for t in range(1, len(s)) if row_passes2(s, c, dl, row, t)]


register_gate("ETM_GATE2", gate_etm2)
