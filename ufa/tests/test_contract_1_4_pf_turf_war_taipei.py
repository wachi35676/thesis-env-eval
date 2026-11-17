"""Contract 1.4, turf_war_taipei: canned telemetry diff test (no game, no browser, no static server).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned page replies
(field names from the hook's own ``snapshot()``, hook/ufa_hook.js) through a fake CDP object that records
every ``call`` and every ``eval``. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations,
events, capabilities and every message sent byte equal. Group on: capabilities valid, the SAME messages
(no page script is added for this game), observations equal after ``strip_1_4``, every observation valid
under ``EpisodeValidator14``, and the outcome per end kind.
"""
from __future__ import annotations

import json
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "turf_war_taipei"


def tw_raw(n: int, *, round_phase: str = "live", round_winner: int = -1, phase: str = "live", winner: int = -1,
           alive: bool = True, scores=(0, 0), team: int = 0, ev: list | None = None) -> dict[str, Any]:
    r = {"frame": 4 * n, "time": 10.0 + n * 0.1333,
         "st": {"phase": phase, "roundPhase": round_phase, "round": 1, "scores": list(scores),
                "phaseLeft": 120.0 - n * 0.1333 if round_phase == "live" else 5.0, "winner": winner,
                "roundWinner": round_winner, "mode": "elimination", "map": "ximending", "tick": 300 + 4 * n},
         "me": {"id": 3, "team": team, "hp": 100 - n if alive else 0, "alive": alive, "money": 800 + 100 * n,
                "kills": n // 3, "deaths": 0 if alive else 1},
         "player": {"pos": [1.0 * n, 0.0, -2.0], "vel": [0.1, 0.0, 0.0], "yaw": 0.1 * n, "pitch": 0.0,
                    "crouch": 0.0, "grounded": n % 2 == 0, "ads": 0.0, "sprint": False, "eye": 1.62, "alive": alive},
         "weapon": "m4", "slot": 0, "ammo": 30 - n, "reserve": 90, "reloading": n == 3, "auto": True, "melee": False,
         "fov": 75.0,
         "actors": [{"id": 5, "bot": True, "team": 1, "name": "b5", "pos": [5.0, 0.0, 5.0], "hp": 100,
                     "alive": True, "los": True, "weapon": "ak", "yaw": 1.0, "crouch": 0.0}],
         "stats": {"shots": n, "hits": n // 2, "kills": n // 3, "headshots": 0, "dmg": 10.0 * n, "taken": 0},
         "events": ev or []}
    return r


def script(end: str) -> list[dict[str, Any]]:
    rows = [tw_raw(0, ev=[{"type": "round_start", "source": None, "target": None, "amount": None,
                                    "detail": {"warmup_frames": 90, "round": 1}}]),
            tw_raw(1),
            tw_raw(2, ev=[{"type": "hit", "source": "self", "target": 5, "amount": None,
                                    "detail": {"zone": "body", "friendly_fire": False}}]),
            tw_raw(3), tw_raw(4)]
    over = {"type": "round_end", "source": None, "target": None, "amount": None, "detail": {"winner": 0}}
    last = {
        "won": lambda: tw_raw(5, round_phase="over", round_winner=0, scores=(1, 0), ev=[over]),
        "lost": lambda: tw_raw(5, round_phase="over", round_winner=1, scores=(0, 1), ev=[over]),
        "draw": lambda: tw_raw(5, round_phase="over", round_winner=-1, ev=[over]),
        "death_live": lambda: tw_raw(5, alive=False),
        "death_over": lambda: tw_raw(5, alive=False, round_phase="over", round_winner=1, scores=(0, 1)),
        "match_end": lambda: tw_raw(5, round_phase="freeze", phase="ended", winner=0, scores=(10, 4)),
        "cap": lambda: tw_raw(5),
    }[end]
    return rows + [last()]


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
    a.config = {"max_steps": 5 if end == "cap" else 0, "width": 1280, "height": 720, "boot_timeout": 4.0,
                "deploy_attempts": 1, "size": "squad", "map": None}
    a._http_port = 41280
    a._cdp = FakeCDP(script(end))
    obs = [a.reset(8801789)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


class TurfWarTaipeiDiff(unittest.TestCase):
    ENDS = {"won": "won", "lost": "lost", "draw": "unknown", "death_live": "unknown", "death_over": "lost",
            "match_end": "won", "cap": "unknown"}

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
                    self.assertEqual(j(s_old), j(s_on))           # no page script, same messages
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))

    def test_rows_and_agent_team_one(self):
        o, _s, c = run(_load_new(GAME), frozenset({"contract_1_4"}), "lost")
        claimed = {k for k in c["obs"] if k.startswith(("extra.objective", "extra.move_state", "episode.outcome",
                                                         "extra.zone", "events.pickup"))}
        self.assertEqual(claimed, {"extra.objective", "extra.move_state", "episode.outcome"})
        rnd = [x["extra"]["objective"][0] for x in o]
        self.assertAlmostEqual(rnd[0]["timer_s"], 120.0)
        self.assertEqual([r["state"] for r in rnd][-2:], ["live", "over"])
        self.assertEqual(rnd[-1]["timer_s"], 5.0)
        sc = [[r["count"] for r in x["extra"]["objective"][2:]] for x in o]
        self.assertEqual(sc[0], [0, 0])
        self.assertEqual(sc[-1], [0, 1])
        self.assertEqual([r["owner"] for r in o[-1]["extra"]["objective"][2:]], ["t0", "t1"])
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, False, True, False, True, False])
        # an agent on team 1 wins the round team 1 wins
        from ufa.adapters.turf_war_taipei import c14
        raw = tw_raw(5, round_phase="over", round_winner=1, team=1)
        self.assertEqual(c14.outcome(raw), "won")
        self.assertEqual(c14.outcome(dict(raw, me=dict(raw["me"], team=-1))), "unknown")


if __name__ == "__main__":
    unittest.main()
