"""Tests for contract 1.1 and 1.2: continuous look, the aim field, the aim macro, the layer's
look cap, target_height, the start-of-step trigger rule (1.2), the smoke look and aim
probes, and the replay check.

Run: python -m unittest discover -s ufa/tests -t .   (standard library only, except
the UfaEnv test, which is skipped without gymnasium)
"""
from __future__ import annotations

import json
import math
import random
import unittest

from ufa.aim import (AIM_FIRE_TOL_DEG, AIM_MAX_TURN_DEG_S, AIM_SIGMA_DEG, ActionResolver, AimMacro,
                     cap_look, deliver, look_to_discrete, perceivable_targets)
from ufa.base import make_capabilities, validate_capabilities
from ufa.contract import (ACTION_FIELDS, N_ACTIONS, STEP_S, TURN_LEFT_FAST, TURN_LEFT_SLOW, TURN_NONE,
                          Action, empty_obs)
from ufa.humanlike import HumanLikeLayer
from ufa.adapters._dummy.adapter import DummyAdapter
from ufa.adapters._dummy import game as dummy_game

CAP = AIM_MAX_TURN_DEG_S * STEP_S          # 53.33 deg per step
INPROC = {"transport": "inproc"}


def obs_with(actors, *, pos=(0.0, 0.0, 0.0), yaw=0.0, pitch=0.0, perceived="absent", eye_now=None):
    o = empty_obs()
    o["self"].update(pos=list(pos), yaw_deg=yaw, pitch_deg=pitch, fov_deg=90.0, hp=100.0)
    o["actors"] = [dict(a) for a in actors]
    if perceived != "absent":
        o["perceived"] = [dict(a) for a in perceived]
    if eye_now is not None:
        o["extra"]["eye_height_now"] = eye_now
    return o


def actor(aid, pos, *, los=True, alive=True, hostile=True):
    return {"id": aid, "kind": "bot", "team": 2, "pos": list(pos), "hp": 50.0,
            "alive": alive, "hostile": hostile, "los": los}


class ContractLookTests(unittest.TestCase):
    def test_n_actions_and_aim_field(self) -> None:
        self.assertEqual(N_ACTIONS, 9600)
        self.assertEqual(list(ACTION_FIELDS)[-1], "aim")
        self.assertEqual(Action(aim=1).encode(), 1)                  # least significant field
        self.assertEqual(Action.decode(1), Action(aim=1))

    def test_look_validation(self) -> None:
        a = Action(look=(5, -2))
        self.assertEqual(a.look, (5.0, -2.0))
        for bad in ({"look": (5.0, 0.0), "turn": 1}, {"look": (5.0, 0.0), "pitch": 2},
                    {"look": (1.0,)}, {"look": "ab"}, {"look": (math.inf, 0.0)},
                    {"look": (400.0, 0.0)}):
            with self.assertRaises(ValueError, msg=bad):
                Action(**bad)

    def test_look_outside_encoding_and_dict_shape(self) -> None:
        a = Action(move=1, fire=1, look=(3.0, 1.0))
        self.assertEqual(a.encode(), Action(move=1, fire=1).encode())
        self.assertIsNone(Action.decode(a.encode()).look)
        # contract 1.0 hooks keep seeing exactly the nine 1.0 keys
        self.assertEqual(set(Action(fire=1).to_dict()), set(ACTION_FIELDS) - {"aim"})
        d = Action(aim=1, look=(3.0, 1.0)).to_dict()
        self.assertEqual(d["aim"], 1)
        self.assertEqual(d["look"], [3.0, 1.0])
        self.assertEqual(Action.from_dict(json.loads(json.dumps(d))), Action(aim=1, look=(3.0, 1.0)))
        self.assertEqual(Action(look=(1.0, 0.0)).replace(fire=1).look, (1.0, 0.0))
        self.assertIsNone(Action(look=(1.0, 0.0)).replace(look=None, turn=1).look)
        self.assertFalse(Action(look=(1.0, 0.0)).is_noop())

    def test_capabilities_look_and_target_height(self) -> None:
        c = make_capabilities(tier="T1", engine="x", actions=["move"], obs={}, speed="lockstep",
                              determinism="expected", headless=True)
        self.assertFalse(c["look"])
        self.assertIsNone(c["humanlike"]["target_height"])
        self.assertTrue(c["actions"]["aim"])                         # resolved by the core
        self.assertEqual(validate_capabilities(c), [])
        d = DummyAdapter().capabilities()
        self.assertTrue(d["look"])
        self.assertEqual(d["humanlike"]["target_height"], 1.2)
        self.assertEqual(validate_capabilities(d), [])


