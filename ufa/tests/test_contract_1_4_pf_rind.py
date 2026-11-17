"""Contract 1.4, Rind: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook states
(field names from hook/UfaHook.cpp ``state_json``) through a fake ``_cmd``. Group ``contract_1_4`` off,
under every GROUP_SETS entry: observations, events, capabilities and every command sent to the game
byte equal. Group on: capabilities valid, equal to the old observations after ``strip_1_4``, every
observation clean under ``EpisodeValidator14``, and the outcome as the game's own end says ("lost" at
its own death, "unknown" at the adapter's step cap).
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

ZONES = {2: [[3.0, 0.5, -4.0]], 3: [[3.0, 0.5, -4.0], [-6.0, 0.5, 2.0]], 4: [[3.0, 0.5, -4.0], [3.0, 0.5, -4.0]]}


def rind_state(t: int, dead: bool = False, grounded: bool = True) -> dict[str, Any]:
    """A fresh hook reply (hook/UfaHook.cpp ``state_json``)."""
    ev: list[list[Any]] = []
    if t == 0:
        ev.append(["round_start", 1.0, "arena", -1, "", 0])
    if t == 1:
        ev.append(["weapon_fired", 1.0, "laser", -1, "self", 1133])
    if t == 2:
        ev += [["hit", 34.0, "laser", 7, "self", 1266], ["damage_dealt", 34.0, "laser", 7, "self", 1266],
               ["damage_taken", 20.0, "attack", -1, "enemy", 1270]]
    if t == 3:
        ev.append(["pickup", 10.0, "heal", -1, "self", 1400])
    if dead:
        ev += [["damage_taken", 40.0, "attack", -1, "enemy", 1000 + 133 * t],
               ["death", 1.0, "attack", -1, "enemy", 1000 + 133 * t],
               ["round_end", 1.0, "player_dead", -1, "", 1000 + 133 * t]]
    return {"t": 1000 + 133 * t, "gt": 0.13333 * t, "steps": 10 + t, "ticks": 80 + 8 * t, "alive": not dead,
            "hp": 0.0 if dead else 100.0 - 10 * t, "hp_max": 100.0, "score": t, "grounded": grounded and t % 2 == 0,
            "cooling": 0.0, "shots_held": t % 3, "gren_cd": 0.0, "strength": 1.0, "protection": 1.0,
            "heal_zone": t == 3, "status": "", "others_died": 0, "fov": 60.0, "aspect": 4 / 3,
            "feet": [1.0 * t, 0.26, -2.0], "eye": [1.0 * t, 1.46, -2.0], "fwd": [0.0, 0.0, -1.0],
            "vel": [0.0, 0.0, -10.0],
            "ents": [[7, "groundEnemySpawner_walker3", [5.0, 0.96, -8.0], 0.7, 66.0, 100.0, "chasing", 1]],
            "proj": [["grenade", [2.0, 1.0, -3.0]]] if t == 2 else [],
            "zones": ZONES.get(t, []), "ev": ev}


class FakeCmd:
    def __init__(self, end: str) -> None:
        self.sent: list[str] = []
        self.t = 0
        self.end = end

    def __call__(self, line: str) -> dict[str, Any]:
        self.sent.append(line)
        if line.startswith("reset"):
            self.t = 0
            return rind_state(0)
        self.t += 1
        return rind_state(self.t, dead=(self.end == "death" and self.t == 5))


def run_rind(mod, groups, end: str = "death"):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"difficulty": "normal", "render": False, "settle_steps": 20,
                "max_steps": 4 if end == "cap" else 0, "debug_validate": False, "alt_attacks": False}
    a._cmd = FakeCmd(end)
    obs = [a.reset(8801722)]
    for i in range(5 if end == "death" else 4):
        o, _ = a.step(Action(move=1, fire=i % 2, use=int(i == 2), look=(2.0, -1.0) if i == 1 else None))
        obs.append(o)
    return obs, a._cmd.sent, a.capabilities()


WANT = {"death": "lost", "cap": "unknown"}


class RindDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old("rind")
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new("rind")
        for g in GROUP_SETS:
            for end in WANT:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_rind(old, g, end)
                    o_new, s_new, c_new = run_rind(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_rind(new, g | {"contract_1_4"}, end)
                    self.assertEqual(j(s_old), j(s_on))
                    self.assertEqual(c_on["contract"], "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], WANT[end])
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    for o in o_on:
                        ex = o["extra"]
                        # on_ground is the game's own isGrounded, as sent
                        self.assertEqual(ex["move_state"]["on_ground"], ex["grounded"])
                        # inside only from the game's own inHealZone flag, never resolved to a region
                        self.assertEqual(ex["zone"]["inside"],
                                         [{"id": "heal_zone", "kind": "other", "name": "heal zone"}]
                                         if ex["in_heal_zone"] else [])
                        self.assertEqual([r["center"] for r in ex["zone"]["regions"]], ex["heal_zones"])
                        self.assertTrue(all(r["radius"] is None and r["min"] is None and r["shape"] is None
                                            for r in ex["zone"]["regions"]))
                        self.assertNotIn("objective", ex)
                    self.assertEqual(len(o_on[4]["extra"]["zone"]["regions"]), 2)   # a repeat position, suffixed


if __name__ == "__main__":
    unittest.main()
