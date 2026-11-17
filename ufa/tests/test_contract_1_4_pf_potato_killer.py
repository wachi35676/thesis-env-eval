"""Contract 1.4, Potato Killer: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from the hook's ``_raw`` in hook/ufa_hook.py) through a fake JSON line channel set on the
instance, which records every line sent to the game. Group ``contract_1_4`` off, under every
GROUP_SETS entry: observations, events, capabilities and sent lines byte equal. Group on: equal after
``strip_1_4``, the same sent lines, every observation valid under ``EpisodeValidator14``, no 1.4
extra key, and the outcome per end kind (lost at the game's own death, unknown at the cap).
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EXTRA_KEYS_1_4, EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "potato_killer"


def pk_raw(tick: int, *, alive: bool = True, life: float = 100.0, ev: list | None = None) -> dict[str, Any]:
    return {"tick": tick, "t": tick / 60.0, "t_hook": tick / 60.0, "p": [16.0 + tick * 0.1, 0.4, 16.0],
            "ax": 0.1 * tick, "ay": 0.0, "life": life if alive else 0.0, "alive": int(alive), "score": tick // 8,
            "ents": [[1, 20.0, 0.3, 18.0, 1, 1, 45.0], [2, 10.0, 0.2, 5.0, 0, 0, 0.0]],
            "ev": ev or [], "knives": int(tick == 16), "fov": 90 - int(alive) * 45, "eye_h": 0.5, "map": 32,
            "n_enemies": 2, "vel": [0.5, 0.0, 0.0]}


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
    raws = [pk_raw(0, ev=[["round_start", 0, None, -1, 0]]), pk_raw(8), pk_raw(16, ev=[["kill", 1, None, 2, 16]]),
            pk_raw(24, life=60.0, ev=[["damage_taken", 40, None, 1, 24]]), pk_raw(32, life=60.0)]
    if end == "death":           # the game's own Player.alive cleared at life 0
        return raws + [pk_raw(40, alive=False, ev=[["death", 1, None, -1, 40]])], 0, "lost"
    if end == "cap":
        return raws + [pk_raw(40, life=60.0)], 5, "unknown"
    raise ValueError(end)


ENDS = ("death", "cap")


def run_pk(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"width": 640, "height": 480, "render": False, "max_steps": max_steps, "debug_validate": False}
    a._ch = FakeChannel(raws)
    obs = [a.reset(8801753)]
    for i in range(5):
        o, _ = a.step(Action(move=1 + i % 4, fire=i % 2, jump=int(i == 1),
                             look=(3.0, 1.0) if i == 4 else None))
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class PotatoKillerDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_pk(old, g, end)
                    o_new, s_new, c_new = run_pk(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(s_old, s_new)
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_pk(new, g | {"contract_1_4"}, end)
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
