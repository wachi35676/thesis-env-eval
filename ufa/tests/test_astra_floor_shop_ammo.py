"""Handicap fix of 2026-11-15 for astra_floor: buy the game's own ammunition refill at each shop.

No game is launched. The adapter is built without ``launch``. ``reset`` is driven against a fake
DevTools client that records the expression the adapter evaluates, so the shop list the hook would
receive can be read back. The OFF case is compared with the adapter file as committed at git HEAD.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import types
import unittest
from pathlib import Path

from ufa.adapters.astra_floor import adapter as mod

REPO = Path(__file__).resolve().parents[2]
REL = "ufa/adapters/astra_floor/adapter.py"


def head_mod():
    try:
        src = subprocess.run(["git", "show", f"HEAD:{REL}"], cwd=REPO, capture_output=True,
                             check=True).stdout.decode("utf-8")
    except Exception:
        return None
    m = types.ModuleType("_old_astra_shop_ammo")
    m.__file__ = str(REPO / REL)
    sys.modules[m.__name__] = m
    exec(compile(src, str(REPO / REL), "exec"), m.__dict__)
    return m


RAW = {"frame": 0, "pos": [0.0, 0.0, 0.0], "vel": [0.0, 0.0, 0.0], "mode": "playing", "enemies": [],
       "events": [], "clock": 0.0, "yaw": 0.0, "pitch": 0.0, "health": 100, "armor": None,
       "weapon": "pistol", "ammo": 12, "reserve": 48, "fov": 70, "wave": 1, "cash": 0, "kills": 0,
       "remaining": 9, "pending": 9, "stamina": 1.0, "grenades": 3, "medicalKits": 3,
       "owned": [True, False, False, False], "reloading": False, "eye_y": 1.7,
       "fireNeedsRelease": True, "errors": 0}


class FakeCDP:
    def __init__(self):
        self.evals: list[str] = []

    def call(self, method, params=None, timeout=60.0):
        return {}

    def eval(self, expr, timeout=60.0):
        self.evals.append(expr)
        if expr.startswith("JSON.stringify(__ufa.reset("):
            return json.dumps(RAW)
        return True   # the boot check


def reset_opts(m, config):
    """Run ``reset`` of a module's adapter on ``config`` and return the options sent to the hook."""
    a = m.ADAPTER_CLASS()
    base = {"difficulty": "normal", "buy": [], "boot_timeout": 5.0}
    a.config = {**base, **config}
    if hasattr(m, "shop_ammo_on"):
        a._shop_ammo = m.shop_ammo_on(a.config)
    cdp = FakeCDP()
    a._cdp = cdp
    a._http_port = 1
    # the boot check compares location.search with the query string, which the fake answers True
    a.reset(7)
    expr = [e for e in cdp.evals if e.startswith("JSON.stringify(__ufa.reset(")][-1]
    return json.loads(re.match(r"JSON\.stringify\(__ufa\.reset\((.*)\)\)$", expr).group(1))


class ShopAmmoTests(unittest.TestCase):
    def test_default_is_off(self):
        self.assertFalse(mod.shop_ammo_on({}))
        self.assertFalse(mod.shop_ammo_on(None))
        self.assertEqual(mod.shop_buy_list({}), [])
        self.assertEqual(mod.shop_buy_list({"buy": []}), [])
        self.assertFalse(mod.AstraFloorAdapter()._shop_ammo)

    def test_on_buys_ammo_first(self):
        self.assertEqual(mod.shop_buy_list({"shop_ammo": True}), ["ammo"])
        self.assertEqual(mod.shop_buy_list({"shop_ammo": True, "buy": ["rifle"]}), ["ammo", "rifle"])

    def test_on_never_duplicates(self):
        self.assertEqual(mod.shop_buy_list({"shop_ammo": True, "buy": ["rifle", "ammo"]}),
                         ["rifle", "ammo"])

    def test_off_keeps_caller_list(self):
        self.assertEqual(mod.shop_buy_list({"shop_ammo": False, "buy": ["rifle"]}), ["rifle"])

    def test_bad_value_refused(self):
        for v in ("on", 1, "true", None, [True]):
            with self.assertRaises(ValueError):
                mod.shop_ammo_on({"shop_ammo": v})

    def test_reset_sends_ammo_when_on(self):
        self.assertEqual(reset_opts(mod, {"shop_ammo": True}), {"difficulty": "normal", "buy": ["ammo"]})

    def test_reset_off_matches_head(self):
        old = head_mod()
        if old is None:
            self.skipTest("git HEAD copy not available")
        for cfg in ({}, {"buy": ["rifle"]}, {"shop_ammo": False}, {"difficulty": "hard"}):
            self.assertEqual(reset_opts(mod, cfg), reset_opts(old, {k: v for k, v in cfg.items()
                                                                     if k != "shop_ammo"}), cfg)

    def test_capabilities_off_match_head(self):
        old = head_mod()
        if old is None:
            self.skipTest("git HEAD copy not available")
        a, b = mod.AstraFloorAdapter(), old.AstraFloorAdapter()
        for x in (a, b):
            x.config = {"width": 960, "height": 540}
        self.assertEqual(json.dumps(a.capabilities()), json.dumps(b.capabilities()))
        self.assertNotIn("handicap_fixes", a.capabilities())

    def test_capabilities_on_are_stamped(self):
        a = mod.AstraFloorAdapter()
        a.config = {"width": 960, "height": 540, "shop_ammo": True}
        a._shop_ammo = True
        caps = a.capabilities()
        self.assertEqual(caps["handicap_fixes"], {"version": mod.HANDICAP_FIXES_VERSION,
                                                  "keys": {"shop_ammo": True}, "shop_buy": ["ammo"]})
        self.assertIn("shop_ammo is ON", caps["notes"])
        # the observation claims are untouched: no new observation key
        b = mod.AstraFloorAdapter()
        b.config = {"width": 960, "height": 540}
        self.assertEqual(caps["obs"], b.capabilities()["obs"])

    def test_observation_unchanged_by_key(self):
        a, b = mod.AstraFloorAdapter(), mod.AstraFloorAdapter()
        a.config = {"shop_ammo": True}
        a._shop_ammo = True
        b.config = {}
        self.assertEqual(json.dumps(a._to_canonical(dict(RAW))), json.dumps(b._to_canonical(dict(RAW))))

    def test_hook_file_unchanged_and_has_buy_path(self):
        js = mod.HOOK_JS.read_text(encoding="utf-8")
        self.assertIn("for (var b = 0; b < buyList.length; b++) g.buy(buyList[b]);", js)
        self.assertIn("buyList = opts.buy || [];", js)


class LiveCheckLogicTests(unittest.TestCase):
    def test_transition_rule(self):
        from ufa.adapters.astra_floor import live_check_shop_ammo as lc
        prev = {"extra": {"wave": 1, "cash": 500}, "self": {}}
        good = {"extra": {"wave": 2, "cash": 700},
                "self": {"ammo_mag": 12, "ammo_reserve": 48, "weapon": "H1 SERVICE PISTOL"}}
        self.assertTrue(lc.check_transition(prev, good)["ok"])
        self.assertEqual(lc.check_transition(prev, good)["cash_expected_if_no_kill_reward"], 700)
        dry = {"extra": {"wave": 2, "cash": 800},
               "self": {"ammo_mag": 0, "ammo_reserve": 0, "weapon": "H1 SERVICE PISTOL"}}
        self.assertFalse(lc.check_transition(prev, dry)["ok"])


if __name__ == "__main__":
    unittest.main()
