"""The R-1e shared network's view and action set (design sections 2 and 3).

THE INPUT, thirteen numbers per control step and two frames (the current and the previous), 26 numbers. Every
number is a fact each game's connector gives in the same form. Nothing a game names a bug or oracle, no
absolute position, no other actor, no ammunition count.

  slot  number
   0    an enemy is in view, 1 or 0 (the target the aim helper's own geometry would choose exists)
   1,2  sine and cosine of the yaw error to that target
   3    yaw error over 10 degrees, clipped to plus or minus 1 (the fine channel)
   4    pitch error over 10 degrees, clipped
   5    pitch error over 90 degrees, clipped (coarse)
   6    distance over the game's position scale, clipped to 1 (``pilot.shared.scales_from_caps``)
   7    own health share, hp over ``hp_max`` (100 when null), clipped to 0..1
   8    own alive flag, always 1 on a training step
   9    weapon ready, 1, 0 or 0.5 (``weapon_ready``: one rule for every game)
  10    the click release flag of a one shot weapon
  11    the body fired on the last step (agent side memory)
  12    own view pitch over 90 degrees

With no enemy in view slots 0 to 6 read 0, 0, 1, 0, 0, 0, 0.

THE ACTION, three heads: look yaw 13 bins (0, 1, 2, 3, 9, 27, 53 degrees each way), look pitch 11 bins
(0, 1, 2, 3, 9, 27 each way), fire 2, with the click release for a one shot weapon. ``aim`` is always 0 (H324).
Gaussian aim noise of 1.0 degree per axis is drawn on every step on which the aim helper's own predicate
(``AimMacro.select`` is not None) says there is a target, whatever the bin, and on every turning step
otherwise, so holding a target costs the network what it costs the rule. The stream is seeded per episode.

ACTION PATH HYGIENE. ``ViewE.act`` reads NOTHING about an enemy except through ``ViewE.target_present``, a
boolean. A unit test checks both, by behaviour (the same heads, seed and flag give the same action whatever
the enemies do) and by source (``act`` never names ``perceived`` or ``actors``).
"""
from __future__ import annotations

import math
import random
from typing import Any, Mapping

import numpy as np

from ..aim import AIM_FIRE_TOL_DEG, AIM_SIGMA_DEG, AimMacro
from ..contract import Action, wrap_deg
from ..reflex.track import TURN_CAP_DEG

FRAME_DIM = 13
OBS_DIM = 2 * FRAME_DIM
YAW_BINS: tuple[float, ...] = (0.0, 1.0, -1.0, 2.0, -2.0, 3.0, -3.0, 9.0, -9.0, 27.0, -27.0, 53.0, -53.0)
PITCH_BINS: tuple[float, ...] = (0.0, 1.0, -1.0, 2.0, -2.0, 3.0, -3.0, 9.0, -9.0, 27.0, -27.0)
HEAD_SIZES = [len(YAW_BINS), len(PITCH_BINS), 2]
FIELDS = ("look_yaw", "look_pitch", "fire")
RECIPE_ID = "R1E-shared-v1 (one shared network, 13 numbers x 2 frames, look yaw 13, look pitch 11, fire 2)"
NO_TARGET = (0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0)


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def weapon_ready(obs: Mapping[str, Any]) -> float:
    """H446 item 2, one rule for every game. 0.0 when ``extra.reloading`` is True. Else, when
    ``self.ammo_mag`` is a number, 1.0 above 0 and 0.0 at 0. Else, when ``self.ammo_reserve`` is a number, the
    same. Else 0.5 (the game does not say)."""
    if ((obs.get("extra") or {}).get("reloading")) is True:
        return 0.0
    s = obs.get("self") or {}
    for key in ("ammo_mag", "ammo_reserve"):
        v = s.get(key)
        if _num(v):
            return 1.0 if float(v) > 0 else 0.0
    return 0.5


