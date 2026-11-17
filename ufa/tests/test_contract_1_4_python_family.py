"""Contract 1.4 rollout, Python only family: canned telemetry diff tests (no game).

For each game the adapter.py of the base commit 38218335 and of this branch are fed the same canned
hook states (field names from each hook's own state builder). Group ``contract_1_4`` off, under every
fix off, the default groups and the default groups plus scale_estimate: observations, events and
capabilities byte equal. Group on: equal after ``strip_1_4``, every observation valid under
``EpisodeValidator14``, and the outcome as the game's own end says.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j


# ------------------------------------------------------------------ cube
def cube_raw(t: int, intermission: bool = False, dead: bool = False) -> dict[str, Any]:
    return {"tick": t, "millis": 133 * t, "fovy": 90.0, "map": "metl3", "mode": -1,
            "p": {"o": [10.0 + t, 20.0, 5.0], "yaw": 30.0 + t, "pitch": 1.0, "vel": [1.0, 0.0, 0.0],
                  "health": 0 if dead else 100, "armour": 50, "gun": 1, "ammo": 10, "state": 1 if dead else 0,
                  "ammo_all": [0, 10, 0, 0, 0], "armourtype": 1, "frags": t, "onfloor": t % 2,
                  "inwater": int(t == 3), "eyeheight": 3.2},
            "mon": [{"i": 0, "o": [30.0, 30.0, 5.0], "eh": 3.0, "health": 80, "state": 0, "los": 1,
                     "name": "ogro", "t": 2, "ms": 1}],
            "events": [{"type": "hit", "tick": t, "source": "player", "target": "m0", "amount": 10,
                        "detail": {"attribution": "hit()"}}] if t == 2 else [],
            "items": [{"id": 4, "kind": "health", "o": [12.0, 22.0, 4.0], "sp": int(t != 2)}],
            "numkilled": t, "monstertotal": 30, "spawnremain": 30 - t, "intermission": int(intermission)}


def run_cube(mod, groups, end: str = "cleared"):
    a = mod.CubeAdapter() if hasattr(mod, "CubeAdapter") else mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"mode": -1, "skill": 3, "map": "metl3", "render_every": 8,
                "max_steps": 4 if end == "cap" else 0}
    seq = iter([cube_raw(0)] + [cube_raw(t, intermission=(end == "cleared" and t == 5)) for t in range(1, 6)])
    a._call = lambda line, timeout=60.0: next(seq)
    obs = [a.reset(8801711)]
    for i in range(5 if end == "cleared" else 4):
        o, _ = a.step(Action(move=1, fire=i % 2))
        obs.append(o)
    return obs, a.capabilities()


# ------------------------------------------------------------------ monstersmash
def mss_state(t: int, dead: bool = False, victory: bool = False) -> dict[str, Any]:
    return {"tick": t, "cam": [100.0 + t, 50.0, 200.0], "dir": [1.0, 0.0, 0.0], "dead": dead,
            "victory": victory, "actors": [[300.0, 0.0, 300.0, 20, 1, 1, 0]], "hp": 0 if dead else 100,
            "ammo": 30, "frags": 36 if victory else t, "ground": t % 2, "ms": 1000 + 133 * t,
            "gclock": 0.133 * t, "frames": 8 * t, "fi": 1 / 60, "vy": 0.0, "shot_reach": 900.0,
            "weapon_busy": False, "pick": [0, 0, 0, 0, 0, 0], "bby": [[0.0, 90.0]],
            "events": [["hit", "self", "monster_0", 10.0, "rifle"]] if t == 2 else []}


def run_mss(mod, groups, end: str = "victory"):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    seq = iter([mss_state(0)] + [mss_state(t, dead=(end == "dead" and t == 4),
                                           victory=(end == "victory" and t == 4)) for t in range(1, 5)])
    a._call = lambda msg, timeout=None: next(seq)
    obs = [a.reset(8801712)]
    for i in range(4):
        o, _ = a.step(Action(move=1, fire=i % 2))
        obs.append(o)
    return obs, a.capabilities()


GAMES = {"cube": (run_cube, ("cleared", "cap"), {"cleared": "won", "cap": "unknown"}),
         "monstersmash": (run_mss, ("victory", "dead"), {"victory": "won", "dead": "lost"})}


class PythonFamilyDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        for game, (run, ends, want) in GAMES.items():
            old = _load_old(game)
            if old is None:
                self.skipTest("base commit not available")
            new = _load_new(game)
            for g in GROUP_SETS:
                for end in ends:
                    with self.subTest(game=game, groups=sorted(g), end=end):
                        o_old, c_old = run(old, g, end)
                        o_new, c_new = run(new, g, end)
                        self.assertEqual(j(o_old), j(o_new))
                        self.assertEqual(j(c_old), j(c_new))
                        self.assertNotIn("contract", c_new)
                        o_on, c_on = run(new, g | {"contract_1_4"}, end)
                        self.assertEqual(validate_capabilities_1_4(c_on), [])
                        self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                        v = EpisodeValidator14(c_on)
                        for o in o_on:
                            self.assertEqual(v(o), [], (game, end))
                        self.assertEqual(o_on[-1]["episode"]["outcome"], want[end])


if __name__ == "__main__":
    unittest.main()
