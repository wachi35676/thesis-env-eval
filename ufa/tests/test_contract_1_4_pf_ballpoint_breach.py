"""Contract 1.4, BALLPOINT BREACH: canned telemetry diff test (no game, no browser, no driver).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook replies (field
names from the hook's own ``state()``, hook/hook.js) through a fake JSON-lines channel set on the
instance, which records every message sent. Group ``contract_1_4`` off, under every GROUP_SETS entry:
observations, events, capabilities and every message sent byte equal. Group on: equal after
``strip_1_4``, the same messages, every observation valid under ``EpisodeValidator14``, and the outcome
as the game's own mode says, for every end kind. Written 2026-11-24 for the planting rollout.
"""
from __future__ import annotations

import copy
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "ballpoint_breach"


def bb_raw(t: int, *, mode: str = "playing", grounded: Any = True, wave: Any = 1, wave_state: Any = "combat",
           remaining: Any = 4, events: list | None = None) -> dict[str, Any]:
    return {"tick": 40 + 8 * t, "frames": 8 * t, "game_time_s": 3.0 + 0.1333 * t, "frames_time_s": 0.1333 * t,
            "mode": mode,
            "self": {"pos": [1.0 + t, 0.9, -2.0], "vel": [0.5, 0.0, -0.25], "grounded": grounded,
                     "eye": [1.0 + t, 2.48, -2.0], "yaw": 0.1 * t, "pitch": 0.05, "cam_yaw": 0.1 * t,
                     "cam_pitch": 0.05, "hp": 0.0 if mode == "defeat" else 100.0 - t, "hp_max": 100.0,
                     "weapon": "rifle" if t % 2 == 0 else "shotgun", "phase": "reloading" if t == 2 else "ready",
                     "mag": 30 - t, "reserve": 90, "fov": 68.0, "aspect": 1.7778},
            "actors": [{"id": "e1", "kind": "scribble", "pos": [5.0, 0.0, -7.0], "hp": 40.0, "hp_max": 40.0,
                        "alive": True, "state": "chase", "los": True},
                       {"id": "e2", "kind": "boss", "pos": [-3.0, 0.0, 4.0], "hp": 0.0, "hp_max": 300.0,
                        "alive": False, "state": "dead", "los": None}],
            "events": events or [],
            "extra": {"eye_height_now": 1.58, "frames_time_s": 0.1333 * t, "score": 10 * t, "wave": wave,
                      "combo": 1, "wave_state": wave_state, "enemies_remaining": remaining, "queued": 0,
                      "victory": mode == "victory"}}


def _seq(end: str) -> tuple[list[dict[str, Any]], int, str]:
    raws = [bb_raw(0, wave_state="announcement", events=[{"type": "round_start", "tick": 40, "source": None,
                                                           "target": None, "amount": None, "detail": {"seed": 1}}]),
            bb_raw(1, grounded=False, wave_state="spawning",
                   events=[{"type": "weapon_fired", "tick": 48, "source": "player", "target": None, "amount": None,
                            "detail": "rifle"}]),
            bb_raw(2, events=[{"type": "pickup", "tick": 56, "source": "player", "target": "health", "amount": None,
                               "detail": {"health": 25, "ammo": 0}}]),
            bb_raw(3, wave=2, wave_state="intermission", remaining=0,
                   events=[{"type": "objective", "tick": 64, "source": "player", "target": None, "amount": None,
                            "detail": {"wave_clear": 1}}]),
            bb_raw(4, wave=2, grounded=None)]
    if end == "victory":
        last = bb_raw(5, mode="victory", wave=5, wave_state="victory", remaining=0,
                      events=[{"type": "round_end", "tick": 80, "source": None, "target": None, "amount": None,
                               "detail": {"result": "victory"}}])
        return raws + [last], 0, "won"
    if end == "defeat":
        last = bb_raw(5, mode="defeat", wave=2,
                      events=[{"type": "death", "tick": 80, "source": None, "target": "player", "amount": None,
                               "detail": None},
                              {"type": "round_end", "tick": 80, "source": None, "target": None, "amount": None,
                               "detail": {"result": "defeat"}}])
        return raws + [last], 0, "lost"
    if end == "max_steps":      # the adapter's own end; the game is still playing
        return raws + [bb_raw(5, wave=2)], 5, "unknown"
    raise ValueError(end)


