"""A toy shooting range that speaks the UFA contract. It is NOT a game and NOT evidence about
any game. It exists so the recipe prototype and the hit calculator can be exercised through
the REAL ``ufa.humanlike_v1_1.HumanLikeLayerV1_1`` and the REAL ``ufa.aim.AimMacro`` without
starting a game process.

The world: the agent stands at the origin and can only turn. One enemy at a time walks
sideways on a circle around the agent (so it crosses the view at a steady angular speed),
shoots back with a small chance per step, and is replaced when killed or after a while (with
``gap_steps`` above 0 the next one stays out of sight for that many steps first). The
agent has a gun and a knife. ``next_weapon`` swaps them and keeps the weapon busy for
``switch_steps`` steps, which is the jam the forensics found. A shot leaves on the first tick
of the step, along the view the step STARTED with (the reason ``ufa/aim.py`` checks the
start of step view), and hits when that view plus the spread is inside the target box.

Everything a real adapter would report is reported: canonical ``self``, ``actors`` with
``los`` True, ``hit``, ``damage_dealt``, ``kill``, ``weapon_fired`` and ``death`` events.
"""
from __future__ import annotations

import math
import random
from typing import Any, Mapping

from ufa.base import Adapter
from ufa.contract import PITCH_DEG, TURN_DEG, Action, wrap_deg
from ufa.humanlike_v1_1 import HumanLikeLayerV1_1

STEP_S = 1.0 / 7.5
DEFAULTS: dict[str, Any] = {
    "ranges": (6.0, 10.0, 16.0),          # metres
    "speeds": (0.0, 2.0, 5.0, 9.0),       # metres per second, sideways
    "spawn_arc_deg": 100.0,               # the enemy appears within this of the current view
    "life_steps": 60,
    "gap_steps": 0,                       # steps with no enemy in sight after each one leaves
    "half_w": 0.25, "half_h": 0.85,       # target box around the aim point, metres
    "spread_deg": 1.0,
    "switch_steps": 4,
    "enemy_hit_p": 0.03, "enemy_dmg": 25.0,
    "gun_dmg": 34.0, "enemy_hp": 100.0,
    "fov_deg": 73.74, "aspect": 16.0 / 9.0,
    "eye_height": 1.6, "target_height": 1.0,
    "fire_release": False,
}


