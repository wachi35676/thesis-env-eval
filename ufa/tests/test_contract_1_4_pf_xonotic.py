"""Contract 1.4, Xonotic: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from the hook's own write_state, hook/ufa_hook.c) through a fake ``_raw``. Group
``contract_1_4`` off, under every GROUP_SETS entry: observations, events, capabilities and every line
sent byte equal. Group on: capabilities valid, equal to the old observations after ``strip_1_4``,
every observation valid under ``EpisodeValidator14``, on_ground bit FL_ONGROUND (512) of the hook's
raw ``flags`` and the outcome "unknown" at both ends.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "xonotic"
# raw flags per state: FL_CLIENT 8, FL_JUMPRELEASED 4096, FL_DUCKED 1 << 18, with and without FL_ONGROUND 512
FLAGS = [8 | 512, 8 | 4096, 8 | 512 | 4096, 8 | (1 << 18), 8 | 512 | (1 << 18), 8, 8 | 512]
WANT_GROUND = [True, False, True, False, True, None, True]     # state 5 has self null


def xo_state(k: int, intermission: bool = False, no_self: bool = False) -> dict[str, Any]:
    st: dict[str, Any] = {"status": "ok", "frame": 8 * k, "sv_time": 5.0 + 8 * k / 60.0, "map": "stormkeep",
                          "cls_state": 2, "signon": 3, "intermission": int(intermission), "fov": 90.0,
                          "vid_w": 640, "vid_h": 480, "teamplay": 0, "rng": 1234 + k, "edicts": 300}
    if no_self:
        st["self"] = None
    else:
        st["self"] = {"num": 1, "cn": "player", "pos": [10.0 + k, 20.0, 30.0], "vel": [100.0, 0.0, 0.0],
                      "v_angle": [-5.0, 40.0 + k, 0.0], "cl_angle": [-5.5, 40.5 + k], "view_ofs": 35.0,
                      "health": 100.0 + (10 if k == 4 else 0), "health_limit": 200.0, "armor": 0.0,
                      "wid": 2, "swid": 2, "clip_load": 0, "clip_size": 0, "ammo": [10, 0, 0, 0, 0],
                      "items": 0, "weapons": [6, 0, 0], "deadflag": 0, "frags": k, "crouch": int(k in (3, 4)),
                      "flags": FLAGS[k], "team": 0, "hit_total": k, "wname": "shotgun", "aname": "shells",
                      "name": "ufa"}
    st["actors"] = [{"id": 2, "bot": 1, "pos": [200.0, 20.0, 30.0], "health": 100.0, "armor": 0.0,
                     "deadflag": 0, "team": 0, "frags": 0, "los": 1, "yaw": 90.0, "name": "bot1"}]
    if k == 4:
        st["events"] = [{"type": "pickup", "tick": 8 * k, "source": None, "target": "self", "amount": 1,
                         "detail": None}]
    elif k == 2:
        st["events"] = [{"type": "hit", "tick": 8 * k, "source": "self", "target": 2, "amount": 10,
                         "detail": {"w": "shotgun"}}]
    else:
        st["events"] = []
    return st


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"map": "stormkeep", "bots": 3, "skill": 4, "warm_frames": 60,
                "mode": "fraglimit_override 0; timelimit_override 0; g_warmup 0",
                "max_steps": 4 if end == "cap" else 0, "render": False}
    n = 6 if end == "intermission" else 4
    states = iter([xo_state(k, intermission=(end == "intermission" and k == n), no_self=(k == 5))
                   for k in range(1, n + 1)])
    sent: list[str] = []

    def raw(line: str, timeout: float = 120.0) -> dict[str, Any]:
        sent.append(line)
        if line.startswith("C "):
            return {"status": "ok"}
        if line.startswith("R "):
            return xo_state(0)
        return next(states)

    a._raw = raw
    obs = [a.reset(8801722)]
    for i in range(n):
        o, _ = a.step(Action(move=1 + i % 4, fire=i % 2, turn=i % 3, jump=int(i == 1)))
        obs.append(o)
    return obs, sent, a.capabilities()


class Xonotic14(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ("intermission", "cap"):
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
                    self.assertNotIn("outcome", o_on[-1]["episode"])          # ruling: not claimed
                    self.assertTrue(all("outcome" not in o["episode"] for o in o_on))

    def test_on_ground_is_the_fl_onground_bit(self):
        new = _load_new(GAME)
        o, _s, _c = run(new, frozenset({"contract_1_4"}), "intermission")
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], WANT_GROUND)


if __name__ == "__main__":
    unittest.main()
