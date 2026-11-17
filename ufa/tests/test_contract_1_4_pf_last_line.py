"""Contract 1.4, Last Line: canned telemetry diff test (no game, no Node, no build).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned harness replies
(field names from the harness's own ``observe`` and ``translate`` in hook/ufa_harness.ts) through a fake
JSON line channel set on the instance, so no Node process starts. Group ``contract_1_4`` off, under every
GROUP_SETS entry: observations, events, capabilities and every message sent to the harness byte equal.
Group on: equal after ``strip_1_4``, the harness messages unchanged, every observation valid under
``EpisodeValidator14``, and the outcome as the game itself says, for every end kind.
"""
from __future__ import annotations

import json
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "last_line"


def ll_raw(t: int, *, alive: bool = True, done: bool = False, reason: Any = None, phase: str = "combat",
           r: float = 600.0, status: str = "waiting", dps: float = 1.0, stage: int = 0, alive_count: int = 50,
           events: list | None = None) -> dict[str, Any]:
    return {"tick": 4 * t, "t": 4 * t / 30.0, "sim_t": 70.0 + 4 * t / 30.0, "phase": phase, "ufa_seed_used": 7,
            "me": {"p": [1.0 + t, 3.76, -2.0], "v": [0.5, 0.0, 0.0], "yaw": 0.1 * t, "pitch": 0.0,
                   "hp": 100.0 if alive else 0.0, "hpmax": 100.0, "armor": 0.0, "weapon": "rifle", "mag": 30 - t,
                   "reserve": 60, "alive": alive, "dep": "grounded", "fov": 1.18, "ar": 0.0,
                   "reloading": False, "kills": 0, "slot": 0},
            "actors": [{"id": "bot-1", "p": [8.0, 3.76, 4.0], "hp": 100.0, "ar": 0.0, "alive": True, "los": True,
                        "dep": "grounded", "yaw": 0.0, "pitch": 0.0, "w": "smg"}],
            "events": events or [], "done": done, "reason": reason,
            "extra": {"map_id": "island", "map_seed": 99, "alive_count": alive_count,
                      "stats": {"shots": 0, "hits": 0, "kills": 0, "damageDealt": 0, "damageTaken": 0},
                      "safe_zone": {"cx": 12.5 + t, "cz": -40.0, "r": r, "status": status, "dps": dps,
                                    "stage": stage},
                      "prelude": {"ticks": 1800, "landed_at_s": 70.0}, "ufa_render": True,
                      "loot": [{"id": "loot-3", "item": "ammo.rifle", "p": [2.0, 3.0, -1.0]}]}}


def _fin(winner: Any) -> list[dict[str, Any]]:
    return [{"type": "round_end", "tick": 20, "source": None, "target": None, "amount": None,
             "detail": {"phase": "finished"}},
            {"type": "objective", "tick": 20, "source": None, "target": None, "amount": None,
             "detail": {"winner": winner, "reason": "last-alive"}}]


def _seq(end: str) -> tuple[list[dict[str, Any]], int, str]:
    raws = [ll_raw(0),
            ll_raw(1, events=[{"type": "weapon_fired", "tick": 4, "source": "self", "target": None,
                               "amount": None, "detail": {"weapon": "rifle"}}]),
            ll_raw(2, status="shrinking", r=520.5, events=[{"type": "objective", "tick": 8, "source": None,
                                                           "target": None, "amount": None,
                                                           "detail": {"safe_zone_stage": 0, "status": "shrinking"}}]),
            ll_raw(3, status="waiting", r=400.0, stage=1, dps=2.5, alive_count=12),
            ll_raw(4, status="closed", r=0.0, stage=6, dps=10.0, alive_count=2)]
    if end == "victory":
        return raws + [ll_raw(5, phase="finished", done=True, reason="victory", status="closed", r=0.0, stage=6,
                              alive_count=1, events=_fin("player"))], 0, "won"
    if end == "death":
        return raws + [ll_raw(5, alive=False, done=True, reason="death", status="closed", r=0.0, stage=6,
                              events=[{"type": "death", "tick": 20, "source": None, "target": "self",
                                       "amount": None, "detail": {"weapon": None, "self": False,
                                                                  "hazard": True}}])], 0, "lost"
    if end == "death_and_finish":   # the agent dies on the tick a bot is left as the last one alive
        return raws + [ll_raw(5, alive=False, done=True, reason="death", phase="finished",
                              events=_fin("bot-7"))], 0, "lost"
    if end == "other_winner":       # a finished match naming another actor, the agent not dead
        return raws + [ll_raw(5, phase="finished", done=True, reason="match_end", events=_fin("bot-7"))], 0, "lost"
    if end == "no_winner":
        return raws + [ll_raw(5, phase="finished", done=True, reason="match_end", events=_fin(None))], 0, "unknown"
    if end == "time_limit":         # the harness's own max_steps end
        return raws + [ll_raw(5, done=True, reason="time_limit")], 5, "unknown"
    raise ValueError(end)


