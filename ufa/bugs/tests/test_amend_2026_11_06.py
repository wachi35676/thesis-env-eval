"""Per game oracle cfg keys added by the dated amendment of 2026-11-06 (Red Eclipse clean
suite corrections E1, E3, E4, E5, ruling B2). Each key: the false firing it removes is gone,
and the symptom it must still detect still fires. Absent keys leave the old behaviour."""
from __future__ import annotations

import unittest

from ufa.bugs.oracles import evaluate_oracle
from ufa.bugs.params import Params
from ufa.bugs.tests.helpers import SB, bot, ev, toy_params


def params(**extra):
    d = toy_params()
    d["weapons"]["melee"] = {"refire_s": 0.5}
    d["regen"] = {"per_s": 50.0, "quantum": 100, "delay_s": 5.0, "interval_s": 2.0}
    d["spawn"]["hp_max"] = 1000
    d.update(extra)
    return Params(d)


P = params()


def O(spec, sb):
    return evaluate_oracle(spec, sb.stream(), P)


class TestE1WeaponFromEvent(unittest.TestCase):
    def test_other_weapon_hit_not_judged_against_held_table(self):
        sb = SB().step(events=[ev("damage_dealt", "self", 1, 241.0, {"weapon": "melee"})])
        self.assertEqual(len(O({"type": "DMG"}, sb)), 1)                       # old: rifle table
        self.assertEqual(O({"type": "DMG", "weapon_from_event": True}, sb), [])  # melee: no table

    def test_wrong_value_of_named_weapon_still_fires(self):
        sb = SB().step(events=[ev("damage_dealt", "self", 1, 20.0, {"weapon": "rifle"})])
        self.assertEqual(len(O({"type": "DMG", "weapon_from_event": True}, sb)), 1)

    def test_no_weapon_named_falls_back_to_held(self):
        sb = SB().step(events=[ev("damage_dealt", "self", 1, 20.0)])
        self.assertEqual(len(O({"type": "DMG", "weapon_from_event": True}, sb)), 1)


class TestE5RegenTick(unittest.TestCase):
    spec = {"type": "DMG", "checks": ["hp_drop_vs_amount"], "regen_tick": True}

    def test_one_tick_before_the_hit_is_allowed(self):
        sb = SB().step(actors=[bot(hp=500.0)]).step(actors=[bot(hp=490.0)],
                                                       events=[ev("damage_dealt", 7, 1, 110.0)])
        self.assertEqual(len(O({"type": "DMG", "checks": ["hp_drop_vs_amount"]}, sb)), 1)
        self.assertEqual(O(self.spec, sb), [])

    def test_tick_not_due_after_recent_pain(self):
        sb = SB().step(actors=[bot(hp=600.0)]).step(actors=[bot(hp=500.0)],
                                                       events=[ev("damage_dealt", 7, 1, 100.0)])
        sb.step(actors=[bot(hp=500.0)], n=3)
        sb.step(actors=[bot(hp=490.0)], events=[ev("damage_dealt", 7, 1, 110.0)])
        self.assertEqual(len(O(self.spec, sb)), 1)

    def test_extra_damage_still_fires(self):
        sb = SB().step(actors=[bot(hp=500.0)]).step(actors=[bot(hp=335.0)],
                                                       events=[ev("damage_dealt", 7, 1, 110.0)])
        self.assertEqual(len(O(self.spec, sb)), 1)


class TestE3E4Fir(unittest.TestCase):
    def test_hold_needs_game_trigger_and_ready_weapon(self):
        spec = {"type": "FIR", "direction": "slow", "held_path": "extra.primary_held",
                "ready_path": "extra.weapon_ready"}
        not_ready = SB(weapon="rifle").step(action={"fire": 1}, extra={"primary_held": True, "weapon_ready": False}, n=4)
        self.assertEqual(len(O({"type": "FIR", "direction": "slow"}, not_ready)), 1)
        self.assertEqual(O(spec, not_ready), [])
        released = SB().step(action={"fire": 1}, extra={"primary_held": False, "weapon_ready": True}, n=4)
        self.assertEqual(O(spec, released), [])
        jam = SB().step(action={"fire": 1}, extra={"primary_held": True, "weapon_ready": True}, n=4)
        self.assertEqual([f.check for f in O(spec, jam)], ["refire_slow"])

    def test_other_weapon_shot_not_counted(self):
        sb = SB()
        sb.step(action={"fire": 1}, events=[ev("weapon_fired", "self", detail={"weapon": "melee"})])
        sb.step(action={"fire": 1}, events=[ev("weapon_fired", "self", detail={"weapon": "rifle"})])
        self.assertEqual(len(O({"type": "FIR", "direction": "fast"}, sb)), 1)
        self.assertEqual(O({"type": "FIR", "direction": "fast", "held_weapon_shots_only": True}, sb), [])
        fast = SB()
        for _ in range(3):
            fast.step(action={"fire": 1}, events=[ev("weapon_fired", "self", detail={"weapon": "rifle"})])
        self.assertEqual(len(O({"type": "FIR", "direction": "fast", "held_weapon_shots_only": True}, fast)), 2)


if __name__ == "__main__":
    unittest.main()
