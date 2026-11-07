"""``UfaEnv``: any UFA adapter as a gymnasium environment for the PPO reflex policy.

The only UFA module that needs gymnasium and numpy. Nothing else imports it.

Action space: ``Discrete(N_ACTIONS)`` (9600), decoded with ``Action.decode``.
``aim`` = 1 is resolved by the aim macro (``ufa.aim``) on the observation the
policy just saw: by the ``HumanLikeLayer`` when the adapter is wrapped in one,
otherwise by this env. ``info["action"]`` is the policy's action and
``info["applied_action"]`` what the adapter received.
Observation: a fixed-size float32 vector built from the canonical obs:

  self block (SELF_DIM = 16):
    pos x, y, z / pos_scale, sin yaw, cos yaw, pitch / 90, vel x, y, z / vel_scale,
    hp / hp_max, armor / 100, ammo_mag / 100, ammo_reserve / 500, alive, crouched,
    fov / 180            (unknown values are 0)
  K = 8 nearest actors (ACTOR_DIM = 9 each), nearest first, zero-padded:
    present, forward, left, up (in the player's yaw frame) / pos_scale,
    distance / pos_scale, hp / 100, alive, hostile, los (1 true, -1 false, 0 unknown)

When the adapter is wrapped in ``HumanLikeLayer`` the actor block is built from
``obs["perceived"]`` instead of ``obs["actors"]`` (set ``use_perceived``).
The raw canonical obs dict is returned in ``info["obs"]`` every step, so the
coach reads exactly what the policy saw.
"""
from __future__ import annotations

import math
from typing import Any, Callable, Mapping

import gymnasium as gym
import numpy as np

from .aim import ActionResolver
from .base import Adapter
from .contract import N_ACTIONS, Action

K_ACTORS = 8
SELF_DIM = 16
ACTOR_DIM = 9
OBS_DIM = SELF_DIM + K_ACTORS * ACTOR_DIM


def default_reward(prev: Mapping[str, Any] | None, obs: Mapping[str, Any]) -> float:
    """+1 per kill, -1 per death, +0.01 per damage dealt, -0.01 per damage taken."""
    r = 0.0
    for e in obs.get("events", []):
        t, amt = e.get("type"), e.get("amount") or 0.0
        if t == "kill" and e.get("source") == "self":
            r += 1.0 if not (isinstance(e.get("detail"), dict) and e["detail"].get("friendly")) else -1.0
        elif t == "death":
            r -= 1.0
        elif t == "damage_dealt":
            r += 0.01 * float(amt)
        elif t == "damage_taken":
            r -= 0.01 * float(amt)
    return r


def agent_credit_excluded(e: Mapping[str, Any]) -> bool:
    """True when a damage event must not be credited to the agent: friendly, team or self
    damage, as the adapters mark it. The same rule as ``ufa.pilot.shared._excluded`` (a unit
    test holds the two equal); copied here so ``ufa.env`` keeps importing nothing from
    ``ufa.pilot``."""
    if e.get("target") == "self":
        return True
    d = e.get("detail")
    if not isinstance(d, dict):
        return False
    if d.get("friendly") or d.get("team_hit") or d.get("team_kill") or d.get("self") is True:
        return True
    return d.get("kind") not in (None, "enemy")


def agent_damage_reward(prev: Mapping[str, Any] | None, obs: Mapping[str, Any]) -> float:
    """``default_reward`` with the damage dealt term restricted to the agent's own damage.

    Added 2026-11-06 under ruling B1 (DECISION-LOG). ``default_reward`` adds every
    ``damage_dealt`` event whatever its source, and some adapters (Red Eclipse,
    ``hook/ufa_hook.cpp`` ``ufa_hook_damage``) emit bot on bot damage as ``damage_dealt``
    with a bot as the source. Here a ``damage_dealt`` event earns +0.01 per point only when
    its source is ``"self"`` and ``agent_credit_excluded`` is false (no friendly, team or
    self damage), matching ``shared_reward``. The kill, death and damage taken terms are
    exactly those of ``default_reward``. ``default_reward`` itself is unchanged, since it is
    frozen with the per-game pilots trained on it."""
    r = 0.0
    for e in obs.get("events", []):
        t, amt = e.get("type"), e.get("amount") or 0.0
        if t == "kill" and e.get("source") == "self":
            r += 1.0 if not (isinstance(e.get("detail"), dict) and e["detail"].get("friendly")) else -1.0
        elif t == "death":
            r -= 1.0
        elif t == "damage_dealt":
            if e.get("source") == "self" and not agent_credit_excluded(e):
                r += 0.01 * float(amt)
        elif t == "damage_taken":
            r -= 0.01 * float(amt)
    return r


#: Per-game pilot rewards selectable by name (``ufa.pilot.ppo.make_env_factory``).
REWARDS: dict[str, Callable[[Mapping[str, Any] | None, Mapping[str, Any]], float]] = {
    "ufa.env.default_reward": default_reward,
    "ufa.env.agent_damage_reward": agent_damage_reward,
}
REWARD_ALIASES: dict[str, str] = {"default": "ufa.env.default_reward",
                                  "agent_damage": "ufa.env.agent_damage_reward"}


def reward_by_name(name: str) -> tuple[str, Callable[[Mapping[str, Any] | None, Mapping[str, Any]], float]]:
    """``(full name, function)`` for a reward name or alias; raises on an unknown name."""
    full = REWARD_ALIASES.get(name, name)
    if full not in REWARDS:
        raise ValueError(f"unknown reward {name!r}; known {sorted(REWARDS) + sorted(REWARD_ALIASES)}")
    return full, REWARDS[full]


