"""``UfaEnv14``: the contract 1.4 action space over the unchanged ``UfaEnv`` (ufa/env.py is pinned).

Action space ``Discrete(N_ACTIONS_1_4)`` (38400). Index ``i`` decodes with ``Action14.decode``: the
two most significant digits are zoom and drop, so ``i < 9600`` is exactly the 1.3 action ``i`` with
zoom and drop at 0. The adapter is wrapped in ``C14Adapter``, which carries zoom and drop to the game
adapter (or zeroes and counts a press the game does not declare) and hands ``UfaEnv`` only the
STRIPPED 1.3 observation (ruling 2): the policy vector (``vectorise``, OBS_DIM 88 unchanged), the aim
macro, the reward and ``info["obs"]`` (what the coach reads) never see a 1.4 field. The full
observation is ``info["obs_1_4"]``.

Extra info keys: ``action_1_4`` (the policy's 1.4 action as a dict), ``unsupported_fields`` (fields
zeroed on this step), ``delivered_1_4`` (zoom and drop as the adapter received them),
``zeroed_counts`` and ``pressed_counts`` (this episode, per field), ``obs_1_4``.
"""
from __future__ import annotations

from typing import Any

import gymnasium as gym

from .contract import Action
from .contract_1_4 import N_ACTIONS_1_4, Action14, as_action_1_4
from .contract_1_4_runtime import C14Adapter
from .env import UfaEnv


class UfaEnv14(UfaEnv):
    def __init__(self, adapter: Any, **kw: Any) -> None:
        shim = adapter if isinstance(adapter, C14Adapter) else C14Adapter(adapter)
        super().__init__(shim, **kw)
        self.c14 = shim
        self.action_space = gym.spaces.Discrete(N_ACTIONS_1_4)

    def reset(self, *, seed: int | None = None, options: dict[str, Any] | None = None):
        v, info = super().reset(seed=seed, options=options)
        info["obs_1_4"] = self.c14.last_full
        return v, info

    def step(self, action: int | Action | Action14):
        a14 = as_action_1_4(action)
        self.c14.set_pending(a14.zoom, a14.drop)
        v, r, term, trunc, info = super().step(a14.to_action_1_3())
        info["action_1_4"] = a14.to_dict()
        info["unsupported_fields"] = list(self.c14.last_zeroed)
        info["delivered_1_4"] = dict(self.c14.last_delivered)
        info["zeroed_counts"] = dict(self.c14.zeroed)
        info["pressed_counts"] = dict(self.c14.pressed)
        info["obs_1_4"] = self.c14.last_full
        return v, r, term, trunc, info
