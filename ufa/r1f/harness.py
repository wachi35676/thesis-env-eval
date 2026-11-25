"""What the harness does OUTSIDE the network (design section 4, H445 and H446). Every body alike, random and rule
copies included, in every game.

1. MOVEMENT. One seeded wander process that never reads the network or any enemy. The move value is drawn
   uniformly from the contract's move values (none, forward, back, left, right) and held for a run whose length is
   geometric with mean 8 steps. Jump is pressed with probability 0.05 per alive step. Crouch, use and next weapon
   stay 0. The stream is seeded by the episode seed and drawn once per control step (three numbers, alive or dead),
   so every body meets the same wander stream on the same episode.
2. RESPAWN. On every step on which ``self.alive`` is exactly False the harness alone acts: no movement, and fire
   pressed on alternate dead steps (pressed, released, pressed ...). The network is not called on a dead step.
3. RELOAD (H446 item 1). On an alive step on which ``self.ammo_mag`` is a number equal to 0 and ``extra.reloading``
   is not True, press reload, and not on the next step, so it alternates. Games whose ``ammo_mag`` is None never get
   it. The presses are counted.
4. The merge. The body's look, aim and fire are kept; movement, jump, reload and the keys are the harness's.
"""
from __future__ import annotations

import random
from typing import Any, Callable, Mapping

from ..contract import MOVE_BACK, MOVE_FORWARD, MOVE_LEFT, MOVE_NONE, MOVE_RIGHT, Action

MOVES = (MOVE_NONE, MOVE_FORWARD, MOVE_BACK, MOVE_LEFT, MOVE_RIGHT)
MEAN_RUN = 8
JUMP_P = 0.05


def is_dead(obs: Mapping[str, Any]) -> bool:
    return (obs.get("self") or {}).get("alive") is False


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


class Wander:
    """The seeded movement stream. ``next()`` once per control step."""

    def __init__(self, seed: int = 0) -> None:
        self.reset(seed)

    def reset(self, seed: int) -> None:
        self.rng = random.Random(f"r1e-wander-{int(seed)}")
        self.move = MOVE_NONE
        self.left = 0
        self.started = False

    def next(self) -> tuple[int, int]:
        u_run, u_move, u_jump = self.rng.random(), self.rng.random(), self.rng.random()
        if not self.started or u_run < 1.0 / MEAN_RUN:
            self.move = MOVES[min(int(u_move * len(MOVES)), len(MOVES) - 1)]
            self.started = True
        return self.move, 1 if u_jump < JUMP_P else 0


class Harness:
    """One per body and launch. ``reset(seed)`` at every episode. ``act(obs, body)`` returns the Action to send.

    ``body(obs) -> Action`` is the network's (or the random body's, or a rule copy's) call. It is NOT called on a
    dead step. ``last`` records what happened for the stream."""

    def __init__(self, seed: int = 0) -> None:
        self.wander = Wander(seed)
        self.counters = {"steps": 0, "dead_steps": 0, "dead_fire_pressed": 0, "reload_pressed": 0, "alive_steps": 0}
        self.reset(seed)

    def reset(self, seed: int) -> None:
        self.wander.reset(seed)
        self.dead_run = 0
        self.reload_last = False
        self.last: dict[str, Any] = {}

    def act(self, obs: Mapping[str, Any], body: Callable[[Mapping[str, Any]], Action]) -> Action:
        self.counters["steps"] += 1
        move, jump = self.wander.next()
        if is_dead(obs):
            self.counters["dead_steps"] += 1
            press = self.dead_run % 2 == 0
            self.dead_run += 1
            self.reload_last = False
            self.counters["dead_fire_pressed"] += int(press)
            self.last = {"dead": True, "fire": int(press)}
            return Action(fire=1 if press else 0)
        self.dead_run = 0
        self.counters["alive_steps"] += 1
        a = body(obs)
        s = obs.get("self") or {}
        mag = s.get("ammo_mag")
        reloading = (obs.get("extra") or {}).get("reloading") is True
        reload_ = 0
        if _num(mag) and float(mag) == 0 and not reloading and not self.reload_last:
            reload_ = 1
            self.counters["reload_pressed"] += 1
        self.reload_last = bool(reload_)
        out = a.replace(move=move, jump=jump, crouch=0, reload=reload_, use=0, next_weapon=0)
        self.last = {"dead": False, "move": move, "jump": jump, "reload": reload_}
        return out