class AimMacroTests(unittest.TestCase):
    def macro(self, **kw):
        kw.setdefault("sigma_deg", 0.0)
        kw.setdefault("eye_height", 0.0)
        kw.setdefault("target_height", 0.0)
        return AimMacro(1, **kw)

    def test_parameters_are_stage3(self) -> None:
        self.assertEqual((AIM_MAX_TURN_DEG_S, AIM_SIGMA_DEG, AIM_FIRE_TOL_DEG), (400.0, 1.0, 3.0))
        self.assertAlmostEqual(AimMacro().max_turn_deg_step, 400.0 / 7.5)

    def test_no_target_does_nothing(self) -> None:
        m = self.macro()
        a = Action(turn=TURN_LEFT_SLOW, fire=1, aim=1)
        self.assertEqual(m.resolve(a, obs_with([])), Action(turn=TURN_LEFT_SLOW, fire=1))
        self.assertEqual(m.resolve(Action(fire=1), obs_with([actor(1, (10, 0, 0))])), Action(fire=1))
        self.assertEqual(m.counters["aim_no_target"], 1)

    def test_on_target_fires_and_off_target_is_capped(self) -> None:
        m = self.macro()
        out = m.resolve(Action(aim=1, turn=TURN_LEFT_FAST), obs_with([actor(1, (10, 0.3, 0))]))
        self.assertEqual((out.aim, out.turn, out.fire), (0, TURN_NONE, 1))   # 1.7 deg at start
        self.assertAlmostEqual(out.look[0], math.degrees(math.atan2(0.3, 10)), places=6)
        far = m.resolve(Action(aim=1, fire=1), obs_with([actor(1, (0, 10, 0))]))   # 90 deg left
        self.assertAlmostEqual(far.look[0], CAP, places=6)
        self.assertAlmostEqual(math.hypot(*far.look), CAP, places=6)
        self.assertEqual(far.fire, 0)                                # 36.7 deg still to go

    # ---- trigger rule, contract 1.2 (2026-11-05): fire is decided on the observed
    # start-of-step view, not on the view after this step's turn (departs from R10 item 2)
    def test_off_target_looks_this_step_and_fires_next(self) -> None:
        m = self.macro()
        a = [actor(1, (10, 10 * math.tan(math.radians(20)), 0))]            # 20 deg left
        first = m.resolve(Action(aim=1, fire=1), obs_with(a, yaw=0.0))
        self.assertAlmostEqual(first.look[0], 20.0, places=6)              # inside the cap
        self.assertEqual(first.fire, 0)                                    # start view 20 deg off
        self.assertAlmostEqual(m.last["error_deg"], 20.0, places=3)
        self.assertAlmostEqual(m.last["post_rotation_error_deg"], 0.0, places=3)  # old rule fired
        self.assertEqual(m.last["fire_check"], "pre_rotation")
        second = m.resolve(Action(aim=1), obs_with(a, yaw=20.0))           # the view arrived
        self.assertEqual(second.fire, 1)
        self.assertAlmostEqual(second.look[0], 0.0, places=6)
        self.assertEqual(m.counters["aim_fired"], 1)

    def test_within_tolerance_fires_at_once(self) -> None:
        m = self.macro()
        a = [actor(1, (10, 10 * math.tan(math.radians(2.9)), 0))]
        out = m.resolve(Action(aim=1), obs_with(a, yaw=0.0))
        self.assertEqual(out.fire, 1)
        self.assertAlmostEqual(out.look[0], 2.9, places=6)                 # still turns onto it
        just_out = m.resolve(Action(aim=1), obs_with([actor(1, (10, 10 * math.tan(math.radians(3.1)), 0))]))
        self.assertEqual(just_out.fire, 0)

    def test_trigger_uses_true_point_not_noisy_look(self) -> None:
        # with a large aim error the look is noisy, but the trigger follows the TRUE
        # start-of-step error only
        a_on = [actor(1, (10, 0.1, 0))]                                    # 0.57 deg
        a_off = [actor(1, (10, 10 * math.tan(math.radians(10)), 0))]       # 10 deg
        m = AimMacro(3, sigma_deg=20.0, eye_height=0.0, target_height=0.0)
        self.assertTrue(all(m.resolve(Action(aim=1), obs_with(a_on)).fire == 1 for _ in range(20)))
        self.assertTrue(all(m.resolve(Action(aim=1), obs_with(a_off)).fire == 0 for _ in range(20)))

    def test_click_mode_releases_between_shots(self) -> None:
        a = [actor(1, (10, 0.2, 0))]
        m = self.macro()
        m.fire_release = True
        fires = [m.resolve(Action(aim=1), obs_with(a)).fire for _ in range(5)]
        self.assertEqual(fires, [1, 0, 1, 0, 1])
        self.assertEqual(m.counters["aim_click_release"], 2)
        # per-step flag from the adapter overrides the capability
        m2 = self.macro()
        o = obs_with(a)
        o["extra"]["fire_needs_release"] = True
        self.assertEqual([m2.resolve(Action(aim=1), o).fire for _ in range(3)], [1, 0, 1])
        o["extra"]["fire_needs_release"] = False
        self.assertEqual([m2.resolve(Action(aim=1), o).fire for _ in range(2)], [1, 1])

    def test_picks_nearest_and_respects_predicate(self) -> None:
        m = self.macro()
        acts = [actor(1, (20, 0, 0)), actor(2, (5, 5, 0)), actor(3, (2, 0, 0), los=False),
                actor(4, (3, 0, 0), hostile=False), actor(5, (1, 1, 0), alive=False)]
        m.resolve(Action(aim=1), obs_with(acts))
        self.assertEqual(m.last["target"], 2)
        self.assertEqual([a["id"] for a in perceivable_targets(obs_with(acts))], [1, 2])
        # hostile None (unknown) is a candidate
        self.assertEqual(len(perceivable_targets(obs_with([actor(9, (1, 0, 0), hostile=None)]))), 1)

    def test_uses_perceived_when_layer_active(self) -> None:
        m = self.macro()
        a = actor(1, (10, 0, 0))
        # layer active and nothing perceived yet: no lock even though actors has los
        self.assertEqual(m.resolve(Action(aim=1), obs_with([a], perceived=[])), Action())
        # a perceived entry must still pass the authoritative predicate (R12)
        stale = dict(a, los=False)
        self.assertIsNone(m.select(obs_with([a], perceived=[stale])))
        self.assertEqual(m.select(obs_with([a], perceived=[a]))["actor"]["id"], 1)

    def test_eye_follows_stance(self) -> None:
        m = self.macro(eye_height=1.6, target_height=1.2)
        a = [actor(1, (10, 0, 0))]
        stand = m.select(obs_with(a))["pitch_deg"]
        crouch = m.select(obs_with(a, eye_now=0.96))["pitch_deg"]
        self.assertAlmostEqual(stand, math.degrees(math.atan2(-0.4, 10)), places=6)
        self.assertAlmostEqual(crouch, math.degrees(math.atan2(0.24, 10)), places=6)

    def test_seeded_noise_is_deterministic(self) -> None:
        o = obs_with([actor(1, (10, 2, 1))])
        runs = []
        for seed in (5, 5, 6):
            m = AimMacro(seed, eye_height=0.0, target_height=0.0)
            runs.append([m.resolve(Action(aim=1), o).look for _ in range(20)])
        self.assertEqual(runs[0], runs[1])
        self.assertNotEqual(runs[0], runs[2])
        exact = math.degrees(math.atan2(2, 10))
        errs = [lk[0] - exact for lk in runs[0]]
        self.assertTrue(0.2 < (sum(e * e for e in errs) / len(errs)) ** 0.5 < 2.5)   # sigma 1 deg

    def test_discrete_fallback_without_look(self) -> None:
        m = self.macro(look_supported=False)
        out = m.resolve(Action(aim=1), obs_with([actor(1, (10, 10 * math.tan(math.radians(40)), 0))]))
        self.assertIsNone(out.look)
        self.assertEqual((out.turn, out.fire), (TURN_LEFT_FAST, 0))      # 27.5 of 40 deg
        near = m.resolve(Action(aim=1), obs_with([actor(1, (10, 0.2, 0))]))
        self.assertEqual((near.turn, near.fire), (TURN_NONE, 1))
        # helpers
        (cy, cp), capped = cap_look((90.0, 0.0), CAP)
        self.assertTrue(capped)
        self.assertAlmostEqual(cy, CAP, places=9)
        self.assertEqual(cp, 0.0)
        self.assertEqual(look_to_discrete(Action(look=(-8.0, -9.0))).to_dict()["turn"], 2)
        self.assertEqual(deliver(Action(aim=1, look=(1.0, 0.0)), look_supported=True), Action(look=(1.0, 0.0)))
        self.assertIsNone(deliver(Action(look=(1.0, 0.0)), look_supported=False).look)


