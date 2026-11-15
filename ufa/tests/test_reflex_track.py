"""Track mode (ufa/reflex/track.py): the network chooses the lead and owns the trigger, through the
REAL human-like layer 1.1. Trained only on the stand in here, never on a game."""
from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from ufa.contract import Action
from ufa.reflex import track as T
from ufa.reflex.aim_v2 import make_layer
from ufa.reflex.debounce import DEBOUNCE, KeyDebounce
from ufa.reflex.standin import StandIn


def obs_with(perceived, actors=None, yaw=0.0):
    return {"game_time_s": 0.0, "self": {"pos": [0.0, 0.0, 0.0], "yaw_deg": yaw, "pitch_deg": 0.0, "alive": True,
                                         "weapon": "gun", "ammo_mag": 5},
            "actors": actors if actors is not None else perceived, "perceived": perceived, "events": [],
            "extra": {}}


ENEMY = {"id": 7, "pos": [10.0, 1.0, 0.0], "alive": True, "hostile": True, "los": True}
CAPS = {"look": True, "humanlike": {"eye_height": 0.0, "target_height": 0.0}}


def heads(view, yaw_bin=0, pitch_bin=0, fire=1, nw=0, ty=0, tp=0):
    return [0, view, yaw_bin, pitch_bin, fire, 0, 0, 0, 0, nw, ty, tp]


class TestTrackAction(unittest.TestCase):
    def test_track_offsets_from_the_bearing(self):
        ta = T.TrackAction(CAPS, sigma_deg=0.0)
        a = ta(heads(T.VIEW_TRACK, ty=T.TRACK_YAW_BINS.index(3.0)), obs_with([ENEMY]))
        bearing = math.degrees(math.atan2(1.0, 10.0))
        self.assertAlmostEqual(a.look[0], bearing + 3.0, places=6)
        self.assertEqual(a.aim, 0)
        self.assertEqual(a.fire, 1)

    def test_offset_grid_covers_the_rule(self):
        """Review P1-3: every lead the rule can apply (0 to LEAD_MAX_DEG) is within 0.5 deg of a yaw
        offset up to 10 deg and within 1.0 deg up to 20, both ways; pitch within 1.0 to 9."""
        from ufa.reflex.aim_v2 import LEAD_MAX_DEG
        self.assertEqual(max(T.TRACK_YAW_BINS), LEAD_MAX_DEG)
        self.assertEqual(len(T.TRACK_YAW_BINS), 31)
        for i in range(0, 2001):
            x = i / 100.0
            for sgn in (1, -1):
                err = min(abs(sgn * x - b) for b in T.TRACK_YAW_BINS)
                self.assertLessEqual(err, 0.5 + 1e-9 if x <= 10 else 1.0 + 1e-9, msg=x)
        for i in range(0, 901):
            x = i / 100.0
            self.assertLessEqual(min(abs(x - b) for b in T.TRACK_PITCH_BINS), 1.0 + 1e-9)
        ta = T.TrackAction(CAPS, sigma_deg=0.0)
        a = ta(heads(T.VIEW_TRACK, ty=T.TRACK_YAW_BINS.index(20.0)), obs_with([ENEMY]))
        self.assertAlmostEqual(a.look[0], math.degrees(math.atan2(1.0, 10.0)) + 20.0, places=6)

    def test_reads_perceived_only(self):
        ta = T.TrackAction(CAPS, sigma_deg=0.0)
        a = ta(heads(T.VIEW_TRACK, yaw_bin=T.YAW_BINS.index(3.0), ty=T.TRACK_YAW_BINS.index(5.0)),
               obs_with([], actors=[ENEMY]))
        self.assertEqual(a.look, (3.0, 0.0))              # free look of the bins, no target used
        self.assertIsNone(ta.target({"self": obs_with([])["self"], "actors": [ENEMY]}))

    def test_macro_mode_asks_the_layer(self):
        ta = T.TrackAction(CAPS)
        self.assertEqual(ta(heads(T.VIEW_MACRO), obs_with([ENEMY])).aim, 1)

    def test_click_release(self):
        ta = T.TrackAction({**CAPS, "fire_release": True}, sigma_deg=0.0)
        f = [ta(heads(T.VIEW_FREE, fire=1), obs_with([ENEMY])).fire for _ in range(4)]
        self.assertEqual(f, [1, 0, 1, 0])

    def test_no_debounce_inside(self):
        ta = T.TrackAction(CAPS)
        self.assertEqual([ta(heads(T.VIEW_FREE, nw=1), obs_with([])).next_weapon for _ in range(3)], [1, 1, 1])


