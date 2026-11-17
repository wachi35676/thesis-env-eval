"""Fix switch wiring of battle_of_bottles, no game (wiring step, 2026-11-17).

battle_of_bottles had no 2026-11-14 fix and so no switch. The wiring keeps only the group it honours,
``contract_1_4``, exactly as for keep_firing_3d and zombie_survival_fps
(ufa/tests/test_fix_switch_wiring_c14.py). ``adapter.py`` is loaded from the base commit 38218335
(``git show``) and from this branch. Both go through their real ``launch`` with every side effect
replaced by a stub that raises (the memory probe is the first one reached, so no process, port,
WSL call or file is touched), then are driven on the same canned hook replies through a fake channel
set on the instance (field names from ``hook/ufa_hook.gd`` ``_obs``).

* every pre-existing group set, by config or by ``UFA_ADAPTER_FIXES``: observations, events,
  capabilities and every message sent to the game are byte equal between base and branch, and no
  ``adapter_fixes`` stamp appears;
* ``contract_1_4`` on: ``_fix`` is exactly ``{"contract_1_4"}``, the stamp names that group alone,
  the messages and events are byte equal and the observations equal the base ones after
  ``strip_1_4`` (the 1.4 fields themselves are tested in
  ufa/tests/test_contract_1_4_pf_battle_of_bottles.py);
* an unknown group name raises ``ValueError`` at launch, before any side effect.
"""
from __future__ import annotations

import copy
import json
import os
import types
import unittest
from typing import Any
from unittest import mock

from ufa.adapter_fixes import DEFAULT_GROUPS, ENV_KEY, FIXES_VERSION
from ufa.contract import Action
from ufa.contract_1_4 import strip_1_4
from ufa.tests.test_contract_1_4_adapters_diff import _load_new, _load_old, j

GAME = "battle_of_bottles"


class _Stop(Exception):
    """Raised by every stubbed side effect: launch stops there, nothing is started."""


def _stop(*_a: Any, **_k: Any) -> Any:
    raise _Stop()


#: Every name in adapter.py that reaches outside the process (memory probe, WSL, ports, processes,
#: display, socket, mirror sync). ``_free_gb`` is called first, so launch stops there.
PATCHES = ("_free_gb", "run_wsl", "find_free_port", "ProcessGroup", "Xvfb", "JsonLineChannel", "sync_build")


def bob_raw(t: int, *, wall: bool = False) -> dict[str, Any]:
    """A fresh hook reply (hook/ufa_hook.gd ``_obs``) for control step ``t``; never shared between runs.
    The player dies at step 2 and the game respawns it at step 4 (Player.gd ``die``). With ``wall``
    the two fields of hook/ufa_hook_c14.gd are added (group contract_1_4 only)."""
    dead = t in (2, 3)
    ev: list[dict[str, Any]] = []
    if t == 0:
        ev.append({"type": "round_start", "tick": 0, "source": None, "target": "self", "amount": None,
                   "detail": {"map": "zombie_map", "seed": 8801792}})
    if t == 1:
        ev += [{"type": "weapon_fired", "tick": 3, "source": "self", "target": None, "amount": None,
                "detail": {"weapon": "machinegun"}},
               {"type": "hit", "tick": 4, "source": "self", "target": "z0", "amount": 10.0, "detail": None},
               {"type": "objective", "tick": 6, "source": None, "target": None, "amount": None,
                "detail": {"wave_started": 1}}]
    if t == 2:
        ev += [{"type": "damage_taken", "tick": 12, "source": None, "target": "self", "amount": 20.0,
                "detail": {"cause": "zombie"}},
               {"type": "death", "tick": 12, "source": None, "target": "self", "amount": None,
                "detail": {"cause": "zombie", "pos": [1.0, 0.5, 2.0]}}]
    if t == 4:
        ev.append({"type": "respawn", "tick": 30, "source": "self", "target": None, "amount": None,
                   "detail": None})
    r: dict[str, Any] = {
        "tick": 8 * t, "pos": [1.0 + t, 0.5, 2.0 - t], "eye": [1.0 + t, 1.564, 2.0 - t],
        "fwd": [0.6, 0.1 * (t % 3), -0.8], "vel": [0.5, -0.25 * (t % 2), 0.25],
        "hp": 0.0 if dead else 100.0 - 5 * t, "hp_max": 100.0, "weapon": "machinegun",
        "ammo": 30 - t, "mag_max": 30, "dead": dead, "spectating": dead, "reloading": t == 3,
        "zooming": t == 1, "fov": 52.5 if t == 1 else 70.0, "on_floor": t % 3 != 1,
        "zombies": [{"id": 0, "pos": [5.0, 0.4, 6.0], "hp": 90.0 if t else 100.0, "los": t % 2 == 0,
                     "target_self": True},
                    {"id": 1, "pos": [-3.0, 0.4, 1.0], "hp": 100.0, "los": False, "target_self": t > 2}],
        "wave": 1 if t == 0 else 2, "queued": max(0, 4 - t), "events": ev, "kills": 0,
        "deaths": 1 if t >= 2 else 0, "shots": min(t, 1), "phys_frame": 1000 + 8 * t,
        "gt": 8 * t / 60.0, "fire_needs_release": False, "eye_h": 1.06402, "tscale": 1.0,
    }
    if wall:
        r["on_wall"] = t == 3
        r["wave_timer_s"] = 0.75 if t == 0 else None
    return r


