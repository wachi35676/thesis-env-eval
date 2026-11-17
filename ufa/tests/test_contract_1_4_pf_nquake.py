"""Contract 1.4, nQuake: canned telemetry diff test (no game, no WSL).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from ``ufa_send_obs`` in hook/ufa_hook.c) through a fake channel set on the instance;
``_start_server`` and ``_stop_server`` are replaced so no server starts. Group ``contract_1_4`` off,
under every GROUP_SETS entry: observations, events, capabilities and every message sent to the game
byte equal. Group on: equal after ``strip_1_4``, the messages unchanged, every observation valid
under ``EpisodeValidator14``, and ``episode.outcome`` absent (not claimed: the hook sends no winner).
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "nquake"


def nq_raw(t: int, *, done: bool = False, ground: int = 1, water: int = 0, frags: int = 0) -> dict[str, Any]:
    ev = []
    if t == 2:
        ev = [{"type": "weapon_fired", "tick": t, "source": "agent", "target": "", "amount": 0.0,
               "detail": {"weapon": "shotgun"}},
              {"type": "hit", "tick": t, "source": "agent", "target": "p3", "amount": 12.0,
               "detail": {"weapon": "shotgun"}}]
    return {"tick": t, "t": 0.1333 * t, "done": int(done), "reason": "match_end" if done else "",
            "map": "aerowalk", "name": "agent",
            "s": {"pos": [100.0 + t, 50.0, 24.0], "vel": [320.0, 0.0, 0.0], "yaw": 10.0 * t, "pitch": 0.0,
                  "hp": 100.0, "hpmax": 100.0, "armor": 0.0, "armortype": 0.0, "weapon": "shotgun", "ammo": 25,
                  "shells": 25, "nails": 0, "rockets": 0, "cells": 0, "items": 4097, "frags": frags,
                  "alive": 1, "eye": 22.0, "ground": ground, "water": water},
            "actors": [{"id": "p3", "pos": [300.0, 50.0, 24.0], "hp": 88.0, "alive": 1, "los": 1, "frags": 2}],
            "events": ev}


def _seq(end: str) -> tuple[list[dict[str, Any]], bool]:
    raws = [nq_raw(0), nq_raw(1, ground=0), nq_raw(2, water=2), nq_raw(3, frags=-1), nq_raw(4)]
    if end == "match_end":      # the game's own intermission_running || match_over
        return raws + [nq_raw(5, done=True, frags=3)], True
    if end == "running":
        return raws + [nq_raw(5)], False
    raise ValueError(end)


ENDS = ("match_end", "running")


class FakeChannel:
    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self.raws = iter(raws)
        self.sent: list[Any] = []

    def send(self, msg: Any) -> None:
        self.sent.append(copy.deepcopy(msg))

    def recv(self, timeout: float = 60) -> dict[str, Any]:
        return copy.deepcopy(next(self.raws))


def run_nq(mod, groups, end: str):
    raws, _done = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.cfg = {"map": "aerowalk", "bots": 3, "skill": 5}
    ch = FakeChannel(raws[1:])
    a._stop_server = lambda: None

    def start(seed):
        a.first = copy.deepcopy(raws[0])
        a.ch = ch

    a._start_server = start
    obs = [a.reset(8801762)]
    for i in range(5):
        o, _ = a.step(Action(move=1, turn=i % 3, fire=i % 2, jump=int(i == 1), next_weapon=int(i == 4)))
        obs.append(o)
    return obs, ch.sent, a.capabilities()


class NQuakeDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_nq(old, g, end)
                    o_new, s_new, c_new = run_nq(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_nq(new, g | {"contract_1_4"}, end)
                    self.assertEqual(j(s_old), j(s_on))          # no zoom or drop reaches the game
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertEqual(o_on[-1]["episode"]["done"], _seq(end)[1])
                    self.assertTrue(all("outcome" not in o["episode"] for o in o_on))   # not claimed

    def test_fields_come_from_the_hook(self):
        new = _load_new(GAME)
        o, _s, c = run_nq(new, frozenset({"contract_1_4"}), "match_end")
        self.assertEqual(sorted(c["contract_1_4"]["sources"]), ["extra.move_state"])
        self.assertNotIn("episode.outcome", c["obs"])
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o],
                         [True, False, True, True, True, True])
        self.assertTrue(all(x["extra"]["move_state"]["wall_contact"] is None for x in o))
        self.assertTrue(all("mode" not in x["extra"]["move_state"] for x in o))
        for k in ("zone", "objective", "streak"):
            self.assertTrue(all(k not in x["extra"] for x in o))


if __name__ == "__main__":
    unittest.main()
