"""Contract 1.4, LinkinLand: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from the hook's ``Ufa.state`` in hook/Ufa.java) through a fake JSON line channel set on
the instance, which records every line sent to the game. Group ``contract_1_4`` off, under every
GROUP_SETS entry: observations, events, capabilities and sent lines byte equal. Group on: equal after
``strip_1_4``, the same sent lines, every observation valid under ``EpisodeValidator14``, no 1.4
extra key, and the outcome per end kind (lost at the game's own game over, unknown at the cap).
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EXTRA_KEYS_1_4, EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "linkinland"


def ll_raw(tick: int, *, dead: bool = False, life: float = 100.0, ev: list | None = None) -> dict[str, Any]:
    return {"tick": tick, "x": 400.0 + 10 * tick, "y": 600.0, "z": 0.0, "eye": 310.0, "vd": 0.5, "sl": 0.0,
            "life": 0.0 if dead else life, "life_max": 100.0, "weapon": "Pistol", "slot": 1, "mag": 12,
            "res": 48, "melee": 0, "auto": 0, "crouch": int(tick == 5), "dead": int(dead), "kills": tick // 4,
            "destroyed": 0, "shots": tick, "map": "arena",
            "m": [[7, 900.0, 650.0, 0.0, 30.0, 1, 1, 21, 687.0], [8, 1200.0, 900.0, 0.0, 0.0, 0, 0, 21, 687.0]],
            "it": [[12, 18, 500.0, 600.0, 0.0, 1], [13, 19, 700.0, 300.0, 0.0, 0]],
            "props": 4, "ev": ev or []}


class FakeChannel:
    """sock.sendall and recv, as ``_cmd`` uses them."""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.sent: list[bytes] = []
        self._it = iter(replies)
        self.sock = self

    def sendall(self, b: bytes) -> None:
        self.sent.append(bytes(b))

    def recv(self, timeout: float = 0) -> dict[str, Any]:
        return next(self._it)


def _seq(end: str) -> tuple[list[dict[str, Any]], int, str]:
    hit = [["hit", 5, "self", 7, 1.0, "monster"], ["damage_dealt", 5, "self", 7, 1.0, "monster"]]
    raws = [ll_raw(0), ll_raw(3), ll_raw(5, ev=hit), ll_raw(8, life=40.0), ll_raw(10)]
    if end == "game_over":         # the game's own MainFrame.gameOver at life <= 0
        return raws + [ll_raw(13, dead=True, ev=[["death", 13, None, "self", 1.0, None]])], 0, "lost"
    if end == "cap":
        return raws + [ll_raw(13)], 5, "unknown"
    if end == "game_over_at_cap":  # the game over wins over the cap, as the adapter orders them
        return raws + [ll_raw(13, dead=True)], 5, "lost"
    raise ValueError(end)


ENDS = ("game_over", "cap", "game_over_at_cap")


def run_ll(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"map": "arena", "difficulty": "easy", "render": False, "max_steps": max_steps,
                "cheats": [], "debug_validate": False}
    a._ch = FakeChannel(raws)
    obs = [a.reset(8801752)]
    for i in range(5):
        o, _ = a.step(Action(move=1 + i % 4, fire=i % 2, crouch=int(i == 2), next_weapon=int(i == 3),
                             look=(5.0, -2.0) if i == 4 else None))
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class LinkinLandDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_ll(old, g, end)
                    o_new, s_new, c_new = run_ll(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(s_old, s_new)
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_ll(new, g | {"contract_1_4"}, end)
                    self.assertEqual(s_old, s_on)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                        self.assertFalse(set(o["extra"]) & set(EXTRA_KEYS_1_4))
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    self.assertEqual(o_on[-1]["episode"]["outcome"], _seq(end)[2])


if __name__ == "__main__":
    unittest.main()