ENDS = ("victory", "death", "death_and_finish", "other_winner", "no_winner", "time_limit")


class FakeChan:
    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self.raws = iter(raws)
        self.sent: list[Any] = []

    def request(self, msg: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        self.sent.append([msg, timeout])
        return json.loads(json.dumps({"ok": True, "obs": next(self.raws)}))


def run_ll(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"map_id": "island", "skip_deployment": True, "disable_ai_snipers": True, "max_steps": max_steps,
                "boot_timeout": 60.0, "log_path": None, "bundle": None, "ufa_bugs": [], "port_block": None,
                "bug_obs": False}
    a._chan = FakeChan(raws)
    obs = [a.reset(8801771)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._chan.sent, a.capabilities()


class LastLineDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_ll(old, g, end)
                    o_new, s_new, c_new = run_ll(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_ll(new, g | {"contract_1_4"}, end)
                    self.assertEqual(j(s_old), j(s_on))          # nothing new reaches the harness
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

    def test_fields_come_from_the_harness(self):
        for g in (frozenset({"contract_1_4"}), frozenset({"contract_1_4", "events", "items"})):
            o, _s, c = run_ll(_load_new(GAME), g, "victory")
            regs = [x["extra"]["zone"]["regions"][0] for x in o]
            self.assertTrue(all(x["extra"]["zone"]["inside"] is None for x in o))
            self.assertTrue(all(r["kind"] == "safe" and r["shape"] == "circle" for r in regs))
            # game (cx, cz) -> contract (x, y); the height is the game's own literal 0
            self.assertEqual([r["center"] for r in regs[:2]], [[12.5, -40.0, 0.0], [13.5, -40.0, 0.0]])
            self.assertEqual([r["radius"] for r in regs], [600.0, 600.0, 520.5, 400.0, 0.0, 0.0])
            self.assertEqual([r["state"] for r in regs[:5]], ["waiting", "waiting", "shrinking", "waiting", "closed"])
            self.assertEqual([r["damage_per_s"] for r in regs[2:5]], [1.0, 2.5, 10.0])
            objs = [x["extra"]["objective"][0] for x in o]
            self.assertEqual([r["count"] for r in objs], [0, 0, 0, 1, 6, 6])
            self.assertTrue(all(r["goal"] is None and r["timer_s"] is None for r in objs))
            self.assertNotIn("move_state", o[0]["extra"])
            self.assertNotIn("extra.move_state", c["obs"])
            # the harness's own alive count is not turned into a 1.4 counter
            self.assertFalse(any(r.get("count") == 50 for r in objs))

    def test_winner_resets_per_episode(self):
        from ufa.adapters.last_line import c14
        a = type("A", (), {})()
        c14.reset_state(a)
        obs = {"extra": {}, "episode": {"done": False, "reason": None}}
        c14.post_obs(a, ll_raw(0, events=_fin("player")), obs)
        self.assertEqual(a._c14_state["winner"], "player")
        c14.reset_state(a)
        obs = {"extra": {}, "episode": {"done": True, "reason": "time_limit"}}
        c14.post_obs(a, ll_raw(1, done=True, reason="time_limit"), obs)
        self.assertEqual(obs["episode"]["outcome"], "unknown")


if __name__ == "__main__":
    unittest.main()
