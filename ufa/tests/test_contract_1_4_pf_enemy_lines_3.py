"""Contract 1.4, enemy_lines_3: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from the hook's own ``state_json``, hook/ufa_hook.cc) through a fake transport. Group
``contract_1_4`` off, under every GROUP_SETS entry: observations, events, capabilities and every
command sent byte equal. Group on: capabilities valid, observations equal after ``strip_1_4``, every
observation valid under ``EpisodeValidator14``, outcome null while running (also across a level
change) and as the game's own end says when done.
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "enemy_lines_3"


def el3_raw(n: int, *, level: int = 1, ltype: int = 1, alive: bool = True, ev: list | None = None,
            y: float = 1.0) -> dict[str, Any]:
    """One hook reply after ``n`` control steps."""
    ms = (n * 400 + 1) // 3
    return {"t": ms, "steps": n, "level": level, "ltype": ltype, "state": 1, "alive": alive,
            "life": 50 if alive else 0, "life_max": 100, "laser": 40 - n, "laser_max": 100,
            "jet": 30, "jet_max": 100, "score": 10 * n, "sc": 0, "gticks": ms if level == 1 else ms - 400,
            "p": [5.0 + 0.1 * n, y, 7.0], "rot": [2.0, 30.0 + n, 0.0],
            "ents": [[1, 2, 9.0, 1.0, 9.0, 1, 1, 0.0],             # monster
                     [2, 4, 12.0, 1.0, 3.0, 1, 0, 90.0],           # gladiator
                     [3, 8, 6.0, 1.0, 6.0, int(n < 3), 1, 0.0],    # extra_life, collected at step 3
                     [4, 6, 15.0, 1.0, 15.0, 1, 0, 0.0]],          # key
            "ev": ev or []}


def script(end: str) -> list[dict[str, Any]]:
    """reset reply, one settle step (same y, so the settle loop stops), then five step replies."""
    rows = [el3_raw(0, ev=[["round_start", 1, "level", -1, 0]]), el3_raw(1)]
    for k in range(1, 6):
        n = k + 1
        ev: list = []
        lvl, lt = (1, 1) if k < 3 else (2, 3)
        if k == 1:
            ev = [["weapon_fired", 1, "laser", -1, 140], ["hit", 1, "laser:2", 1, 140],
                  ["damage_dealt", 1, "laser:2", 1, 140], ["kill", 1, "laser:2", 1, 140]]
        elif k == 2:
            ev = [["pickup", 8, "pick", -1, 300], ["objective", 1, "goal", -1, 300],
                  ["round_end", 2, "next_level", -1, 300], ["level_change", 2, "next_level", -1, 300],
                  ["round_start", 2, "next_level", -1, 300]]
        alive = not (end == "death" and k == 5)
        if not alive:
            ev = [["damage_taken", 50, "robot_contact", -1, 790], ["death", 0, "robot_contact", -1, 790]]
        rows.append(el3_raw(n, level=lvl, ltype=lt, alive=alive, ev=ev))
    return rows


def run_el3(mod, groups, end: str = "death"):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"width": 480, "height": 360, "difficulty": "easy", "render": False, "settle_steps": 20,
                "max_steps": 4 if end == "cap" else 0}
    seq = iter(script(end))
    sent: list[str] = []

    def fake(line: str) -> dict[str, Any]:
        sent.append(line)
        return next(seq)
    a._cmd = fake
    obs = [a.reset(8801741)]
    for i in range(5 if end == "death" else 4):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, sent, a.capabilities()


class EnemyLines3Diff(unittest.TestCase):
    ENDS = {"death": "lost", "cap": "unknown"}

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in self.ENDS.items():
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_el3(old, g, end)
                    o_new, s_new, c_new = run_el3(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_el3(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(s_old), j(s_on))
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))

    def test_objective_rows_are_the_games_own_values(self):
        o, _s, c = run_el3(_load_new(GAME), frozenset({"contract_1_4"}), "death")
        self.assertNotIn("extra.move_state", c["obs"])
        self.assertNotIn("events.pickup.via_buy", c["obs"])
        first, after = o[0]["extra"]["objective"][0], o[3]["extra"]["objective"][0]
        self.assertEqual((first["kind"], first["level"], first["level_type"], first["state"]),
                         ("kill_goal", 1, "kills", "playing"))
        self.assertEqual((after["kind"], after["level"], after["level_type"]), ("collect", 2, "keys"))
        for o_ in o:
            row = o_["extra"]["objective"][0]
            self.assertIsNone(row["count"])
            self.assertIsNone(row["goal"])
            self.assertIsNone(row["progress"])
            self.assertIsNone(row["timer_s"])
        self.assertTrue(any(e["type"] == "level_change" for e in o[2]["events"]))
        self.assertIsNone(o[2]["episode"]["outcome"])


if __name__ == "__main__":
    unittest.main()