class ViewE:
    """One per body and launch. ``reset(seed)`` at every episode. ``caps`` is ``layer.capabilities()``."""

    def __init__(self, caps: Mapping[str, Any], pos_scale: float, *, sigma_deg: float = AIM_SIGMA_DEG) -> None:
        self.geom = AimMacro(0, sigma_deg=0.0).configure(caps)          # eye, point and target choice, to perceive only
        self.fire_release = bool((caps or {}).get("fire_release"))
        self.pos_scale = float(pos_scale)
        self.sigma_deg = float(sigma_deg)
        self.counters = {"steps": 0, "turn_steps": 0, "noise_steps": 0, "fire_released": 0}
        self.reset(0)

    def reset(self, seed: int) -> None:
        self.rng = random.Random(f"r1e-view-{int(seed)}")
        self.fired_last = False
        self.prev: np.ndarray | None = None

    def dead_step(self) -> None:
        """The harness acted alone on a dead step: the network saw nothing, so its memory of the last frame and of
        its own last shot are dropped."""
        self.prev = None
        self.fired_last = False

    # ------------------------------------------------------------------ perception (input only)
    def target(self, obs: Mapping[str, Any]) -> dict[str, Any] | None:
        if obs.get("perceived") is None:
            return None
        t = self.geom.select(obs)
        if t is None:
            return None
        s = obs["self"]
        t["yaw_err"] = wrap_deg(t["yaw_deg"] - float(s["yaw_deg"]))
        t["pitch_err"] = t["pitch_deg"] - float(s["pitch_deg"])
        return t

    def click_flag(self, obs: Mapping[str, Any]) -> bool:
        needs = (obs.get("extra") or {}).get("fire_needs_release")
        return bool(needs) if isinstance(needs, bool) else self.fire_release

    def frame(self, obs: Mapping[str, Any]) -> list[float]:
        s = obs.get("self") or {}
        t = self.target(obs)
        v = [0.0] * FRAME_DIM
        if t is None:
            v[0:7] = NO_TARGET
        else:
            ye, pe = math.radians(t["yaw_err"]), t["pitch_err"]
            v[0:7] = [1.0, math.sin(ye), math.cos(ye), max(-1.0, min(1.0, t["yaw_err"] / 10.0)),
                      max(-1.0, min(1.0, pe / 10.0)), max(-1.0, min(1.0, pe / 90.0)),
                      min(1.0, t["dist"] / self.pos_scale)]
        hp, hpm = s.get("hp"), s.get("hp_max")
        m = float(hpm) if _num(hpm) and float(hpm) > 0 else 100.0
        v[7] = max(0.0, min(1.0, float(hp) / m)) if _num(hp) and math.isfinite(float(hp)) else 0.0
        v[8] = 1.0 if s.get("alive") is True else 0.0
        v[9] = weapon_ready(obs)
        v[10] = 1.0 if self.click_flag(obs) else 0.0
        v[11] = 1.0 if self.fired_last else 0.0
        py = s.get("pitch_deg")
        v[12] = max(-1.0, min(1.0, float(py) / 90.0)) if _num(py) else 0.0
        return v

    def vec(self, obs: Mapping[str, Any], commit: bool = True) -> np.ndarray:
        """The 26 numbers. ``commit`` False only peeks (a bootstrap value) and leaves the frame memory alone."""
        f = np.asarray(self.frame(obs), dtype=np.float32)
        p = f if self.prev is None else self.prev
        if commit:
            self.prev = f
        return np.concatenate([f, p]).astype(np.float32)

    # ------------------------------------------------------------------ the action path (no enemy position)
    def target_present(self, obs: Mapping[str, Any] | None) -> bool:
        """The rule's own predicate, ``AimMacro.select is not None``: the only enemy fact the action path may use."""
        return bool(obs) and obs.get("perceived") is not None and self.geom.select(obs) is not None

    def act(self, heads: list[int] | tuple[int, ...], obs: Mapping[str, Any] | None) -> Action:
        from ..aim import cap_look
        d = dict(zip(FIELDS, (int(x) for x in heads)))
        self.counters["steps"] += 1
        dy, dp = YAW_BINS[d["look_yaw"]], PITCH_BINS[d["look_pitch"]]
        turns = dy != 0.0 or dp != 0.0
        noisy = self.sigma_deg > 0 and (turns or self.target_present(obs))
        look = None
        if turns or noisy:
            self.counters["turn_steps"] += int(turns)
            gy = self.rng.gauss(0.0, self.sigma_deg) if noisy else 0.0
            gp = self.rng.gauss(0.0, self.sigma_deg) if noisy else 0.0
            self.counters["noise_steps"] += int(noisy)
            look, _ = cap_look((dy + gy, dp + gp), TURN_CAP_DEG)
        fire = d["fire"]
        needs = ((obs or {}).get("extra") or {}).get("fire_needs_release")
        click = bool(needs) if isinstance(needs, bool) else self.fire_release
        if click and fire and self.fired_last:
            fire = 0
            self.counters["fire_released"] += 1
        self.fired_last = bool(fire)
        a = Action(move=0, turn=0, pitch=0, fire=fire, jump=0, crouch=0, reload=0, use=0, next_weapon=0, aim=0,
                   look=look)
        assert a.aim == 0
        return a
