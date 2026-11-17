"""Contract 1.4, dust_corridor: canned telemetry diff test (no game, no driver, no browser).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from the hook's own ``obs()``, hook/ufa_hook.js) through a fake JSON-lines channel set on
the instance, which records every message sent. Group ``contract_1_4`` off, under every GROUP_SETS
entry: observations, events, capabilities and every message byte equal. Group on: capabilities valid,
the same messages (the 1.4 work is Python only), observations equal after ``strip_1_4``, every
observation valid under ``EpisodeValidator14``, and the outcome per end kind: team A at the score
limit (won), team B at the limit (lost), time expiry with a leader (the game names it), and a tie at
expiry (no winner, unknown).
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "dust_corridor"


def dc_raw(n: int, *, a: int = 0, b: int = 0, time_left: float | None = None, state: str = "playing",
           ended: str | None = None, ev: list | None = None) -> dict[str, Any]:
    done = ended is not None
    return {"tick": 16 * n, "game_time_s": n * 16 / 120,
            "self": {"pos": [0.3 * n, -1.0, 0.0], "yaw_deg": 90.0 + n, "pitch_deg": 0.0, "vel": [0.0, 1.2, 0.0],
                     "hp": 100 - n, "hp_max": 100, "armor": None, "weapon": "MK18", "ammo_mag": 30 - n,
                     "ammo_reserve": 120, "alive": True, "crouched": False, "fov_deg": 58.7},
            "actors": [{"id": "7", "kind": "enemy_ai", "team": "B", "pos": [6.0, 2.0, 0.0], "hp": 100,
                        "alive": True, "hostile": True, "los": n % 2 == 1}],
            "events": ev or [],
            "episode": {"done": done, "reason": ended},
            "extra": {"state": state, "time_left_s": 600.0 - n * 16 / 120 if time_left is None else time_left,
                      "scores": {"A": a, "B": b}, "kills": a, "deaths": b, "grenades": None,
                      "reloading": n == 3, "fire_needs_release": False, "eye": [0.3 * n, -1.0, 1.62],
                      "eye_height_now": 1.62, "stance_blend": 0.0,
                      "map": "Suq Al-Rimal (procedural, WORLD_SEED fixed)"}}


ENDS = {
    "a_limit": (30, 12, "A", "Score limit reached", "won"),
    "b_limit": (9, 30, "B", "Score limit reached", "lost"),
    "expiry_lead": (11, 14, "B", "Time expired", "lost"),
    "expiry_tie": (13, 13, None, "Time expired", "unknown"),
}


def script(end: str) -> list[dict[str, Any]]:
    a, b, winner, reason, _ = ENDS[end]
    tl = 0.0 if reason == "Time expired" else None
    return [dc_raw(0, ev=[{"type": "round_start", "tick": 0, "source": None, "target": None, "amount": None,
                           "detail": {"seed": 5}}]),
            dc_raw(1, a=1),
            dc_raw(2, a=1, b=1, ev=[{"type": "damage_taken", "tick": 30, "source": "7", "target": "self",
                                     "amount": 12.0, "detail": {"kind": "bullet", "self_damage": False,
                                                                "friendly_fire": False, "hazard": False}}]),
            dc_raw(3, a=a - 1 if winner == "A" else a, b=b - 1 if winner == "B" else b),
            dc_raw(4, a=a, b=b, time_left=tl, state="ended", ended=reason,
                   ev=[{"type": "round_end", "tick": 60, "source": None, "target": None, "amount": None,
                        "detail": {"winner": winner, "reason": reason}}]),
            dc_raw(5, a=a, b=b, time_left=tl, state="ended", ended=reason)]     # after the end: no event


class FakeChannel:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = iter(rows)
        self.sent: list[Any] = []

    def request(self, msg: Any, timeout: float = 60.0) -> Any:
        self.sent.append(copy.deepcopy(msg))
        return copy.deepcopy(next(self.rows))


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"channel": "msedge", "width": 1280, "height": 720, "boot_timeout": 240.0, "node": "node"}
    a._info = {"aspect": 16 / 9, "eyeHeight": 1.62}
    a._ch = FakeChannel(script(end))
    obs = [a.reset(31)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class DustCorridorDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, row in ENDS.items():
                want = row[-1]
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
                    # the verdict is in the ending step's event, and held on the step after it
                    self.assertEqual([o["episode"]["outcome"] for o in o_on], [None] * 4 + [want, want])

    def test_rows(self):
        o, _s, c = run(_load_new(GAME), frozenset({"contract_1_4"}), "a_limit")
        self.assertEqual(sorted(c["contract_1_4"]["sources"]), ["episode.outcome", "extra.objective"])
        clock = [x["extra"]["objective"][0] for x in o]
        self.assertEqual([r["timer_s"] for r in clock[:2]], [600.0, 600.0 - 16 / 120])
        self.assertEqual([r["state"] for r in clock], ["playing"] * 4 + ["ended"] * 2)
        a_rows = [x["extra"]["objective"][1] for x in o]
        b_rows = [x["extra"]["objective"][2] for x in o]
        self.assertEqual([r["count"] for r in a_rows], [0, 1, 1, 29, 30, 30])
        self.assertEqual([r["count"] for r in b_rows], [0, 0, 1, 12, 12, 12])
        self.assertTrue(all(r["goal"] == 30 and r["kind"] == "kill_goal" for r in a_rows + b_rows))
        self.assertEqual({r["owner"] for r in a_rows}, {"A"})
        self.assertEqual({r["owner"] for r in b_rows}, {"B"})

    def test_reset_clears_the_latch(self):
        from ufa.adapters.dust_corridor import c14
        a = _load_new(GAME).ADAPTER_CLASS()
        c14.reset(a)
        c14.post_obs(a, script("a_limit")[4])
        c14.reset(a)
        later = dc_raw(6, a=30, b=12, state="ended", ended="Score limit reached")
        c14.post_obs(a, later)
        self.assertEqual(later["episode"]["outcome"], "unknown")


if __name__ == "__main__":
    unittest.main()
