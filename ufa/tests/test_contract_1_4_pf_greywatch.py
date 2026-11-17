"""Contract 1.4, Greywatch: canned telemetry diff test (no game, no browser).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned page states
(field names from the hook's own ``U.obs`` in hook/ufa_hook.js) through a fake CDP object set on the
instance, so no Edge, HTTP server or page starts. Group ``contract_1_4`` off, under every GROUP_SETS
entry: observations, events, capabilities and every message sent to the page byte equal. Group on:
equal after ``strip_1_4``, the page messages unchanged, every observation valid under
``EpisodeValidator14``, and the outcome as the game's own winner says, for every end kind.
"""
from __future__ import annotations

import json
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "greywatch"


def gw_raw(t: int, *, team: int = 0, winner: Any = None, state: str = "playing",
           grounded: bool = True, owners: tuple = (None, 1, 0), tickets: tuple = (400, 400),
           events: list | None = None) -> dict[str, Any]:
    return {"tick": 8 * t, "clock": 0.1333 * t, "state": state, "pos": [1.0 + t, 2.5, 3.0], "floorY": 0.0,
            "eye": [1.0 + t, 4.05, 3.0], "yaw": 0.1 * t, "pitch": 0.0, "hp": 100.0, "hpMax": 100.0,
            "alive": True, "fireNeedsRelease": False, "crouched": False, "grounded": grounded,
            "weapon": "rifle", "ammo": 30 - t, "mag": 30, "reloading": False, "fov": 1.2, "team": team,
            "bots": [{"id": 0, "team": 1 - team, "pos": [10.0, 0.0, 20.0], "center": [10.0, 0.9, 20.0],
                      "hp": 100.0, "alive": True, "hostile": True, "los": True},
                     {"id": 1, "team": team, "pos": [-5.0, 0.0, 2.0], "center": [-5.0, 0.9, 2.0],
                      "hp": 80.0, "alive": True, "hostile": False, "los": False}],
            "seat": 0, "tickets": list(tickets), "winner": winner, "map": "hollowmere",
            "points": [{"id": "A", "owner": owners[0], "pos": [11.0, 2.0, 33.0]},
                       {"id": "B", "owner": owners[1], "pos": [-40.0, 7.5, 5.0]},
                       {"id": "C", "owner": owners[2], "pos": [60.0, 0.5, -70.0]}],
            "rendered": t, "renderErrors": 0, "renderError": None, "events": events or []}


def _seq(end: str) -> tuple[list[dict[str, Any]], int, str]:
    team = 1 if end == "won_team1" else 0
    raws = [gw_raw(0, team=team),
            gw_raw(1, team=team, grounded=False,
                   events=[{"type": "weapon_fired", "tick": 8, "source": "self", "target": None,
                            "amount": None, "detail": {"weapon": "rifle"}}]),
            gw_raw(2, team=team, owners=(0, 1, 0), tickets=(399, 398),
                   events=[{"type": "objective", "tick": 16, "source": None, "target": "A", "amount": None,
                            "detail": {"point": "A", "owner": 0, "was": None}}]),
            gw_raw(3, team=team, owners=(0, 1, 0), tickets=(390, 380)),
            gw_raw(4, team=team, owners=(0, 1, 1), tickets=(12, 3))]
    end_ev = lambda w: [{"type": "round_end", "tick": 40, "source": None, "target": None, "amount": None,
                         "detail": {"winner": w}}]
    if end == "won_team0":       # the game's winner 0 is the agent's team 0
        return raws + [gw_raw(5, team=0, winner=0, state="roundover", tickets=(5, 0), events=end_ev(0))], 0, "won"
    if end == "won_team1":       # winner 1 and agent team 1
        return raws + [gw_raw(5, team=1, winner=1, state="roundover", tickets=(0, 5), events=end_ev(1))], 0, "won"
    if end == "lost":            # winner 1, agent team 0
        return raws + [gw_raw(5, team=0, winner=1, state="roundover", tickets=(0, 5), events=end_ev(1))], 0, "lost"
    if end == "roundover_no_winner":
        return raws + [gw_raw(5, team=0, winner=None, state="roundover", events=end_ev(None))], 0, "unknown"
    if end == "time_limit":      # the adapter's own max_steps end
        return raws + [gw_raw(5, team=0)], 5, "unknown"
    raise ValueError(end)


ENDS = ("won_team0", "won_team1", "lost", "roundover_no_winner", "time_limit")


class FakeCDP:
    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self.raws = iter(raws)
        self.sent: list[Any] = []

    def call(self, method: str, params: Any = None, timeout: float = 30) -> Any:
        self.sent.append(["call", method, params])
        return {}

    def eval(self, expr: str, timeout: float = 30) -> Any:
        self.sent.append(["eval", expr])
        if expr.startswith("location.search"):
            return True
        return json.dumps(next(self.raws))


def run_gw(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"map": "", "max_steps": max_steps, "width": 1280, "height": 720, "render_every": 1,
                "boot_timeout": 240.0}
    a._http_port = 40561
    a._cdp = FakeCDP(raws)
    obs = [a.reset(8801761)]
    for i in range(5):
        o, _ = a.step(Action(move=1, turn=i % 3, fire=i % 2, jump=int(i == 1)))
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


class GreywatchDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_gw(old, g, end)
                    o_new, s_new, c_new = run_gw(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_gw(new, g | {"contract_1_4"}, end)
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
        new = _load_new(GAME)
        for g in (frozenset({"contract_1_4"}), frozenset({"contract_1_4", "events"})):
            o, _s, _c = run_gw(new, g, "lost")
            z = o[0]["extra"]["zone"]
            self.assertIsNone(z["inside"])
            self.assertEqual([r["id"] for r in z["regions"]], ["A", "B", "C"])
            # Babylon (x, y up, z) -> contract (x, z, y), from the hook's raw points in every group set
            self.assertEqual(z["regions"][1]["center"], [-40.0, 5.0, 7.5])
            self.assertTrue(all(r["radius"] is None and r["shape"] == "circle" for r in z["regions"]))
            self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o[:3]], [True, False, True])
            obj = {r["id"]: r for r in o[3]["extra"]["objective"]}
            self.assertEqual([obj["point_" + k]["owner"] for k in "ABC"], ["team0", "team1", "team0"])
            self.assertIsNone(o[0]["extra"]["objective"][0]["owner"])          # neutral flag
            self.assertTrue(all(obj["point_" + k]["progress"] is None for k in "ABC"))
            self.assertEqual((obj["tickets_0"]["count"], obj["tickets_1"]["count"]), (390, 380))
            self.assertEqual((obj["tickets_0"]["owner"], obj["tickets_1"]["owner"]), ("team0", "team1"))
            self.assertIsNone(obj["tickets_0"]["goal"])


if __name__ == "__main__":
    unittest.main()
