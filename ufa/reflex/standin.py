"""The STAND IN environment for the R-1 dry run. NOT A GAME. NEVER A RESULT.

It is explorer D's toy range (``ufa/reflex_explore/D/toy_range.py``, ``ToyRange``), an adapter
that speaks the UFA contract: one enemy at a time crossing the view at a steady angular speed, a
gun and a knife, ``next_weapon`` jamming the gun for ``switch_steps`` steps, shots that leave on
the first tick along the start of step view. R-1 puts it behind the REAL human-like layer 1.1 and
the REAL aim helpers exactly as it puts a game, so the dry run exercises every line of the
harness except the adapter launch of a real game.

Everything the dry run writes is labelled ``STAND-IN, NOT A RESULT`` in its manifest, its unit
records and its analysis, and its seeds come from a band no game uses (``r1_plan.DRYRUN_BASE``).
"""
from __future__ import annotations

from typing import Any

from ..reflex_explore.D.toy_range import DEFAULTS, ToyRange
from . import aim_v2

NAME = "_r1_standin"
LABEL = "STAND-IN, NOT A RESULT"
#: the stand in's own declared target box (ToyRange DEFAULTS half_w 0.25 m, half_h 0.85 m), so the
#: range trigger body can be exercised. Not a game's hit box.
aim_v2.HITBOX.setdefault(NAME, {"half_w": float(DEFAULTS["half_w"]), "half_h": float(DEFAULTS["half_h"]),
                                "verified": True, "source": "ufa/reflex_explore/D/toy_range.py DEFAULTS (stand in)"})


class StandIn(ToyRange):
    name = NAME
    engine = "python-toy (stand in for the R-1 dry run)"

    def __init__(self, **config: Any) -> None:
        super().__init__(**{"gap_steps": 4, **config})

    def capabilities(self) -> dict[str, Any]:
        c = super().capabilities()
        c["standin"] = LABEL
        return c
