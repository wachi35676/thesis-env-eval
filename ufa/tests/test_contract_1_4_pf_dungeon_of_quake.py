"""Contract 1.4, Dungeon of Quake: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from the hook's ``send_state`` in hook/ufahk.c) through a fake channel on the instance,
which records every message sent to the game. Group ``contract_1_4`` off, under every GROUP_SETS
entry: observations, events, capabilities and sent messages byte equal. Group on: sent messages
equal, observations equal after ``strip_1_4``, every observation valid under ``EpisodeValidator14``,
and the outcome as the game's own end says, for every end kind.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "dungeon_of_quake"


def dq_raw(t: int, *, hp: float = 10.0, fin: int = 0, gt: int = 1, ev: list | None = None) -> dict[str, Any]:
    return {"tick": t, "frames": 8 * t, "p": [1.0 + t, 2.25, -3.0], "v": [0.5, 0.0, -0.25],
            "l": [0.6, -0.1, -0.79], "e": [0.0, 0.1, 0.0], "hp": hp, "gun": 1, "am": [20, 45, 5],
            "gt": gt, "paused": fin, "fin": fin, "dead": 0, "fov": 90.0, "tp": 0.2 + t * 8 / 60,
            "es": [[0, 0, 10.0, 3.7, -10.0, 1.5, 1, 0.0, 0.0, 0.0, 0],
                   [1, 0, -8.0, 3.0, 6.0, 1.0 if t < 3 else 0.0, 0, 0.1, 0.0, 0.0, 1]],
            "ev": ev or [], "ngp": 2, "nhp": 1, "finish": [40.0, 0.0, -40.0], "start": [0.0, 2.25, 0.0]}


HIT = {"t": "hit", "tick": 2, "s": "player", "g": "grunt0", "a": 0.05, "d": "machinegun"}
DEATH = {"t": "death", "tick": 5, "s": "grunt0", "g": "player", "a": 1, "d": ""}
FINISH = [{"t": "objective", "tick": 5, "s": "player", "g": "", "a": 1, "d": "level_finish_portal"},
          {"t": "round_end", "tick": 5, "s": "world", "g": "", "a": 1, "d": "level_finished"}]


def _seq(end: str) -> list[dict[str, Any]]:
    raws = [dq_raw(0), dq_raw(1, gt=0), dq_raw(2, ev=[HIT]), dq_raw(3, hp=9.0), dq_raw(4)]
    if end == "finish":          # the game's own player_finishMap
        return raws + [dq_raw(5, fin=1, ev=FINISH)]
    if end == "death":           # health 0 seen by the adapter: its own end, no game end
        return raws + [dq_raw(5, hp=0.0, ev=[DEATH])]
    if end == "death_respawned":  # the hook's death event, health already back after world_reset
        return raws + [dq_raw(5, hp=10.0, ev=[DEATH])]
    raise ValueError(end)


ENDS = ("finish", "death", "death_respawned")
WANT = {"finish": "won", "death": "unknown", "death_respawned": "unknown"}


class FakeCh:
    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self.sent: list[str] = []
        self._it = iter(raws)

    def request(self, msg: Any, timeout: float = 60.0) -> dict[str, Any]:
        self.sent.append(j(msg))
        return next(self._it)


def run_dq(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"width": 640, "height": 360}
    a._map = "ARENA"
    a._ch = FakeCh(_seq(end))
    obs = [a.reset(8801760)]
    for i in range(5):
        o, _ = a.step(Action(move=1 + i % 4, turn=i % 3, fire=i % 2, jump=int(i == 1)))
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class DungeonOfQuakeDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_dq(old, g, end)
                    o_new, s_new, c_new = run_dq(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(s_old, s_new)
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_dq(new, g | {"contract_1_4"}, end)
                    self.assertEqual(s_old, s_on)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    last = o_on[-1]["episode"]
                    if end == "death_respawned" and "events" not in g:
                        # without the events group the adapter does not end on the hook's death event
                        self.assertFalse(last["done"])
                        self.assertIsNone(last["outcome"])
                    else:
                        self.assertTrue(last["done"])
                        self.assertEqual(last["outcome"], WANT[end])

    def test_fields_come_from_the_hook(self):
        new = _load_new(GAME)
        o, _s, _c = run_dq(new, frozenset({"contract_1_4"}), "finish")
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, False, True, True, True, True])
        self.assertTrue(all(x["extra"]["move_state"]["wall_contact"] is None for x in o))
        self.assertEqual([x["extra"]["objective"][0]["state"] for x in o], [None] * 5 + ["finished"])
        self.assertEqual(o[-1]["episode"]["reason"], "level_finished")


if __name__ == "__main__":
    unittest.main()
