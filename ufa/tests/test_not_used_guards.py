"""The two handicap fixes the student dropped on 2026-11-15 cannot be switched on by a config.

Last Line ("Drop this fix"): launch refuses ``prelude_full_loot`` and ``prelude_full_loot_in_obs``.
ET Legacy ("Stay as medic, drop this fix"): launch refuses every ON value of ``class_choice``,
and (orchestrator ruling 2026-11-15) any ``agent_class`` other than the census medic 1.
In both, the OFF values and the census launch are unchanged. No game, process or socket is
started: the refusal happens before any of them, and the census path is driven with fakes.

    python -m unittest ufa.tests.test_not_used_guards -v
"""
from __future__ import annotations

import unittest
from unittest import mock

from ufa.adapters.et_legacy import adapter as ET
from ufa.adapters.last_line import adapter as LL


class _NoProcess:
    """Raises if launch gets as far as starting anything."""

    def __getattr__(self, name):
        raise AssertionError(f"launch reached {name} before refusing")


class LastLineGuard(unittest.TestCase):
    def test_flag_is_on_by_default(self):
        self.assertIs(LL.FULL_LOOT_NOT_USED, True)
        self.assertIn("student decision of 2026-11-15", LL.FULL_LOOT_NOT_USED_MSG)
        self.assertIn("Drop this fix", LL.FULL_LOOT_NOT_USED_MSG)

    def test_on_keys_refused_before_anything_starts(self):
        for cfg in ({LL.FULL_LOOT_KEY: True},
                    {LL.FULL_LOOT_KEY: True, LL.FULL_LOOT_OBS_KEY: True},
                    {LL.FULL_LOOT_OBS_KEY: True}):
            with self.subTest(cfg=cfg), \
                 mock.patch.object(LL.apply_hook, "apply", side_effect=AssertionError("built")), \
                 mock.patch.object(LL, "ProcessGroup", side_effect=AssertionError("started")):
                with self.assertRaises(ValueError) as cm:
                    LL.LastLineAdapter().launch(1, cfg)
                self.assertIn("student decision of 2026-11-15", str(cm.exception))

    def test_off_values_pass_the_guard(self):
        for cfg in ({}, {LL.FULL_LOOT_KEY: False}, {LL.FULL_LOOT_KEY: False, LL.FULL_LOOT_OBS_KEY: False}):
            with self.subTest(cfg=cfg), \
                 mock.patch.object(LL.apply_hook, "apply", side_effect=RuntimeError("census path reached")):
                with self.assertRaises(RuntimeError) as cm:     # got past the guard to the census build
                    LL.LastLineAdapter().launch(1, cfg)
                self.assertEqual(str(cm.exception), "census path reached")

    def test_non_bool_still_rejected_as_before(self):
        with self.assertRaises(ValueError) as cm:
            LL.LastLineAdapter().launch(1, {LL.FULL_LOOT_KEY: "yes"})
        self.assertIn("must be true or false", str(cm.exception))


class EtLegacyGuard(unittest.TestCase):
    def test_flag_is_on_by_default(self):
        self.assertIs(ET.CLASS_CHOICE_NOT_USED, True)
        self.assertIn("student decision of 2026-11-15", ET.CLASS_CHOICE_NOT_USED_MSG)
        self.assertIn("Stay as medic, drop this fix", ET.CLASS_CHOICE_NOT_USED_MSG)

    def test_on_values_refused_before_anything_starts(self):
        for on in (True, "on", "yes", "1", "true", "soldier", "medic", "engineer", "field ops",
                   "covert_ops"):
            with self.subTest(on=on), \
                 mock.patch.object(ET, "run_wsl", side_effect=AssertionError("wsl called")):
                a = ET.EtLegacyAdapter()
                a._procs = _NoProcess()
                with self.assertRaises(ValueError) as cm:
                    a.launch(7, {ET.CLASS_CHOICE_KEY: on})
                self.assertIn("student decision of 2026-11-15", str(cm.exception))
                a._closed = True

    def test_misspelt_value_still_rejected(self):
        a = ET.EtLegacyAdapter()
        a._procs = _NoProcess()
        with self.assertRaises(ValueError):
            a.launch(7, {ET.CLASS_CHOICE_KEY: "sniper"})
        a._closed = True

    def test_off_values_pass_the_guard(self):
        for off in (None, False, "", "off", "no", "0", "false"):
            with self.subTest(off=off), \
                 mock.patch.object(ET, "enabled_groups", side_effect=RuntimeError("past the guard")):
                a = ET.EtLegacyAdapter()
                with self.assertRaises(RuntimeError) as cm:
                    a.launch(7, {ET.CLASS_CHOICE_KEY: off})
                self.assertEqual(str(cm.exception), "past the guard")
                self.assertEqual(a.cfg["agent_class"], ET.CENSUS_CLASS)   # the census medic
                a._closed = True


class EtLegacyAgentClassGuard(unittest.TestCase):
    """Orchestrator ruling 2026-11-15 on the auditor's note: the older launch key agent_class is
    covered by the same "Stay as medic" decision, so any class other than the census medic (1)
    is refused at launch, before anything starts."""

    def test_other_classes_refused_before_anything_starts(self):
        for ac in (0, 2, 3, 4, "0", "3", True, "medic", None, 1.5, 1.0, " 1"):
            with self.subTest(ac=ac):
                a = ET.EtLegacyAdapter()
                a._procs = _NoProcess()
                with mock.patch.object(ET, "run_wsl", side_effect=AssertionError("wsl reached")),                      self.assertRaises(ValueError) as cm:
                    a.launch(7, {"agent_class": ac})
                self.assertIn("refused", str(cm.exception))
                self.assertIn("census medic", str(cm.exception))
                a._closed = True

    def test_medic_passes_the_guard(self):
        for cfg in (None, {}, {"agent_class": 1}, {"agent_class": "1"}):
            with self.subTest(cfg=cfg),                  mock.patch.object(ET, "enabled_groups", side_effect=RuntimeError("past the guard")):
                a = ET.EtLegacyAdapter()
                with self.assertRaises(RuntimeError) as cm:
                    a.launch(7, cfg)
                self.assertEqual(str(cm.exception), "past the guard")
                a._closed = True


if __name__ == "__main__":
    unittest.main()
