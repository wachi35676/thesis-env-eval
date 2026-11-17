"""Contract 1.4, Red Planet Rampage: canned telemetry diff test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from ``ObsJson`` in hook/UfaHook.cs) through a fake channel on the instance, so no
process starts. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations, events and
capabilities byte equal. Group on: equal after ``strip_1_4``, every observation valid under
``EpisodeValidator14``, and the outcome as the game's own round end says, for every end kind,
including a step after done (the verdict is kept) and a second episode (the verdict is cleared).
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "red_planet_rampage"


def ev(t: int, typ: str, detail: Any = None, src: Any = None, tgt: Any = None, amount: Any = None):
    return {"type": typ, "tick": t, "source": src, "target": tgt, "amount": amount, "detail": detail}


def rpr_raw(t: int, *, alive: bool = True, in_air: Any = False, chips: int = 0, mode: str = "FirstTo30Chips",
            done: bool = False, reason: Any = None, events: list | None = None) -> dict[str, Any]:
    extra: dict[str, Any] = {"chips": chips, "chips_gained": chips, "shots": t, "hits": 0, "kills_agent": 0,
                             "damage_dealt_total": 0.0, "dry_fires": 0, "round_elapsed": 0.12 + t * 0.133,
                             "round_length": 180.0, "game_mode": mode, "scene": "CraterTown",
                             "load_frames": 40, "rng": "s0:1", "fixed_time": 1.0 + t, "bot_ammo": "6 6 ",
                             "eye_height_now": 1.837, "eye_height_stand": 1.837}
    if in_air is not None:
        extra["in_air"] = in_air
    return {"tick": 8 * t, "time": 0.133 * t, "pos": [1.0 + t, 0.5, 2.0], "vel": [1.0, 0.0, 0.0],
            "eye": [1.0 + t, 2.337, 2.0], "yaw": 10.0, "pitch": 0.0, "hp": 100.0 if alive else 0.0,
            "hp_max": 100, "alive": alive, "crouched": False, "fov": 90.0, "weapon": "Body+Barrel",
            "ammo": 6, "mag": 6,
            "actors": [{"id": "p1", "pos": [9.0, 0.5, 9.0], "aim": [9.0, 1.72, 9.0], "hp": 100.0,
                        "alive": True, "los": True}],
            "events": events or [], "done": done, "reason": reason, "extra": extra}


def _ep(end: str) -> tuple[list[dict[str, Any]], Any]:
    """One reset reply then 5 step replies; the 5th step is a step after done."""
    raws = [rpr_raw(0, events=[ev(0, "round_start", "seed 1 map CraterTown")]),
            rpr_raw(1, in_air=True), rpr_raw(2, chips=2, events=[ev(2, "pickup", "chips", "self", None, 2)]),
            rpr_raw(3, chips=2, mode="SixRounds")]
    if end == "won":
        last = rpr_raw(4, chips=4, done=True, reason="round_end", events=[ev(4, "round_end", "won")])
        after = rpr_raw(5, chips=4, done=True, reason="round_end")
        return raws + [last, after], "won"
    if end == "lost":
        last = rpr_raw(4, done=True, reason="round_end", events=[ev(4, "round_end", "lost")])
        after = rpr_raw(5, done=True, reason="round_end")
        return raws + [last, after], "lost"
    if end == "timer":
        last = rpr_raw(4, done=True, reason="round_end", events=[ev(4, "round_end", "timer")])
        after = rpr_raw(5, done=True, reason="round_end")
        return raws + [last, after], "unknown"
    if end == "death":
        last = rpr_raw(4, alive=False, done=True, reason="death",
                       events=[ev(4, "death", "Bullet", "p1", "self"), ev(4, "round_end", "death")])
        after = rpr_raw(5, alive=False, done=True, reason="death")
        return raws + [last, after], "unknown"
    if end == "running":
        return raws + [rpr_raw(4), rpr_raw(5, in_air=None)], None
    raise ValueError(end)


ENDS = ("won", "lost", "timer", "death", "running")


class FakeCh:
    def __init__(self, raws):
        self._it = iter(copy.deepcopy(raws))
        self.sent: list[dict[str, Any]] = []

    def request(self, msg, timeout=None):
        self.sent.append(msg)
        return next(self._it)


def run_rpr(mod, groups, ends):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    raws: list[dict[str, Any]] = []
    for e in ends:
        raws += _ep(e)[0]
    a._ch = FakeCh(raws)
    obs = []
    for _e in ends:
        obs.append(a.reset(8801746))
        for i in range(5):
            o, evs = a.step(Action(move=1, fire=i % 2, jump=int(i == 0)))
            obs.append(o)
            obs.append({"events_returned": evs})
    return obs, a.capabilities(), a._ch.sent


def _real(obs):
    return [o for o in obs if "events_returned" not in o]


class RedPlanetRampageDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, c_old, s_old = run_rpr(old, g, [end])
                    o_new, c_new, s_new = run_rpr(new, g, [end])
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertNotIn("contract", c_new)
                    o_on, c_on, s_on = run_rpr(new, g | {"contract_1_4"}, [end])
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

    def test_verdict_cleared_at_reset(self):
        new = _load_new(GAME)
        o, _c, _s = run_rpr(new, frozenset({"contract_1_4"}), ["won", "timer", "lost"])
        r = _real(o)
        self.assertEqual([x["episode"]["outcome"] for x in r[4:6]], ["won", "won"])
        self.assertIsNone(r[6]["episode"]["outcome"])
        self.assertEqual([x["episode"]["outcome"] for x in r[10:12]], ["unknown", "unknown"])
        self.assertEqual([x["episode"]["outcome"] for x in r[16:18]], ["lost", "lost"])

    def test_fields_come_from_the_hook(self):
        new = _load_new(GAME)
        o, _c, _s = run_rpr(new, frozenset({"contract_1_4"}), ["death"])
        r = _real(o)
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in r],
                         [True, False, True, True, None, None])        # null once the agent is dead
        self.assertTrue(all(x["extra"]["move_state"]["wall_contact"] is None for x in r))
        self.assertEqual([x["extra"]["objective"][0]["count"] for x in r], [0, 0, 2, 2, 0, 0])
        self.assertEqual([x["extra"]["objective"][0]["goal"] for x in r], [30, 30, 30, None, 30, 30])
        o, _c, _s = run_rpr(new, frozenset({"contract_1_4"}), ["running"])
        self.assertIsNone(_real(o)[-1]["extra"]["move_state"]["on_ground"])   # field absent


if __name__ == "__main__":
    unittest.main()
