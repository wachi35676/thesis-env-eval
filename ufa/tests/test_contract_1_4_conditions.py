"""Reviewer conditions on edefc51d, as ruled by the orchestrator on 2026-11-17 (no game)."""
from __future__ import annotations

import unittest
from pathlib import Path

from ufa.contract import empty_obs
from ufa.contract_1_4 import strip_1_4, validate_obs_1_4

REPO = Path(__file__).resolve().parents[2]


class Conditions(unittest.TestCase):
    def test_1_xo_beta_never_claims_move_state(self):
        # xo_beta's 1.3 observation already carries its own extra.move_state (a state string):
        # claiming the 1.4 key would make strip_1_4 remove it and change the 1.3 observation.
        self.assertFalse((REPO / "ufa" / "adapters" / "xo_beta" / "c14.py").exists())
        o = empty_obs()
        o["extra"]["move_state"] = "walking"
        claimed = {"contract": "1.4", "obs": {"extra.move_state": "authoritative"}}
        self.assertNotIn("move_state", strip_1_4(o, claimed)["extra"])   # what a claim would do
        self.assertEqual(strip_1_4(o, {"obs": {}}), o)                    # the 1.3 record keeps it

    def test_3_librequake_refuses_won_outside_single_player(self):
        from ufa.adapters.librequake import c14
        raw = {"intermission": 1, "self": {"flags": 512}, "counts": [1, 2, 0, 1]}
        for cfg, want in (({}, "won"), ({"map": "lq_e0m6", "skill": 1}, "won"), ({"deathmatch": 1}, "unknown"),
                          ({"coop": True}, "unknown"), ({"coop": 0}, "won"),
                          ({"args": "+set deathmatch 1"}, "unknown"), ({"cvars": ["coop", "1"]}, "unknown")):
            o = empty_obs()
            o["episode"] = {"done": True, "reason": "intermission"}
            c14.post_obs(raw, o, cfg)
            self.assertEqual(o["episode"]["outcome"], want, cfg)

    def test_4_fps2_and_claude_death_rests_on_a_cited_final_death(self):
        for game, words in (("fps2_unfa", "no continuation"), ("claude_of_duty", "never respawns")):
            src = (REPO / "ufa" / "adapters" / game / "c14.py").read_text(encoding="utf-8")
            self.assertIn(words, src, game)

    def test_5_g_2_slowa_owner_zero_is_null(self):
        from ufa.adapters.g_2_slowa_do_ojca_dyr import c14
        self.assertIsNone(c14._owner(0))
        self.assertIsNone(c14._owner(-1))
        self.assertEqual(c14._owner(3), 3)

    def test_2_dead_signal_expiry_cites_the_game_failure_branch(self):
        src = (REPO / "ufa" / "adapters" / "dead_signal_exclusion_zone" / "c14.py").read_text(encoding="utf-8")
        for cite in ("Mission.ts:89", "Game.ts:441", ":712"):
            self.assertIn(cite, src)

    def test_6_astra_buy_list_defaults_empty(self):
        from ufa.adapters.astra_floor.adapter import shop_buy_list
        self.assertEqual(shop_buy_list({}), [])
        self.assertEqual(shop_buy_list(None), [])


if __name__ == "__main__":
    unittest.main()
