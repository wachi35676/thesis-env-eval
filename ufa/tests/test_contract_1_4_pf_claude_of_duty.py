"""Contract 1.4, claude_of_duty: canned telemetry diff test (no game, no driver, no browser).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned driver replies
(field names from the hook's own ``state()``, hook/ufa_hook.js) through a fake JSON-lines channel set
on the instance, which records every message sent. Group ``contract_1_4`` off, under every GROUP_SETS
entry: observations, events, capabilities and every message byte equal. Group on: capabilities valid,
the same messages (the 1.4 work is Python only), observations equal after ``strip_1_4``, every
observation valid under ``EpisodeValidator14``, and the outcome per end kind (lost at the game's own
death, unknown at the adapter's enemies_cleared and time_limit ends), held over the steps after the end.
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "claude_of_duty"


def cd_state(n: int, *, dead: bool = False, alive_enemies: int = 6, ev: list | None = None) -> dict[str, Any]:
    actors = [{"id": f"s{k}", "pos": [3.0 + k, 0.0, -4.0], "hp": 100 if k < alive_enemies else 0,
               "alive": k < alive_enemies, "team": 1, "los": k % 2 == 0, "state": "patrol"} for k in range(6)]
    return {"frame": 500 + 8 * n, "tick": 8 * n, "elapsed": 10.0 + n * 8 / 60, "eye": 1.66,
            "pos": [0.2 * n, 0.0, -0.1 * n], "vel": [0.0, 0.0, -1.5], "yaw": 0.05 * n, "pitch": 0.01,
            "hp": 0 if dead else 100 - 5 * n, "hp_max": 100, "dead": dead, "stance": "stand", "fov": 80.0,
            "weapon": "rifle", "fire_mode": "auto", "mag": 31 - n, "reserve": 90, "reloading": False,
            "reloads": 0, "ai_on_ai_hits": 0, "aspect": 1.7778, "actors": actors, "events": ev or []}


def script(end: str) -> list[dict[str, Any]]:
    rows = [cd_state(0), cd_state(1),
            cd_state(2, ev=[{"type": "weapon_fired", "tick": 16, "source": "self", "target": None,
                             "amount": None, "detail": {"weapon": "rifle"}}]),
            cd_state(3, alive_enemies=5 if end != "cleared" else 3)]
    if end == "death":
        rows.append(cd_state(4, dead=True, ev=[{"type": "death", "tick": 32, "source": None, "target": "self",
                                                "amount": None, "detail": None}]))
    elif end == "cleared":
        rows.append(cd_state(4, alive_enemies=0))
    else:
        rows.append(cd_state(4))          # time_limit by the adapter's max_episode_s
    return rows


class FakeChannel:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = iter(rows)
        self.sent: list[Any] = []
        self.first = True

    def request(self, msg: Any, timeout: float = 30.0) -> Any:
        self.sent.append(copy.deepcopy(msg))
        st = copy.deepcopy(next(self.rows))
        if self.first:
            self.first = False
            return {"made": 6, "boot_ms": 1234, "state": st}
        return {"state": st}


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"max_episode_s": 0.5 if end == "time" else 600.0, "quality": "low", "width": 640, "height": 360,
                "connect_timeout": 90.0, "node": "node"}
    a._ch = FakeChannel(script(end))
    obs = [a.reset(99)]
    for i in range(5):                    # the fifth step is after the end: the adapter holds the last obs
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class ClaudeOfDutyDiff(unittest.TestCase):
    WANT = {"death": "lost", "cleared": "unknown", "time": "unknown"}
    REASON = {"death": "death", "cleared": "enemies_cleared", "time": "time_limit"}

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in self.WANT.items():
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
                    self.assertEqual([k for k in c_on["obs"] if k in c_on["contract_1_4"]["sources"]],
                                     ["episode.outcome"])
                    self.assertEqual(j(s_old), j(s_on))
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertEqual(o_on[4]["episode"]["reason"], self.REASON[end])
                    self.assertEqual([o["episode"]["outcome"] for o in o_on], [None] * 4 + [want, want])


if __name__ == "__main__":
    unittest.main()
