"""The layer input fix cannot be switched on in world_of_padman or xo_beta until it is decided.

Orchestrator ruling 2026-11-15: world_of_padman (a held out game) and xo_beta (given as held out
in the ruling, but a PARKED game in ROUNDS-REGISTRATION.md 19.3 and 19.5, so its guard waits for
a dated decision by the orchestrator or the student) keep the built code, off by default, and launch refuses every ON value of the config key ``layer_inputs`` while the module
flag LAYER_INPUTS_HELD_OUT is True. The refusal happens before any process, file or socket is
touched. OFF values pass the guard and reach the census path. The old environment switch
UFA_LAYER_INPUTS is no switch at all.

    python -m unittest ufa.tests.test_layer_inputs_held_out -v
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

from ufa.adapters.world_of_padman import adapter as WOP
from ufa.adapters.xo_beta import adapter as XO

ON_VALUES = (True, 1, "on", "yes", "1", "true", " ON ")
OFF_VALUES = (None, False, 0, "", "off", "no", "0", "false")


class _Past(Exception):
    """Raised by a fake to prove launch got past the guard."""


class HeldOutGuard(unittest.TestCase):
    def test_flags_on_by_default(self):
        for M in (WOP, XO):
            with self.subTest(M=M.__name__):
                self.assertIs(M.LAYER_INPUTS_HELD_OUT, True)
                self.assertIn("student", M.LAYER_INPUTS_HELD_OUT_MSG)
        self.assertIn("is a held out game", WOP.LAYER_INPUTS_HELD_OUT_MSG)
        self.assertIn("parked", XO.LAYER_INPUTS_HELD_OUT_MSG)

    def _wop_launch(self, cfg):
        with mock.patch.object(WOP, "enabled_groups", lambda c: frozenset()), \
             mock.patch.object(WOP.os, "makedirs", side_effect=_Past("census path reached")), \
             mock.patch.object(WOP, "run_wsl", side_effect=AssertionError("wsl reached")):
            WOP.ADAPTER_CLASS().launch(7, cfg)

    def _xo_launch(self, cfg):
        with mock.patch.object(XO.apply_hook, "apply", side_effect=_Past("census path reached")):
            XO.ADAPTER_CLASS().launch(7, cfg)

    def test_on_refused_before_anything_starts(self):
        for launch in (self._wop_launch, self._xo_launch):
            for on in ON_VALUES:
                with self.subTest(launch=launch.__name__, on=on):
                    with self.assertRaises(ValueError) as cm:
                        launch({"layer_inputs": on})
                    self.assertIn("layer_inputs refused", str(cm.exception))
                    self.assertIn("decid", str(cm.exception))

    def test_off_passes_the_guard(self):
        for launch in (self._wop_launch, self._xo_launch):
            for off in OFF_VALUES:
                with self.subTest(launch=launch.__name__, off=off), self.assertRaises(_Past):
                    launch({"layer_inputs": off})
            with self.subTest(launch=launch.__name__, cfg="absent"), self.assertRaises(_Past):
                launch({})

    def test_environment_cannot_switch_it_on(self):
        with mock.patch.dict(os.environ, {"UFA_LAYER_INPUTS": "1"}):
            for launch in (self._wop_launch, self._xo_launch):
                with self.subTest(launch=launch.__name__), self.assertRaises(_Past):
                    launch({})

    def test_misspelt_value_raises(self):
        for launch in (self._wop_launch, self._xo_launch):
            with self.subTest(launch=launch.__name__), self.assertRaises(ValueError) as cm:
                launch({"layer_inputs": "maybe"})
            self.assertIn("is not on or off", str(cm.exception))

    def test_lowered_flag_reaches_the_built_code(self):
        # the guard is the only thing in the way: lowered, launch goes on to the census path
        for M, launch in ((WOP, self._wop_launch), (XO, self._xo_launch)):
            with self.subTest(M=M.__name__), mock.patch.object(M, "LAYER_INPUTS_HELD_OUT", False), \
                 self.assertRaises(_Past):
                launch({"layer_inputs": True})


if __name__ == "__main__":
    unittest.main()
