"""Contract 1.4, Ex Astris: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned states (client
field names from the hook's ``UfaHook::state`` in hook/ufa.patch, server field names from its tick
reply) through a fake ``_raw_step`` on the instance; ``_start_game`` is replaced so no process
starts. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations, events and
capabilities byte equal. Group on: equal after ``strip_1_4``, every observation valid under
``EpisodeValidator14``, and the outcome as the game's own end says, for every end kind.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "ex_astris"


def ea_raw(t: int, *, state: str = "game", hp: float = 100.0, level: int = 0, ai: int = 3,
           on_ground: Any = True, killed: int = 0) -> dict[str, Any]:
    srv = {"ticks": 4 * t, "level": level, "players": 1, "ai": ai, "clock": 0.133 * t, "net_sent": 10 * t,
           "net_waits": 0, "net_timeouts": 0, "hits_ai": t, "dmg_ai": 5.0 * t, "hits_spawner": 0,
           "dmg_spawner": 0.0, "hits_player": 0, "dmg_player": 100.0 - hp, "headshots": 0, "ai_killed": killed}
    r: dict[str, Any] = {"frame": 8 * t, "state": state, "shots": t, "clock": 0.133 * t, "net_sent": 5 * t,
                         "net_recv": 5 * t, "net_waits": 0, "net_timeouts": 0, "net": True, "player": None,
                         "actors": [], "server": srv}
    if state == "game":
        p = {"id": 7, "pos": [1.0 + t, 3.25, 2.0], "yaw": 0.1 * t, "pitch": 0.0, "fov": 90.0,
             "aspect": 1.7778, "frozen": False, "hp": hp, "hp_max": 100.0, "vel": [1.0, 0.0, 0.0],
             "mag": 30, "mag_max": 30, "reserve": 0, "reserve_max": 0, "reloading": False,
             "damage": 10.0, "perks": 0, "abilities": 0}
        if on_ground is not None:
            p["on_ground"] = on_ground
        r["player"] = p
        r["actors"] = [{"id": 20, "name": "alien", "pos": [10.0, 0.0, 10.0], "hp": 50.0 - t, "hp_max": 50.0,
                        "los": True}]
        r["pickups"] = 2
    return r


#: the reset reads 3 warm states; then 5 steps
def _seq(end: str) -> tuple[list[dict[str, Any]], int, str]:
    raws = [ea_raw(0), ea_raw(0), ea_raw(0), ea_raw(1, on_ground=False), ea_raw(2, on_ground=None),
            ea_raw(3, level=1, ai=4), ea_raw(4, level=2, ai=1)]
    if end == "win":             # the game's own WinState after the server's win packet
        return raws + [ea_raw(5, state="win", level=0, ai=5)], 0, "won"
    if end == "lose":            # the game's own LoseState
        return raws + [ea_raw(5, state="lose")], 0, "lost"
    if end == "hp_zero":         # the adapter's own end at hp <= 0, still in GameState
        return raws + [ea_raw(5, hp=0.0)], 0, "unknown"
    if end == "menu":            # any other client state
        return raws + [ea_raw(5, state="menu")], 0, "unknown"
    if end == "cap":
        return raws + [ea_raw(5)], 5, "unknown"
    raise ValueError(end)


ENDS = ("win", "lose", "hp_zero", "menu", "cap")


def run_ea(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"warmup_steps": 10, "max_steps": max_steps, "render": False}
    a._procs = object()            # "launched"; no process exists
    a._cli = None                  # so reset does not try to stop a game
    a._start_game = lambda seed: None
    seq = iter(raws)
    a._raw_step = lambda cmd: next(seq)
    obs = [a.reset(8801746)]
    for i in range(5):
        o, _ = a.step(Action(move=1, fire=i % 2, jump=int(i == 0)))
        obs.append(o)
    return obs, a.capabilities()


class ExAstrisDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, c_old = run_ea(old, g, end)
                    o_new, c_new = run_ea(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, c_on = run_ea(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    self.assertEqual(o_on[-1]["episode"]["outcome"], _seq(end)[2])

    def test_fields_come_from_the_hook(self):
        new = _load_new(GAME)
        o, _c = run_ea(new, frozenset({"contract_1_4"}), "win")
        g = [x["extra"]["move_state"]["on_ground"] for x in o]
        self.assertEqual(g[:3], [True, False, None])
        self.assertEqual([x["extra"]["objective"][0]["count"] for x in o], [0, 0, 0, 1, 2, 0])
        self.assertTrue(all(x["extra"]["objective"][0]["goal"] == 3 for x in o))
        self.assertEqual(o[-1]["extra"]["objective"][0]["state"], "won")
        self.assertIsNone(o[-1]["extra"]["move_state"]["on_ground"])   # no player outside GameState


if __name__ == "__main__":
    unittest.main()
