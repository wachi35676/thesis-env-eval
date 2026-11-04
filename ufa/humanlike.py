"""The generic human-like layer (ADAPTER-DESIGN.md section 5). Standard library only.

``HumanLikeLayer(adapter)`` is itself an Adapter. It leaves the authoritative
``actors`` list untouched (oracles need it) and adds:

  obs["perceived"]  the actors a human-limited player could react to now:
                    inside the camera frustum (vertical ``self.fov_deg``, horizontal
                    from the render aspect), with ``los`` True, and continuously so
                    for MORE than ``delay_steps`` steps (default 2: an actor that
                    appears at step t is perceived from step t+2 on). Leaving view
                    removes it at once. ``los`` null counts as not visible.
  obs["humanlike"]  layer status and counters.

On the action side it caps turning at ``max_turn_deg_s`` (400 deg/s = 53.33 deg
per step): a turn whose realised size (``capabilities()["humanlike"]["turn_deg"]``,
else the contract's 9.2 / 27.5) exceeds the cap is downgraded (fast -> slow ->
none). A continuous ``Action.look`` is capped on its angular size
(hypot of yaw and pitch) to the same per-step allowance and counted in
``looks_capped``. It also measures the realised yaw change (``yaw_violations``) and
the realised view change, yaw and pitch together (``look_violations``), every step,
since a game can turn by more than it was told to.

``Action.aim`` is resolved HERE, before the caps, by ``ufa.aim.AimMacro`` on the
observation the policy last saw: the macro may lock only a member of
``obs["perceived"]`` (when the layer is active) that also passes the authoritative
predicate (Stage 3H ruling R12). A look is then sent to the adapter only when it
declares ``capabilities()["look"]``; otherwise it becomes the nearest discrete turn.

When the adapter does not supply ``fov_deg`` and ``los`` the layer marks itself
unsupported, passes observations through with ``perceived = None``, and (with
``strict=True``) refuses to launch.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from .aim import AimMacro, cap_look, deliver, look_angle
from .base import Adapter
from .contract import (STEP_S, TURN_FAST_DEG, TURN_LEFT_FAST, TURN_LEFT_SLOW,
                       TURN_NONE, TURN_RIGHT_FAST, TURN_RIGHT_SLOW, TURN_SLOW_DEG,
                       Action, wrap_deg)

DEFAULT_ASPECT: float = 16.0 / 9.0
DEFAULT_DELAY_STEPS: int = 2
DEFAULT_MAX_TURN_DEG_S: float = 400.0


def horizontal_fov(vfov_deg: float, aspect: float) -> float:
    """Horizontal fov from vertical fov and aspect: tan(h/2) = tan(v/2) * aspect."""
    return 2.0 * math.degrees(math.atan(math.tan(math.radians(vfov_deg) / 2.0) * aspect))


def in_frustum(eye: tuple[float, float, float] | list[float], yaw_deg: float, pitch_deg: float,
               vfov_deg: float, aspect: float, point: tuple[float, float, float] | list[float]) -> bool:
    """True if ``point`` lies inside the camera's view frustum (no near/far planes).

    Frame: z up, yaw counter-clockwise from +x, pitch positive up (see contract.py).
    """
    y, p = math.radians(yaw_deg), math.radians(pitch_deg)
    f = (math.cos(p) * math.cos(y), math.cos(p) * math.sin(y), math.sin(p))
    r = (math.sin(y), -math.cos(y), 0.0)
    u = (r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0])
    d = (point[0] - eye[0], point[1] - eye[1], point[2] - eye[2])
    zc = d[0] * f[0] + d[1] * f[1] + d[2] * f[2]
    if zc <= 1e-9:
        return False
    xc = d[0] * r[0] + d[1] * r[1] + d[2] * r[2]
    yc = d[0] * u[0] + d[1] * u[1] + d[2] * u[2]
    th = math.tan(math.radians(horizontal_fov(vfov_deg, aspect)) / 2.0)
    tv = math.tan(math.radians(vfov_deg) / 2.0)
    return abs(xc) <= zc * th + 1e-12 and abs(yc) <= zc * tv + 1e-12


class HumanLikeLayer(Adapter):
    """Wrap any adapter with the human-like perception and turn limits."""

    #: The layer resolves ``Action.aim`` itself; callers above it must not.
    resolves_aim = True

    def __init__(self, adapter: Adapter, *, aspect: float | None = None,
                 delay_steps: int = DEFAULT_DELAY_STEPS,
                 max_turn_deg_s: float = DEFAULT_MAX_TURN_DEG_S,
                 eye_height: float | None = None, target_height: float | None = None,
                 strict: bool = False, aim_seed: int = 0,
                 aim_kw: Mapping[str, Any] | None = None) -> None:
        self.inner = adapter
        self.name, self.tier, self.engine = adapter.name, adapter.tier, adapter.engine
        self._aspect_arg, self._eye_arg, self._target_arg = aspect, eye_height, target_height
        self.delay_steps = int(delay_steps)
        self.max_turn_deg_step = max_turn_deg_s * STEP_S          # 53.33 deg at 400 deg/s
        self.strict = strict
        self.supported = False
        self.reason: str | None = "not launched"
        self.aspect = aspect or DEFAULT_ASPECT
        self.eye_height = eye_height or 0.0
        self.target_height = target_height
        self._turn_deg = {"slow": TURN_SLOW_DEG, "fast": TURN_FAST_DEG}
        self._seen: dict[Any, int] = {}
        self._prev_yaw: float | None = None
        self._prev_pitch: float | None = None
        self._prev_alive: bool | None = None
        self._last_obs: dict[str, Any] | None = None
        self.last_applied: Action | None = None
        self.look_supported = False
        self.macro = AimMacro(aim_seed, max_turn_deg_s=max_turn_deg_s, **dict(aim_kw or {}))
        self.counters = {"steps": 0, "turns_capped": 0, "yaw_violations": 0,
                         "max_realised_turn_deg": 0.0, "steps_without_fov": 0,
                         "looks_capped": 0, "look_violations": 0, "max_realised_look_deg": 0.0}

    # ------------------------------------------------------------ setup
    def _configure(self, caps: Mapping[str, Any]) -> None:
        hl = caps.get("humanlike") or {}
        missing = [k for k in ("fov_deg", "los") if not hl.get(k)]
        self.supported = not missing
        self.reason = None if self.supported else f"adapter does not supply {', '.join(missing)}"
        self.aspect = self._aspect_arg or hl.get("aspect") or DEFAULT_ASPECT
        self.eye_height = self._eye_arg if self._eye_arg is not None else (hl.get("eye_height") or 0.0)
        if self._target_arg is not None:
            self.target_height = self._target_arg
        elif isinstance(hl.get("target_height"), (int, float)):
            self.target_height = float(hl["target_height"])
        else:
            self.target_height = self.eye_height
        if hl.get("turn_deg"):
            self._turn_deg.update({k: float(v) for k, v in hl["turn_deg"].items()})
        self.look_supported = bool(caps.get("look"))
        # the macro sees the same eye, target point, look support and turn sizes as the layer
        self.macro.eye_height = float(self.eye_height or 0.0)
        self.macro.target_height = self.target_height
        self.macro.look_supported = self.look_supported
        self.macro.turn_deg = dict(self._turn_deg)

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._configure(self.inner.capabilities())
        if self.strict and not self.supported:
            raise RuntimeError(f"human-like layer unsupported: {self.reason}")
        self.inner.launch(seed, config)
        self._configure(self.inner.capabilities())   # some adapters know more after launch

    def capabilities(self) -> dict[str, Any]:
        caps = dict(self.inner.capabilities())
        caps["humanlike_layer"] = {"active": self.supported, "reason": self.reason,
                                   "delay_steps": self.delay_steps,
                                   "max_turn_deg_step": self.max_turn_deg_step,
                                   "aspect": self.aspect,
                                   "target_height": self.target_height,
                                   "aim_macro": {"sigma_deg": self.macro.sigma_deg,
                                                 "fire_tol_deg": self.macro.fire_tol_deg,
                                                 "max_turn_deg_step": self.macro.max_turn_deg_step}}
        return caps

    def close(self) -> None:
        self.inner.close()

    def screenshot(self, path: Any) -> bool:
        return self.inner.screenshot(path)

    # ------------------------------------------------------------ episode
    def reset(self, seed: int) -> dict[str, Any]:
        self._seen.clear()
        self._prev_yaw = None
        self._prev_pitch = None
        self._prev_alive = None
        self.macro.reset(seed)
        obs = self.inner.reset(seed)
        s = obs.get("self") or {}
        self._prev_yaw, self._prev_pitch, self._prev_alive = s.get("yaw_deg"), s.get("pitch_deg"), s.get("alive")
        self._last_obs = self._perceive(obs)
        return self._last_obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        action = self.resolve_action(action)
        self.last_applied = action
        obs, events = self.inner.step(action)
        self._check_realised_turn(obs, events)
        obs = self._perceive(obs)
        self._last_obs = obs
        return obs, obs.get("events", events)

    def resolve_action(self, action: Action) -> Action:
        """Aim macro (on the obs the policy last saw), then the caps, then delivery: the
        action exactly as the inner adapter receives it (``aim`` 0, look only if declared)."""
        if action.aim:
            action = self.macro.resolve(action, self._last_obs)
        action = self.cap_action(action)
        return deliver(action, look_supported=self.look_supported, turn_deg=self._turn_deg,
                       cap_deg=self.max_turn_deg_step)

    # ------------------------------------------------------------ action side
    def cap_action(self, action: Action) -> Action:
        """Downgrade any turn whose realised size exceeds the per-step cap, and scale any
        look whose angular size exceeds it."""
        if action.look is not None:
            look, capped = cap_look(action.look, self.max_turn_deg_step)
            if capped:
                self.counters["looks_capped"] += 1
                action = action.replace(look=look)
        t = action.turn
        if t == TURN_NONE:
            return action
        size = self._turn_deg["fast"] if t in (TURN_LEFT_FAST, TURN_RIGHT_FAST) else self._turn_deg["slow"]
        if size <= self.max_turn_deg_step + 1e-9:
            return action
        self.counters["turns_capped"] += 1
        left = t in (TURN_LEFT_SLOW, TURN_LEFT_FAST)
        if t in (TURN_LEFT_FAST, TURN_RIGHT_FAST) and self._turn_deg["slow"] <= self.max_turn_deg_step:
            return action.replace(turn=TURN_LEFT_SLOW if left else TURN_RIGHT_SLOW)
        return action.replace(turn=TURN_NONE)

    def _check_realised_turn(self, obs: Mapping[str, Any], events: list[dict[str, Any]]) -> None:
        s = obs.get("self") or {}
        yaw, pitch, alive = s.get("yaw_deg"), s.get("pitch_deg"), s.get("alive")
        teleport = any(e.get("type") in ("respawn", "death", "level_change", "round_start")
                       for e in events) or alive != self._prev_alive
        if yaw is not None and self._prev_yaw is not None and not teleport:
            d = abs(wrap_deg(yaw - self._prev_yaw))
            self.counters["max_realised_turn_deg"] = max(self.counters["max_realised_turn_deg"], d)
            if d > self.max_turn_deg_step + 0.5:
                self.counters["yaw_violations"] += 1
            if pitch is not None and self._prev_pitch is not None:
                dv = look_angle((wrap_deg(yaw - self._prev_yaw), pitch - self._prev_pitch))
                self.counters["max_realised_look_deg"] = max(self.counters["max_realised_look_deg"], dv)
                if dv > self.max_turn_deg_step + 0.5:
                    self.counters["look_violations"] += 1
        self._prev_yaw, self._prev_pitch, self._prev_alive = yaw, pitch, alive

    # ------------------------------------------------------------ perception
    def visible_now(self, obs: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Actors inside the frustum with los True at this instant (no delay applied)."""
        s = obs.get("self") or {}
        fov = s.get("fov_deg")
        if fov is None or s.get("pos") is None:
            return []
        px, py, pz = s["pos"]
        # The eye follows the body: a crouching body has a lower eye (Stage 3H ruling R14).
        # An adapter reports the current height as extra.eye_height_now; without it the
        # layer falls back to the standing eye and counts the steps where that is wrong.
        now = (obs.get("extra") or {}).get("eye_height_now")
        if isinstance(now, (int, float)):
            eye_h = float(now)
        else:
            eye_h = self.eye_height
            if s.get("crouched"):
                self.counters["crouched_eye_unknown"] = self.counters.get("crouched_eye_unknown", 0) + 1
        eye = (px, py, pz + eye_h)
        th = self.target_height if self.target_height is not None else self.eye_height
        out = []
        for a in obs.get("actors") or []:
            if a.get("los") is not True or not a.get("alive", True):
                continue
            ax, ay, az = a["pos"]
            if in_frustum(eye, s["yaw_deg"], s["pitch_deg"], fov, self.aspect, (ax, ay, az + th)):
                out.append(a)
        return out

    def _perceive(self, obs: dict[str, Any]) -> dict[str, Any]:
        self.counters["steps"] += 1
        if not self.supported:
            obs["perceived"] = None
            obs["humanlike"] = {"supported": False, "reason": self.reason}
            return obs
        if (obs.get("self") or {}).get("fov_deg") is None:
            self.counters["steps_without_fov"] += 1
        vis = self.visible_now(obs)
        ids = {a["id"] for a in vis}
        self._seen = {i: self._seen.get(i, 0) + 1 for i in ids}
        obs["perceived"] = [dict(a) for a in vis if self._seen[a["id"]] > self.delay_steps]
        obs["humanlike"] = {"supported": True, "visible_now": len(vis),
                            "perceived": len(obs["perceived"]), **self.counters}
        return obs
