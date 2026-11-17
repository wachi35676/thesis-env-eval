"""Differential no-op proof of the three pilot adapters, no game (plan test (f), offline half).

Each pilot ``adapter.py`` is loaded TWICE: as it stands at the base commit 38218335 (``git show``) and as
it stands now. Both are fed the same canned game telemetry through fake transports (a fake CDP page for
sandstorm_cla_go, a fake JSON line channel for godot_small_fps, canned hook states for unvanquished).

* group ``contract_1_4`` off, under every-fix-off and under the default groups: observations, events,
  capabilities and every message sent to the game are byte equal between old and new;
* group on: the observation after ``strip_1_4`` is byte equal to the old one, and the message to the
  game differs only by the ``zoom`` and ``drop`` keys (sandstorm) or not at all (the others).

The canned telemetry is synthetic (field names from each hook's own state builder), so this proves the
adapter code paths, not the games. The live half runs in the pilot batch.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
import types
import unittest
from pathlib import Path
from typing import Any

from ufa.adapter_fixes import DEFAULT_GROUPS
from ufa.contract import Action
from ufa.contract_1_4 import strip_1_4

REPO = Path(__file__).resolve().parents[2]
BASE = "38218335"
GROUP_SETS = [frozenset(), frozenset(DEFAULT_GROUPS), frozenset(DEFAULT_GROUPS) | {"scale_estimate"}]


def _load_old(game: str) -> types.ModuleType | None:
    r = subprocess.run(["git", "show", f"{BASE}:ufa/adapters/{game}/adapter.py"], cwd=REPO,
                       capture_output=True)
    if r.returncode != 0:
        return None
    name = f"_old_{game}_adapter"
    mod = types.ModuleType(name)
    mod.__file__ = str(REPO / "ufa" / "adapters" / game / "adapter.py")   # same HERE paths
    exec(compile(r.stdout.decode("utf-8"), mod.__file__, "exec"), mod.__dict__)
    sys.modules[name] = mod
    return mod


def _load_new(game: str) -> types.ModuleType:
    return importlib.import_module(f"ufa.adapters.{game}.adapter")


def j(o: Any) -> str:
    return json.dumps(o, sort_keys=True, default=str)


# ------------------------------------------------------------------ sandstorm
def ss_raw(frame: int, over: bool = False, reason: Any = None, events: list | None = None) -> dict[str, Any]:
    return {"frame": frame, "over": over, "reason": reason,
            "player": {"pos": [1.0, 0.0, -2.0], "vel": [0.1, 0.0, 0.2], "yaw": 0.3, "pitch": 0.1, "hp": 90,
                       "armor": 0, "helmet": False, "alive": True, "ducked": False, "sliding": False,
                       "onGround": True, "scoped": 0, "fov": 58.7, "aspect": 1.7778, "eye": 1.626, "team": "CT",
                       "money": 800, "planting": False, "defusing": False, "sprinting": False,
                       "needsRelease": True, "slot": "secondary", "hasC4": False, "hasDefuser": False,
                       "reloading": False},
            "weapon": "usp", "ammo": 12, "reserve": 24,
            "actors": [{"id": 1, "name": "b1", "team": "T", "pos": [5.0, 0.0, 5.0], "hp": 100, "alive": True,
                        "los": True, "yaw": 1.0, "weapon": "glock", "ducked": False}],
            "events": events or [], "mode": "comp", "phase": "live", "round": 1,
            "score": {"CT": 0, "T": 0}, "timeLeft": 100.0 - frame / 60, "frozen": False,
            "inSite": "A" if frame % 2 else None, "inBuyZone": frame < 30,
            "bomb": {"planted": False, "dropped": False, "site": None, "timer": 40, "exploded": False,
                     "defused": False, "pos": [0, 0, 0], "carrierIsAgent": False},
            "kills": 0, "deaths": 0,
            "items": [{"id": 3, "kind": "glock", "pos3": [2.0, 0.0, 1.0], "rest": True}],
            "canBuy": True, "hud": {"money": "800", "mag": "12", "reserve": "24", "buyhint": True},
            "defuseT": None, "defuserIsAgent": False,
            "inv": {"primary": None, "secondary": {"id": "usp", "mag": 12, "reserve": 24}}, "gtime": frame / 60}


class FakeCDP:
    def __init__(self, c14: bool) -> None:
        self.sent: list[str] = []
        self.n = 0
        self.c14 = c14

    def eval(self, expr: str, timeout: float = 30) -> Any:
        self.sent.append(expr)
        if "__ufa.reset" in expr:
            r = ss_raw(0)
        else:
            self.n += 1
            ev = []
            done = self.n == 6
            if done:
                ev = [{"type": "round_end", "frame": 48, "source": None, "target": None, "amount": None,
                       "detail": {"winner": "CT", "reason": "elim", "win": True, "score": {"CT": 1, "T": 0}}}]
            r = ss_raw(8 * self.n, over=done, reason="victory" if done else None, events=ev)
        if self.c14:
            r["c14"] = {"onGround": True, "scopeWeapon": False, "scoped": 0, "bombCarrier": 1,
                        "regions": [{"id": "site_A", "kind": "objective", "name": "bomb site A",
                                     "min": [24, -42], "max": [42, -24], "center": [33, 1.1, -35]}],
                        "buys": [], "zoomPresses": 0}
        return json.dumps(r)


def run_sandstorm(mod: types.ModuleType, groups: frozenset[str], buttons: list | None = None):
    a = mod.SandstormClaGoAdapter()
    a._fix = groups
    a.config = {"max_steps": 0, "mode": "comp", "team": "CT", "diff": "normal", "size": 5,
                "skip_freeze": False, "end_on_death": True}
    a._cdp = FakeCDP("contract_1_4" in groups)
    obs = [a.reset(8801703)]
    for i in range(6):
        if buttons is not None:
            a.c14_buttons = buttons[i]
        o, _ = a.step(Action(move=1 + i % 4, fire=i % 2))
        a.c14_buttons = None
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


# ------------------------------------------------------------------ godot
def gsf_raw(tick: int, dead: bool = False) -> dict[str, Any]:
    return {"tick": tick, "physics_frames": 100 + tick, "pps": 60,
            "player": {"pos": [0.0, 1.0, float(tick)], "eye": [0.0, 2.7, float(tick)], "fwd": [0.0, 0.0, -1.0],
                       "pitch": 0.0, "vel": [0.0, 0.0, 1.0], "health": 0 if dead else 100, "health_max": 100,
                       "dead": dead, "paused": dead, "fov": 75.0, "on_floor": tick % 3 == 0,
                       "on_wall": tick % 2 == 0, "crouch_held": False, "last_attack_pos": [1.0, 1.0, 1.0]},
            "robots": [{"name": "Robot1", "pos": [3.0, 0.0, 3.0], "defeated": False, "interested": True,
                        "los": True, "dist": 4.0}],
            "healthpacks": [{"name": "HP1", "pos": [2.0, 0.0, 2.0]}], "fired": 1, "ball_hits": [],
            "balls_live": 1, "balls_pos": []}


class FakeChannel:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.t = 0

    def request(self, msg: dict[str, Any], timeout: float = 0) -> dict[str, Any]:
        self.sent.append(copy.deepcopy(msg))
        if msg["cmd"] == "reset":
            self.t = 0
        else:
            self.t += 8
        return gsf_raw(self.t, dead=self.t >= 40)


def run_godot(mod: types.ModuleType, groups: frozenset[str]):
    a = mod.GodotSmallFpsAdapter()
    a._fix = groups
    a.config = {"max_steps": 0, "fresh_reset": False}
    a._resets = 1
    a._cfg_in = {}
    a._ch = FakeChannel()
    obs = [a.reset(8801701)]
    for i in range(5):
        o, _ = a.step(Action(move=1, fire=i % 2, jump=i == 2))
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


# ------------------------------------------------------------------ unvanquished
def unv_state(step: int, intermission: bool = False, lastwin: int = 0) -> dict[str, Any]:
    return {"step": step, "time": 1000 + 133 * step, "match": 133 * step, "intermission": int(intermission),
            "lastwin": lastwin,
            "agent": {"cn": 0, "spawned": 1, "team": 2, "alive": 1, "pmtype": 0, "pos": [1.0, 2.0, 3.0],
                      "vel": [0.0, 0.0, 0.0], "ang": [10.0, 5.0], "hp": 100, "hpmax": 100, "class": "human_naked",
                      "weapon": "rifle", "ammo": 30, "clips": 3, "maxammo": 30, "wstate": 0, "pmf": 0, "vh": 24,
                      "ground": step % 2, "score": 0, "credits": 1, "stamina": 100, "kills": 0, "deaths": 0,
                      "shots": 1 if step % 3 == 0 else 0, "fovy": 67.5, "infammo": 0, "rebases": 0,
                      "rays": [100, 200]},
            "players": [{"cn": 1, "name": "bot", "bot": 1, "team": 1, "class": "level0", "pos": [5.0, 5.0, 5.0],
                         "vh": 10, "hp": 25, "alive": 1, "los": 1}],
            "buildables": [{"id": 9, "c": "overmind", "team": 1, "pos": [50.0, 50.0, 0.0], "hp": 1000, "los": 0}],
            "ev": [{"e": "out", "tgt": 1, "kind": "client", "rel": "enemy", "amt": 10.0, "mod": 1}] if step == 2 else []}


def run_unv(mod: types.ModuleType, groups: frozenset[str]):
    a = mod.UnvanquishedAdapter()
    a._fix = groups
    a.cfg = {"map": "plat23", "kticks": 7, "max_steps": 0}
    a._st = unv_state(0)
    a._t0 = 1000
    obs = [a._to_canonical(a._st, [])]
    for s in range(1, 6):
        st = unv_state(s, intermission=s == 5, lastwin=2)
        a._tick += 7
        a._st = st
        obs.append(a._to_canonical(st, a._events(st)))
    return obs, [], a.capabilities()


RUNNERS = {"sandstorm_cla_go": run_sandstorm, "godot_small_fps": run_godot, "unvanquished": run_unv}


class AdapterDiff(unittest.TestCase):
    def _mods(self, game):
        old = _load_old(game)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(game)

    def test_group_off_byte_equal_and_group_on_equal_after_strip(self):
        for game, run in RUNNERS.items():
            old, new = self._mods(game)
            for g in GROUP_SETS:
                with self.subTest(game=game, groups=sorted(g)):
                    o_old, s_old, c_old = run(old, g)
                    o_new, s_new, c_new = run(new, g)
                    self.assertEqual(j(o_old), j(o_new))                  # observations and events
                    self.assertEqual(j(s_old), j(s_new))                  # every message to the game
                    self.assertEqual(j(c_old), j(c_new))                  # capabilities
                    o_on, s_on, c_on = run(new, g | {"contract_1_4"})
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    if game == "sandstorm_cla_go":
                        self.assertEqual(len(s_on), len(s_old))
                        for x, y in zip(s_old, s_on):
                            self.assertEqual(x, y.replace(', "zoom": 0, "drop": 0', ""))
                    else:
                        self.assertEqual(j(s_old), j(s_on))
                    ep = o_on[-1]["episode"]
                    self.assertTrue(ep["done"])
                    self.assertIn(ep["outcome"], ("won", "lost", "unknown"))
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))

    def test_outcomes_on_canned_ends(self):
        _old, new = self._mods("sandstorm_cla_go")
        o, _s, _c = run_sandstorm(new, frozenset({"contract_1_4"}))
        self.assertEqual(o[-1]["episode"]["outcome"], "won")          # endRound named CT, the agent's team
        _old, new = self._mods("godot_small_fps")
        o, _s, _c = run_godot(new, frozenset({"contract_1_4"}))
        self.assertEqual(o[-1]["episode"]["outcome"], "lost")         # the game's own death
        _old, new = self._mods("unvanquished")
        o, _s, _c = run_unv(new, frozenset({"contract_1_4"}))
        self.assertEqual(o[-1]["episode"]["outcome"], "won")          # lastWin humans, agent humans

    def test_sandstorm_buttons_reach_the_page(self):
        _old, new = self._mods("sandstorm_cla_go")
        b = [{"zoom": 1, "drop": 0}, None, {"zoom": 0, "drop": 1}, None, None, None]
        _o, sent, _c = run_sandstorm(new, frozenset({"contract_1_4"}), buttons=b)
        steps = [s for s in sent if "__ufa.step" in s]
        self.assertIn('"zoom": 1, "drop": 0', steps[0])
        self.assertIn('"zoom": 0, "drop": 0', steps[1])
        self.assertIn('"zoom": 0, "drop": 1', steps[2])


if __name__ == "__main__":
    unittest.main()