class FakeChannel:
    """Records every message to the game and answers with the next canned hook reply."""

    def __init__(self, wall: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self.t = 0
        self.wall = wall

    def request(self, msg: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        self.sent.append(copy.deepcopy(msg))
        self.t = 0 if msg["cmd"] == "reset" else self.t + 1
        return bob_raw(self.t, wall=self.wall)


ACTS = [Action(move=1, fire=1), Action(look=(2.5, -1.0)), Action(turn=1, pitch=2, jump=1),
        Action(move=3, reload=1), Action(next_weapon=1, fire=1), Action(move=2)]


def run_bob(mod: types.ModuleType, config: dict[str, Any], env: dict[str, str], end: str = "cap",
            wall: bool = False):
    """Real launch (stubbed), then reset and six steps on the canned replies. ``end`` "cap" sets
    max_steps 6 (the adapter's own end), "open" runs without an end."""
    a = mod.ADAPTER_CLASS()
    base = {"max_steps": 6} if end == "cap" else {}
    _launch(mod, a, {**base, **config}, env)
    a._ch = FakeChannel(wall)
    obs = [a.reset(8801792)]
    evs = []
    for act in ACTS:
        o, e = a.step(act)
        obs.append(o)
        evs.append(e)
    return obs, evs, a._ch.sent, a.capabilities(), a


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


def _patches(mod, env) -> list[Any]:
    ps: list[Any] = [mock.patch.object(mod, n, _stop) for n in PATCHES]
    ps.append(_EnvPatch(env))
    return ps


def _launch(mod, a, config, env) -> None:
    """Run the real ``launch`` with every side effect stubbed; it must stop at a stub."""
    ps = _patches(mod, env)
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
    ("cfg off over env c14", {"adapter_fixes": "off"}, {ENV_KEY: "contract_1_4"}),
    ("env 1", {}, {ENV_KEY: "1"}),
    ("env on", {}, {ENV_KEY: "on"}),
    ("env defaults", {}, {ENV_KEY: "items,scale,events"}),
    ("env defaults+scale_estimate", {}, {ENV_KEY: "items,scale,events,scale_estimate"}),
    ("env aim_target", {}, {ENV_KEY: "aim_target"}),
    ("env all census", {}, {ENV_KEY: "items,scale,events,scale_estimate,aim_target"}),
]
C14_SWITCHES = [
    ("cfg c14", {"adapter_fixes": ["contract_1_4"]}, {}),
    ("cfg defaults+c14", {"adapter_fixes": D + ["scale_estimate", "contract_1_4"]}, {}),
    ("env c14", {}, {ENV_KEY: "contract_1_4"}),
    ("env defaults+c14", {}, {ENV_KEY: "items,scale,events,contract_1_4"}),
    ("cfg c14 over env defaults", {"adapter_fixes": ["contract_1_4"]}, {ENV_KEY: "1"}),
]
ENDS = ("cap", "open")


def _same(tc: unittest.TestCase, x: Any, y: Any) -> None:
    tc.assertEqual(json.dumps(x, default=str), json.dumps(y, default=str))   # key order too
    tc.assertEqual(j(x), j(y))


class FixSwitchWiringBoB(unittest.TestCase):
    def _mods(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(GAME)

    def test_old_group_sets_byte_equal(self):
        old, new = self._mods()
        for end in ENDS:
            ref = run_bob(old, {}, {}, end)[:4]
            for label, cfg, env in OLD_SWITCHES:
                with self.subTest(end=end, switch=label):
                    o_old, e_old, s_old, c_old, _a = run_bob(old, cfg, env, end)
                    o_new, e_new, s_new, c_new, a_new = run_bob(new, cfg, env, end)
                    self.assertEqual(a_new._fix, frozenset())
                    _same(self, o_old, o_new)          # observations, events inside them
                    _same(self, e_old, e_new)          # events returned by step
                    _same(self, s_old, s_new)          # every message sent to the game
                    _same(self, c_old, c_new)          # capabilities
                    self.assertNotIn("adapter_fixes", c_new)
                    self.assertNotIn("contract", c_new)
                    _same(self, ref, (o_new, e_new, s_new, c_new))   # the switch changes nothing

    def test_c14_stamps_and_strips_to_base(self):
        old, new = self._mods()
        for end in ENDS:
            o_old, e_old, s_old, _c_old, _a = run_bob(old, {}, {}, end)
            for label, cfg, env in C14_SWITCHES:
                with self.subTest(end=end, switch=label):
                    o_new, e_new, s_new, c_new, a_new = run_bob(new, cfg, env, end, wall=True)
                    self.assertEqual(a_new._fix, frozenset({"contract_1_4"}))
                    self.assertEqual(c_new["adapter_fixes"],
                                     {"version": FIXES_VERSION, "groups": ["contract_1_4"]})
                    _same(self, s_old, s_new)                              # the group sends nothing new
                    self.assertEqual(j(e_old), j(e_new))                   # and adds no event
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_new) for o in o_new]))

    def test_canned_runs_reach_their_ends(self):
        _old, new = self._mods()
        o, _e, s, _c, _a = run_bob(new, {}, {}, "cap")
        self.assertEqual(o[-1]["episode"], {"done": True, "reason": "max_steps"})
        self.assertTrue(all(not x["episode"]["done"] for x in o[:-1]))
        self.assertEqual(s[0], {"cmd": "reset", "seed": 8801792})
        self.assertIn("look", s[2]["action"])                       # the look step reached the game
        self.assertEqual([x["self"]["alive"] for x in o], [True, True, False, False, True, True, True])
        o, _e, _s, _c, _a = run_bob(new, {}, {}, "open")
        self.assertTrue(all(not x["episode"]["done"] for x in o))

    def test_unknown_group_raises_before_any_side_effect(self):
        _old, new = self._mods()
        for cfg, env in (({"adapter_fixes": ["contract_14"]}, {}), ({}, {ENV_KEY: "items,bogus"})):
            with self.subTest(cfg=cfg, env=env):
                ps = _patches(new, env)
                for p in ps:
                    p.start()
                try:
                    with self.assertRaises(ValueError):
                        new.ADAPTER_CLASS().launch(1, cfg)
                finally:
                    for p in reversed(ps):
                        p.stop()

    def test_init_and_unlaunched_caps(self):
        _old, new = self._mods()
        a = new.ADAPTER_CLASS()
        self.assertEqual(a._fix, frozenset())
        self.assertNotIn("adapter_fixes", a.capabilities())
        self.assertNotIn("contract", a.capabilities())

    def test_filter_is_contract_1_4_only(self):
        _old, new = self._mods()
        self.assertEqual(new._FIX_GROUPS, frozenset({"contract_1_4"}))


if __name__ == "__main__":
    unittest.main()
