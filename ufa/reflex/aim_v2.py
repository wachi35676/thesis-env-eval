"""Aim helper version 2.0: the pinned helper plus a constant speed lead. Standard library only.

Why (JUDGEMENT-2026-11-15.md sections 1.2 and 1.3). The pinned helper ``ufa.aim.AimMacro``
turns the view onto where the enemy is NOW and presses fire only when the view at the START
of the step is within 3 degrees of where the enemy is now. On the next step the view sits
where the enemy WAS, so the gap equals one step of the enemy's motion plus noise. Version 2.0
changes one thing: the direction it turns toward is where the enemy will be one control step
later if it keeps its ANGULAR velocity, both sightings seen from the CURRENT eye. The agent's own motion over the
next step is not predicted ("own motion removed" in the judgement's table, the row that reads
0.37 without and 0.56 with the lead on OpenArena paths). The fire check is the pinned one,
unchanged: the observed start of step view against the TRUE current point, inside the
tolerance. The lead only moves where the next step's view will be.

Versions, selected by the explicit key ``CONFIG_KEY`` = "aim_helper" in a configuration, the
pattern ``ufa.humanlike_v1_1`` uses for the layer:

  "1.0"        ``ufa.aim.AimMacro`` itself, the pinned file, never a copy. The DEFAULT.
  "2.0"        constant speed lead, the pinned fixed 3.0 degree fire window
  "2.0-range"  constant speed lead, a fire window that follows range from a DECLARED hit box
               (``HITBOX``); refused for a game without a verified entry
  "2.0-open"   constant speed lead, an OPEN trigger: fire on every step with a target (the click
               release of a one shot per press weapon kept). Added 2026-11-15 by the R-1 review
               (P0-1): the third rule aimed copy bar (c) compares against

``ufa/aim.py`` is not edited and stays the default everywhere. A configuration that names no
helper gets "1.0", and ``make_layer`` then returns exactly what
``ufa.humanlike_v1_1.make_layer`` returns, untouched.

Parameters and where each value comes from:

  max turn, noise, fixed tolerance   inherited from ``ufa.aim`` unchanged (400 deg/s, 1.0 deg per
                                     axis, 3.0 deg; Stage 3H rulings R11 and R12)
  LEAD_STEPS = 1                     one control step: the gap the judgement measured (the error
                                     at the start of the next step). More would aim past where the
                                     next shot leaves
  velocity                           the bearing now minus the bearing of the same id's point at
                                     its last observation, BOTH seen from the eye now, divided by
                                     the game time between them (``game_time_s``, which the
                                     contract requires), so a step on which the body did not ask
                                     for aim does not inflate the lead. ANGULAR, the judgement's
                                     law (its recount extrapolated bearings). On the same OpenArena
                                     triples a LINEAR extrapolation of the position scored higher
                                     (0.605 against 0.566, pilot 0.711 against 0.533); it is not
                                     what the judgement measured and is not used
  MAX_GAP_S = 4 steps (0.533 s)      ASSUMPTION. An older last sighting gives no lead. Chosen as
                                     twice the layer's two step perception delay
  LEAD_MAX_DEG = 20.0                ASSUMPTION, not from the judgement. A predicted move larger
                                     than this in one step is taken for a teleport or respawn and
                                     no lead is applied. 20 is about twice the 75th percentile of
                                     crossing speed the judgement gives for OpenArena (10.2 deg per
                                     step); the replay test prints the share of triples it drops
  HITBOX (2.0-range only)            half width and half height in GAME UNITS, read from the
                                     game's own source on disk (cited per entry)

Determinism: the random stream is drawn exactly as in 1.0 (two draws per step with a target,
in the same order), so on the same seeds 1.0 and 2.0 see the same noise and differ only in the
lead (and, for 2.0-range, the window).
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from ..aim import (AIM_PITCH_LIMIT_DEG, AimMacro, _pitch_signed, _turn_signed, cap_look, direction,
                   look_to_discrete, perceivable_targets)
from ..contract import PITCH_NONE, STEP_S, TURN_NONE, Action, wrap_deg

#: The configuration key that selects the helper version.
CONFIG_KEY: str = "aim_helper"
#: What a configuration gets when it names none: the pinned file.
DEFAULT_VERSION: str = "1.0"

LEAD_STEPS: int = 1
MAX_GAP_S: float = 4 * STEP_S
LEAD_MAX_DEG: float = 20.0

#: Hit boxes for the range window, in game units, read from the shipped game source on disk.
HITBOX: dict[str, dict[str, Any]] = {
    "openarena": {"half_w": 15.0, "half_h": 28.0, "verified": True,
                  "source": "D:/fps-slr/games/N0026-openarena/src/code/game/g_client.c lines 27 and 28: "
                            "playerMins {-15,-15,-24}, playerMaxs {15,15,32}. Half width 15, height 56 "
                            "(half 28) about the box centre at +4, which is the adapter's target_height 4.0"},
    "assaultcube": {"half_w": 1.1, "half_h": 2.6, "verified": True,
                    "source": "D:/fps-slr/games/N0041-assaultcube/src/source/src/entity.h lines 458 to 461: "
                              "playerent radius 1.1, maxeyeheight 4.5, aboveeye 0.7. Height 5.2 (half 2.6). "
                              "The adapter's target_height is 2.25, so the window is centred 0.35 units "
                              "below the body's middle (disclosed, not corrected)"},
}


class AimMacroV2(AimMacro):
    """The pinned macro with a constant speed lead. ``fire_window`` "fixed" is the pinned
    3.0 degree rule; "range" uses the half angles of a declared hit box at the target's range."""

    version: str = "2.0"

    def __init__(self, seed: int = 0, *, fire_window: str = "fixed", hitbox: Mapping[str, Any] | None = None,
                 lead_max_deg: float = LEAD_MAX_DEG, **kw: Any) -> None:
        super().__init__(seed, **kw)
        if fire_window not in ("fixed", "range", "open"):
            raise ValueError(f"unknown fire window {fire_window!r}")
        if fire_window == "range":
            if not hitbox or not hitbox.get("verified"):
                raise ValueError("the range fire window needs a verified HITBOX entry for the game")
            self.hit_half_w, self.hit_half_h = float(hitbox["half_w"]), float(hitbox["half_h"])
        self.fire_window = fire_window
        self.lead_max_deg = float(lead_max_deg)
        self._prev: dict[Any, tuple[tuple[float, float, float], float]] = {}
        self.counters.update({"lead_applied": 0, "lead_no_history": 0, "lead_dropped_large": 0})

    def reset(self, seed: int) -> None:
        super().reset(seed)
        self._prev = {}

    # ------------------------------------------------------------ the lead
    def predict_bearing(self, obs: Mapping[str, Any], actor: Mapping[str, Any]) -> tuple[float, float, float, str]:
        """(yaw, pitch, lead_deg, status) of the actor's aim point LEAD_STEPS control steps on, at
        constant ANGULAR speed seen from the CURRENT eye: both the point now and the point at its
        last observation are seen from the eye now, so the agent's own motion is taken out (the
        judgement's "own motion removed" rows). Status "lead" or "no_history"."""
        eye = self.eye(obs)
        y1, p1, _ = direction(eye, self.point(actor))
        rec = self._prev.get(actor.get("id"))
        t_now = _game_time(obs)
        if rec is None or t_now is None:
            return y1, p1, 0.0, "no_history"
        prev, t_prev = rec
        dt = t_now - t_prev
        if not (1e-6 < dt <= MAX_GAP_S + 1e-9):
            return y1, p1, 0.0, "no_history"
        y0, p0, _ = direction(eye, prev)
        k = LEAD_STEPS * STEP_S / dt
        dy, dp = k * wrap_deg(y1 - y0), k * (p1 - p0)
        return wrap_deg(y1 + dy), p1 + dp, math.hypot(dy, dp), "lead"

    def observe(self, obs: Mapping[str, Any] | None) -> None:
        """Remember every perceivable target's aim point and the game time of this observation."""
        s = (obs or {}).get("self") or {}
        t = _game_time(obs)
        if not obs or s.get("pos") is None or s.get("alive") is False or t is None:
            self._prev = {}
            return
        keep = {k: v for k, v in self._prev.items() if t - v[1] <= MAX_GAP_S + 1e-9}
        for a in perceivable_targets(obs):
            keep[a.get("id")] = (self.point(a), t)
        self._prev = keep

    # ------------------------------------------------------------ resolution
    def resolve(self, action: Action, obs: Mapping[str, Any] | None) -> Action:
        out = self._resolve(action, obs)
        self.observe(obs)
        return out

    def _resolve(self, action: Action, obs: Mapping[str, Any] | None) -> Action:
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
        py, ppit, lead_deg, status = self.predict_bearing(obs, tgt["actor"])
        aim_yaw, aim_pitch = tgt["yaw_deg"], tgt["pitch_deg"]
        if status == "lead":
            if lead_deg > self.lead_max_deg:
                status = "dropped_large"
            else:
                aim_yaw, aim_pitch = py, ppit
        self.counters[{"lead": "lead_applied", "no_history": "lead_no_history",
                       "dropped_large": "lead_dropped_large"}[status]] += 1
        want_yaw = aim_yaw + gy
        want_pitch = max(-AIM_PITCH_LIMIT_DEG, min(AIM_PITCH_LIMIT_DEG, aim_pitch + gp))
        raw = (wrap_deg(want_yaw - yaw0), want_pitch - pitch0)
        look, capped = cap_look(raw, self.max_turn_deg_step)
        out = action.replace(aim=0, turn=TURN_NONE, pitch=PITCH_NONE, look=look)
        if not self.look_supported:
            out = look_to_discrete(out, turn_deg=self.turn_deg, cap_deg=self.max_turn_deg_step)
            realised = (_turn_signed(out.turn, self.turn_deg), _pitch_signed(out.pitch))
        else:
            realised = look
        # The trigger: the PINNED rule, the observed start of step view against the TRUE point now.
        ey = wrap_deg(tgt["yaw_deg"] - yaw0)
        ep = tgt["pitch_deg"] - pitch0
        pre_error = math.hypot(ey, ep)
        if self.fire_window == "fixed":
            fire = 1 if pre_error <= self.fire_tol_deg else 0
            window = [self.fire_tol_deg, self.fire_tol_deg]
        elif self.fire_window == "open":
            fire = 1
            window = [180.0, 90.0]
        else:
            d = max(float(tgt["dist"]), 1e-9)
            wy = math.degrees(math.atan2(self.hit_half_w, d))
            wp = math.degrees(math.atan2(self.hit_half_h, d))
            fire = 1 if (abs(ey) <= wy and abs(ep) <= wp) else 0
            window = [round(wy, 4), round(wp, 4)]
        needs = (obs.get("extra") or {}).get("fire_needs_release")  # type: ignore[union-attr]
        click = bool(needs) if isinstance(needs, bool) else getattr(self, "fire_release", False)
        if click and fire and getattr(self, "_fired_last", False):
            fire = 0
            self.counters["aim_click_release"] = self.counters.get("aim_click_release", 0) + 1
        self._fired_last = bool(fire)
        self.counters["aim_fired"] += fire
        out = out.replace(fire=fire)
        rem = math.hypot(wrap_deg(tgt["yaw_deg"] - (yaw0 + realised[0])), tgt["pitch_deg"] - (pitch0 + realised[1]))
        self.last = {"target": tgt["actor"].get("id"), "dist": round(tgt["dist"], 4),
                     "error_deg": round(pre_error, 4), "fire_check": "pre_rotation",
                     "fire_window": self.fire_window, "window_deg": window,
                     "lead": status, "lead_deg": round(lead_deg, 4),
                     "look": [round(realised[0], 4), round(realised[1], 4)], "capped": capped,
                     "post_rotation_error_deg": round(rem, 4), "fire": fire, "aim_version": self.version}
        return out