class ToyRange(Adapter):
    name = "_toy_range"
    tier = "T1"
    engine = "python-toy"

    def __init__(self, **config: Any) -> None:
        self.cfg = {**DEFAULTS, **config}
        self.rng = random.Random(0)
        self._events: list[dict[str, Any]] = []

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg.update(config or {})

    def close(self) -> None:
        pass

    def capabilities(self) -> dict[str, Any]:
        c = self.cfg
        return {"tier": self.tier, "engine": self.engine, "look": True, "units": "m", "units_per_m": 1.0,
                "fire_release": bool(c["fire_release"]),
                "actions": {k: True for k in ("move", "turn", "pitch", "fire", "jump", "crouch", "reload",
                                              "use", "next_weapon", "aim")},
                "humanlike": {"fov_deg": True, "los": True, "supported": True, "eye_height": c["eye_height"],
                              "aspect": c["aspect"], "turn_deg": None, "target_height": c["target_height"]}}

    # ---------------------------------------------------------------- episode
    def reset(self, seed: int) -> dict[str, Any]:
        self.rng = random.Random(int(seed))
        self.t = 0
        self.yaw, self.pitch = 0.0, 0.0
        self.hp = 100.0
        self.weapon, self.busy = "gun", 0
        self.kills = self.deaths = 0
        self._spawn()
        self._events = [{"type": "round_start", "tick": 0, "source": None, "target": None, "amount": None,
                         "detail": {}}]
        return self._obs()

    def _spawn(self) -> None:
        c = self.cfg
        self.e_id = getattr(self, "e_id", 0) + 1
        self.e_r = self.rng.choice(c["ranges"])
        self.e_bearing = wrap_deg(self.yaw + self.rng.uniform(-c["spawn_arc_deg"], c["spawn_arc_deg"]))
        v = self.rng.choice(c["speeds"]) * self.rng.choice((-1.0, 1.0))
        self.e_omega = math.degrees(v * STEP_S / self.e_r)        # degrees per step, signed
        self.e_hp = c["enemy_hp"]
        self.e_age = 0
        self.e_hidden = int(c["gap_steps"]) if getattr(self, "t", 0) > 0 else 0

    def _enemy_pos(self) -> list[float]:
        b = math.radians(self.e_bearing)
        return [self.e_r * math.cos(b), self.e_r * math.sin(b), 0.0]

    def _obs(self) -> dict[str, Any]:
        c = self.cfg
        return {"tick": self.t * 8, "game_time_s": round(self.t * STEP_S, 4),
                "self": {"pos": [0.0, 0.0, 0.0], "yaw_deg": self.yaw, "pitch_deg": self.pitch,
                         "vel": [0.0, 0.0, 0.0], "hp": self.hp, "hp_max": 100.0, "armor": 0.0,
                         "weapon": self.weapon, "ammo_mag": None, "ammo_reserve": None, "alive": True,
                         "crouched": False, "fov_deg": c["fov_deg"]},
                "actors": [{"id": self.e_id, "kind": "bot", "team": "red", "pos": self._enemy_pos(),
                            "hp": self.e_hp, "alive": True, "hostile": True,
                            "los": self.e_hidden == 0}],
                "events": list(self._events), "episode": {"done": False, "reason": None},
                "extra": {"eye_height_now": c["eye_height"], "weapon_busy": self.busy,
                          "kills": self.kills, "deaths": self.deaths}}

    def view_error(self) -> tuple[float, float]:
        """(yaw, pitch) from the current view to the enemy's aim point, degrees."""
        c = self.cfg
        pitch_to = math.degrees(math.atan2(c["target_height"] - c["eye_height"], self.e_r))
        return wrap_deg(self.e_bearing - self.yaw), pitch_to - self.pitch

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        c, ev = self.cfg, []
        self.t += 1

        def emit(kind: str, source: Any, target: Any, amount: Any = None, detail: Any = None) -> None:
            ev.append({"type": kind, "tick": self.t * 8, "source": source, "target": target,
                       "amount": amount, "detail": detail})

        # tick 0: the shot leaves along the start of step view
        if action.fire and self.weapon == "gun" and self.busy == 0:
            emit("weapon_fired", "self", None, 1.0, "gun")
            ey, ep = self.view_error()
            a, r = self.rng.random() * 2.0 * math.pi, self.rng.random() * c["spread_deg"]
            tw = math.degrees(math.atan(c["half_w"] / self.e_r))
            th = math.degrees(math.atan(c["half_h"] / self.e_r))
            if self.e_hidden == 0 and abs(ey + r * math.cos(a)) <= tw and abs(ep + r * math.sin(a)) <= th:
                emit("hit", "self", self.e_id, 1.0, {"kind": "enemy"})
                emit("damage_dealt", "self", self.e_id, c["gun_dmg"], {"kind": "enemy"})
                self.e_hp -= c["gun_dmg"]
        # weapon handling
        if self.busy > 0:
            self.busy -= 1
        if action.next_weapon:
            self.weapon = "knife" if self.weapon == "gun" else "gun"
            self.busy = int(c["switch_steps"])
        # the view turns over the step
        if action.look is not None:
            self.yaw = wrap_deg(self.yaw + action.look[0])
            self.pitch = max(-89.0, min(89.0, self.pitch + action.look[1]))
        else:
            self.yaw = wrap_deg(self.yaw + TURN_DEG[action.turn])
            self.pitch = max(-89.0, min(89.0, self.pitch + PITCH_DEG[action.pitch]))
        # the enemy
        if self.e_hp <= 0.0:
            emit("kill", "self", self.e_id, 1.0, {"kind": "enemy"})
            self.kills += 1
            self._spawn()
        elif self.e_hidden > 0:
            self.e_hidden -= 1                      # behind cover: unseen, cannot be hit, still shoots
            if self.rng.random() < c["enemy_hit_p"]:
                self.hp -= c["enemy_dmg"]
                emit("damage_taken", self.e_id, "self", c["enemy_dmg"], None)
                if self.hp <= 0.0:
                    emit("death", self.e_id, "self", None, None)
                    self.deaths += 1
                    self.hp = 100.0
        else:
            self.e_bearing = wrap_deg(self.e_bearing + self.e_omega)
            self.e_age += 1
            if self.rng.random() < c["enemy_hit_p"]:
                self.hp -= c["enemy_dmg"]
                emit("damage_taken", self.e_id, "self", c["enemy_dmg"], None)
                if self.hp <= 0.0:
                    emit("death", self.e_id, "self", None, None)
                    self.deaths += 1
                    self.hp = 100.0
            if self.e_age >= c["life_steps"]:
                self._spawn()
        self._events = ev
        return self._obs(), ev


def make(seed: int = 0, **config: Any) -> HumanLikeLayerV1_1:
    """A toy range behind the real human-like layer 1.1, launched and ready for ``reset``."""
    env = HumanLikeLayerV1_1(ToyRange(**config), aim_seed=seed)
    env.launch(seed)
    return env
