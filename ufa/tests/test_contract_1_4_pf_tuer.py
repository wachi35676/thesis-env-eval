"""Contract 1.4, TUER (tuer_truly_unusual_experience_of_revolut): canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook states (field
names from the hook's own ``state()`` and ``ev()`` builders in hook/java/engine/ufa/UfaHook.java)
through a fake ``_call`` on the instance. ``launch`` and ``close`` are replaced by stubs that raise,
so a reset that would relaunch the game fails the test instead of starting anything.

Group ``contract_1_4`` off, under every set of GROUP_SETS: observations, events and capabilities byte
equal. Group on: capabilities valid, equal to the old observations after ``strip_1_4``, every
observation valid under ``EpisodeValidator14``, the outcome null until the last observation and then as
the game's own end says (mission COMPLETED, mission FAILED, death; any other end unknown).
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "tuer_truly_unusual_experience_of_revolut"
N_STEPS = 5


def tuer_raw(t: int, end: str | None = None) -> dict[str, Any]:
    """One hook reply. ``end`` on the last step: "completed", "failed" or "death"."""
    status = {"completed": "COMPLETED", "failed": "FAILED", "death": "DECEASED"}.get(end or "")
    events: list[dict[str, Any]] = []
    if t == 2:
        events = [{"t": "shot", "tick": 16, "src": "self", "tgt": None, "amt": None, "fatal": None},
                  {"t": "enemy_hit", "tick": 16, "src": "self", "tgt": "soldier_0", "amt": 10, "fatal": False}]
    if t == 3:
        events = [{"t": "enemy_hit", "tick": 24, "src": "self", "tgt": "soldier_0", "amt": 10, "fatal": True},
                  {"t": "objective", "tick": 24, "src": None, "tgt": "kill_all_enemies", "amt": None,
                   "fatal": None}]
    if end in ("completed", "failed"):
        events = [{"t": "mission_end", "tick": 8 * t, "src": None, "tgt": status, "amt": None, "fatal": None}]
    if end == "death":
        events = [{"t": "player_hit", "tick": 8 * t, "src": "soldier_1", "tgt": "self", "amt": 25,
                   "fatal": True}]
    return {"tick": 8 * t, "gt": 8 * t / 60.0, "state": "GameState", "loc": [1.0 + t, 0.5, -2.0 - t],
            "dir": [1.0, 0.0, 0.0], "hp": 0 if end == "death" else 100, "fov": 45.0, "aspect": 1.777778,
            "pstate": "IDLE", "weapon": "pistol", "mag": 8, "reserve": 30, "status": status,
            "killed": 1 if t >= 3 and end != "failed" else 0, "enemy_shots": 0, "shots": 1 if t >= 2 else 0,
            "hits": 2 if t >= 3 else (1 if t == 2 else 0), "level": "1",
            "enemies": [{"id": "soldier_0", "x": 5.0, "z": -5.0, "y": 0.0, "cy": 0.41, "hy": 0.4,
                         "hp": 0 if t >= 3 else 20, "alive": t < 3, "los": True},
                        {"id": "soldier_1", "x": 8.0, "z": -1.0, "y": 0.0, "cy": 0.41, "hy": 0.4,
                         "hp": 20, "alive": True, "los": False}],
            "events": events}


def _no_game(*_a: Any, **_k: Any) -> None:
    raise AssertionError("the test tried to launch or close the game")


def run_tuer(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"level": "1", "preroll": 0, "draw_every": 1000000, "max_steps": 0,
                "connect_timeout": 60.0, "boot_timeout": 240.0}
    a.launch = _no_game
    a.close = _no_game
    seq = iter([tuer_raw(0)] + [tuer_raw(t, end if t == N_STEPS else None) for t in range(1, N_STEPS + 1)])
    a._call = lambda msg, timeout: next(seq)
    obs = [a.reset(8801751)]
    for i in range(N_STEPS):
        o, _ = a.step(Action(move=1, fire=i % 2))
        obs.append(o)
    return obs, a.capabilities()


ENDS = {"completed": "won", "failed": "lost", "death": "lost"}


class TuerContract14Diff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in ENDS.items():
                with self.subTest(groups=sorted(g), end=end):
                    o_old, c_old = run_tuer(old, g, end)
                    o_new, c_new = run_tuer(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, c_on = run_tuer(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)

    def test_objective_rows_carry_the_game_counters(self):
        new = _load_new(GAME)
        o_on, _c = run_tuer(new, frozenset({"contract_1_4"}), "completed")
        kill, mission = o_on[-1]["extra"]["objective"]
        self.assertEqual((kill["id"], kill["kind"], kill["count"], kill["goal"], kill["progress"]),
                         ("kill_all_enemies", "kill_goal", 1, None, None))
        self.assertEqual((mission["id"], mission["kind"], mission["state"]), ("mission", "exit", "COMPLETED"))
        self.assertIsNone(o_on[0]["extra"]["objective"][1]["state"])
        self.assertNotIn("move_state", o_on[-1]["extra"])

    def test_other_end_is_unknown(self):
        from ufa.adapters.tuer_truly_unusual_experience_of_revolut import c14
        obs = {"extra": {}, "episode": {"done": True, "reason": "max_steps"}}
        c14.post_obs(tuer_raw(4), obs)
        self.assertEqual(obs["episode"]["outcome"], "unknown")


if __name__ == "__main__":
    unittest.main()
