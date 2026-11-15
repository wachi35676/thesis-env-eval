"""Tests for the et_legacy layer input fix of 2026-11-15 (launch config key ``layer_inputs``,
first named ``layer_live_fov`` and renamed the same night by orchestrator ruling).

No game is launched. Each test builds the adapter without ``launch`` and feeds its own
conversion a hand built hook state line, as ufa/tests/test_adapter_fixes_quake.py does.
Record: docs/fps-expansion/coach-v3/layer-inputs/et_legacy.md.
Run: python -m unittest ufa.adapters.et_legacy.test_layer_live_fov -v
"""
from __future__ import annotations

import math
import unittest

from ufa.contract import validate_obs
from ufa.humanlike import in_frustum
from ufa.adapters.et_legacy import adapter as M


def state(weapon: int = 3, eflags: int = 0, alive: int = 1) -> dict:
    ag = {"cn": 0, "pos": [0.0, 0.0, 0.0], "alive": alive, "ang": [0.0, 0.0], "hp": 125 if alive else 0,
          "hpmax": 125, "weapon": weapon, "clip": 30, "ammo": 60, "pmf": 0, "vel": [0.0, 0.0, 0.0],
          "team": 1, "vh": 40, "class": 4, "eflags": eflags}
    return {"time": 1000, "agents": [ag], "players": [], "objectives": [], "gamestate": 0}


def adapter(cfg_extra: dict | None = None) -> M.EtLegacyAdapter:
    a = M.EtLegacyAdapter()
    a.cfg = {"map": "oasis", "kticks": 4, "max_steps": 0, **(cfg_extra or {})}
    return a


def vfov(h: float) -> float:
    return 2.0 * math.degrees(math.atan(math.tan(math.radians(h) / 2.0) / (4.0 / 3.0)))


class Off(unittest.TestCase):
    """Without the key (Rounds 0 and 1) the old constant is reported whatever the state."""

    def test_absent_and_off_values_keep_constant(self):
        for extra in (None, {"layer_inputs": False}, {"layer_inputs": "off"},
                      {"layer_inputs": 0}, {"layer_inputs": None}):
            for w, ef in ((41, 0), (3, M.EF_ZOOMING), (3, M.EF_MG42_ACTIVE), (47, 0)):
                with self.subTest(extra=extra, w=w, ef=ef):
                    a = adapter(extra)
                    o = a._to_canonical(state(w, ef), [])
                    self.assertEqual(o["self"]["fov_deg"], M.FOV_V)
                    self.assertNotIn(M.LIVE_FOV_KEY, a.capabilities())

    def test_off_output_identical_to_default(self):
        o0 = adapter()._to_canonical(state(41, M.EF_ZOOMING), [])
        o1 = adapter({"layer_inputs": False})._to_canonical(state(41, M.EF_ZOOMING), [])
        self.assertEqual(o0, o1)


class On(unittest.TestCase):
    def fov(self, w: int, ef: int = 0, alive: int = 1) -> float:
        a = adapter({"layer_inputs": True})
        o = a._to_canonical(state(w, ef, alive), [])
        self.assertEqual(validate_obs(o), [])
        return o["self"]["fov_deg"]

    def test_plain_weapon_equals_old_constant(self):
        self.assertAlmostEqual(self.fov(3), M.FOV_V, places=9)
        self.assertAlmostEqual(M.FOV_V, vfov(90.0), places=9)

    def test_scoped_weapons_zoom_to_20(self):
        for w in (40, 41, 42):
            with self.subTest(w=w):
                self.assertAlmostEqual(self.fov(w), vfov(20.0), places=9)

    def test_binoculars_zoom(self):
        self.assertAlmostEqual(self.fov(20, M.EF_ZOOMING), vfov(20.0), places=9)

    def test_heavy_weapons_and_tank(self):
        self.assertAlmostEqual(self.fov(33, M.EF_MG42_ACTIVE), vfov(55.0), places=9)
        self.assertAlmostEqual(self.fov(33, M.EF_AAGUN_ACTIVE), vfov(55.0), places=9)
        self.assertAlmostEqual(self.fov(47), vfov(55.0), places=9)
        self.assertAlmostEqual(self.fov(50), vfov(55.0), places=9)
        self.assertAlmostEqual(self.fov(3, M.EF_MOUNTEDTANK), vfov(75.0), places=9)
        # CG_CalcFov: the heavy weapon override wins over a scope
        self.assertAlmostEqual(self.fov(41, M.EF_MG42_ACTIVE), vfov(55.0), places=9)

    def test_unscoped_alternatives_do_not_zoom(self):
        for w in (31, 32, 25, 43, 30):    # k43, fg42, garand, mortar_set, mobile_mg42
            with self.subTest(w=w):
                self.assertAlmostEqual(self.fov(w), M.FOV_V, places=9)

    def test_dead_body_has_no_zoom(self):
        self.assertAlmostEqual(self.fov(41, M.EF_ZOOMING, alive=0), M.FOV_V, places=9)

    def test_capabilities_stamped(self):
        a = adapter({"layer_inputs": "on"})
        self.assertIn(M.LIVE_FOV_KEY, a.capabilities())

    def test_old_name_refused(self):
        for v in (True, False, "on", None):
            with self.subTest(v=v), self.assertRaises(ValueError) as cm:
                M.live_fov_on({M.OLD_LIVE_FOV_KEY: v})
            self.assertIn("renamed", str(cm.exception))
        with self.assertRaises(ValueError):
            adapter({M.OLD_LIVE_FOV_KEY: True})._to_canonical(state(41), [])

    def test_key_is_the_shared_name(self):
        self.assertEqual(M.LIVE_FOV_KEY, "layer_inputs")
        self.assertEqual(M.LAYER_INPUTS_KEY, "layer_inputs")

    def test_bad_value_raises(self):
        with self.assertRaises(ValueError):
            M.live_fov_on({"layer_inputs": "maybe"})


class WhatTheLayerSees(unittest.TestCase):
    """An enemy 25 degrees to the side is inside the 90 degree cone and outside the scope."""

    def test_scope_hides_side_enemy(self):
        eye = (0.0, 0.0, 40.0)
        side = (500.0 * math.cos(math.radians(25)), 500.0 * math.sin(math.radians(25)), 40.0)
        for on, expect in ((False, True), (True, False)):
            a = adapter({"layer_inputs": on})
            o = a._to_canonical(state(41), [])
            with self.subTest(on=on):
                self.assertEqual(in_frustum(eye, 0.0, 0.0, o["self"]["fov_deg"], 4.0 / 3.0, side), expect)


if __name__ == "__main__":
    unittest.main()
