"""The aim macro under human-like limits (ADAPTER-DESIGN.md section 10). Standard library only.

Why it exists: the contract's smallest turn is 9.2 degrees per step, too coarse to
put the crosshair on a distant target (student ruling, 2026-11-04). ``Action.aim = 1``
asks this macro to do what Stage 3H's aim macro did, under the same limits:

  * TARGET.  The nearest target the agent MAY perceive: ``obs["perceived"]`` when the
    human-like layer is active, otherwise ``obs["actors"]``. Either way the target
    must also pass the authoritative predicate the policy's own list is built from:
    alive, ``los`` True, and not ``hostile`` False (Stage 3H ruling R12, leak 2: the
    macro must never lock a body the policy could not see).
  * EYE.  ``self.pos`` plus ``extra.eye_height_now`` when the adapter publishes it,
    otherwise the declared standing ``eye_height`` (ruling R14: the eye follows stance).
  * POINT.  The target's ``pos`` plus ``target_height`` (torso centre), falling back
    to ``eye_height`` exactly as the human-like layer does.
  * TURN.  A look delta toward the point, its angular size (hypot of yaw and pitch)
    clamped to the per-step cap, 400 deg/s = 53.33 deg per step. The adapter applies
    it as a RATE over the step's ticks, never a snap (ruling R10). An adapter without
    look support gets the nearest discrete turn and pitch instead.
  * NOISE.  An independent zero-mean Gaussian on the intended yaw and pitch, every
    control step with a target, BEFORE the cap, so the cap stays a hard guarantee.
  * TRIGGER (contract 1.2, dated 2026-11-05).  Fire is pressed only when the angle
    from the OBSERVED view at the START of the step (the orientation the observation
    reports, before this step's turn) to the TRUE (noise-free) point is inside the
    tolerance. The macro still issues this step's capped look toward the target in the
    same step. With a target the macro owns the trigger; with no target it does
    nothing at all.
    Why: every adapter presses fire on the first engine tick of the step, before the
    look has moved the view, so the shot leaves along the start view, or within
    look/N of it when the adapter applies the first look increment before the press.
    Checking the start view checks the view the shot actually uses. It is also how a
    human clicks: turn on one decision, click on the next once the crosshair is seen
    on the target. The cost is one control step of delay before the first shot of an
    engagement, so the rule errs toward a weaker agent, the conservative direction.
    This departs DELIBERATELY from Stage 3H ruling R10 item 2, which checked the angle
    that remains after the step's turn. That check let the press on tick 0 leave off
    target, which is what Phantom Overload's replay showed (0 hits from 48 shots).
    The departure applies to the FPS expansion contract only; the frozen Stage 3H
    instrument under bridges/ is untouched. R10 item 1 (the turn is spread as a rate
    over the step's ticks, never a snap) is unchanged. The angle that remains after
    the turn is still computed and logged as ``post_rotation_error_deg``, as a
    diagnostic only. Analysis: docs/fps-expansion/AUDIT-FIRE-TICK.md section 4.

Deterministic given the seed and the observations: the random stream is drawn only
on steps with a target, two draws per such step.

Parameter sources (Stage 3, ``bridges/openfire/humanlike/hl_params.py``, read only):
  AIM_MAX_TURN_DEG_S = 400.0  hl_params.TURN_CAP_DPS, an instrument parameter, not a
                              human measurement (ruling R11; plausibility check:
                              Kanervisto et al. 2023, Table VII, 3.24 sd above the mean)
  AIM_SIGMA_DEG = 1.0         hl_params.AIM_SIGMA_DEG, per axis, per control step,
                              before the cap (ruling R11)
  AIM_FIRE_TOL_DEG = 3.0      hl_params.FIRE_TOL_DEG, torso half-width 0.425 m subtends
                              3.0 deg at 8.1 m in OpenFire (ruling R12 corrected facts)
The 3.0 deg tolerance was derived for OpenFire's torso and weapons. In another game
it may be wider or narrower than that game's own dispersion; that is per-game and is
disclosed, not tuned.
"""
from __future__ import annotations