class AimMacroV2Range(AimMacroV2):
    version: str = "2.0-range"


class AimMacroV2Open(AimMacroV2):
    version: str = "2.0-open"


def _game_time(obs: Mapping[str, Any] | None) -> float | None:
    v = (obs or {}).get("game_time_s")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _v1(seed: int = 0, *, game: str | None = None, **kw: Any) -> AimMacro:
    return AimMacro(seed, **kw)


def _v2(seed: int = 0, *, game: str | None = None, **kw: Any) -> AimMacroV2:
    return AimMacroV2(seed, fire_window="fixed", **kw)


def _v2r(seed: int = 0, *, game: str | None = None, **kw: Any) -> AimMacroV2:
    if game not in HITBOX:
        raise ValueError(f"no declared hit box for {game!r}; the range window is refused")
    return AimMacroV2Range(seed, fire_window="range", hitbox=HITBOX[game], **kw)


def _v2o(seed: int = 0, *, game: str | None = None, **kw: Any) -> AimMacroV2:
    return AimMacroV2Open(seed, fire_window="open", **kw)


#: Every helper version a configuration may name. "1.0" builds the pinned class itself.
AIMS: dict[str, Any] = {"1.0": _v1, "2.0": _v2, "2.0-range": _v2r, "2.0-open": _v2o}
CLASSES: dict[str, type] = {"1.0": AimMacro, "2.0": AimMacroV2, "2.0-range": AimMacroV2Range,
                            "2.0-open": AimMacroV2Open}


