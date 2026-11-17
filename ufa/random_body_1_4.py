"""The contract 1.4 random body (ruling 3 of 2026-11-17).

The ten 1.3 draws come from ``ufa.coach.coach.RandomBody`` unchanged (one generator, field order),
so a 1.3 random baseline reproduces by seed. Zoom and drop come from a SEPARATE generator seeded from
the same seed, each pressed with probability 0.5, the same per step press probability as every other
two way button of ``Action.random`` (``rng.randrange(2)``).
"""
from __future__ import annotations

import random
from typing import Any, Mapping

from .contract_1_4 import NEW_ACTION_FIELDS, Action14

STREAM_TAG = "ufa-contract-1.4-random-new-fields"


def new_fields_rng(seed: int) -> random.Random:
    return random.Random(f"{STREAM_TAG}:{int(seed)}")


class RandomBody14:
    name = "random_1_4"

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0) -> None:
        from .coach.coach import RandomBody
        self.base = RandomBody(caps, seed)
        self.reset(seed)

    def reset(self, seed: int | None = None) -> None:
        self.base.reset(seed)
        self.seed = self.base.seed
        self.rng_new = new_fields_rng(self.seed)

    def __call__(self, obs: Mapping[str, Any] | None) -> Action14:
        a = self.base(obs)
        extra = {k: self.rng_new.randrange(n) for k, n in NEW_ACTION_FIELDS.items()}
        return Action14.from_action_1_3(a, **extra)
