"""Contract 1.4, Open Quartz: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from the hook's ``write_state`` in hook/ufa_hook.c) through a fake JSON line channel set
on the instance, which records every line sent to the game. Group ``contract_1_4`` off, under every
GROUP_SETS entry: observations, events, capabilities and sent lines byte equal. Group on: equal after
``strip_1_4``, the same sent lines, every observation valid under ``EpisodeValidator14``, on_ground the
FL_ONGROUND bit of the game's flags, and episode.outcome never present (not claimed).
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "open_quartz"


def oq_raw(frame: int, *, flags: int | None = 512 | 8, intermission: int = 0, self_none: bool = False,
           events: list | None = None) -> dict[str, Any]:
    r: dict[str, Any] = {"status": "ok", "frame": frame, "sv_time": 1.0 + frame / 60.0, "map": "void1",
                         "cls_state": 2, "signon": 4, "intermission": intermission, "fov_x": 90.0,
                         "vid_w": 640, "vid_h": 480, "rng": 12345 + frame, "edicts": 120,
                         "actors": [{"id": 2, "bot": 1, "pos": [100.0, 50.0, 24.0], "health": 100.0,
                                     "armor": 0.0, "deadflag": 0, "team": 0, "frags": 0, "los": 1,
                                     "yaw": 90.0, "name": "bot1"}],
                         "events": events or []}
    if self_none:
        r["self"] = None
    else:
        s = {"num": 1, "cn": "player", "pos": [10.0 + frame, 20.0, 24.0], "vel": [320.0, 0.0, 0.0],
             "v_angle": [0.0, 30.0, 0.0], "cl_angle": [0.0, 30.0], "view_ofs": 22.0, "health": 100.0,
             "max_health": 100.0, "armor": 0.0, "weapon": 1, "currentammo": 25, "ammo": [25, 0, 0, 0],
             "items": 4097 | 256, "deadflag": 0, "frags": 0, "team": 0, "name": "player"}
        if flags is not None:
            s["flags"] = flags
        r["self"] = s
    return r


class FakeChannel:
    """sock.sendall / sock.settimeout and recv, as ``_raw`` uses them."""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.sent: list[bytes] = []
        self._it = iter(replies)
        self.sock = self

    def settimeout(self, t: float) -> None:
        pass

    def sendall(self, b: bytes) -> None:
        self.sent.append(bytes(b))

    def recv(self, timeout: float = 0) -> dict[str, Any]:
        return next(self._it)


def _seq(end: str) -> tuple[list[dict[str, Any]], int]:
    hit = [{"type": "hit", "tick": 16, "source": "self", "target": 2, "amount": 10.0, "detail": None}]
    replies = [{"status": "ok"},                      # the reset's C line
               oq_raw(0)]                             # the reset's R line
    steps = [oq_raw(8, flags=8), oq_raw(16, flags=512 | 4096, events=hit), oq_raw(24, self_none=True),
             oq_raw(32, flags=0)]
    if end == "intermission":
        steps.append(oq_raw(40, intermission=1))
        return replies + steps, 0
    if end == "cap":
        steps.append(oq_raw(40))
        return replies + steps, 5
    raise ValueError(end)


ENDS = ("intermission", "cap")


def run_oq(mod, groups, end: str):
    replies, max_steps = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"map": "void1", "bots": 3, "skill": 1, "maxplayers": 4, "warm_frames": 8,
                "max_steps": max_steps,
                "mode": "deathmatch 1; coop 0; teamplay 0; fraglimit 0; timelimit 0; noexit 0",
                "connect_timeout": 60.0, "render": False}
    a._ch = FakeChannel(replies)
    obs = [a.reset(8801751)]
    for i in range(5):
        o, _ = a.step(Action(move=1, fire=i % 2, jump=int(i == 0), next_weapon=int(i == 3)))
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class OpenQuartzDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_oq(old, g, end)
                    o_new, s_new, c_new = run_oq(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(s_old, s_new)
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_oq(new, g | {"contract_1_4"}, end)
                    self.assertEqual(s_old, s_on)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertNotIn("episode.outcome", c_on["obs"])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                        self.assertNotIn("outcome", o["episode"])
                        self.assertEqual(set(o["extra"]) - set(o_old[0]["extra"]) - {"items", "item_bits"},
                                         {"move_state"})
                    self.assertTrue(o_on[-1]["episode"]["done"])

    def test_on_ground_is_the_game_flag_bit(self):
        new = _load_new(GAME)
        o, _s, _c = run_oq(new, frozenset({"contract_1_4"}), "cap")
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o],
                         [True, False, True, None, False, True])
        for x in o:
            self.assertIsNone(x["extra"]["move_state"]["wall_contact"])
            self.assertIsNone(x["extra"]["move_state"]["on_ladder"])
            self.assertNotIn("mode", x["extra"]["move_state"])
        o, _s, _c = run_oq(new, frozenset({"contract_1_4"}), "intermission")
        self.assertEqual(o[-1]["episode"]["reason"], "intermission")
        self.assertNotIn("outcome", o[-1]["episode"])

    def test_flags_missing_gives_null(self):
        from ufa.adapters.open_quartz import c14
        obs = {"extra": {}}
        c14.post_obs(oq_raw(0, flags=None), obs)
        self.assertIsNone(obs["extra"]["move_state"]["on_ground"])


if __name__ == "__main__":
    unittest.main()
