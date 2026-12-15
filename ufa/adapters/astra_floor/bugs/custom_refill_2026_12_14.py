"""Astra Floor (uid R15350) AF9 REFILL gates, 2026-12-14 (refill brief BRIEF-NEWCAUSES-2026-12-14, design
bugs-work/refill1214/DESIGN-AF9-RF-2026-12-14.md). New file; custom_2026_12_09.py stays as frozen at bugs-astra_floor-freeze2.

Gate type AF9RF (cfg ``pred``): the steps at which the refill predicate ``pred`` holds on the FROZEN AF9 tracker's features
(custom_2026_12_09.Tracker, imported unchanged; same feature cache). Each predicate is a line by line port of its cause block in
lib/game.ts (make_armed_set_refill_2026_12_14.py). The oracle is the frozen AF9_BIT.

Standard library only.
"""
from __future__ import annotations

from ufa.bugs import register_gate
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

from . import custom_2026_12_09 as AF9

V3 = AF9.V3            # 0.16, own speed 3 m/s over one control step
SP2 = 0.0711           # 2 m/s, the frozen constant AF9.SP2


def cross_ge(x, F, c):
    """own step across the line to the target (t-1 positions) squared >= c, no square root:
    4 d2 v2 - (d2 + v2 - dn2)^2 >= 4 d2 c (same operation order as the JS block)"""
    a = x["d2"] + F["v2"] - x["dn2"]
    return 4.0 * x["d2"] * F["v2"] - a * a >= 4.0 * x["d2"] * c


RF = {
    "RF-R01": lambda F: AF9.kill_any(F, lambda k: k["d2"] >= 100.0 and cross_ge(k, F, 0.16)),
    "RF-R02": lambda F: AF9.kill_any(F, lambda k: k["d2"] >= 225.0 and cross_ge(k, F, 0.0711)),
    "RF-R03": lambda F: F["v2"] >= V3 and AF9.burst(F, 2, 3) and AF9.hit_any(F, lambda h: h["d2"] >= 100.0),
    "RF-R04": lambda F: (F["air"] or F["pair"]) and AF9.burst(F, 2, 3) and AF9.hit_any(F, lambda h: h["d2"] >= 100.0),
    "RF-R05": lambda F: F["v2"] >= V3 and AF9.burst(F, 3, 5) and AF9.hit_any(F, lambda h: h["d2"] >= 100.0),
    "RF-R06": lambda F: F["v2"] >= V3 and AF9.kill_any(F, lambda k: k["d2"] >= 225.0 and AF9.fast_kill(k, F, 5)),
    "RF-P01": lambda F: len(F["kills"]) > 0 and F["reserve"] == 0,
    "RF-P02": lambda F: F["wave"] >= 2 and bool(F["dmg"]),
    "RF-P03": lambda F: bool(F["empty_done"]) and F["reserve"] <= 12,
}


def gate_af9rf(s: Stream, P: Params, cfg: dict) -> list[int]:
    pred = RF[str(cfg["pred"])]
    return [t for t, F in enumerate(AF9._features(s)) if F is not None and pred(F)]


register_gate("AF9RF", gate_af9rf, replace=True)

REFILL_PATCHED = "D:/fps-slr/bugs-2026-12/astra_floor/refill-2026-12-14/patched"


def memguard() -> None:
    """Launch preflight: remove a stale vinext dev lock in the REFILL patched mirror only (never the hook-only copy)."""
    from pathlib import Path
    lock = Path(REFILL_PATCHED) / ".vinext" / "dev" / "lock.json"
    if lock.is_file():
        lock.unlink()
