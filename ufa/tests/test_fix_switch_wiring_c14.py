"""Fix switch wiring of keep_firing_3d and zombie_survival_fps, no game (wiring step only).

These two adapters had no 2026-11-14 fix and so no switch. The wiring keeps only the group they
honour, ``contract_1_4``. Each ``adapter.py`` is loaded from the base commit 38218335 (``git show``)
and from this branch. Both go through their real ``launch`` with every side effect replaced by a stub
that raises (no process, no port, no file), then are driven on the same canned telemetry through a
fake transport set on the instance (field names from ``hook/UfaHook.cs`` ObsJson and
``hook/ufa_hook.js`` snapshot).

* every pre-existing group set, by config or by ``UFA_ADAPTER_FIXES``: observations, events,
  capabilities and every message sent to the game are byte equal between base and branch;
* ``contract_1_4`` on: the only difference is ``capabilities()["adapter_fixes"]`` with groups
  ``["contract_1_4"]``;
* an unknown group name raises ``ValueError`` at launch, before any side effect.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from ufa.adapter_fixes import DEFAULT_GROUPS, ENV_KEY, FIXES_VERSION
from ufa.contract import Action
from ufa.tests.test_contract_1_4_adapters_diff import _load_new, _load_old, j


class _Stop(Exception):
    """Raised by every stubbed side effect: launch stops there, nothing is started."""


def _stop(*_a: Any, **_k: Any) -> Any:
    raise _Stop()


# ------------------------------------------------------------------ keep_firing_3d
def kf_raw(tick: int, done: bool = False) -> dict[str, Any]:
    ev = []
    if tick == 16:
        ev = [{"type": "damage_taken", "tick": tick, "source": None, "target": "self", "amount": 5.0,
               "detail": None}]
    if done:
        ev += [{"type": "death", "tick": tick, "source": None, "target": "self", "amount": None, "detail": None},
               {"type": "round_end", "tick": tick, "source": None, "target": None, "amount": None,
                "detail": "death"}]
    return {"tick": tick, "clock": tick / 60, "fclock": tick / 60, "uclock": tick / 59, "rclock": tick / 58,
            "pos": [1.0 + tick, 0.5, 2.0], "vel": [0.5, 0.0, 0.25], "look": [3.0, 40.0 + tick],
            "hp": 0.0 if done else 100.0, "hp_max": -1.0 if tick == 8 else 100.0, "alive": not done,
            "grounded": tick % 16 == 0, "fov": None if tick == 24 else 60.0, "aspect": 1.7778,
            "eye": [1.0 + tick, 1.0, 2.0],
            "actors": [{"id": "e1", "name": "Enemy(Clone)", "pos": [5.0, 0.4, 6.0], "hp": 30.0, "los": tick % 2 == 0},
                       {"id": "e2", "name": "Enemy(Clone)", "pos": [-3.0, 0.4, 1.0], "hp": 10.0, "los": False}],
            "events": ev, "done": done, "reason": "death" if done else None,
            "extra": {"score": tick, "level": 1, "combo": 0, "kills_game": 0, "kills_agent": 0,
                      "self_destructs": 0, "shots": tick // 8, "alive_time": tick / 60, "damage_stat": 1.0}}


class FakeKFChannel:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.t = 0

    def request(self, msg: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        self.sent.append(copy.deepcopy(msg))
        if msg["cmd"] == "reset":
            self.t = 0
            r = kf_raw(0)
            r["events"] = [{"type": "round_start", "tick": 0, "source": None, "target": None, "amount": None,
                            "detail": "seed 8801790"}]
            return r
        self.t += 8
        return kf_raw(self.t, done=self.t == 40)


KF_PATCHES = ("_load_apply", "_memory_guard", "find_free_port", "ProcessGroup", "JsonLineChannel")


def run_kf(mod: types.ModuleType, config: dict[str, Any], env: dict[str, str]):
    a = mod.ADAPTER_CLASS()
    _launch(mod, a, KF_PATCHES, config, env, {})
    a._ch = FakeKFChannel()
    obs = [a.reset(8801790)]
    evs = []
    acts = [Action(move=1, fire=1), Action(look=(2.5, -1.0)), Action(turn=1, pitch=2, jump=1),
            Action(move=3, fire=0), Action(look=(-4.0, 0.5), fire=1)]
    for act in acts:
        o, e = a.step(act)
        obs.append(o)
        evs.append(e)
    return obs, evs, a._ch.sent, a.capabilities()


# ------------------------------------------------------------------ zombie_survival_fps
def zs_raw(tick: int, state: str = "playing") -> dict[str, Any]:
    ev = []
    if tick == 1016:
        ev = [{"type": "weapon_fired", "tick": tick, "source": "self", "target": None, "amount": 1,
               "detail": {"weapon": "rifle"}},
              {"type": "hit", "tick": tick, "source": "self", "target": "z1", "amount": 1,
               "detail": {"corpse": False, "zombie_type": "NORMAL"}}]
    if state == "gameOver":
        ev = [{"type": "death", "tick": tick, "source": None, "target": "self", "amount": None,
               "detail": {"wave": 1}},
              {"type": "round_end", "tick": tick, "source": None, "target": None, "amount": None,
               "detail": {"reason": "death", "wave_reached": 1, "kills": 0}}]
    return {"tick": tick, "clock_s": (tick - 1000) / 60, "events": ev, "errors": [],
            "pos": {"x": 1.0, "y": 2.0, "z": -3.0 - (tick - 1000) / 8}, "vel": {"x": 0.0, "y": 0.0, "z": -7.5},
            "yaw": 0.25, "pitch": -0.1, "fov": 75.0, "aspect": 1.7778,
            "health": 0 if state == "gameOver" else 100, "maxHealth": 100, "weapon": "rifle",
            "mag": 10, "magMax": 10, "machinegunAmmo": 50,
            "alive": state == "playing", "state": state, "done": state != "playing",
            "actors": [{"id": "z1", "x": 5.0, "y": 0.0, "z": -6.0, "hp": 3, "alive": True, "type": "NORMAL",
                        "scale": 1.0, "attacking": False},
                       {"id": "z2", "x": -2.0, "y": 0.0, "z": 4.0, "hp": None, "alive": False, "type": "FAST",
                        "scale": 0.8, "attacking": False}],
            "game": {"wave": 1, "kills": 0, "zombiesThisWave": 5, "spawned": 2, "waveInProgress": True,
                     "healthPacks": 1, "ammoPacks": 0, "healthPacksCollected": 0, "ammoPacksCollected": 0,
                     "timers": 3, "rafLoops": 2}}


class FakeCDP:
    def __init__(self, end_at: int | None) -> None:
        self.sent: list[str] = []
        self.t = 1000
        self.end_at = end_at

    def eval(self, expr: str) -> Any:
        self.sent.append(expr)
        if expr.startswith("__UFA.reset"):
            self.t = 1000
            return zs_raw(self.t)
        self.t += 8
        over = self.end_at is not None and self.t >= 1000 + 8 * self.end_at
        return zs_raw(self.t, "gameOver" if over else "playing")


ZS_PATCHES = ("memory_guard", "find_free_port", "ProcessGroup")


def run_zs(mod: types.ModuleType, config: dict[str, Any], env: dict[str, str], end: str = "death"):
    a = mod.ADAPTER_CLASS()
    base = {"max_steps": 3} if end == "cap" else {}
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "vendor").mkdir()
        (Path(td) / "vendor" / "ufa_hook.js").write_text("")
        _launch(mod, a, ZS_PATCHES, {**base, **config}, env, {"GAME": Path(td)})
    a._cdp = FakeCDP(4 if end == "death" else None)
    obs = [a.reset(8801791)]
    evs = []
    acts = [Action(move=1, fire=1), Action(look=(2.5, -1.0)), Action(turn=1, next_weapon=1), Action(move=2)]
    for act in acts:
        o, e = a.step(act)
        obs.append(o)
        evs.append(e)
    return obs, evs, a._cdp.sent, a.capabilities()


# ------------------------------------------------------------------ launch with side effects stubbed
class _EnvPatch:
    """os.environ with UFA_ADAPTER_FIXES exactly as ``env`` says (absent unless given)."""

    def __init__(self, env: dict[str, str]) -> None:
        self.env = env
        self.p = mock.patch.dict(os.environ, {})

    def start(self) -> None:
        self.p.start()
        os.environ.pop(ENV_KEY, None)
        os.environ.update(self.env)

    def stop(self) -> None:
        self.p.stop()


def _patches(mod, names, env, extra=None) -> list[Any]:
    ps: list[Any] = [mock.patch.object(mod, n, _stop) for n in names]
    ps += [mock.patch.object(mod, k, v) for k, v in (extra or {}).items()]
    ps.append(_EnvPatch(env))
    return ps


def _launch(mod, a, names, config, env, extra) -> None:
    """Run the real ``launch`` with every side effect stubbed; it must stop at a stub."""
    ps = _patches(mod, names, env, extra)
    for p in ps:
        p.start()
    try:
        try:
            a.launch(1, config)
        except _Stop:
            return
        raise AssertionError("launch did not stop at a stubbed side effect")
    finally:
        for p in reversed(ps):
            p.stop()


D = list(DEFAULT_GROUPS)
# every pre-existing way to set groups: (label, config, environment)
OLD_SWITCHES = [
    ("off", {}, {}),
    ("cfg True", {"adapter_fixes": True}, {}),
    ("cfg on", {"adapter_fixes": "on"}, {}),
    ("cfg defaults", {"adapter_fixes": D}, {}),
    ("cfg defaults+scale_estimate", {"adapter_fixes": D + ["scale_estimate"]}, {}),
    ("cfg aim_target", {"adapter_fixes": ["aim_target"]}, {}),
    ("cfg all census", {"adapter_fixes": D + ["scale_estimate", "aim_target"]}, {}),
    ("cfg False over env c14", {"adapter_fixes": False}, {ENV_KEY: "contract_1_4"}),
    ("env 1", {}, {ENV_KEY: "1"}),
    ("env on", {}, {ENV_KEY: "on"}),
    ("env defaults", {}, {ENV_KEY: "items,scale,events"}),
    ("env defaults+scale_estimate", {}, {ENV_KEY: "items,scale,events,scale_estimate"}),
    ("env aim_target", {}, {ENV_KEY: "aim_target"}),
]
C14_SWITCHES = [
    ("cfg c14", {"adapter_fixes": ["contract_1_4"]}, {}),
    ("cfg defaults+c14", {"adapter_fixes": D + ["scale_estimate", "contract_1_4"]}, {}),
    ("env c14", {}, {ENV_KEY: "contract_1_4"}),
    ("env defaults+c14", {}, {ENV_KEY: "items,scale,events,contract_1_4"}),
    ("cfg c14 over env defaults", {"adapter_fixes": ["contract_1_4"]}, {ENV_KEY: "1"}),
]

RUNS = {"keep_firing_3d": [("death", run_kf)],
        "zombie_survival_fps": [("death", lambda m, c, e: run_zs(m, c, e, "death")),
                                ("cap", lambda m, c, e: run_zs(m, c, e, "cap"))]}


def _same(tc: unittest.TestCase, x: Any, y: Any) -> None:
    tc.assertEqual(json.dumps(x, default=str), json.dumps(y, default=str))   # key order too
    tc.assertEqual(j(x), j(y))


class FixSwitchWiring(unittest.TestCase):
    def _mods(self, game):
        old = _load_old(game)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(game)

    def test_old_group_sets_byte_equal(self):
        for game, runs in RUNS.items():
            old, new = self._mods(game)
            for end, run in runs:
                ref = run(old, {}, {})
                for label, cfg, env in OLD_SWITCHES:
                    with self.subTest(game=game, end=end, switch=label):
                        o_old, e_old, s_old, c_old = run(old, cfg, env)
                        o_new, e_new, s_new, c_new = run(new, cfg, env)
                        _same(self, o_old, o_new)          # observations, events inside them
                        _same(self, e_old, e_new)          # events returned by step
                        _same(self, s_old, s_new)          # every message sent to the game
                        _same(self, c_old, c_new)          # capabilities
                        self.assertNotIn("adapter_fixes", c_new)
                        _same(self, ref, (o_new, e_new, s_new, c_new))   # the switch changes nothing

    def test_c14_only_stamps(self):
        # Narrowed 2026-11-17 when both games gained their c14 fields (step 2, own test
        # test_contract_1_4_pf_keep_firing_3d_zombie_survival_fps.py): with contract_1_4 on the switch
        # still sends the game exactly the same messages, stamps groups ["contract_1_4"] only, and every
        # observation, event and capability equals the base once the 1.4 additions are stripped.
        from ufa.contract_1_4 import CLAIMS_1_4, strip_1_4
        for game, runs in RUNS.items():
            old, new = self._mods(game)
            for end, run in runs:
                o_old, e_old, s_old, c_old = run(old, {}, {})
                for label, cfg, env in C14_SWITCHES:
                    with self.subTest(game=game, end=end, switch=label):
                        o_new, e_new, s_new, c_new = run(new, cfg, env)
                        _same(self, o_old, [strip_1_4(o, c_new) for o in o_new])
                        _same(self, e_old, [strip_1_4({"events": e}, c_new)["events"] if isinstance(e, list) else e
                                            for e in e_new])
                        _same(self, s_old, s_new)
                        self.assertEqual(c_new["adapter_fixes"],
                                         {"version": FIXES_VERSION, "groups": ["contract_1_4"]})
                        c_rest = {k: v for k, v in c_new.items()
                                  if k not in ("adapter_fixes", "contract", "actions_1_4", "contract_1_4")}
                        c_rest["obs"] = {k: v for k, v in c_new["obs"].items() if k not in CLAIMS_1_4}
                        _same(self, c_old, c_rest)

    def test_canned_runs_reach_their_ends(self):
        _old, new = self._mods("keep_firing_3d")
        o, _e, s, _c = run_kf(new, {}, {})
        self.assertTrue(o[-1]["episode"]["done"])
        self.assertIn("lk", s[2])                                   # the look step reached the game
        _old, new = self._mods("zombie_survival_fps")
        o, _e, _s, _c = run_zs(new, {}, {}, "death")
        self.assertEqual(o[-1]["episode"], {"done": True, "reason": "death"})
        o, _e, _s, _c = run_zs(new, {}, {}, "cap")
        self.assertEqual(o[3]["episode"], {"done": True, "reason": "max_steps"})

    def test_unknown_group_raises_before_any_side_effect(self):
        for game in RUNS:
            _old, new = self._mods(game)
            names = KF_PATCHES if game == "keep_firing_3d" else ZS_PATCHES
            for cfg, env in (({"adapter_fixes": ["contract_14"]}, {}), ({}, {ENV_KEY: "items,bogus"})):
                with self.subTest(game=game, cfg=cfg, env=env):
                    ps = _patches(new, names, env)
                    for p in ps:
                        p.start()
                    try:
                        with self.assertRaises(ValueError):
                            new.ADAPTER_CLASS().launch(1, cfg)
                    finally:
                        for p in reversed(ps):
                            p.stop()

    def test_init_and_unlaunched_caps(self):
        for game in RUNS:
            _old, new = self._mods(game)
            a = new.ADAPTER_CLASS()
            self.assertEqual(a._fix, frozenset())
            self.assertNotIn("adapter_fixes", a.capabilities())


if __name__ == "__main__":
    unittest.main()
