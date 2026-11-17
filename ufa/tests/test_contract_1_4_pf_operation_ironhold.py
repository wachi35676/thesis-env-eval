"""Contract 1.4, operation_ironhold: canned telemetry diff test (no game, no browser).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned page replies
(field names from the hook's own ``state()`` and its ``endGame`` wrapper, hook/ufa_hook.js) through a
fake CDP object that records every ``call`` and every ``eval``. Group ``contract_1_4`` off, under every
GROUP_SETS entry: observations, events, capabilities and every message sent byte equal. Group on:
capabilities valid, the same messages (Python only), observations equal after ``strip_1_4``, every
observation valid under ``EpisodeValidator14``, and the outcome per end: the game's win, the game's
death, the game's own clock expiry and the adapter's step cap.
"""
from __future__ import annotations

import json
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "operation_ironhold"


def oi_raw(n: int, *, over: bool = False, dead: bool = False, kills: int = 0, time: float | None = None,
           ev: list | None = None, on_ground: bool = True) -> dict[str, Any]:
    return {"frame": 8 * n, "over": over, "started": not over, "running": not over,
            "player": {"pos": [1.0 + n, 1.58, -2.0], "vel": [0.1, 0.0, 0.2], "yaw": 0.3, "pitch": 0.1,
                       "hp": 0 if dead else 90, "armor": 20, "dead": dead, "crouch": n == 3, "sprint": False,
                       "onGround": on_ground, "ads": False, "fov": 75.0, "aspect": 1.7778, "eye": 1.58},
            "weapon": "rifle", "ammo": 30 - n, "reserve": 90, "reloading": False,
            "enemies": [{"id": k, "name": f"E{k}", "pos": [5.0 + k, 0.0, 5.0], "hp": 0 if k < kills else 100,
                         "dead": k < kills, "los": None if k < kills else bool(k % 2), "yaw": 1.0,
                         "state": "patrol"} for k in range(10)],
            "events": ev or [], "kills": kills, "headshots": 0, "shots": n, "hits": kills,
            "time": 180.0 - n * 8 / 60 if time is None else time, "grace": 2.0 - n * 0.1,
            "elapsed": n * 8 / 60}


def _end_ev(win: bool, reason: str, kills: int) -> list[dict[str, Any]]:
    ev = [{"type": "round_end", "frame": 40, "source": None, "target": None, "amount": None,
           "detail": {"win": win, "reason": reason}}]
    if win:
        ev.append({"type": "objective", "frame": 40, "source": "self", "target": None, "amount": None,
                   "detail": {"victory": True, "kills": kills}})
    return ev


def script(end: str) -> list[dict[str, Any]]:
    rows = [oi_raw(0), oi_raw(1), oi_raw(2, on_ground=False),
            oi_raw(3, kills=1, ev=[{"type": "kill", "frame": 22, "source": "self", "target": 0, "amount": None,
                                    "detail": {"head": False, "name": "E0"}}]),
            oi_raw(4, kills=1)]
    if end == "won":
        rows.append(oi_raw(5, over=True, kills=10, ev=_end_ev(True, "victory", 10)))
    elif end == "death":
        rows.append(oi_raw(5, over=True, dead=True, kills=1, ev=_end_ev(False, "death", 1)))
    elif end == "expiry":
        rows.append(oi_raw(5, over=True, kills=1, time=0.0, ev=_end_ev(False, "time_limit", 1)))
    else:
        rows.append(oi_raw(5, kills=1))
    return rows


class FakeCDP:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = iter(rows)
        self.sent: list[Any] = []

    def call(self, method: str, params: Any = None, timeout: float = 60.0) -> dict[str, Any]:
        self.sent.append(["call", method, params])
        return {}

    def eval(self, expr: str, timeout: float = 60.0) -> Any:
        self.sent.append(["eval", expr])
        if expr.startswith("location.search"):
            return True
        return json.dumps(next(self.rows))


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"max_steps": 5 if end == "cap" else 0, "width": 1280, "height": 720, "boot_timeout": 5.0}
    a._http_port = 40900
    a._cdp = FakeCDP(script(end))
    obs = [a.reset(8801751)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


class IronholdDiff(unittest.TestCase):
    ENDS = {"won": "won", "death": "lost", "expiry": "lost", "cap": "unknown"}

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in self.ENDS.items():
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run(old, g, end)
                    o_new, s_new, c_new = run(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(j(s_old), j(s_on))
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))

    def test_expiry_flag_makes_the_game_clock_end_unknown(self):
        from ufa.adapters.operation_ironhold import c14
        old = c14.GAME_EXPIRY_IS_LOST
        try:
            c14.GAME_EXPIRY_IS_LOST = False
            o, _s, _c = run(_load_new(GAME), frozenset({"contract_1_4"}), "expiry")
            self.assertEqual(o[-1]["episode"]["outcome"], "unknown")
            o, _s, _c = run(_load_new(GAME), frozenset({"contract_1_4"}), "death")
            self.assertEqual(o[-1]["episode"]["outcome"], "lost")
        finally:
            c14.GAME_EXPIRY_IS_LOST = old

    def test_objective_rows_are_the_games_own_values(self):
        o, _s, c = run(_load_new(GAME), frozenset({"contract_1_4"}), "won")
        kills = [x["extra"]["objective"][0] for x in o]
        clock = [x["extra"]["objective"][1] for x in o]
        self.assertEqual([r["count"] for r in kills], [0, 0, 0, 1, 1, 10])
        self.assertTrue(all(r["goal"] == 10 and r["kind"] == "kill_goal" and r["progress"] is None for r in kills))
        self.assertEqual(kills[-1]["state"], "won")
        self.assertEqual(clock[0]["timer_s"], 180.0)
        self.assertEqual([r["state"] for r in clock], ["running"] * 5 + ["over"])
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, True, False, True, True, True])
        self.assertNotIn("events.pickup.via_buy", c["obs"])


if __name__ == "__main__":
    unittest.main()
