"""Contract 1.4, Sandbox (Ursina): canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned driver states
(field names from hook/driver.py ``_state``) through a fake ``_call``. Group ``contract_1_4`` off, under
every GROUP_SETS entry: observations, events and capabilities byte equal. Group on: capabilities valid,
equal to the old observations after ``strip_1_4``, every observation clean under ``EpisodeValidator14``,
and the outcome as the game's own end says ("lost" at its death, null while running).
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j


def su_state(t: int, dead: bool = False, first: bool = False) -> dict[str, Any]:
    """A fresh driver reply (hook/driver.py ``_state``); never shared between runs (the adapter mutates it)."""
    hp = 0.0 if dead else 10.0 - min(t, 3)
    events: list[dict[str, Any]] = []
    if first:
        events.append({"type": "round_start", "tick": 0, "source": None, "target": None, "amount": None,
                       "detail": {"seed": 8801721}})
    if t == 1:
        events.append({"type": "weapon_fired", "tick": 8, "source": "self", "target": None, "amount": None,
                       "detail": {"weapon": "rifle"}})
    if t == 2:
        events += [{"type": "hit", "tick": 16, "source": "self", "target": "e0", "amount": 1,
                    "detail": {"weapon": "rifle"}},
                   {"type": "damage_dealt", "tick": 16, "source": "self", "target": "e0", "amount": 1,
                    "detail": {"weapon": "rifle"}},
                   {"type": "damage_taken", "tick": 16, "source": "enemy_ai", "target": "self", "amount": 1,
                    "detail": {"self_damage": False, "team_hit": False, "friendly_fire": False,
                               "cause": "enemy_bullet"}}]
    if t == 3:   # the fall penalty of 5, which the events group relabels
        events.append({"type": "damage_taken", "tick": 24, "source": "enemy_ai", "target": "self", "amount": 5,
                       "detail": {"self_damage": False, "team_hit": False, "friendly_fire": False,
                                  "cause": "enemy_bullet"}})
    if dead:
        events += [{"type": "damage_taken", "tick": 8 * t, "source": "enemy_ai", "target": "self", "amount": 2,
                    "detail": {"self_damage": False, "team_hit": False, "friendly_fire": False,
                               "cause": "enemy_bullet"}},
                   {"type": "death", "tick": 8 * t, "source": "enemy_ai", "target": "self", "amount": None,
                    "detail": {"self_damage": False}}]
    return {
        "tick": 8 * t, "game_time_s": 0.13333 * t,
        "self": {"pos": [-60.0 + t, 16.0, 15.0], "yaw_deg": 0.0, "pitch_deg": 0.0, "vel": [7.5, 0.0, 0.0],
                 "hp": hp, "hp_max": 10.0, "armor": None, "weapon": "rifle", "ammo_mag": None,
                 "ammo_reserve": None, "alive": not dead, "crouched": False, "fov_deg": 67.67},
        "actors": [{"id": "e0", "kind": "enemy_ai", "team": "enemy", "pos": [-40.0, 16.0, 20.0], "hp": 2.0,
                    "hp_max": 2.0, "alive": True, "hostile": True, "los": bool(t % 2)},
                   {"id": "e1", "kind": "enemy_ai", "team": "enemy", "pos": [-30.0, 10.0, 25.0], "hp": 4.0,
                    "hp_max": 4.0, "alive": False, "hostile": True, "los": None}],
        "events": events,
        "episode": {"done": dead, "reason": "death" if dead else None},
        "extra": {"eye_height_now": 2.0, "score": t, "map": "FloatingIslands", "shots_total": 1 if t else 0,
                  "grounded": t % 2 == 0, "fire_needs_release": False, "eye_pos": [-60.0 + t, 16.0, 17.0],
                  "aspect": 16 / 9, "hfov_deg": 100.0},
    }


def run_su(mod, groups, end: str = "death"):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"debug_validate": False}
    seq = iter([su_state(0, first=True)] + [su_state(t, dead=(end == "death" and t == 5)) for t in range(1, 6)])
    a._call = lambda msg: next(seq)
    obs = [a.reset(8801721)]
    for i in range(5):
        o, _ = a.step(Action(move=1, fire=i % 2, jump=int(i == 2)))
        obs.append(o)
    return obs, a.capabilities()


WANT = {"death": "lost", "none": None}


class SandboxUrsinaDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old("sandbox_ursina")
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new("sandbox_ursina")
        for g in GROUP_SETS:
            for end in WANT:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, c_old = run_su(old, g, end)
                    o_new, c_new = run_su(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, c_on = run_su(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on["contract"], "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertEqual(o_on[-1]["episode"]["outcome"], WANT[end])
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    # on_ground is the game's own grounded flag, as sent
                    self.assertEqual([o["extra"]["move_state"]["on_ground"] for o in o_on],
                                     [o["extra"]["grounded"] for o in o_on])
                    self.assertNotIn("zone", o_on[-1]["extra"])
                    self.assertNotIn("objective", o_on[-1]["extra"])

    def test_non_death_end_is_unknown(self):
        # the adapter has no end of its own besides the game's death; an end supplied from outside is unknown
        from ufa.adapters.sandbox_ursina import c14
        o = su_state(2)
        o["episode"] = {"done": True, "reason": "max_steps"}
        self.assertEqual(c14.post_obs(o)["episode"]["outcome"], "unknown")
        o = su_state(2)
        o["extra"].pop("grounded")
        self.assertIsNone(c14.post_obs(o)["extra"]["move_state"]["on_ground"])


if __name__ == "__main__":
    unittest.main()