class FrameAdapter(DummyAdapter):
    """Scripted observations; records what the layer actually sends."""

    def __init__(self, frames, look=True):
        super().__init__()
        self.frames, self.i, self.sent, self.look = frames, 0, [], look

    def launch(self, seed, config=None):
        pass

    def reset(self, seed):
        self.i = 0
        return json.loads(json.dumps(self.frames[0]))

    def step(self, action):
        self.sent.append(action)
        self.i = min(self.i + 1, len(self.frames) - 1)
        o = json.loads(json.dumps(self.frames[self.i]))
        return o, o["events"]

    def capabilities(self):
        c = super().capabilities()
        c["look"] = self.look
        c["humanlike"] = dict(c["humanlike"], eye_height=0.0, aspect=1.0, target_height=0.0)
        return c


class LayerLookTests(unittest.TestCase):
    def test_look_of_90_is_capped(self) -> None:
        fa = FrameAdapter([obs_with([])])
        hl = HumanLikeLayer(fa)
        hl.launch(1)
        hl.reset(1)
        hl.step(Action(look=(90.0, 0.0)))
        self.assertAlmostEqual(fa.sent[-1].look[0], CAP, places=6)
        self.assertEqual(hl.counters["looks_capped"], 1)
        hl.step(Action(look=(60.0, 60.0)))                        # the angular size is capped
        self.assertAlmostEqual(math.hypot(*fa.sent[-1].look), CAP, places=6)
        hl.step(Action(look=(10.0, 0.0)))
        self.assertEqual(fa.sent[-1].look, (10.0, 0.0))
        self.assertEqual(hl.counters["looks_capped"], 2)

    def test_realised_look_violation_counted(self) -> None:
        frames = [obs_with([], yaw=0.0, pitch=0.0), obs_with([], yaw=40.0, pitch=40.0)]
        hl = HumanLikeLayer(FrameAdapter(frames))
        hl.launch(1)
        hl.reset(1)
        hl.step(Action.noop())
        self.assertEqual(hl.counters["yaw_violations"], 0)        # 40 deg of yaw is legal
        self.assertEqual(hl.counters["look_violations"], 1)       # 56.6 deg of view is not

    def test_layer_resolves_aim_on_perceived_after_delay(self) -> None:
        frames = [obs_with([actor(7, (10, 0.3, 0))])] * 6               # 1.7 deg: fires at once
        fa = FrameAdapter(frames)
        hl = HumanLikeLayer(fa, aim_kw={"sigma_deg": 0.0})
        hl.launch(1)
        hl.reset(1)
        for _ in range(4):
            hl.step(Action(aim=1, turn=TURN_LEFT_SLOW))
        # visible in the reset obs (t = 0), so perceived from the step 2 obs (delay 2): the
        # actions decided on the reset and step 1 obs have no target, the next ones do
        self.assertEqual([a.look is not None for a in fa.sent], [False, False, True, True])
        self.assertEqual(fa.sent[0].turn, TURN_LEFT_SLOW)         # no target: policy turn kept
        self.assertTrue(all(a.aim == 0 for a in fa.sent))
        self.assertEqual(fa.sent[-1].fire, 1)

    def test_layer_never_sends_look_to_adapter_without_it(self) -> None:
        fa = FrameAdapter([obs_with([actor(7, (10, 8, 0))])] * 6, look=False)   # 38.7 deg left
        hl = HumanLikeLayer(fa)
        hl.launch(1)
        hl.reset(1)
        for _ in range(4):
            hl.step(Action(aim=1))
        hl.step(Action(look=(20.0, 0.0)))
        self.assertTrue(all(a.look is None for a in fa.sent))
        self.assertEqual([a.turn for a in fa.sent[:4]], [0, 0, TURN_LEFT_FAST, TURN_LEFT_FAST])
        self.assertEqual(fa.sent[4].turn, TURN_LEFT_FAST)          # nearest discrete to 20 deg

    def test_target_height_from_capabilities(self) -> None:
        hl = HumanLikeLayer(DummyAdapter())
        hl.launch(1, INPROC)
        try:
            self.assertEqual(hl.target_height, 1.2)
            self.assertEqual(hl.macro.target_height, 1.2)
            self.assertTrue(hl.macro.look_supported)
        finally:
            hl.close()

        class NoTarget(DummyAdapter):
            def capabilities(self):
                c = super().capabilities()
                c["humanlike"] = dict(c["humanlike"], target_height=None)
                return c
        hl2 = HumanLikeLayer(NoTarget())
        hl2.launch(1, INPROC)
        try:
            self.assertEqual(hl2.target_height, 1.6)               # falls back to eye height
        finally:
            hl2.close()


