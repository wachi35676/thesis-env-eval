"""Theasis (uid R00162) refill gates, 2026-12-15 (bugs-work/refill/DESIGN-REFILL-2026-12-15.md). Loaded AFTER the frozen plugin
custom_2026_12_10 (TH10), which is not changed.

Gate type THRF (cfg ``pred``): the steps of a stream at which the refill predicate ``pred`` (thrf_track.ALL) holds; ``pred``
"PFX-<id>" is the P prefix of a refill RP cause (thrf_track.PFX). An RP gate is the chain (THRF PFX-<id>, THRF <id>), same life, not
strict, which equals the full predicate (the frozen TH10 house form).
Oracle: the FROZEN type TH10_BIT (custom_2026_12_10) with bits 37 to 52: the refill block adds its causes' bits to player.energy in
the same step and the same field as the frozen block (extra.energy less the clean value 20).

Row model: a life starts at row 0 and at every restart row (observation tick 0), as in the frozen plugin. Standard library only.
"""
from __future__ import annotations

from ufa.bugs import register_gate
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

from ufa.adapters.theasis.bugs import custom_2026_12_10  # noqa: F401  (registers TH10 and TH10_BIT first)
from ufa.adapters.theasis.bugs import thrf_track as R

ALL = dict(R.ALL)
ALL.update({"PFX-" + k: v for k, v in R.PFX.items()})


def _features(s: Stream) -> list:
    f = getattr(s, "_thrf_features", None)
    if f is None:
        f = R.run_rows(s.records)
        s._thrf_features = f
    return f


def gate_thrf(s: Stream, P: Params, cfg: dict) -> list[int]:
    pred = ALL[str(cfg["pred"])]
    return [t for t, G in enumerate(_features(s)) if G is not None and pred(G)]


register_gate("THRF", gate_thrf, replace=True)
