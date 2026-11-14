"""Tests for the bSerene aim point repair of 2026-11-15 (launch config key ``aim_eye_level``).

No game is launched. Each test builds the adapter without ``launch`` and feeds its own
conversion a hand built hook reply, as ufa/tests/test_adapter_fixes_native.py does.
Run: python -m unittest ufa.adapters.bserene_alifegames.test_aim_eye_level -v
"""
from __future__ import annotations

import math
import unittest

from ufa.aim import AimMacro
from ufa.coach.acceptance import aim_error_deg
from ufa.contract import Action, validate_obs
from ufa.adapters.bserene_alifegames import adapter as mod
from ufa.tests.test_adapter_fixes_native import GOLDEN, digest, raw_bserene


def raw(dist: float, yaw_deg: float = 30.0, player_y: float = 2.0, monster_y: float = 0.0) -> dict:
    """A hook reply with one monster ``dist`` units straight ahead of the view."""
    r = raw_bserene()
    px, pz = 1.0, 3.0
    r.update(x=px, z=pz, y=player_y, yaw=yaw_deg, events=[])
    t = math.radians(yaw_deg)
    r["actors"] = [{"n": 1, "x": px + dist * math.cos(t), "y": monster_y, "z": pz + dist * math.sin(t),
                    "hp": 100, "a": 1, "los": 1},
                   {"n": 0, "x": px - 4.0, "y": player_y, "z": pz, "hp": 500, "a": 1, "los": 1}]
    return r


def adapter(eye_level: bool, groups=frozenset()):
    a = mod.ADAPTER_CLASS()
    a._eye_level = eye_level
    a._fix = frozenset(groups)
    return a


def fires(a, r) -> int:
    obs = a._to_canonical(r)
    m = AimMacro(seed=1, sigma_deg=0.0).configure(a.capabilities())
    return m.resolve(Action(aim=1), obs).fire


class OffIsUnchanged(unittest.TestCase):
    def test_default_and_explicit_off_match_census_golden(self):
        for a in (mod.ADAPTER_CLASS(), adapter(False)):
            self.assertEqual(digest((a._to_canonical(raw_bserene()), a.capabilities())),
                             GOLDEN["bserene_alifegames"])

    def test_switch_parsing(self):
        self.assertFalse(mod.parse_eye_level(None))
        self.assertFalse(mod.parse_eye_level({}))
        self.assertFalse(mod.parse_eye_level({"aim_eye_level": False}))
        self.assertFalse(mod.parse_eye_level({"aim_eye_level": "off"}))
        self.assertTrue(mod.parse_eye_level({"aim_eye_level": True}))
        self.assertTrue(mod.parse_eye_level({"aim_eye_level": "on"}))
        self.assertTrue(mod.parse_eye_level({"aim_eye_level": 1}))
        with self.assertRaises(ValueError):
            mod.parse_eye_level({"aim_eye_level": "maybe"})

    def test_aim_target_group_unchanged(self):
        a = adapter(False, {"aim_target"})
        self.assertEqual(a.capabilities()["humanlike"]["target_height"], 2.0)
        self.assertNotIn("aim_height", a._to_canonical(raw(5.0))["actors"][0])


class TheDefect(unittest.TestCase):
    """The census behaviour: no fire under 26.3 units with the crosshair on the monster."""

    def test_cut_at_26_3_units_when_off(self):
        a = adapter(False)
        for d in (1.0, 3.1, 9.8, 22.5, 26.0):
            self.assertEqual(fires(a, raw(d)), 0, d)
        for d in (26.6, 35.0, 60.0):
            self.assertEqual(fires(a, raw(d)), 1, d)
        self.assertAlmostEqual(1.38 / math.tan(math.radians(3.0)), 26.33, places=2)


class TheRepair(unittest.TestCase):
    def test_fires_at_every_distance(self):
        a = adapter(True)
        for d in (1.0, 3.1, 9.8, 22.5, 26.0, 35.0, 60.0):
            self.assertEqual(fires(a, raw(d)), 1, d)

    def test_still_needs_yaw_on_target(self):
        a = adapter(True)
        r = raw(5.0)
        r["yaw"] = 30.0 + 10.0          # view 10 deg off the monster
        self.assertEqual(fires(a, r), 0)

    def test_levitating_eye(self):
        """The eye at y = 8 (LEVHEIGHT 6 + 2). aim_target's constant 2.0 still blocks fire."""
        self.assertEqual(fires(adapter(True), raw(10.0, player_y=8.0)), 1)
        self.assertEqual(fires(adapter(False, {"aim_target"}), raw(10.0, player_y=8.0)), 0)

    def test_falling_monster(self):
        self.assertEqual(fires(adapter(True), raw(6.0, monster_y=-0.5)), 1)

    def test_aim_height_on_enemies_only_and_caps(self):
        a = adapter(True)
        obs = a._to_canonical(raw(5.0, player_y=3.5, monster_y=0.25))
        monster, selene = obs["actors"]
        self.assertAlmostEqual(monster["aim_height"], 3.5 - 0.25)
        self.assertNotIn("aim_height", selene)
        self.assertEqual(validate_obs(obs), [])
        caps = a.capabilities()
        self.assertIs(caps["aim_eye_level"]["on"], True)
        self.assertEqual(caps["humanlike"]["target_height"], 0.62)   # view test unchanged
        self.assertNotIn("adapter_fixes", caps)

    def test_acceptance_aim_row_uses_the_same_point(self):
        off = aim_error_deg(adapter(False)._to_canonical(raw(3.0)), AimMacro(sigma_deg=0.0).configure(adapter(False).capabilities()))
        on = aim_error_deg(adapter(True)._to_canonical(raw(3.0)), AimMacro(sigma_deg=0.0).configure(adapter(True).capabilities()))
        self.assertGreater(off, 20.0)      # atan(1.38 / 3) = 24.7 deg
        self.assertLess(on, 1e-6)


if __name__ == "__main__":
    unittest.main()