class DummyLookTests(unittest.TestCase):
    def test_look_is_a_rate_over_ticks(self) -> None:
        g = dummy_game.DummyGame(n_bots=0)
        g.reset(1)
        yaws = []
        orig = g._physics_tick

        def tick():
            orig()
            yaws.append(g.p["yaw"])
        g._physics_tick = tick
        o = g.step(Action(look=(40.0, -8.0)))
        steps = [round(b - a, 9) for a, b in zip([45.0] + yaws[:-1], yaws)]
        self.assertEqual(len(steps), dummy_game.TICKS_PER_STEP)
        self.assertTrue(all(abs(s - 5.0) < 1e-9 for s in steps), steps)   # 40 / 8 every tick
        self.assertAlmostEqual(o["self"]["yaw_deg"], 85.0)
        self.assertAlmostEqual(o["self"]["pitch_deg"], -8.0)

    def test_aim_kills_the_static_target(self) -> None:
        with DummyAdapter() as ad:
            ad.launch(1, {"transport": "inproc", "target": True, "bots": 0})
            res = ActionResolver(ad).configure(ad.capabilities())
            res.reset(1)
            obs = ad.reset(1)
            self.assertTrue(any(a["id"] == 200 and a["los"] for a in obs["actors"]))
            kinds = []
            for _ in range(20):
                obs, ev = ad.step(res(Action(aim=1), obs))
                kinds += [e["type"] for e in ev]
            self.assertIn("hit", kinds)
            self.assertIn("kill", kinds)