class TestFeaturesAndReturn(unittest.TestCase):
    def test_dimensions_and_debounce_inputs(self):
        deb = KeyDebounce(DEBOUNCE)
        body = T.TrackBody(CAPS, deb)
        o = obs_with([ENEMY])
        self.assertEqual(body.vec(o).shape, (208,))
        deb.filter(Action(next_weapon=1), o)
        v = body.feat(o, body.action, deb)
        self.assertAlmostEqual(v[11], 1.0 / 8.0)
        self.assertEqual(len(v), T.FEATURE_DIM)

    def test_return(self):
        ev = [{"type": "hit", "source": "self", "target": 3, "detail": {"kind": "enemy"}},
              {"type": "damage_dealt", "source": "self", "target": 3, "amount": 10, "detail": {"kind": "enemy"}},
              {"type": "kill", "source": "self", "target": 3, "detail": {"kind": "enemy"}},
              {"type": "death", "source": 3, "target": "self"},
              {"type": "hit", "source": "self", "target": 4, "detail": {"friendly": True}}]
        self.assertAlmostEqual(T.event_return({"events": ev}), -0.001 + 0.2 + 0.2 + 5.0, places=9)

    def test_budget(self):
        self.assertEqual(T.budget_steps(1_000_000), 999_424)
        self.assertEqual(T.HP["rollout"], 4096)

    def test_initial_biases(self):
        b = T.initial_logit_bias()
        p = 1 / (1 + math.exp(-b[T.FIELDS.index("next_weapon")][1]))
        self.assertAlmostEqual(p, 0.02, places=6)


class TestTrainOnStandIn(unittest.TestCase):
    def _runner(self, start=0):
        layer = make_layer(StandIn(), {"humanlike_layer": "1.1"}, aim_seed=3, strict=True)
        layer.launch(3)
        deb = KeyDebounce(DEBOUNCE)
        body = T.TrackBody(layer.capabilities(), deb, 1.0, 1.0)
        return T.Runner(layer, body, deb, lambda k: 399200 * 10 + k, start_episode=start)

    def test_train_resume_and_stop(self):
        with tempfile.TemporaryDirectory() as td:
            ck = Path(td) / "resume.pt"
            st = T.train(self._runner(), 4242, 4096, ck, log=lambda s: None)
            self.assertEqual(st["steps"], 4096)
            self.assertTrue(ck.exists())
            # resume to a larger budget continues from 4,096
            st2 = T.train(self._runner(st["next_episode"]), 4242, 8192, ck, log=lambda s: None)
            self.assertEqual(st2["steps"], 8192)
            self.assertEqual(st2["updates"], 2)
            # a stop request at a rollout boundary saves and raises
            with self.assertRaises(T.StopRequested):
                T.train(self._runner(st2["next_episode"]), 4242, 16384, ck, log=lambda s: None,
                        should_stop=lambda: "STOP file")
            self.assertEqual(torch.load(ck, weights_only=False)["steps"], 8192)
            net, s = T.load_net(ck)
            un, _ = T.load_net(ck, untrained=True)
            self.assertFalse(all(torch.equal(a, b) for a, b in zip(net.state_dict().values(), un.state_dict().values())))
            torch.manual_seed(4242)
            fresh = T.Net(208, T.SIZES, T.initial_logit_bias())
            for k, v in fresh.state_dict().items():
                self.assertTrue(torch.equal(v, un.state_dict()[k]), msg=k)

    def test_refuses_another_run(self):
        with tempfile.TemporaryDirectory() as td:
            ck = Path(td) / "resume.pt"
            T.train(self._runner(), 4242, 4096, ck, log=lambda s: None)
            with self.assertRaises(ValueError):
                T.train(self._runner(), 999, 8192, ck, log=lambda s: None)

    def test_sample_is_deterministic(self):
        net = T.Net(208, T.SIZES, T.initial_logit_bias())
        x = np.zeros(208, np.float32)
        a = T.sample(net, x, np.random.default_rng(1))
        b = T.sample(net, x, np.random.default_rng(1))
        self.assertEqual(a, b)


class TestRuleAim(unittest.TestCase):
    def test_override_when_perceived(self):
        from ufa.reflex.bodies import TrackPolicy
        from ufa.tests.test_reflex_debounce import tiny_ckpt
        with tempfile.TemporaryDirectory() as td:
            ck = tiny_ckpt(Path(td) / "r.pt")
            caps = {**CAPS, "units": "m"}
            deb = KeyDebounce(DEBOUNCE)
            p = TrackPolicy(ck, caps, deb, rule_aim=True)
            p.reset(3)
            a = p(obs_with([ENEMY]))
            self.assertEqual((a.aim, a.turn, a.pitch, a.look, a.fire), (1, 0, 0, None, 0))
            b = p(obs_with([]))
            self.assertIsNone(b.look if b.aim == 1 and b.look is not None else None)   # no override without a target
            self.assertNotIn("rule_aim", p.info)


if __name__ == "__main__":
    unittest.main()