import math
import random
from typing import Any, Mapping

from .contract import (PITCH_DOWN, PITCH_NONE, PITCH_STEP_DEG, PITCH_UP, STEP_S, TURN_FAST_DEG,
                       TURN_LEFT_FAST, TURN_LEFT_SLOW, TURN_NONE, TURN_RIGHT_FAST, TURN_RIGHT_SLOW,
                       TURN_SLOW_DEG, Action, wrap_deg)

AIM_MAX_TURN_DEG_S: float = 400.0     # hl_params.TURN_CAP_DPS (R11)
AIM_SIGMA_DEG: float = 1.0            # hl_params.AIM_SIGMA_DEG (R11)
AIM_FIRE_TOL_DEG: float = 3.0         # hl_params.FIRE_TOL_DEG (R12)
AIM_PITCH_LIMIT_DEG: float = 89.0     # never ask for a view past straight up or down

PARAMS: dict[str, Any] = {
    "max_turn_deg_s": AIM_MAX_TURN_DEG_S,
    "max_turn_deg_step": AIM_MAX_TURN_DEG_S * STEP_S,
    "sigma_deg": AIM_SIGMA_DEG,
    "fire_tol_deg": AIM_FIRE_TOL_DEG,
    "fire_check": "pre_rotation",     # contract 1.2, 2026-11-05: start-of-step view, not R10 item 2
    "source": "bridges/openfire/humanlike/hl_params.py (TURN_CAP_DPS, AIM_SIGMA_DEG, FIRE_TOL_DEG); "
              "docs/stage3/STAGE3H-RULINGS.md R10, R11, R12, R14",
}


# ======================================================================= helpers

def look_angle(look: tuple[float, float] | None) -> float:
    """Angular size of a look delta, hypot(dyaw, dpitch), in degrees (0 for None)."""
    return 0.0 if look is None else math.hypot(look[0], look[1])


def cap_look(look: tuple[float, float], cap_deg: float) -> tuple[tuple[float, float], bool]:
    """Scale ``look`` so its angular size is at most ``cap_deg``; return (look, was_capped)."""
    size = look_angle(look)
    if size <= cap_deg + 1e-9 or size == 0.0:
        return (float(look[0]), float(look[1])), False
    k = cap_deg / size
    return (look[0] * k, look[1] * k), True


def turn_options(turn_deg: Mapping[str, float] | None, cap_deg: float) -> dict[int, float]:
    """Discrete turn value -> realised signed yaw per step, keeping only sizes under the cap."""
    slow = float((turn_deg or {}).get("slow", TURN_SLOW_DEG))
    fast = float((turn_deg or {}).get("fast", TURN_FAST_DEG))
    opts = {TURN_NONE: 0.0}
    if slow <= cap_deg + 1e-9:
        opts.update({TURN_LEFT_SLOW: slow, TURN_RIGHT_SLOW: -slow})
    if fast <= cap_deg + 1e-9:
        opts.update({TURN_LEFT_FAST: fast, TURN_RIGHT_FAST: -fast})
    return opts


def _nearest(opts: Mapping[int, float], want: float) -> tuple[int, float]:
    # ties go to the smaller change, then the lower value: deterministic
    k = min(opts, key=lambda v: (abs(opts[v] - want), abs(opts[v]), v))
    return k, opts[k]


def look_to_discrete(action: Action, *, turn_deg: Mapping[str, float] | None = None,
                     cap_deg: float = AIM_MAX_TURN_DEG_S * STEP_S,
                     pitch_deg: float = PITCH_STEP_DEG) -> Action:
    """Replace ``action.look`` by the discrete turn and pitch nearest to it."""
    if action.look is None:
        return action
    t, _ = _nearest(turn_options(turn_deg, cap_deg), action.look[0])
    p, _ = _nearest({PITCH_NONE: 0.0, PITCH_UP: pitch_deg, PITCH_DOWN: -pitch_deg}, action.look[1])
    return action.replace(look=None, turn=t, pitch=p)


