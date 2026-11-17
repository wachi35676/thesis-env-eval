"""Contract 1.4, keep_firing_3d and zombie_survival_fps: canned telemetry diff test (no game, no browser).

Both adapters filter their fix groups to ``contract_1_4`` inside ``launch``, so every run here goes
through the real ``launch`` with each side effect replaced by a stub that raises (the helpers of
``test_fix_switch_wiring_c14``), never by setting ``_fix`` directly. The adapter.py of the base commit
38218335 and of this branch are then fed the same canned telemetry (field names from
``hook/UfaHook.cs`` ObsJson and ``hook/ufa_hook.js`` snapshot) through a fake transport that records
every message.

* every pre-existing switch (``OLD_SWITCHES``): observations, events, capabilities and every message
  byte equal between base and branch, and no 1.4 key anywhere;
* ``contract_1_4`` on (``C14_SWITCHES``): capabilities valid for 1.4, the same messages (Python only),
  observations equal to the base after ``strip_1_4``, every observation valid under
  ``EpisodeValidator14``, outcome null while running, "lost" at the game's own death and "unknown" at
  the adapter's step cap or any other end;
* the filled values are the game's own values as sent.
"""
from __future__ import annotations

import copy
import types
import unittest
from typing import Any
from unittest import mock

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import _load_new, _load_old, j
from ufa.tests.test_fix_switch_wiring_c14 import (C14_SWITCHES, KF_PATCHES, OLD_SWITCHES, ZS_PATCHES,
                                                  _launch)

KF, ZS = "keep_firing_3d", "zombie_survival_fps"
NEW_CLAIM_PREFIXES = ("extra.zone", "extra.move_state", "extra.objective", "extra.streak", "extra.items.dropped_by",
                      "events.pickup", "episode.")


# ------------------------------------------------------------------ keep_firing_3d
def kf_raw(tick: int, done: bool = False) -> dict[str, Any]:
    n = tick // 8
    ev = []
    if n == 2:
        ev = [{"type": "objective", "tick": tick, "source": "self", "target": None, "amount": 2.0,
               "detail": "level_up"}]
    if done:
        ev += [{"type": "death", "tick": tick, "source": None, "target": "self", "amount": None, "detail": None},
               {"type": "round_end", "tick": tick, "source": None, "target": None, "amount": None,
                "detail": "death"}]
    return {"tick": tick, "clock": tick / 60, "fclock": tick / 60, "uclock": tick / 59, "rclock": tick / 58,
            "pos": [1.0 + n, 0.5, 2.0], "vel": [0.5, 0.0, 0.25], "look": [3.0, 40.0 + n],
            "hp": -4.0 if done else 100.0 - n, "hp_max": -1.0, "alive": not done,
            "grounded": n % 3 != 1, "fov": 70.0, "aspect": 1.7778, "eye": [1.0 + n, 1.0, 2.0],
            "actors": [{"id": "e1", "name": "Enemy(Clone)", "pos": [5.0, 0.4, 6.0], "hp": 30.0, "los": True}],
            "events": ev, "done": done, "reason": "death" if done else None,
            "extra": {"score": 15 * n, "level": 1 + (n >= 2), "combo": 1 + n // 2, "kills_game": n,
                      "kills_agent": n, "self_destructs": 0, "shots": n, "alive_time": tick / 60,
                      "damage_stat": 1.0}}


