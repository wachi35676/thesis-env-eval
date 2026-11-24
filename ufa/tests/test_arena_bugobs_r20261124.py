"""Offline tests of the arena bug observation erratum of 2026-11-24 (ruling H425). No game is launched."""
from __future__ import annotations

import copy
import unittest

from ufa.adapter_fixes import enabled_groups
from ufa.adapters.arena import bugview_r20261124 as V
from ufa.adapters.arena.adapter import ArenaAdapter
from ufa.adapters.arena.adapter_bugobs_r20261124 import BUG_KEY, ArenaAdapterBugObsR20261124 as Rev, strip_bug_flag


def raw_flag_on():
    """A step as the hook sends it with --bugs-obs 1 (arena_hook.mjs lines 92, 132, 336 to 345)."""
    return {"tick": 5, "game_time_s": 0.6, "self": {"hp": 80.0}, "actors": [],
            "events": [{"type": "hit", "tick": 5, "source": "self", "target": "Ash", "amount": 20,
                        "detail": {"weapon": "rifle", "headshot": False, "hp_before": 100, "hp_after": 80}},
                       {"type": "pickup", "tick": 5, "source": "self", "target": "self", "amount": 45,
                        "detail": {"kind": "health_pack", "index": 2, "item_id": 2}},
                       {"type": "kill", "tick": 5, "source": "self", "target": "Ash", "amount": None,
                        "detail": {"weapon": "rifle", "headshot": False}}],
            "episode": {"done": False, "reason": None},
            "extra": {"score": 3, "kills": 3, "reloading": False, "room_tick": 40, "mode": "ffa",
                      "ufa_x": {"items": [{"id": 2, "kind": "health_pack", "pos": [0, 0, 0], "available": False,
                                           "respawn_s": 20.0}], "overlap": False}}}


def raw_flag_off():
    """The same step as the hook sends it without the flag."""
    r = raw_flag_on()
    del r["extra"]["ufa_x"]
    del r["events"][0]["detail"]["hp_before"], r["events"][0]["detail"]["hp_after"]
    r["events"][1]["source"] = None
    del r["events"][1]["detail"]["item_id"]
    return r


def adapter(cls, groups, bug):
    a = cls()
    a.config = {"adapter_fixes": groups, **({"bugs_obs": True} if bug else {})}
    a._fix = enabled_groups(a.config)
    return a


class SplitTests(unittest.TestCase):
    def test_strip_gives_the_flag_off_observation(self):
        self.assertEqual(strip_bug_flag(raw_flag_on()), raw_flag_off())

    def test_agent_fields_equal_the_off_path(self):
        for groups in ([], ["contract_1_4"], ["items", "scale", "events"], ["events"], ["items"]):
            on = adapter(Rev, groups, True)._split(raw_flag_on())
            off_src = raw_flag_on() if "items" in groups else raw_flag_off()   # the off path's hook output
            off = adapter(ArenaAdapter, groups, False)
            want = off._apply_fixes(off_src) if off._fix else off_src
            got = {k: v for k, v in on.items() if k != BUG_KEY}
            self.assertEqual(got, want, groups)
            self.assertEqual(list(got["extra"]), list(want["extra"]), groups)     # key order too

    def test_view_equals_the_frozen_bug_path(self):
        on = adapter(Rev, [], True)._split(raw_flag_on())
        frozen = ArenaAdapter._bugs_obs(raw_flag_on())
        self.assertEqual(V.view_obs(on), frozen)
        self.assertIsInstance(on["extra"]["score"], int)
        self.assertIsInstance(V.view_obs(on)["extra"]["score"], dict)

    def test_capabilities_off_value(self):
        on, off = adapter(Rev, [], True), adapter(ArenaAdapter, [], False)
        self.assertEqual(on.capabilities(), off.capabilities())
        self.assertNotIn("extra.score", on.capabilities()["obs"])

    def test_alias_bug_obs(self):
        a = Rev()
        a.config = {"bug_obs": True}
        self.assertTrue(a._bug_on())
        a.config = {}
        self.assertFalse(a._bug_on())

    def test_off_delegates(self):
        a = adapter(Rev, [], False)
        self.assertFalse(a._bug_on())


class ViewTests(unittest.TestCase):
    def test_wrapper_evaluates_inner_on_the_view(self):
        from ufa.bugs.gates import evaluate_gate, register_gate
        from ufa.bugs.params import Params
        from ufa.bugs.stream import Stream
        register_gate("T_BUGVIEW_PROBE", lambda s, P, c: [t for t in range(len(s))
                                                          if isinstance(s.extra(t, "score"), dict)], replace=True)
        on = adapter(Rev, [], True)._split(raw_flag_on())
        s = Stream([on, copy.deepcopy(on)])
        self.assertEqual(evaluate_gate({"type": "T_BUGVIEW_PROBE"}, s, Params({})), [])
        self.assertEqual(evaluate_gate({"type": "AR_BUGVIEW", "gates": [{"type": "T_BUGVIEW_PROBE"}]}, s,
                                       Params({})), [0, 1])

    def test_key_names_agree(self):
        self.assertEqual(V.BUG_KEY, BUG_KEY)


if __name__ == "__main__":
    unittest.main()
