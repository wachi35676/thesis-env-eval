"""Contract 1.4, bSerene (bserene_alifegames): canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook states (field
names from the hook's own ``UfaState`` and ``UfaEvent`` builders in hook/ufa_hook.inc) through a fake
``_call`` on the instance.

Group ``contract_1_4`` off, under every set of GROUP_SETS: observations, events and capabilities byte
equal. Group on: capabilities valid, equal to the old observations after ``strip_1_4``, every
observation valid under ``EpisodeValidator14``, the outcome null until the last observation and then as
the hook's end reason (the game's own flags) says: arena_won "won"; player_dead, fell_off_world and
outnumbered "lost"; step_limit "unknown"; a win on a pass where the game also counts the player dead
"unknown".
"""
from __future__ import annotations

import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "bserene_alifegames"
N_STEPS = 5


def ev(type_: str, tick: int, source: str = "", target: str = "", amount: float | None = None,
       detail: str = "") -> dict[str, Any]:
    return {"type": type_, "tick": tick, "source": source, "target": target, "amount": amount, "detail": detail}


def bs_raw(t: int, end: str | None = None) -> dict[str, Any]:
    """One hook reply. ``end`` on the last step: arena_won, player_dead, fell_off_world, outnumbered,
    step_limit or won_dead (arena_won with the game's IsDead also true)."""
    reason = "arena_won" if end == "won_dead" else (end or "")
    dead = end in ("player_dead", "fell_off_world", "outnumbered", "won_dead")
    events: list[dict[str, Any]] = []
    if t == 2:
        events = [ev("weapon_fired", 16, "self"), ev("hit", 16, "self", "monster3", 10.0, "projectile")]
    if end == "arena_won" or end == "won_dead":
        events = [ev("objective", 8 * t, "self", "arena", None, "win condition, dead > 0.75 * ever born"),
                  ev("round_end", 8 * t, "", "", None, "arena_won")]
    elif end and end != "step_limit":
        events = [ev("death", 8 * t, "", "self", None, end), ev("round_end", 8 * t, "", "", None, end)]
    elif end == "step_limit":
        events = [ev("round_end", 8 * t, "", "", None, end)]
    deadm = 4 + t
    return {"tick": 8 * t, "game_time_s": 8 * t / 60.0, "x": 1.0 + t, "z": 2.0, "y": 2.0, "yaw": 10.0 * t,
            "hp": -1.0 if end in ("player_dead", "won_dead") else 80.0, "energy": 30.0, "reload": 0.0,
            "armor": 5.0, "crystals": 0, "credits": 3, "invis_s": 0.0, "invisible": 0,
            "levitating": int(t == 3), "falling": int(end == "fell_off_world"), "score": 100 + t,
            "dead": int(dead), "live": 12 - t, "deadm": deadm, "mstart": 12, "extent": 60.0, "rr": 1.0,
            "arena": 1, "difficulty": 100, "done": int(end is not None), "reason": reason,
            "actors": [{"n": -3, "x": 9.0, "z": 9.0, "y": 0.5, "hp": 40.0, "a": 1, "los": 1, "r": 1.2,
                        "boss": 0},
                       {"n": -4, "x": 19.0, "z": 9.0, "y": 0.5, "hp": 0.0, "a": 0, "los": 0, "r": 1.0,
                        "boss": 0},
                       {"n": 0, "x": 3.0, "z": 3.0, "y": 2.0, "hp": 100.0, "a": 1, "los": 1, "r": 1.3,
                        "boss": 0}],
            "events": events}


def run_bs(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"arena": 1, "difficulty": 100, "max_steps": N_STEPS if end == "step_limit" else 0,
                "port_block": (40240, 40259), "connect_timeout": 20.0}
    seq = iter([bs_raw(0)] + [bs_raw(t, end if t == N_STEPS else None) for t in range(1, N_STEPS + 1)])
    a._call = lambda msg: next(seq)
    obs = [a.reset(8801752)]
    for i in range(N_STEPS):
        o, _ = a.step(Action(move=1, fire=i % 2, jump=int(i == 2)))
        obs.append(o)
    return obs, a.capabilities()


ENDS = {"arena_won": "won", "player_dead": "lost", "fell_off_world": "lost", "outnumbered": "lost",
        "step_limit": "unknown", "won_dead": "unknown"}


class BsereneContract14Diff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in ENDS.items():
                with self.subTest(groups=sorted(g), end=end):
                    o_old, c_old = run_bs(old, g, end)
                    o_new, c_new = run_bs(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, c_on = run_bs(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)

    def test_objective_row_carries_the_game_counters(self):
        new = _load_new(GAME)
        o_on, c_on = run_bs(new, frozenset({"contract_1_4"}), "arena_won")
        row = o_on[-1]["extra"]["objective"][0]
        self.assertEqual((row["id"], row["kind"], row["count"], row["goal"], row["progress"], row["state"]),
                         ("arena", "kill_goal", 4 + N_STEPS, None, None, "won"))
        self.assertEqual((row["live"], row["at_start"]), (12 - N_STEPS, 12))
        self.assertIsNone(o_on[0]["extra"]["objective"][0]["state"])
        self.assertNotIn("move_state", o_on[-1]["extra"])
        self.assertNotIn("extra.move_state", c_on["obs"])


if __name__ == "__main__":
    unittest.main()