class FakeKFChannel:
    def __init__(self, end_at: int | None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.t = 0
        self.end_at = end_at

    def request(self, msg: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        self.sent.append(copy.deepcopy(msg))
        if msg["cmd"] == "reset":
            self.t = 0
            r = kf_raw(0)
            r["events"] = [{"type": "round_start", "tick": 0, "source": None, "target": None, "amount": None,
                            "detail": "seed 8801790"}]
            return r
        self.t += 8
        return kf_raw(self.t, done=self.end_at is not None and self.t == 8 * self.end_at)


def run_kf(mod: types.ModuleType, config: dict[str, Any], env: dict[str, str], end: str = "death"):
    a = mod.ADAPTER_CLASS()
    _launch(mod, a, KF_PATCHES, config, env, {})
    a._ch = FakeKFChannel(5 if end == "death" else None)
    obs = [a.reset(8801790)]
    acts = [Action(move=1, fire=1), Action(look=(2.5, -1.0)), Action(turn=1, pitch=2, jump=1),
            Action(move=3, fire=0), Action(look=(-4.0, 0.5), fire=1)]
    for act in acts:
        o, _e = a.step(act)
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


# ------------------------------------------------------------------ zombie_survival_fps
def zs_raw(tick: int, state: str = "playing") -> dict[str, Any]:
    n = (tick - 1000) // 8
    ev = []
    if state == "gameOver":
        ev = [{"type": "death", "tick": tick, "source": None, "target": "self", "amount": None,
               "detail": {"wave": 2}},
              {"type": "round_end", "tick": tick, "source": None, "target": None, "amount": None,
               "detail": {"reason": "death", "wave_reached": 2, "kills": 3}}]
    wave = 1 if n < 2 else 2
    return {"tick": tick, "clock_s": (tick - 1000) / 60, "events": ev, "errors": [],
            "pos": {"x": 1.0, "y": 2.0, "z": -3.0 - n}, "vel": {"x": 0.0, "y": 0.0, "z": -7.5},
            "yaw": 0.25, "pitch": -0.1, "fov": 75.0, "aspect": 1.7778,
            "health": 0 if state == "gameOver" else 100, "maxHealth": 100, "weapon": "rifle",
            "mag": 10, "magMax": 10, "machinegunAmmo": 50,
            "alive": state == "playing", "state": state, "done": state != "playing",
            "actors": [{"id": "z1", "x": 5.0, "y": 0.0, "z": -6.0, "hp": 3, "alive": True, "type": "NORMAL",
                        "scale": 1.0, "attacking": False}],
            "game": {"wave": wave, "kills": n, "zombiesThisWave": 3 if wave == 1 else 5,
                     "spawned": min(n, 3) if wave == 1 else n - 2, "waveInProgress": n != 2,
                     "healthPacks": 1, "ammoPacks": 0, "healthPacksCollected": 0, "ammoPacksCollected": 0,
                     "timers": 3, "rafLoops": 2}}


class FakeCDP:
    def __init__(self, end_at: int | None, end_state: str) -> None:
        self.sent: list[str] = []
        self.t = 1000
        self.end_at = end_at
        self.end_state = end_state

    def eval(self, expr: str) -> Any:
        self.sent.append(expr)
        if expr.startswith("__UFA.reset"):
            self.t = 1000
            return zs_raw(self.t)
        self.t += 8
        over = self.end_at is not None and self.t >= 1000 + 8 * self.end_at
        return zs_raw(self.t, self.end_state if over else "playing")


def run_zs(mod: types.ModuleType, config: dict[str, Any], env: dict[str, str], end: str = "death"):
    a = mod.ADAPTER_CLASS()
    base = {"max_steps": 3} if end == "cap" else {}
    # GAME stands in as a mock, so ``GAME / "vendor" / "ufa_hook.js"`` ``.exists()`` is truthy with no
    # file anywhere; launch then stops at the stubbed memory guard right after.
    _launch(mod, a, ZS_PATCHES, {**base, **config}, env, {"GAME": mock.MagicMock(name="GAME")})
    a._cdp = FakeCDP(None if end == "cap" else 4, "paused" if end == "paused" else "gameOver")
    obs = [a.reset(8801791)]
    acts = [Action(move=1, fire=1), Action(look=(2.5, -1.0)), Action(turn=1, next_weapon=1), Action(move=2)]
    for act in acts:
        o, _e = a.step(act)
        obs.append(o)
        if o["episode"]["done"]:
            break
    return obs, a._cdp.sent, a.capabilities()


RUNS = {KF: [("death", "lost", lambda m, c, e: run_kf(m, c, e, "death")),
             ("open", None, lambda m, c, e: run_kf(m, c, e, "open"))],
        ZS: [("death", "lost", lambda m, c, e: run_zs(m, c, e, "death")),
             ("cap", "unknown", lambda m, c, e: run_zs(m, c, e, "cap")),
             ("paused", "unknown", lambda m, c, e: run_zs(m, c, e, "paused"))]}


def _new_claims(caps: dict[str, Any]) -> list[str]:
    return sorted(k for k in caps["obs"] if k.startswith(NEW_CLAIM_PREFIXES))


class C14Diff(unittest.TestCase):
    def _mods(self, game):
        old = _load_old(game)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(game)

    def test_off_byte_equal_on_valid_and_equal_after_strip(self):
        for game, runs in RUNS.items():
            old, new = self._mods(game)
            for end, want, run in runs:
                o_ref, s_ref, c_ref = run(old, {}, {})
                for label, cfg, env in OLD_SWITCHES:
                    with self.subTest(game=game, end=end, switch=label):
                        o_old, s_old, c_old = run(old, cfg, env)
                        o_new, s_new, c_new = run(new, cfg, env)
                        self.assertEqual(j(o_old), j(o_new))
                        self.assertEqual(j(s_old), j(s_new))
                        self.assertEqual(j(c_old), j(c_new))
                        self.assertNotIn("contract", c_new)
                        self.assertEqual(_new_claims(c_new), [])
                        self.assertTrue(all("outcome" not in o["episode"] and "objective" not in o["extra"]
                                            and "move_state" not in o["extra"] for o in o_new))
                for label, cfg, env in C14_SWITCHES:
                    with self.subTest(game=game, end=end, switch=label):
                        o_on, s_on, c_on = run(new, cfg, env)
                        self.assertEqual(c_on.get("contract"), "1.4")
                        self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                        self.assertEqual(validate_capabilities_1_4(c_on), [])
                        self.assertEqual(j(s_ref), j(s_on))                      # Python only
                        self.assertEqual(j(o_ref), j([strip_1_4(o, c_on) for o in o_on]))
                        v = EpisodeValidator14(c_on)
                        for o in o_on:
                            self.assertEqual(v(o), [])
                        self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                        self.assertEqual(o_on[-1]["episode"]["done"], want is not None)
                        self.assertEqual(o_on[-1]["episode"]["outcome"], want)

    def test_claims(self):
        _o, _s, c = run_kf(_load_new(KF), {"adapter_fixes": ["contract_1_4"]}, {})
        self.assertEqual(_new_claims(c), ["episode.outcome", "extra.move_state", "extra.objective"])
        _o, _s, c = run_zs(_load_new(ZS), {"adapter_fixes": ["contract_1_4"]}, {})
        self.assertEqual(_new_claims(c), ["episode.outcome", "extra.objective"])

    def test_kf_values_are_the_games_own(self):
        o, _s, _c = run_kf(_load_new(KF), {}, {"UFA_ADAPTER_FIXES": "contract_1_4"})
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o],
                         [True, False, True, True, False, True])
        self.assertTrue(all(x["extra"]["move_state"]["wall_contact"] is None
                            and x["extra"]["move_state"]["on_ladder"] is None for x in o))
        lv = [x["extra"]["objective"][0] for x in o]
        sc = [x["extra"]["objective"][1] for x in o]
        self.assertEqual([r["count"] for r in lv], [1, 1, 2, 2, 2, 2])
        self.assertEqual([r["count"] for r in sc], [0, 15, 30, 45, 60, 75])
        self.assertEqual([r["combo"] for r in sc], [1, 1, 2, 2, 3, 3])
        self.assertTrue(all(r["goal"] is None and r["progress"] is None and r["timer_s"] is None
                            and r["kind"] == "other" for r in lv + sc))
        self.assertNotIn("streak", o[-1]["extra"])

    def test_zs_values_are_the_games_own(self):
        o, _s, _c = run_zs(_load_new(ZS), {"adapter_fixes": ["contract_1_4"]}, {}, "death")
        rows = [x["extra"]["objective"][0] for x in o]
        self.assertEqual([r["count"] for r in rows], [1, 1, 2, 2, 2])
        self.assertEqual([r["state"] for r in rows],
                         ["in_progress", "in_progress", "between_waves", "in_progress", "in_progress"])
        self.assertEqual([r["zombies_this_wave"] for r in rows], [3, 3, 5, 5, 5])
        self.assertEqual([r["zombies_spawned"] for r in rows], [0, 1, 0, 1, 2])
        self.assertTrue(all(r["goal"] is None and r["timer_s"] is None and r["kind"] == "wave" for r in rows))
        self.assertNotIn("move_state", o[-1]["extra"])

    def test_kf_lost_needs_the_games_death(self):
        from ufa.adapters.keep_firing_3d import c14
        obs = {"extra": {}, "episode": {"done": True, "reason": "death"}}
        raw = kf_raw(40, done=True)
        self.assertEqual(c14.post_obs(raw, copy.deepcopy(obs))["episode"]["outcome"], "lost")
        raw["reason"] = "other"
        self.assertEqual(c14.post_obs(raw, copy.deepcopy(obs))["episode"]["outcome"], "unknown")


if __name__ == "__main__":
    unittest.main()