def _checked(v: Any) -> str:
    """A version must be one of the exact strings in AIMS (a float such as 2.0 is refused)."""
    if not isinstance(v, str) or v not in AIMS:
        raise ValueError(f"unknown aim helper version {v!r}, known {sorted(AIMS)}")
    return v


def version_from_config(config: Mapping[str, Any] | None) -> str:
    return _checked((config or {}).get(CONFIG_KEY, DEFAULT_VERSION))


#: The values the layer copies into its macro at construction and in ``_configure``.
_CARRY = ("max_turn_deg_step", "sigma_deg", "fire_tol_deg", "eye_height", "target_height", "look_supported",
          "turn_deg", "fire_release")


def swap_macro(layer: Any, version: str, *, game: str | None = None) -> Any:
    """Replace ``layer.macro`` by a fresh macro of ``version`` carrying every configured value of
    the old one. Safe before or after ``launch``: the layer re-copies its values on launch."""
    old = layer.macro
    new = AIMS[_checked(version)](old.seed, game=game)
    for k in _CARRY:
        if hasattr(old, k):
            setattr(new, k, getattr(old, k))
    layer.macro = new
    return new


def make_layer(adapter: Any, config: Mapping[str, Any] | None = None, *, game: str | None = None,
               **layer_kw: Any) -> Any:
    """The layer version the configuration names (``ufa.humanlike_v1_1.make_layer``) with the aim
    helper version it names. No helper key, or "1.0": exactly what that function builds."""
    from ..humanlike_v1_1 import make_layer as make_hl
    v = version_from_config(config)
    layer = make_hl(adapter, {k: x for k, x in (config or {}).items() if k != CONFIG_KEY}, **layer_kw)
    if v != DEFAULT_VERSION:
        swap_macro(layer, v, game=game)
    return layer


def aim_version_of(layer: Any) -> str:
    m = getattr(layer, "macro", None)
    for v, c in CLASSES.items():
        if type(m) is c:
            return v
    raise ValueError(f"unknown macro class {type(m)!r}")
