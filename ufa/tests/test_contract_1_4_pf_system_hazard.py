"""Contract 1.4, System Hazard: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from ``ObsJson`` in hook/UfaHook.cs) through a fake channel on the instance, so no
process starts. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations, events and
capabilities byte equal. Group on: equal after ``strip_1_4``, every observation valid under
``EpisodeValidator14``, and the outcome as the game's own end says, for every end kind, including a
step after done (the hook keeps its reason once done).
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "system_hazard"


def ev(t: int, typ: str, detail: Any = None, src: Any = None, tgt: Any = None, amount: Any = None):
    return {"type": typ, "tick": t, "source": src, "target": tgt, "amount": amount, "detail": detail}


def sh_raw(t: int, *, grounded: bool = True, alive: bool = True, done: bool = False, reason: Any = None,
           events: list | None = None, fov: float = 60.0) -> dict[str, Any]:
    return {"tick": t, "frames": 8 * t, "t": 0.133 * t, "pos": [17.0 + t, 1.0, -30.0], "vel": [0.5, 0.0, 0.0],
            "fwd": [0.0, 0.0, 1.0], "body_fwd": [0.0, 0.0, 1.0], "eye": [17.0 + t, 1.783, -30.0],
            "feet": 0.0, "hp": 26.0 if alive else 0.0, "hp_max": 100.0, "ammo": 0, "mags": 0,     # F(0f) prints 0
            "alive": alive, "crouched": False, "grounded": grounded, "fov": fov, "aspect": 16 / 9,
            "actors": [{"id": "e1", "kind": "walker", "pos": [25.0, 0.0, -30.0], "centre": [25.0, 1.65, -30.0],
                        "aim_height": 1.65, "hp": 40.0, "los": False}],
            "events": events or [], "done": done, "reason": reason,
            "extra": {"energy_packs": 0, "shots": 0, "hits": 0, "kills_agent": 0, "stamina_lantern": False,
                      "scene": "GamePlay"}}


def _ep(end: str) -> tuple[list[dict[str, Any]], Any]:
    """One reset reply then 5 step replies; the 5th step is a step after done."""
    raws = [sh_raw(0, events=[ev(0, "round_start", "seed 1")]), sh_raw(1, grounded=False), sh_raw(2),
            sh_raw(3)]
    if end == "exit":            # the FinishLevel trigger: LevelManager.isLoading with the player alive
        last = sh_raw(4, done=True, reason="level_complete",
                      events=[ev(4, "objective", "reached the exit of the level", "self"),
                              ev(4, "round_end", "level_complete")])
        return raws + [last, sh_raw(5, done=True, reason="level_complete")], "won"
    if end == "death":           # the game's own death: energy 0, Death pref 1, end screen loads
        last = sh_raw(4, alive=False, done=True, reason="death",
                      events=[ev(4, "death", None, None, "self"), ev(4, "round_end", "death")])
        return raws + [last, sh_raw(5, alive=False, done=True, reason="death")], "lost"
    if end == "other":           # any end without a game reason (defensive; the hook sends none today)
        return raws + [sh_raw(4, done=True), sh_raw(5, done=True)], "unknown"
    if end == "running":         # the step cap is the runner's: the adapter never ends, outcome stays null
        return raws + [sh_raw(4), sh_raw(5)], None
    raise ValueError(end)


ENDS = ("exit", "death", "other", "running")


class FakeCh:
    def __init__(self, raws):
        self._it = iter(copy.deepcopy(raws))
        self.sent: list[dict[str, Any]] = []

    def request(self, msg, timeout=None):
        self.sent.append(msg)
        return next(self._it)


def run_sh(mod, groups, end):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a._ch = FakeCh(_ep(end)[0])
    obs = [a.reset(8801746)]
    for i in range(5):
        o, evs = a.step(Action(move=1, fire=i % 2, jump=int(i == 0)))
        obs.append(o)
        obs.append({"events_returned": evs})
    return obs, a.capabilities(), a._ch.sent


def _real(obs):
    return [o for o in obs if "events_returned" not in o]


class SystemHazardDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, c_old, s_old = run_sh(old, g, end)
                    o_new, c_new, s_new = run_sh(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertNotIn("contract", c_new)
                    o_on, c_on, s_on = run_sh(new, g | {"contract_1_4"}, end)
                    self.assertEqual(j(s_old), j(s_on))
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    r_old, r_on = _real(o_old), _real(o_on)
                    self.assertEqual(j(r_old), j([strip_1_4(o, c_on) for o in r_on]))
                    v = EpisodeValidator14(c_on)
                    for o in r_on:
                        self.assertEqual(v(o), [], end)
                    want = _ep(end)[1]
                    if want is None:
                        self.assertTrue(all(o["episode"]["outcome"] is None for o in r_on))
                    else:
                        self.assertTrue(all(o["episode"]["outcome"] is None for o in r_on[:4]))
                        self.assertEqual(r_on[4]["episode"]["outcome"], want)
                        self.assertEqual(r_on[5]["episode"]["outcome"], want)    # step after done

    def test_fields_come_from_the_hook(self):
        new = _load_new(GAME)
        o, _c, _s = run_sh(new, frozenset({"contract_1_4"}), "exit")
        r = _real(o)
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in r], [True, False, True, True, True, True])
        self.assertTrue(all(x["extra"]["move_state"]["wall_contact"] is None for x in r))
        self.assertEqual([x["extra"]["objective"][0]["state"] for x in r],
                         [None, None, None, None, "reached", "reached"])
        self.assertTrue(all(x["extra"]["objective"][0]["kind"] == "exit" for x in r))
        o, _c, _s = run_sh(new, frozenset({"contract_1_4"}), "death")
        self.assertIsNone(_real(o)[4]["extra"]["objective"][0]["state"])


if __name__ == "__main__":
    unittest.main()