ENDS = ("victory", "defeat", "max_steps")


class FakeChannel:
    def __init__(self, raws: list[dict[str, Any]]) -> None:
        self._it = iter(raws)
        self.sent: list[dict[str, Any]] = []

    def request(self, msg: dict[str, Any], timeout: float = 0) -> dict[str, Any]:
        self.sent.append(copy.deepcopy(msg))
        return copy.deepcopy(next(self._it))


def run_bb(mod, groups, end: str):
    raws, max_steps, _want = _seq(end)
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"max_steps": max_steps, "connect_timeout": 120.0, "log_path": None, "port_block": None,
                "hook_dir": None, "dist_root": None, "ufa_bugs": [], "bug_obs": False}
    a._bug_obs = False
    a._ch = FakeChannel(raws)
    obs = [a.reset(8803104)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(copy.deepcopy(o))
    return obs, a._ch.sent, a.capabilities()


class BallpointBreachDiff(unittest.TestCase):
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_bb(old, g, end)
                    o_new, s_new, c_new = run_bb(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_bb(new, g | {"contract_1_4"}, end)
                    self.assertEqual(j(s_old), j(s_on))          # nothing new reaches the page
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

    def test_on_caps_differ_from_off_caps_only_by_the_1_4_entries(self):
        new = _load_new(GAME)
        for g in GROUP_SETS:
            _o, _s, c_off = run_bb(new, g, "max_steps")
            _o, _s, c_on = run_bb(new, g | {"contract_1_4"}, "max_steps")
            claims = {"extra.move_state", "extra.objective", "episode.outcome"}
            self.assertEqual(set(c_on["obs"]) - set(c_off["obs"]), claims)
            self.assertEqual(set(c_off["obs"]) - set(c_on["obs"]), set())
            for k in set(c_off) | set(c_on):
                if k not in ("obs", "contract", "actions_1_4", "contract_1_4", "adapter_fixes"):
                    self.assertEqual(j(c_off.get(k)), j(c_on.get(k)), k)

    def test_fields_come_from_the_hook(self):
        o, _s, c = run_bb(_load_new(GAME), frozenset({"contract_1_4"}), "victory")
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, False, True, True, None, True])
        for x in o:
            self.assertIsNone(x["extra"]["move_state"]["wall_contact"])
            self.assertIsNone(x["extra"]["move_state"]["on_ladder"])
            self.assertEqual(len(x["extra"]["objective"]), 1)
        rows = [x["extra"]["objective"][0] for x in o]
        self.assertEqual([r["count"] for r in rows], [1, 1, 1, 2, 2, 5])
        self.assertEqual([r["state"] for r in rows],
                         ["announcement", "spawning", "combat", "intermission", "combat", "victory"])
        self.assertEqual([r["enemies_remaining"] for r in rows], [4, 4, 4, 0, 4, 0])
        self.assertTrue(all(r["kind"] == "wave" and r["progress"] is None and r["timer_s"] is None for r in rows))
        self.assertNotIn("goal", rows[0])
        self.assertNotIn("extra.zone", c["obs"])
        self.assertNotIn("extra.streak", c["obs"])

    def test_bad_values_give_null_never_a_guess(self):
        from ufa.adapters.ballpoint_breach import c14
        obs = {"extra": {}, "episode": {"done": False, "reason": None}}
        c14.post_obs(bb_raw(0, wave="2", wave_state=7, remaining=-1), obs)
        r = obs["extra"]["objective"][0]
        self.assertIsNone(r["count"])
        self.assertIsNone(r["state"])
        self.assertIsNone(r["enemies_remaining"])
        obs = {"extra": {}, "episode": {"done": True, "reason": "something_else"}}
        c14.post_obs(bb_raw(0, mode="paused"), obs)
        self.assertEqual(obs["episode"]["outcome"], "unknown")


if __name__ == "__main__":
    unittest.main()
