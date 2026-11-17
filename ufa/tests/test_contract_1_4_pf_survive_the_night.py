"""Contract 1.4, survive_the_night: canned telemetry diff test (no game, no Node server).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from ``hook/stn_hook.mjs`` ``observe()``) through a fake JSON line channel that records
every message. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations, events,
capabilities and every message sent byte equal. Group on: capabilities valid, the same messages,
observations equal after ``strip_1_4``, every observation valid under ``EpisodeValidator14``, and the
outcome per end kind (keyed on the game's own phase, never on the hook's end reason).
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "survive_the_night"


def stn_obs(n: int, *, phase: int = 1, day: int = 1, wave: int = 0, supplies=(0, 0, 0, 0, 0), alive: bool = True,
            reason: str | None = None, ev: list | None = None) -> dict[str, Any]:
    return {
        "tick": 3 * n, "game_time_s": round(0.1333 * n, 3),
        "self": {"pos": [1.0 * n, -2.0, 0.0], "yaw_deg": 90.0, "pitch_deg": 0.0, "vel": [0.5, 0.0, 0.0],
                 "hp": 100 - n if alive else 0, "hp_max": 100, "armor": 0, "weapon": "Knife", "ammo_mag": None,
                 "ammo_reserve": None, "alive": alive, "crouched": False, "fov_deg": 75},
        "actors": [{"id": 7, "kind": "enemy_ai", "team": "dead", "pos": [5.0, 5.0, 0.0], "hp": 40, "alive": True,
                    "hostile": True, "los": True, "aim_height": 0.9, "ztype": 0, "name": "Walker"}],
        "events": ev or [],
        "episode": {"done": reason is not None, "reason": reason},
        "extra": {"eye_height_now": 1.62, "fire_needs_release": False, "phase": phase, "day": day,
                  "time_left_s": round(360.0 - 0.13 * n, 2), "night_wave": wave, "supplies": list(supplies),
                  "zombies_alive": 3, "nearest_zombie_m": 6.5, "on_ground": n % 3 != 1, "downed": False,
                  "sprinting": False, "stamina": 1.0, "reloading": n == 2, "slot": 0, "weapons": [1, 0, 0, 0, 0],
                  "seed": 5, "stats": {"shots": 0, "hits": 0, "kills": 0, "damage_dealt": 0, "damage_taken": 0,
                                       "pickups": 0},
                  "inventory": [["Bandage", 1]]},
    }


def script(end: str) -> list[dict[str, Any]]:
    rows = [stn_obs(0, ev=[{"type": "round_start", "tick": 0, "source": "game", "target": None, "amount": None,
                            "detail": {"seed": 5, "phase": 1, "day": 1}}]),
            stn_obs(1),
            stn_obs(2, supplies=(1, 0, 0, 0, 0),
                    ev=[{"type": "objective", "tick": 6, "source": "self", "target": None, "amount": 1,
                         "detail": {"kind": "car_supply", "total": 1}}]),
            stn_obs(3, phase=2, wave=1, supplies=(1, 0, 0, 0, 0)),
            stn_obs(4, phase=2, wave=2, supplies=(1, 0, 0, 0, 0))]
    if end == "victory":
        rows.append(stn_obs(5, phase=4, day=4, supplies=(2, 1, 1, 1, 1), reason="victory"))
    elif end == "gameover":
        rows.append(stn_obs(5, phase=3, wave=2, alive=False, reason="death"))
    elif end == "death_live":
        rows.append(stn_obs(5, phase=2, wave=2, alive=False, reason="death"))
    else:
        rows.append(stn_obs(5, phase=2, wave=3))
    return rows


class FakeChannel:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = iter(rows)
        self.sent: list[dict[str, Any]] = []

    def request(self, msg: dict[str, Any], timeout: float = 0) -> dict[str, Any]:
        self.sent.append(copy.deepcopy(msg))
        return copy.deepcopy(next(self.rows))


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"max_steps": 5 if end == "cap" else 0, "difficulty": "nightfall"}
    a._ch = FakeChannel(script(end))
    obs = [a.reset(8801731)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class SurviveTheNightDiff(unittest.TestCase):
    ENDS = {"victory": "won", "gameover": "lost", "death_live": "unknown", "cap": "unknown"}

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in self.ENDS.items():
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
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))

    def test_rows(self):
        o, _s, c = run(_load_new(GAME), frozenset({"contract_1_4"}), "victory")
        claimed = {k for k in c["obs"] if k in ("extra.objective", "extra.move_state", "episode.outcome",
                                                 "extra.zone", "events.pickup.via_buy")}
        self.assertEqual(claimed, {"extra.objective", "extra.move_state", "episode.outcome"})
        ph = [x["extra"]["objective"][0] for x in o]
        self.assertEqual([r["state"] for r in ph], ["day", "day", "day", "night", "night", "victory"])
        self.assertEqual(ph[0]["timer_s"], 360.0)
        self.assertIsNone(ph[-1]["timer_s"])          # the game does not count timeLeft down at victory
        self.assertEqual([r["day"] for r in ph], [1, 1, 1, 1, 1, 4])
        wv = [x["extra"]["objective"][1] for x in o]
        self.assertEqual([r["count"] for r in wv], [0, 0, 0, 1, 2, 0])
        self.assertTrue(all(r["goal"] == 3 and r["kind"] == "wave" for r in wv))
        sup = [[r["count"] for r in x["extra"]["objective"][2:]] for x in o]
        self.assertEqual(sup[2], [1, 0, 0, 0, 0])
        self.assertEqual(sup[-1], [2, 1, 1, 1, 1])
        self.assertTrue(all(r["goal"] is None for x in o for r in x["extra"]["objective"][2:]))
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o],
                         [True, False, True, True, False, True])
        self.assertTrue(all(x["extra"]["move_state"]["on_ladder"] is None for x in o))


if __name__ == "__main__":
    unittest.main()