def deliver(action: Action, *, look_supported: bool, turn_deg: Mapping[str, float] | None = None,
            cap_deg: float = AIM_MAX_TURN_DEG_S * STEP_S) -> Action:
    """The last step before an adapter: ``aim`` is cleared (the core resolves it) and a
    ``look`` is converted to discrete turns when the adapter does not declare look."""
    if action.aim:
        action = action.replace(aim=0)
    if action.look is not None and not look_supported:
        action = look_to_discrete(action, turn_deg=turn_deg, cap_deg=cap_deg)
    return action


def perceivable_targets(obs: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Candidates the agent may perceive: ``perceived`` if present, else ``actors``,
    filtered by the authoritative predicate (alive, los True, hostile not False)."""
    if not obs:
        return []
    pool = obs.get("perceived")
    if pool is None:
        pool = obs.get("actors") or []
    out = []
    for a in pool:
        if not isinstance(a, dict) or a.get("pos") is None:
            continue
        if a.get("alive") is not True or a.get("los") is not True or a.get("hostile") is False:
            continue
        out.append(a)
    return out


def direction(eye: tuple[float, float, float], point: tuple[float, float, float]) -> tuple[float, float, float]:
    """(yaw_deg, pitch_deg, distance) from ``eye`` to ``point`` in the canonical frame."""
    dx, dy, dz = point[0] - eye[0], point[1] - eye[1], point[2] - eye[2]
    h = math.hypot(dx, dy)
    yaw = math.degrees(math.atan2(dy, dx)) if h > 1e-12 else 0.0
    pitch = math.degrees(math.atan2(dz, h)) if (h > 1e-12 or abs(dz) > 1e-12) else 0.0
    return wrap_deg(yaw), pitch, math.sqrt(h * h + dz * dz)


# ======================================================================= the macro

class AimMacro:
    """Resolve ``Action.aim`` into a capped look (or discrete turns) plus a trigger decision."""

    def __init__(self, seed: int = 0, *, max_turn_deg_s: float = AIM_MAX_TURN_DEG_S,
                 sigma_deg: float = AIM_SIGMA_DEG, fire_tol_deg: float = AIM_FIRE_TOL_DEG,
                 eye_height: float | None = None, target_height: float | None = None,
                 look_supported: bool = True, turn_deg: Mapping[str, float] | None = None) -> None:
        self.max_turn_deg_step = float(max_turn_deg_s) * STEP_S        # 53.33 deg at 400 deg/s
        self.sigma_deg = float(sigma_deg)
        self.fire_tol_deg = float(fire_tol_deg)
        self.eye_height = float(eye_height or 0.0)
        self.target_height = target_height
        self.look_supported = bool(look_supported)
        self.turn_deg = dict(turn_deg) if turn_deg else None
        self.seed = int(seed)
        self.rng = random.Random(self.seed)
        self.last: dict[str, Any] = {}
        self.fire_release = False
        self._fired_last = False
        self.counters = {"aim_steps": 0, "aim_with_target": 0, "aim_fired": 0, "aim_no_target": 0,
                         "aim_eye_from_stance": 0}

    # ------------------------------------------------------------ setup
    def configure(self, caps: Mapping[str, Any] | None) -> "AimMacro":
        """Take eye height, target height, look support and realised turn sizes from caps."""
        caps = caps or {}
        hl = caps.get("humanlike") or {}
        self.eye_height = float(hl.get("eye_height") or 0.0)
        th = hl.get("target_height")
        self.target_height = float(th) if isinstance(th, (int, float)) else None
        self.look_supported = bool(caps.get("look"))
        self.turn_deg = dict(hl["turn_deg"]) if hl.get("turn_deg") else None
        # Semi-automatic triggers fire once per press, so a held trigger is one shot. An
        # adapter declares caps["fire_release"] = True (or sets extra.fire_needs_release
        # per step for the current weapon) and the macro then clicks: never two fire steps
        # in a row, as a human would. 3.75 presses per second at 7.5 Hz.
        self.fire_release = bool(caps.get("fire_release"))
        return self

    def reset(self, seed: int) -> None:
        """Restart the noise stream (call on every episode reset)."""
        self.seed = int(seed)
        self.rng = random.Random(self.seed)
        self.last = {}
        self._fired_last = False

    # ------------------------------------------------------------ geometry
    def eye(self, obs: Mapping[str, Any]) -> tuple[float, float, float]:
        s = obs.get("self") or {}
        px, py, pz = s["pos"]
        now = (obs.get("extra") or {}).get("eye_height_now")
        if isinstance(now, (int, float)) and not isinstance(now, bool):
            self.counters["aim_eye_from_stance"] += 1
            return (px, py, pz + float(now))
        return (px, py, pz + self.eye_height)

    def point(self, actor: Mapping[str, Any]) -> tuple[float, float, float]:
        # Per-actor aim height (above actor pos) wins over the adapter-wide target_height,
        # for games whose enemies differ in size or stance (crawlers, prone bots, turrets).
        ah = actor.get("aim_height")
        if isinstance(ah, (int, float)) and not isinstance(ah, bool):
            ax, ay, az = actor["pos"]
            return (ax, ay, az + float(ah))
        th = self.target_height if self.target_height is not None else self.eye_height
        ax, ay, az = actor["pos"]
        return (ax, ay, az + th)

    def select(self, obs: Mapping[str, Any] | None) -> dict[str, Any] | None:
        """The nearest perceivable target as {actor, yaw_deg, pitch_deg, dist}, or None."""
        if not obs or (obs.get("self") or {}).get("pos") is None:
            return None
        if (obs.get("self") or {}).get("alive") is False:
            return None
        cands = perceivable_targets(obs)
        if not cands:
            return None
        eye = self.eye(obs)
        best = None
        for a in cands:
            yaw, pitch, dist = direction(eye, self.point(a))
            key = (dist, str(a.get("id")))
            if best is None or key < best[0]:
                best = (key, {"actor": a, "yaw_deg": yaw, "pitch_deg": pitch, "dist": dist})
        return best[1] if best else None

    # ------------------------------------------------------------ resolution
    def resolve(self, action: Action, obs: Mapping[str, Any] | None) -> Action:
        """Return the action to apply. ``aim`` 0: unchanged. ``aim`` 1 with no target:
        the policy's own action with ``aim`` cleared. With a target: look (or discrete
        turns) toward it, the policy's turn, pitch and look discarded, fire decided here."""
        if not action.aim:
            return action
        self.counters["aim_steps"] += 1
        tgt = self.select(obs)
        if tgt is None:
            self.counters["aim_no_target"] += 1
            self.last = {"target": None}
            return action.replace(aim=0)
        self.counters["aim_with_target"] += 1
        s = obs["self"]                                            # type: ignore[index]
        yaw0, pitch0 = float(s["yaw_deg"]), float(s["pitch_deg"])
        gy = self.rng.gauss(0.0, self.sigma_deg) if self.sigma_deg > 0 else 0.0
        gp = self.rng.gauss(0.0, self.sigma_deg) if self.sigma_deg > 0 else 0.0
        want_yaw = tgt["yaw_deg"] + gy
        want_pitch = max(-AIM_PITCH_LIMIT_DEG, min(AIM_PITCH_LIMIT_DEG, tgt["pitch_deg"] + gp))
        raw = (wrap_deg(want_yaw - yaw0), want_pitch - pitch0)
        look, capped = cap_look(raw, self.max_turn_deg_step)
        out = action.replace(aim=0, turn=TURN_NONE, pitch=PITCH_NONE, look=look)
        if not self.look_supported:
            out = look_to_discrete(out, turn_deg=self.turn_deg, cap_deg=self.max_turn_deg_step)
            realised = (_turn_signed(out.turn, self.turn_deg), _pitch_signed(out.pitch))
        else:
            realised = look
        # The trigger is decided on the angle from the OBSERVED start-of-step view to the
        # TRUE point (contract 1.2): the shot leaves on tick 0, before this step's look.
        pre_error = math.hypot(wrap_deg(tgt["yaw_deg"] - yaw0), tgt["pitch_deg"] - pitch0)
        # Diagnostic only: the angle that would remain after this step's turn (the
        # Stage 3H R10 item 2 quantity, no longer used for the trigger).
        rem_yaw = wrap_deg(tgt["yaw_deg"] - (yaw0 + realised[0]))
        rem_pitch = tgt["pitch_deg"] - (pitch0 + realised[1])
        post_error = math.hypot(rem_yaw, rem_pitch)
        fire = 1 if pre_error <= self.fire_tol_deg else 0
        needs = (obs.get("extra") or {}).get("fire_needs_release")  # type: ignore[union-attr]
        click = bool(needs) if isinstance(needs, bool) else getattr(self, "fire_release", False)
        if click and fire and getattr(self, "_fired_last", False):
            fire = 0
            self.counters["aim_click_release"] = self.counters.get("aim_click_release", 0) + 1
        self._fired_last = bool(fire)
        self.counters["aim_fired"] += fire
        out = out.replace(fire=fire)
        self.last = {"target": tgt["actor"].get("id"), "dist": round(tgt["dist"], 4),
                     "error_deg": round(pre_error, 4),            # start of step: decides fire
                     "fire_check": "pre_rotation",
                     "look": [round(realised[0], 4), round(realised[1], 4)], "capped": capped,
                     "post_rotation_error_deg": round(post_error, 4),   # diagnostic only
                     "fire": fire}
        return out


