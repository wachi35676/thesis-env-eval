"""Contract 1.4, Alien Arena: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook lines
(field names from the hook's own UFA_SendState, hook/ufa_hook.c) through a fake ``_line``. Group
``contract_1_4`` off, under every GROUP_SETS entry: observations, events, capabilities and every line
sent byte equal. Group on: capabilities valid, equal to the old observations after ``strip_1_4``,
every observation valid under ``EpisodeValidator14``, on_ground the hook's own ``ground`` and the
outcome "unknown" at both ends.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "alien_arena"
TICKS = [0, 13, 26, 40, 53, 66, 80]          # 13, 13 and 14 server frames per control step


def aa_state(k: int, inter: bool = False, no_client: bool = False) -> dict[str, Any]:
    st: dict[str, Any] = {"f": 1000 + TICKS[k], "t": 10000.0 + 10.0 * TICKS[k], "inter": int(inter), "cn": 4,
                          "spawned": 1}
    if not no_client:
        st.update({"alive": 1, "pos": [100.0 + k, 50.0, 24.0], "vel": [10.0, 0.0, 0.0], "ang": [30.0 + k, -5.0],
                   "hp": 100 - k, "hpmax": 100, "armor": 0, "ammo": 25, "ammo_ok": 1, "ducked": int(k == 3),
                   "vh": 22, "fov": 90.0, "ground": int(k % 2 == 0), "score": k, "weapon": "weapon_blaster"})
    st.update({"shots": 1 if k % 2 else 0, "hits": int(k == 2), "dmg_out": 20 if k == 2 else 0, "dmg_in": 0,
               "dmg_self": 0, "dmg_world": 0, "d_kills": int(k == 2), "d_deaths": 0, "d_pick": int(k == 4),
               "victim": 5 if k == 2 else 0, "killer": 0, "mod": 1, "attacker": 0,
               "pick": "item_health" if k == 4 else "",
               "p": [{"cn": 5, "name": "Cyborg", "team": 2, "pos": [300.0, 50.0, 24.0], "hp": 100,
                      "alive": 1, "los": 1, "score": 0}]})
    return st


ITEMS = [{"c": "item_health", "pos": [120.0, 40.0, 16.0]}, {"c": "weapon_rocketlauncher", "pos": [0.0, 0.0, 0.0]}]


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.cfg = {"map": "dm-deathray", "tickrate": 100, "max_steps": 4 if end == "cap" else 0}
    seed = 8801721
    a._fresh, a._boot_seed, a._items = True, seed, list(ITEMS)     # reset() then does not boot
    a._last = aa_state(0)
    n = 6 if end == "inter" else 5     # the cap of 4 steps fires at tick 66: 53 * 15 < 4 * 2 * 100
    seq = iter([aa_state(k, inter=(end == "inter" and k == n), no_client=(k == 5)) for k in range(1, n + 1)])
    sent: list[str] = []

    def line(text: str) -> dict[str, Any]:
        sent.append(text)
        return next(seq)

    a._line = line
    obs = [a.reset(seed)]
    for i in range(n):
        o, _ = a.step(Action(move=1 + i % 4, fire=i % 2, turn=i % 3))
        obs.append(o)
    return obs, sent, a.capabilities()


class AlienArena14(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ("inter", "cap"):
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

    def test_on_ground_is_the_hooks_ground(self):
        new = _load_new(GAME)
        o, _s, _c = run(new, frozenset({"contract_1_4"}), "inter")
        got = [x["extra"]["move_state"]["on_ground"] for x in o]
        self.assertEqual(got, [True, False, True, False, True, None, True])   # state 5 has no client block
        for x in o:
            self.assertIsNone(x["extra"]["move_state"]["wall_contact"])
            self.assertIsNone(x["extra"]["move_state"]["on_ladder"])


if __name__ == "__main__":
    unittest.main()
