"""Contract 1.4, ashworth_station: canned telemetry diff test (no game, no browser).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned page replies
(field names from the hook's own ``state()``, hook/ufa_hook.js) through a fake CDP object that records
every ``call`` and every ``eval``. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations,
events, capabilities and every message sent byte equal. Group on: capabilities valid, the same messages
(Python only, no page script), observations equal after ``strip_1_4``, every observation valid under
``EpisodeValidator14``, outcome null while running and as the game's own end says when done.
"""
from __future__ import annotations

import json
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "ashworth_station"


def ash_raw(n: int, *, gs: str = "playing", wstate: str = "intermission", wnum: int = 0, wt: float = 4.5,
            ev: list | None = None, on_ground: bool = True) -> dict[str, Any]:
    return {"frame": 8 * n, "gameState": gs,
            "player": {"pos": [0.1 * n, 1.68, 30.0 - n], "y": 0.0 if on_ground else 0.4, "vel": [0.0, 0.0, -1.0],
                       "yaw": 0.01 * n, "pitch": 0.0, "hp": 100 - 3 * n, "onGround": on_ground, "fov": 74.0,
                       "aspect": 1.7778, "eye": 1.68},
            "gameT": n * 8 / 60, "weapon": "pistol", "fireNeedsRelease": True, "ammo": 12 - n % 3,
            "reserve": 48, "reloading": False,
            "enemies": [{"id": 1, "type": "walker", "pos": [2.0, 0.0, 20.0], "hp": 60, "max": 60, "dead": False,
                         "los": True, "yaw": 0.5, "state": "chase", "aimh": None},
                        {"id": 2, "type": "crawler", "pos": [-3.0, -1.0, 18.0], "hp": 0, "max": 40, "dead": n > 2,
                         "los": None if n > 2 else False, "yaw": 0.0, "state": "chase", "aimh": 0.3}],
            "events": ev or [], "wave": {"num": wnum, "state": wstate, "queue": 3 if wstate == "spawning" else 0,
                                         "t": wt},
            "score": 10 * n, "kills": n // 3, "shots": n, "hits": n // 2, "train": "away",
            "pickups": [{"kind": "med", "pos": [1.0, 0.2, 25.0]}], "casual": False, "suspends": 0,
            "waveCleared": 0}


def script(end: str) -> list[dict[str, Any]]:
    rows = [ash_raw(0)]
    rows.append(ash_raw(1, wt=3.4))
    rows.append(ash_raw(2, wstate="spawning", wnum=1, wt=0.0, on_ground=False,
                        ev=[{"type": "round_start", "frame": 16, "source": None, "target": None, "amount": None,
                             "detail": {"wave": 1, "final": False}}]))
    rows.append(ash_raw(3, wstate="fighting", wnum=1, wt=3.5,
                        ev=[{"type": "kill", "frame": 22, "source": "self", "target": 2, "amount": None,
                             "detail": {"enemy": "crawler", "head": False}}]))
    rows.append(ash_raw(4, wstate="intermission", wnum=1, wt=9.0,
                        ev=[{"type": "round_end", "frame": 30, "source": None, "target": None, "amount": None,
                             "detail": {"wave": 1}}]))
    if end == "won":
        rows.append(ash_raw(5, gs="won", wstate="fighting", wnum=15, wt=0.0,
                            ev=[{"type": "objective", "frame": 40, "source": "self", "target": None,
                                 "amount": None, "detail": {"victory": True, "wave": 15}}]))
    elif end == "death":
        rows.append(ash_raw(5, gs="over", wstate="fighting", wnum=1, wt=0.0,
                            ev=[{"type": "death", "frame": 40, "source": 1, "target": "self", "amount": None,
                                 "detail": {"wave": 1}}]))
    else:
        rows.append(ash_raw(5, wstate="intermission", wnum=1, wt=7.9))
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
    a.config = {"casual": False, "max_steps": 5 if end == "cap" else 0, "width": 1280, "height": 720,
                "boot_timeout": 5.0}
    a._http_port = 40060
    a._cdp = FakeCDP(script(end))
    obs = [a.reset(8801741)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


class AshworthDiff(unittest.TestCase):
    ENDS = {"won": "won", "death": "lost", "cap": "unknown"}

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

    def test_wave_row_and_ground_flag_are_the_games_own_values(self):
        o, _s, c = run(_load_new(GAME), frozenset({"contract_1_4"}), "death")
        self.assertNotIn("events.pickup.via_buy", c["obs"])
        self.assertNotIn("extra.zone", c["obs"])
        rows = [x["extra"]["objective"][0] for x in o]
        self.assertEqual([r["count"] for r in rows], [0, 0, 1, 1, 1, 1])
        self.assertTrue(all(r["goal"] == 15 and r["kind"] == "wave" and r["progress"] is None for r in rows))
        # timer_s only in intermission (the game's own seconds to the next wave), never the door timer
        self.assertEqual([r["timer_s"] for r in rows], [4.5, 3.4, None, None, 9.0, None])
        self.assertEqual(rows[2]["state"], "spawning")
        self.assertEqual(rows[2]["spawn_queue"], 3)
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, True, False, True, True, True])


if __name__ == "__main__":
    unittest.main()
