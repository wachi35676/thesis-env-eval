"""Contract 1.4, IRONSIGHT: canned telemetry diff test (no game, no browser, no build).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies (field
names from the hook's own ``snapshot`` in hook/ufa_hook.ts) through a fake CDP object set on the
instance, so no Edge, HTTP server or page starts. Group ``contract_1_4`` off, under every GROUP_SETS
entry: observations, events, capabilities and every message sent to the page byte equal. Group on:
equal after ``strip_1_4``, the page messages unchanged, every observation valid under
``EpisodeValidator14``, and the outcome as the game's own MatchState.winner says, for every end kind.
"""
from __future__ import annotations

import json
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "ironsight"


def is_raw(t: int, *, team: int = 0, phase: str = "Live", time: float = 600.0, winner: Any = None,
           ended: bool = False, tickets: tuple = (450, 450), owners: tuple = ("Neutral", "Coalition", "Insurgent"),
           contested: tuple = (False, False, True), progress: tuple = (0.0, 1.0, -1.0), grounded: bool = True,
           move: str = "Walk", events: list | None = None) -> dict[str, Any]:
    return {"tick": 8 * t, "simTime": 8 * t / 60.0,
            "player": {"pos": [1.0 + t, 0.0, -3.0], "vel": [0.2, 0.0, 0.0], "yaw": 0.1 * t, "pitch": 0.0,
                       "hp": 100.0, "alive": True, "downed": False, "team": team, "stance": "Stand",
                       "grounded": grounded, "move": move, "stamina": 1.0, "suppression": 0.0, "eye": 1.6},
            "weapon": {"def": "m4", "ammo": 30 - t, "reserve": 120, "reloading": False, "heat": 0.0},
            "fov": 75.0, "aspect": 1.7778,
            "actors": [{"aim_height": 1.36, "stance": "Stand", "id": 1, "entity": 17, "name": "VIPER-2",
                        "team": 1 - team, "pos": [10.0, 0.0, 20.0], "hp": 100.0, "alive": True, "hostile": True,
                        "vis": 0.8, "behaviour": "Attack", "squad": 1, "target": "player",
                        "forward": [0.0, 0.0, -1.0], "downed": False}],
            "events": events or [],
            "match": {"phase": phase, "time": time, "tickets": list(tickets), "winner": winner,
                      "points": [{"id": pid, "owner": owners[i], "progress": progress[i], "contested": contested[i]}
                                 for i, pid in enumerate(("ALPHA", "BRAVO", "CHARLIE"))],
                      "score": {"kills": 0, "deaths": 0, "assists": 0, "captures": 0, "score": 0}},
            "ended": ended}


def _seq(end: str) -> tuple[list[dict[str, Any]], int, str]:
    team = 1 if end == "won_insurgent" else 0
    raws = [is_raw(0, team=team, phase="Warmup", time=895.0),
            is_raw(1, team=team, grounded=False, move="Air", tickets=(449.6, 450),
                   events=[{"type": "weapon_fired", "tick": 8, "source": "player", "target": None, "amount": None,
                            "detail": {"weapon": "m4"}}]),
            is_raw(2, team=team, tickets=(449, 449.2), owners=("Coalition", "Coalition", "Insurgent"),
                   events=[{"type": "objective", "tick": 16, "source": "Coalition", "target": "ALPHA",
                            "amount": None, "detail": {"kind": "captured"}}]),
            is_raw(3, team=team, phase="Overtime", time=120.0, tickets=(12.5, 10.0)),
            is_raw(4, team=team, phase="Overtime", time=3.0, tickets=(5.0, 1.0))]
    end_ev = lambda w: [{"type": "round_end", "tick": 40, "source": None, "target": None, "amount": None,
                         "detail": {"winner": w, "tickets": {"0": 5, "1": 0}}}]
    if end == "won_coalition":
        return raws + [is_raw(5, team=0, phase="Ended", winner="Coalition", ended=True, tickets=(5.0, 0),
                              events=end_ev("Coalition"))], 0, "won"
    if end == "won_insurgent":
        return raws + [is_raw(5, team=1, phase="Ended", winner="Insurgent", ended=True, tickets=(0, 5.0),
                              events=end_ev("Insurgent"))], 0, "won"
    if end == "lost":
        return raws + [is_raw(5, team=0, phase="Ended", winner="Insurgent", ended=True, tickets=(0, 5.0),
                              events=end_ev("Insurgent"))], 0, "lost"
    if end == "draw":
        return raws + [is_raw(5, team=0, phase="Ended", winner=None, ended=True, tickets=(3, 3),
                              events=end_ev(None))], 0, "unknown"
    if end == "time_limit":     # the adapter's own max_steps end
        return raws + [is_raw(5, team=0)], 5, "unknown"
    raise ValueError(end)


ENDS = ("won_coalition", "won_insurgent", "lost", "draw", "time_limit")


class FakeCDP:
    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self.raws = iter(raws)
        self.sent: list[Any] = []

    def call(self, method: str, params: Any = None, timeout: float = 60.0) -> dict[str, Any]:
        self.sent.append(["call", method, params])
        return {}

    def eval(self, expr: str, timeout: float = 60.0) -> Any:
        self.sent.append(["eval", expr])
        return json.dumps(next(self.raws))


def run_is(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"max_steps": max_steps, "width": 1280, "height": 720, "boot_timeout": 300.0, "angle": "d3d11",
                "reload_on_reset": False, "log_path": None}
    a._cdp = FakeCDP(raws)
    obs = [a.reset(8801781)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


class IronsightDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_is(old, g, end)
                    o_new, s_new, c_new = run_is(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_is(new, g | {"contract_1_4"}, end)
                    self.assertEqual(j(s_old), j(s_on))          # no zoom or drop reaches the page
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    self.assertEqual(o_on[-1]["episode"]["outcome"], _seq(end)[2])

    def test_fields_come_from_the_hook(self):
        for g in (frozenset({"contract_1_4"}), frozenset({"contract_1_4", "events"})):
            o, _s, c = run_is(_load_new(GAME), g, "lost")
            rows = [{r["id"]: r for r in x["extra"]["objective"]} for x in o]
            self.assertEqual([rows[0]["point_" + k]["owner"] for k in ("ALPHA", "BRAVO", "CHARLIE")],
                             [None, "coalition", "insurgent"])
            self.assertEqual(rows[2]["point_ALPHA"]["owner"], "coalition")
            self.assertEqual(rows[0]["point_CHARLIE"]["state"], "contested")
            self.assertEqual(rows[0]["point_ALPHA"]["state"], "uncontested")
            self.assertTrue(all(r["progress"] is None for x in rows for r in x.values()))   # signed meter
            # whole ticket values only; the game's fractional bleed is null, never rounded
            self.assertEqual([(r["tickets_coalition"]["count"], r["tickets_insurgent"]["count"]) for r in rows],
                             [(450, 450), (None, 450), (449, None), (None, 10), (5, 1), (0, 5)])
            self.assertEqual([r["match_clock"]["timer_s"] for r in rows], [None, 600.0, 600.0, 120.0, 3.0, None])
            self.assertEqual([r["match_clock"]["state"] for r in rows],
                             ["Warmup", "Live", "Live", "Overtime", "Overtime", "Ended"])
            self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o[:3]], [True, False, True])
            self.assertEqual(o[1]["extra"]["move_state"]["mode"], "Air")
            self.assertNotIn("zone", o[0]["extra"])
            self.assertNotIn("extra.zone", c["obs"])


if __name__ == "__main__":
    unittest.main()