class SmokeProbeTests(unittest.TestCase):
    def test_look_and_aim_probes(self) -> None:
        from ufa.smoke import run_smoke
        rep = run_smoke(DummyAdapter, episodes=1, steps=60, det_steps=30,
                        config={"transport": "inproc", "target": True}, timeout_s=60)
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])
        self.assertEqual(rep["probes"]["look"]["status"], "pass")
        self.assertEqual(rep["probes"]["look"]["realised_yaw_deg"], [5.0, 5.0, 5.0])
        self.assertEqual(rep["probes"]["aim"]["status"], "pass")
        self.assertGreater(rep["probes"]["aim"]["steps_with_target"], 0)

    def test_adapter_without_look_never_receives_look_or_aim(self) -> None:
        from ufa.smoke import run_smoke
        got = []

        class NoLook(DummyAdapter):
            def capabilities(self):
                c = super().capabilities()
                c["look"] = False
                return c

            def step(self, action):
                got.append(action)
                return super().step(action)
        rep = run_smoke(NoLook, episodes=1, steps=80, det_steps=30,
                        config={"transport": "inproc", "target": True}, timeout_s=60)
        self.assertEqual(rep["verdict"]["status"], "PASS", rep["verdict"])
        self.assertEqual(rep["probes"]["look"]["status"], "unsupported")
        self.assertEqual(rep["probes"]["aim"]["status"], "pass")
        self.assertTrue(got)
        self.assertTrue(all(a.look is None and a.aim == 0 for a in got))


