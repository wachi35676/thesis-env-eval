"""Contract 1.4, theasis: canned telemetry diff test (no game, no browser).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned page replies
(field names from the hook's own ``observe()`` and ``startCheck()``, hook/ufa_hook.js) through a fake CDP
object that records every ``call`` and every ``eval``. Group ``contract_1_4`` off, under every GROUP_SETS
entry: observations, events, capabilities and every message sent byte equal. Group on: capabilities
valid, the same messages (Python only), observations equal after ``strip_1_4``, every observation valid
under ``EpisodeValidator14``, and the outcome per end: the game's own victory flag ("won"), the adapter's
all-dead victory before the game's flag, the adapter's death end and its step cap (all "unknown").
"""
from __future__ import annotations

import json
import unittest
from typing import Any
from unittest import mock

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "theasis"
NAMES = ["skull1", "zombie1", "skeleton1"]


def th_raw(n: int, *, health: float = 20.0, dead: tuple[int, ...] = (), gate: bool = False, won: bool = False,
           ev: list | None = None) -> dict[str, Any]:
    return {"frame": 8 * n, "eframe": 8 * n + 1,
            "player": {"health": health, "energy": 100, "cw": 0, "pos": [10.0 + n, 2.0, 5.0],
                       "rot": [0.0, 0.1 * n], "fov": 0.8},
            "ammo": [12, 0, 0, 0, 0], "wnames": ["pistol", "rifle", "shotgun", "sniper", "rpg"],
            "vel": [0.5, 0.0, 0.0],
            "actors": [{"i": k, "name": nm, "kind": "Enemy", "pos": [20.0 + k, 1.0, 5.0], "hp": 0 if k in dead else 10,
                        "destroyed": k in dead, "half_h": 1.0, "los": False if k in dead else True}
                       for k, nm in enumerate(NAMES)],
            "eye": 2.0, "ground": 0.0, "pick_left": 30, "gateOpen": gate, "won": won, "events": ev or [],
            "errors": []}


def script(end: str) -> list[dict[str, Any]]:
    rows = [th_raw(0, ev=[{"type": "round_start", "frame": 0, "source": None, "target": None, "amount": None,
                           "detail": "page load"}]),
            th_raw(1), th_raw(2, dead=(0,)), th_raw(3, dead=(0, 1), gate=True), th_raw(4, dead=(0, 1), gate=True)]
    if end == "won":
        rows.append(th_raw(5, dead=(0, 1, 2), gate=True, won=True))
    elif end == "all_dead":
        rows.append(th_raw(5, dead=(0, 1, 2), gate=True, won=False))
    elif end == "death":
        rows.append(th_raw(5, health=0.0, dead=(0, 1), gate=True))
    else:
        rows.append(th_raw(5, dead=(0, 1), gate=True))
    return rows


GOOD = {"good": True, "bad": [], "load_errors": 0, "gltf_roots": [], "pending": 0, "console": [], "errors": []}


class FakeCDP:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = iter(rows)
        self.sent: list[Any] = []

    def call(self, method: str, params: Any = None, timeout: float = 60.0) -> dict[str, Any]:
        self.sent.append(["call", method, params])
        return {}

    def eval(self, expr: str, timeout: float = 60.0) -> Any:
        self.sent.append(["eval", expr])
        if expr.startswith("location.search"):
            return True
        if expr == "__ufa.pending()":
            return 0
        if "startCheck" in expr:
            return json.dumps(GOOD)
        if expr == "__ufa.clockStarted()":
            return True
        return json.dumps(next(self.rows))


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"max_steps": 5 if end == "cap" else 0, "width": 1280, "height": 720, "boot_timeout": 5.0}
    a._http_port = 41240
    a._cdp = FakeCDP(script(end))
    with mock.patch("time.sleep"):
        obs = [a.reset(8801761)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


class TheasisDiff(unittest.TestCase):
    ENDS = {"won": "won", "all_dead": "unknown", "death": "unknown", "cap": "unknown"}

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in self.ENDS.items():
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run(old, g, end)
                    o_new, s_new, c_new = run(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(s_old), j(s_on))
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))

    def test_objective_rows_are_the_games_own_values(self):
        o, _s, c = run(_load_new(GAME), frozenset({"contract_1_4"}), "won")
        self.assertNotIn("extra.move_state", c["obs"])
        gate = [x["extra"]["objective"][0] for x in o]
        allr = [x["extra"]["objective"][1] for x in o]
        self.assertEqual([r["state"] for r in gate], ["closed", "closed", "closed", "open", "open", "open"])
        self.assertTrue(all(r["goal"] == 14 and r["count"] is None and r["progress"] is None for r in gate))
        self.assertTrue(all(r["goal"] == 19 and r["count"] is None and r["kind"] == "kill_goal" for r in allr))
        self.assertEqual([r["state"] for r in allr], [None] * 5 + ["completed"])


if __name__ == "__main__":
    unittest.main()
