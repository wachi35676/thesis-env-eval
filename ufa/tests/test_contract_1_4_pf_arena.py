"""Contract 1.4, arena: canned telemetry diff test (no game, no Node hook process).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies
(field names from the hook's own ``observe()``, hook/arena_hook.mjs) through a fake JSON-lines channel
set on the instance, which records every message sent. Group ``contract_1_4`` off, under every
GROUP_SETS entry: observations, events, capabilities and every message byte equal. Group on:
capabilities valid, the same messages (arena's 1.4 work is Python only), observations equal after
``strip_1_4``, every observation valid under ``EpisodeValidator14``, and the outcome per end kind.
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "arena"


def ar_raw(n: int, *, mode: str = "ffa", phase: str = "live", score: int = 0, done: bool = False,
           on_ground: bool = True, ev: list | None = None) -> dict[str, Any]:
    return {"tick": 8 * n, "game_time_s": round(n * 0.133334, 6),
            "self": {"pos": [0.5 * n, 1.0, 0.0], "yaw_deg": 10.0 * n, "pitch_deg": 0.0, "vel": [0.0, 0.0, 0.0],
                     "hp": 100 - n, "hp_max": 100, "armor": None, "weapon": "rifle", "ammo_mag": 30 - n,
                     "ammo_reserve": None, "alive": True, "crouched": False, "fov_deg": 80.0},
            "actors": [{"id": "Bot 1", "kind": "bot", "team": None, "pos": [4.0, 4.0, 0.0], "hp": 100,
                        "alive": True, "hostile": True, "los": n % 2 == 0}],
            "events": ev or [],
            "episode": {"done": done, "reason": "round_end" if done else None},
            "extra": {"map": "warehouse", "mode": mode, "phase": phase, "score": score, "kills": score,
                      "deaths": 0, "round_ms_left": max(0, 180000 - 133 * n), "on_ground": on_ground,
                      "reloading": False, "spawn_protected": n == 0, "recoil_deg": [0.0, 0.0],
                      "eye_height_m": 1.65, "eye_height_now": 1.65, "fire_needs_release": False,
                      "server_pos_canon": [0.5 * n, 1.0, 0.0], "room_tick": 3 * n, "room_clock_s": 0.15 * n}}


RESULTS = {
    "won": ("ffa", {"reason": "scorelimit", "winnerId": "agent", "winnerName": "Agent"}),
    "lost": ("ffa", {"reason": "timeup", "winnerId": "bot-3", "winnerName": "Bot 3"}),
    "draw": ("ffa", {"reason": "draw"}),
    "team": ("tdm", {"reason": "scorelimit", "winnerTeam": "A"}),
    "cap": ("ffa", None),
}
WANT = {"won": "won", "lost": "lost", "draw": "unknown", "team": "unknown", "cap": "unknown"}


def script(end: str) -> list[dict[str, Any]]:
    mode, res = RESULTS[end]
    rows = [ar_raw(0, mode=mode, ev=[{"type": "round_start", "tick": 0, "source": None, "target": None,
                                      "amount": None, "detail": {"map": "warehouse", "mode": mode, "bots": 5}}]),
            ar_raw(1, mode=mode, on_ground=False),
            ar_raw(2, mode=mode, score=1, ev=[{"type": "kill", "tick": 16, "source": "self", "target": "Bot 1",
                                               "amount": None, "detail": {"weapon": "rifle", "headshot": False}}]),
            ar_raw(3, mode=mode, score=1, ev=[{"type": "pickup", "tick": 24, "source": None, "target": "self",
                                               "amount": 25, "detail": {"kind": "health_pack", "index": 2}}]),
            ar_raw(4, mode=mode, score=1)]
    if res is None:
        rows.append(ar_raw(5, mode=mode, score=1))
    else:
        rows.append(ar_raw(5, mode=mode, score=2, phase="scoreboard", done=True,
                           ev=[{"type": "round_end", "tick": 40, "source": None, "target": None, "amount": None,
                                "detail": {"result": res}}]))
    return rows


class FakeChannel:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = iter(rows)
        self.sent: list[Any] = []

    def request(self, msg: Any, timeout: float = 30.0) -> Any:
        self.sent.append(copy.deepcopy(msg))
        return copy.deepcopy(next(self.rows))


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"mode": RESULTS[end][0], "bots": 5, "difficulty": "normal", "map": None, "primary": "rifle",
                "max_steps": 5 if end == "cap" else 0, "connect_timeout": 30.0, "memory_guard": False}
    a._ch = FakeChannel(script(end))
    obs = [a.reset(424242)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


class ArenaDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in WANT.items():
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

    def test_rows_and_ground_flag(self):
        o, _s, c = run(_load_new(GAME), frozenset({"contract_1_4"}), "won")
        self.assertEqual({k for k in c["obs"] if k.startswith(("extra.move", "extra.obj", "episode.out"))},
                         {"extra.move_state", "extra.objective", "episode.outcome"})
        self.assertNotIn("extra.zone", c["obs"])
        self.assertNotIn("events.pickup.via_buy", c["obs"])
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, False, True, True, True, True])
        clock = [x["extra"]["objective"][0] for x in o]
        self.assertTrue(all(r["timer_s"] is None and r["kind"] == "match_clock" for r in clock))
        self.assertEqual([r["state"] for r in clock], ["live"] * 5 + ["scoreboard"])
        goal = [x["extra"]["objective"][1] for x in o]
        self.assertEqual([r["count"] for r in goal], [0, 0, 1, 1, 1, 2])
        self.assertTrue(all(r["goal"] == 30 and r["kind"] == "kill_goal" for r in goal))
        # tdm keeps its team score outside what the hook sends: no count row
        o, _s, _c = run(_load_new(GAME), frozenset({"contract_1_4"}), "team")
        self.assertTrue(all(len(x["extra"]["objective"]) == 1 for x in o))

    def test_outcome_latched_after_the_ending_step(self):
        from ufa.adapters.arena import c14
        a = _load_new(GAME).ADAPTER_CLASS()
        a._fix = frozenset({"contract_1_4"})
        c14.reset(a)
        end = script("won")[-1]
        c14.post_obs(a, end)
        self.assertEqual(end["episode"]["outcome"], "won")
        later = ar_raw(6, score=2, phase="scoreboard", done=True)       # no round_end event any more
        c14.post_obs(a, later)
        self.assertEqual(later["episode"]["outcome"], "won")
        c14.reset(a)
        again = ar_raw(6, score=2, phase="scoreboard", done=True)
        c14.post_obs(a, again)
        self.assertEqual(again["episode"]["outcome"], "unknown")

    def test_score_either_shape(self):
        from ufa.adapters.arena import c14
        self.assertEqual(c14._score({"score": {"self": 4, "kills": 4, "teams": None}}), 4)
        self.assertEqual(c14._score({"score": 3}), 3)
        self.assertIsNone(c14._score({"score": None}))


if __name__ == "__main__":
    unittest.main()