class ReplayTests(unittest.TestCase):
    def test_replay_same_hash_twice_on_dummy(self) -> None:
        from ufa.replay import run_replay
        rep = run_replay(DummyAdapter, steps=200, seeds=[1, 2],
                         config={"transport": "inproc", "target": True}, timeout_s=60)
        v = rep["verdict"]
        self.assertIs(v["deterministic_in_combat"], True, v)
        self.assertTrue(v["combat_reached"])
        self.assertGreater(rep["combat"]["hit"], 0)
        for s in ("1", "2"):
            runs = rep["seeds"][s]["runs"]
            self.assertEqual(runs["first"]["hashes"], runs["second_in_process"]["hashes"])
            self.assertEqual(runs["first"]["hashes"], runs["fresh_launch"]["hashes"])
            self.assertEqual(len(runs["first"]["hashes"]), 201)
            for c in rep["seeds"][s]["comparisons"].values():
                self.assertTrue(c["identical"])
                self.assertIsNone(c["first_divergence_step"])
        self.assertNotEqual(rep["seeds"]["1"]["runs"]["first"]["hashes"],
                            rep["seeds"]["2"]["runs"]["first"]["hashes"])

    def test_replay_reports_divergence(self) -> None:
        from ufa.replay import run_replay
        state = {"n": 0}

        class Drifting(DummyAdapter):
            def launch(self, seed, config=None):
                state["n"] += 1
                super().launch(seed, config)

            def step(self, action):
                obs, ev = super().step(action)
                if state["n"] > 1 and self._game.steps >= 50:     # only the fresh launch drifts
                    obs["self"]["hp"] = obs["self"]["hp"] - 1.0
                return obs, ev
        rep = run_replay(Drifting, steps=120, seeds=[1], config={"transport": "inproc", "target": True},
                         timeout_s=60)
        v = rep["verdict"]
        self.assertIs(v["deterministic_in_combat"], False, v)
        comps = rep["seeds"]["1"]["comparisons"]
        self.assertTrue(comps["in_process"]["identical"])
        self.assertEqual(comps["fresh_launch"]["first_divergence_step"], 50)
        self.assertEqual(comps["fresh_launch"]["diverging_fields"], ["self.hp"])

    def test_replay_no_combat(self) -> None:
        from ufa.replay import run_replay

        class Pacifist(DummyAdapter):                              # shots never land
            def step(self, action):
                obs, _ = super().step(action)
                obs["events"] = [e for e in obs["events"] if e["type"] not in ("hit", "damage_dealt", "kill")]
                return obs, obs["events"]
        rep = run_replay(Pacifist, steps=60, seeds=[3], config={"transport": "inproc", "bots": 0},
                         relaunch=False, timeout_s=60)
        self.assertEqual(rep["verdict"]["deterministic_in_combat"], "no combat reached", rep["verdict"])
        self.assertTrue(rep["verdict"]["deterministic"])


class EnvAimTests(unittest.TestCase):
    def test_env_resolves_aim(self) -> None:
        try:
            import gymnasium  # noqa: F401
        except ImportError:
            self.skipTest("gymnasium not installed")
        from ufa.env import UfaEnv
        for wrap in (False, True):
            ad = DummyAdapter()
            env = UfaEnv(HumanLikeLayer(ad) if wrap else ad,
                         config={"transport": "inproc", "target": True, "bots": 0}, max_steps=30)
            try:
                self.assertEqual(env.action_space.n, 9600)
                env.reset(seed=1)
                looks = 0
                for _ in range(8):
                    _x, _r, _t, _tr, info = env.step(Action(aim=1).encode())
                    self.assertEqual(info["action"]["aim"], 1)
                    self.assertNotIn("aim", info["applied_action"])
                    looks += "look" in info["applied_action"]
                    self.assertIn("aim", info)
                self.assertGreater(looks, 0, f"wrapped={wrap}")
            finally:
                env.close()


if __name__ == "__main__":
    unittest.main()


class TestAimHeight(unittest.TestCase):
    def test_per_actor_aim_height_wins(self):
        from ufa.aim import AimMacro
        m = AimMacro(seed=1, sigma_deg=0.0).configure(
            {"look": True, "humanlike": {"eye_height": 1.6, "target_height": 1.2}})
        self.assertEqual(m.point({"pos": [0, 0, 0]}), (0, 0, 1.2))
        self.assertEqual(m.point({"pos": [0, 0, 0], "aim_height": 0.3}), (0, 0, 0.3))
