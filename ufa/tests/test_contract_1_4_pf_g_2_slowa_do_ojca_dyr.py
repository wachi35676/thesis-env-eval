"""Contract 1.4, 2 slowa do ojca dyr: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from ``UfaHook.State`` in hook/UfaHook.cs) through a fake channel on the instance, which
records every message sent to the game. Group ``contract_1_4`` off, under every GROUP_SETS entry and
both settings of the aim_eye_level launch key: observations, events, capabilities and sent messages
byte equal. Group on: sent messages equal, observations equal after ``strip_1_4``, every observation
valid under ``EpisodeValidator14``, and the outcome as the game's own end call says, for every end kind.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "g_2_slowa_do_ojca_dyr"


def g2_raw(t: int, *, life: int = 5, owners: tuple[int, int] = (-1, -1), ended: bool = False,
           reason: str = "", events: list | None = None) -> dict[str, Any]:
    return {"ticks": 8 * t, "gtime": 0 if t == 0 else 8 * t * 0.0166667,
            "self": [2.0 + 0.1 * t, 3.0, 0.5, 1.2 + 0.05 * t, 1.57, life, 3 * t],
            "actors": [[1, "Hunter", 6.0, 3.0, 0.5, 0.3, 2, 1], [2, "Thief", 4.0, 8.0, 0.5, 2.0, 1 if t < 4 else 0, 0]],
            "gifts": [[5.0, 5.0, 0.1, owners[0]], [7.0, 2.0, 0.1, owners[1]]],
            "events": events or [], "ended": ended, "reason": reason, "map": "data/level1.xml"}


def _seq(end: str) -> list[dict[str, Any]]:
    raws = [g2_raw(0, events=[["round_start", 0, -1, -1, 0, "data/level1.xml"]]),
            g2_raw(1, events=[["weapon_fired", 8, 0, -1, 1, "handgun"]]),
            g2_raw(2, owners=(2, -1), events=[["objective", 16, 2, -1, 0, "gift_taken"]]),
            g2_raw(3, life=4, owners=(2, -1), events=[["damage_taken", 24, 1, 0, 1, "enemy_attack"]]),
            g2_raw(4, owners=(-1, -1), events=[["kill", 32, 0, 2, 1, "handgun"]])]
    if end == "win":             # GameModeArcade: score reached max_score -> endGameWin
        return raws + [g2_raw(5, ended=True, reason="win", events=[["round_end", 40, -1, -1, 0, "win"]])]
    if end == "death":           # endGameLost("You Die")
        return raws + [g2_raw(5, life=0, ended=True, reason="death",
                              events=[["death", 40, 1, 0, 1, "killed_by_enemy"], ["round_end", 40, -1, -1, 0, "death"]])]
    if end == "gift_stolen":     # endGameLost("Gift have been stolen")
        return raws + [g2_raw(5, owners=(0, 1), ended=True, reason="gift_stolen",
                              events=[["round_end", 40, -1, -1, 0, "gift_stolen"]])]
    raise ValueError(end)


ENDS = ("win", "death", "gift_stolen")
WANT = {"win": "won", "death": "lost", "gift_stolen": "lost"}


class FakeCh:
    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self.sent: list[str] = []
        self._it = iter(raws)

    def request(self, msg: Any, timeout: float = 60.0) -> dict[str, Any]:
        self.sent.append(j(msg))
        return next(self._it)


def run_g2(mod, groups, end: str, eye_level: bool = False):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a._eye_level = eye_level
    a.config = {"mode": "arcade" if end == "win" else "survival", "area": 1, "arcade_level": 1}
    a._ch = FakeCh(_seq(end))
    obs = [a.reset(8801762)]
    for i in range(5):
        look = (3.0, -1.0) if i == 3 else None
        tp = (0, 0) if look is not None else (i % 3, i % 2)
        o, _ = a.step(Action(move=1 + i % 4, turn=tp[0], pitch=tp[1], fire=i % 2, look=look))
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class TwoSlowaDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for eye in (False, True):
                for end in ENDS:
                    with self.subTest(groups=sorted(g), eye_level=eye, end=end):
                        o_old, s_old, c_old = run_g2(old, g, end, eye)
                        o_new, s_new, c_new = run_g2(new, g, end, eye)
                        self.assertEqual(j(o_old), j(o_new))
                        self.assertEqual(s_old, s_new)
                        self.assertEqual(j(c_old), j(c_new))
                        self.assertNotIn("contract", c_new)
                        o_on, s_on, c_on = run_g2(new, g | {"contract_1_4"}, end, eye)
                        self.assertEqual(s_old, s_on)
                        self.assertEqual(c_on.get("contract"), "1.4")
                        self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                        self.assertEqual(validate_capabilities_1_4(c_on), [])
                        self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                        v = EpisodeValidator14(c_on)
                        for o in o_on:
                            self.assertEqual(v(o), [], end)
                        self.assertTrue(o_on[-1]["episode"]["done"])
                        self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                        self.assertEqual(o_on[-1]["episode"]["outcome"], WANT[end])

    def test_fields_come_from_the_hook(self):
        new = _load_new(GAME)
        o, _s, _c = run_g2(new, frozenset({"contract_1_4"}), "gift_stolen")
        owners = [[r["owner"] for r in x["extra"]["objective"]] for x in o]
        self.assertEqual(owners, [[None, None], [None, None], [2, None], [2, None], [None, None], [None, 1]])        # owner 0 null by the ruling of 2026-11-17
        self.assertEqual([r["id"] for r in o[0]["extra"]["objective"]], ["gift0", "gift1"])


if __name__ == "__main__":
    unittest.main()
