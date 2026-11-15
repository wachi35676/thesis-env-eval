"""Tests for the opt-in adapter fixes switch (ufa/adapter_fixes.py)."""
from __future__ import annotations

import unittest

from ufa.adapter_fixes import (DEFAULT_GROUPS, FIXES_VERSION, enabled_groups, fix_on,
                               fixes_enabled, item_row, mark_caps)
from ufa.contract import validate_extra


class SwitchTests(unittest.TestCase):
    def test_default_is_off(self):
        self.assertEqual(enabled_groups({}, environ={}), frozenset())
        self.assertFalse(fixes_enabled(None, environ={}))

    def test_true_gives_default_groups_only(self):
        g = enabled_groups({"adapter_fixes": True}, environ={})
        self.assertEqual(g, frozenset(DEFAULT_GROUPS))
        self.assertFalse(fix_on(g, "scale_estimate"))
        self.assertFalse(fix_on(g, "aim_target"))

    def test_list_and_env(self):
        self.assertEqual(enabled_groups({"adapter_fixes": ["items", "scale_estimate"]}, environ={}),
                         frozenset({"items", "scale_estimate"}))
        self.assertEqual(enabled_groups({}, environ={"UFA_ADAPTER_FIXES": "events,scale"}),
                         frozenset({"events", "scale"}))
        self.assertEqual(enabled_groups({}, environ={"UFA_ADAPTER_FIXES": "1"}),
                         frozenset(DEFAULT_GROUPS))

    def test_config_off_beats_env(self):
        self.assertEqual(enabled_groups({"adapter_fixes": False},
                                        environ={"UFA_ADAPTER_FIXES": "1"}), frozenset())

    def test_unknown_group_raises(self):
        with self.assertRaises(ValueError):
            enabled_groups({"adapter_fixes": ["itemz"]}, environ={})
        with self.assertRaises(ValueError):
            fix_on(frozenset(), "nope")

    def test_mark_caps(self):
        self.assertEqual(mark_caps({"a": 1}, frozenset()), {"a": 1})
        c = mark_caps({}, frozenset({"items"}))
        self.assertEqual(c["adapter_fixes"], {"version": FIXES_VERSION, "groups": ["items"]})

    def test_item_row_validates(self):
        obs = {"extra": {"items": [item_row(1, "health", (1, 2, 3), True),
                                   item_row("w", "weapon_rocket", [0, 0, 0], None, respawn_s=30)]}}
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])


if __name__ == "__main__":
    unittest.main()
