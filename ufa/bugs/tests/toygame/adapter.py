"""In-process adapter for the toy arena, used only by the ufa.bugs tests.

Config: ``game_root`` (directory holding the rules.py to load, the hook-only or a
patched copy), ``ufa_bugs`` (the armed list, delivered as the UFA_BUGS environment
variable while the rules module is imported, the native-code route), ``console``
(list of admin lines run at launch, a non-injection sabotage route) and
``max_steps``.
"""
from __future__ import annotations

import importlib.util
import itertools
import math
import os
from typing import Any, Mapping

from ufa.base import Adapter, make_capabilities
from ufa.contract import TURN_DEG, Action, empty_obs

_N = itertools.count()


class ToyAdapter(Adapter):
    name = "toy"
    tier = "T1"
    engine = "toy"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self.mod: Any = None
        self.game: Any = None
        self.steps = 0

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"max_steps": 0, "console": [], **dict(config or {})}
        path = os.path.join(self.cfg["game_root"], "rules.py")
        spec = importlib.util.spec_from_file_location(f"_toy_rules_{next(_N)}", path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        old = os.environ.get("UFA_BUGS")
        os.environ["UFA_BUGS"] = ",".join(self.cfg.get("ufa_bugs") or [])
        try:
            spec.loader.exec_module(mod)
        finally:
            if old is None:
                os.environ.pop("UFA_BUGS", None)
            else:
                os.environ["UFA_BUGS"] = old
        self.mod = mod

    def reset(self, seed: int) -> dict[str, Any]:
        self.game = self.mod.Game(seed, console=list(self.cfg.get("console") or []))
        self.steps = 0
        evs = [{"type": "round_start", "tick": 0, "source": None, "target": None, "amount": None, "detail": None}]
        return self._obs(evs)

    def admin(self, line: str) -> None:
        self.game.console(line)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        act = {"move": action.move, "fire": action.fire, "reload": action.reload,
               "dyaw": TURN_DEG[action.turn] if action.look is None else action.look[0]}
        evs = self.game.step(act)
        self.steps += 1
        obs = self._obs(evs)
        if self.cfg["max_steps"] and self.steps >= int(self.cfg["max_steps"]):
            obs["episode"] = {"done": True, "reason": "max_steps"}
        return obs, obs["events"]

    def _obs(self, evs: list[dict[str, Any]]) -> dict[str, Any]:
        g = self.game
        a = g.agent
        o = empty_obs()
        o["tick"] = g.tick
        o["game_time_s"] = round(g.time, 6)
        o["self"].update(pos=list(a["pos"]), yaw_deg=a["yaw"], pitch_deg=0.0, hp=float(a["hp"]),
                         hp_max=100.0, armor=float(a["armor"]), weapon=a["weapon"], ammo_mag=a["mag"],
                         ammo_reserve=a["reserve"], alive=a["alive"], crouched=False, fov_deg=75.0)
        o["actors"] = [{"id": b["id"], "kind": "bot", "team": 2, "pos": list(b["pos"]), "hp": float(b["hp"]),
                        "alive": b["alive"], "hostile": True,
                        "los": math.hypot(b["pos"][0] - a["pos"][0], b["pos"][1] - a["pos"][1]) < 40.0}
                       for b in g.bots]
        o["events"] = [dict(e) for e in evs]
        o["extra"] = {
            "items": [{"id": i["id"], "kind": i["kind"], "pos": list(i["pos"]), "available": i["available"],
                       "respawn_s": i["respawn_s"]} for i in g.items],
            "score": {"self": g.score, "kills": g.kills, "teams": None},
            "reload_active": a["reload_left"] > 0,
            "phase": {"name": "live", "index": g.wave},
        }
        return o

    def close(self) -> None:
        self.game = None

    def capabilities(self) -> dict[str, Any]:
        obs = {k: "authoritative" for k in ("self.pos", "self.hp", "self.weapon", "extra.items", "extra.score",
                                            "extra.reload_active", "extra.phase")}
        return make_capabilities(tier="T1", engine="toy", actions=["move", "turn", "fire", "reload"], obs=obs,
                                 speed="lockstep", determinism="expected", headless=True, fov_deg=True, los=True,
                                 eye_height=0.0)

    def screenshot(self, path: Any) -> bool:
        return False


class ToyCoach:
    """A tiny scripted body for the tests. Route "fight": turn toward the nearest live
    bot and fire when aligned, reloading an empty magazine. Route "items": walk to the
    health pack and stand on it. Deterministic in its observations."""

    name = "toycoach"

    def __init__(self, caps: Mapping[str, Any] | None = None, *, route: str = "fight") -> None:
        self.route = route

    def reset(self, seed: int) -> None:
        self.t = 0

    def __call__(self, obs: dict[str, Any]) -> Action:
        self.t += 1
        me = obs["self"]
        if not me["alive"]:
            return Action()
        if me["ammo_mag"] == 0:
            return Action(reload=1)
        goal = None
        items = {i["id"]: i for i in obs["extra"]["items"]}
        if self.route == "items":
            goal = items["h1"]["pos"]
        if goal is None:
            live = [b for b in obs["actors"] if b["alive"]]
            if not live:
                return Action()
            goal = min(live, key=lambda b: math.dist(b["pos"], me["pos"]))["pos"]
        ang = math.degrees(math.atan2(goal[1] - me["pos"][1], goal[0] - me["pos"][0]))
        d = (ang - me["yaw_deg"] + 180.0) % 360.0 - 180.0
        if abs(d) > 4.6:
            turn = (1 if d > 0 else 2) if abs(d) < 18 else (3 if d > 0 else 4)
            return Action(turn=turn)
        if self.route == "items":
            return Action(move=1 if math.dist(goal, me["pos"]) > 0.3 else 0)
        return Action(fire=1)


ADAPTER_CLASS = ToyAdapter


class ItemsCoach(ToyCoach):
    """The toy body that walks to the health pack and stands on it."""

    name = "itemscoach"

    def __init__(self, caps: Mapping[str, Any] | None = None) -> None:
        super().__init__(caps, route="items")