def _num(x: Any, scale: float = 1.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return 0.0
    return v / scale if math.isfinite(v) else 0.0


def vectorise(obs: Mapping[str, Any], *, pos_scale: float = 50.0, vel_scale: float = 10.0,
              use_perceived: bool = False) -> np.ndarray:
    """Canonical obs dict -> float32 vector of length OBS_DIM."""
    v = np.zeros(OBS_DIM, dtype=np.float32)
    s = obs.get("self") or {}
    pos = s.get("pos") or [0.0, 0.0, 0.0]
    vel = s.get("vel") or [0.0, 0.0, 0.0]
    yaw = math.radians(_num(s.get("yaw_deg")))
    hp_max = _num(s.get("hp_max")) or 100.0
    v[0:3] = [_num(p, pos_scale) for p in pos]
    v[3], v[4] = math.sin(yaw), math.cos(yaw)
    v[5] = _num(s.get("pitch_deg"), 90.0)
    v[6:9] = [_num(x, vel_scale) for x in vel]
    v[9] = _num(s.get("hp")) / hp_max
    v[10] = _num(s.get("armor"), 100.0)
    v[11] = _num(s.get("ammo_mag"), 100.0)
    v[12] = _num(s.get("ammo_reserve"), 500.0)
    v[13] = 1.0 if s.get("alive") else 0.0
    v[14] = 1.0 if s.get("crouched") else 0.0
    v[15] = _num(s.get("fov_deg"), 180.0)
    actors = obs.get("perceived") if use_perceived else obs.get("actors")
    rows = []
    for a in actors or []:
        ap = a.get("pos") or pos
        d = (ap[0] - pos[0], ap[1] - pos[1], ap[2] - pos[2])
        dist = math.sqrt(d[0] ** 2 + d[1] ** 2 + d[2] ** 2)
        fwd = d[0] * math.cos(yaw) + d[1] * math.sin(yaw)
        left = -d[0] * math.sin(yaw) + d[1] * math.cos(yaw)
        los = a.get("los")
        rows.append((dist, [1.0, fwd / pos_scale, left / pos_scale, d[2] / pos_scale, dist / pos_scale,
                            _num(a.get("hp"), 100.0), 1.0 if a.get("alive") else 0.0,
                            1.0 if a.get("hostile") else 0.0,
                            1.0 if los is True else (-1.0 if los is False else 0.0)]))
    rows.sort(key=lambda r: r[0])
    for i, (_, row) in enumerate(rows[:K_ACTORS]):
        o = SELF_DIM + i * ACTOR_DIM
        v[o:o + ACTOR_DIM] = row
    return np.clip(v, -10.0, 10.0)


class UfaEnv(gym.Env):
    """Gymnasium wrapper. The adapter is launched lazily on the first ``reset``."""

    metadata = {"render_modes": []}

    def __init__(self, adapter: Adapter, *, config: Mapping[str, Any] | None = None,
                 max_steps: int = 600, launch_seed: int = 0,
                 reward_fn: Callable[[Mapping[str, Any] | None, Mapping[str, Any]], float] = default_reward,
                 pos_scale: float = 50.0, use_perceived: bool | None = None) -> None:
        super().__init__()
        self.adapter = adapter
        self.config = dict(config or {})
        self.max_steps = int(max_steps)
        self.launch_seed = int(launch_seed)
        self.reward_fn = reward_fn
        self.pos_scale = pos_scale
        self.use_perceived = use_perceived
        self.action_space = gym.spaces.Discrete(N_ACTIONS)
        self.observation_space = gym.spaces.Box(-10.0, 10.0, shape=(OBS_DIM,), dtype=np.float32)
        self._launched = False
        self._t = 0
        self._prev: dict[str, Any] | None = None
        self._episode_seed = 0
        self.resolver = ActionResolver(adapter)

    def _vec(self, obs: Mapping[str, Any]) -> np.ndarray:
        up = self.use_perceived if self.use_perceived is not None else obs.get("perceived") is not None
        return vectorise(obs, pos_scale=self.pos_scale, use_perceived=bool(up))

    def reset(self, *, seed: int | None = None, options: dict[str, Any] | None = None):
        super().reset(seed=seed)
        if not self._launched:
            self.adapter.launch(self.launch_seed if seed is None else seed, self.config)
            self._launched = True
            self.resolver.configure(self.adapter.capabilities())
        if seed is not None:
            self._episode_seed = int(seed)
        else:
            self._episode_seed += 1
        self.resolver.reset(self._episode_seed)
        obs = self.adapter.reset(self._episode_seed)
        self._t, self._prev = 0, obs
        return self._vec(obs), {"obs": obs}

    def step(self, action: int | Action):
        a = action if isinstance(action, Action) else Action.decode(int(action))
        applied = self.resolver(a, self._prev)
        obs, _events = self.adapter.step(applied)
        if self.resolver.passthrough:
            applied = getattr(self.adapter, "last_applied", None) or applied
        self._t += 1
        reward = float(self.reward_fn(self._prev, obs))
        self._prev = obs
        terminated = bool((obs.get("episode") or {}).get("done"))
        truncated = bool(self.max_steps and self._t >= self.max_steps and not terminated)
        info = {"obs": obs, "action": a.to_dict(), "applied_action": applied.to_dict()}
        if a.aim:
            macro = getattr(self.adapter, "macro", None) if self.resolver.passthrough else self.resolver.macro
            info["aim"] = dict(getattr(macro, "last", {}) or {})
        return self._vec(obs), reward, terminated, truncated, info

    def close(self) -> None:
        if self._launched:
            self.adapter.close()
            self._launched = False