def _turn_signed(turn: int, turn_deg: Mapping[str, float] | None) -> float:
    """Realised signed yaw per step for a discrete turn value (+ = left)."""
    slow = float((turn_deg or {}).get("slow", TURN_SLOW_DEG))
    fast = float((turn_deg or {}).get("fast", TURN_FAST_DEG))
    return {TURN_NONE: 0.0, TURN_LEFT_SLOW: slow, TURN_RIGHT_SLOW: -slow,
            TURN_LEFT_FAST: fast, TURN_RIGHT_FAST: -fast}[turn]


def _pitch_signed(pitch: int) -> float:
    return {PITCH_NONE: 0.0, PITCH_UP: PITCH_STEP_DEG, PITCH_DOWN: -PITCH_STEP_DEG}[pitch]


# ======================================================================= bare adapters

class ActionResolver:
    """Macro plus delivery for a caller driving an adapter WITHOUT the human-like layer
    (``UfaEnv``, the smoke harness, the replay check). If the adapter resolves aim itself
    (``HumanLikeLayer.resolves_aim``), this only passes the action through."""

    def __init__(self, adapter: Any = None, seed: int = 0, **macro_kw: Any) -> None:
        self.passthrough = bool(getattr(adapter, "resolves_aim", False))
        self.macro = AimMacro(seed, **macro_kw)
        self.look_supported = False
        self.turn_deg: dict[str, float] | None = None

    def configure(self, caps: Mapping[str, Any] | None) -> "ActionResolver":
        self.macro.configure(caps)
        self.look_supported = self.macro.look_supported
        self.turn_deg = self.macro.turn_deg
        return self

    def reset(self, seed: int) -> None:
        self.macro.reset(seed)

    def __call__(self, action: Action, obs: Mapping[str, Any] | None) -> Action:
        if self.passthrough:
            return action
        # Without the layer only the macro's own look is capped (by the macro); capping a
        # caller-issued look is the human-like layer's job.
        action = self.macro.resolve(action, obs)
        return deliver(action, look_supported=self.look_supported, turn_deg=self.turn_deg,
                       cap_deg=self.macro.max_turn_deg_step)
