"""Tests for the human-like layer version 1.1 (ufa/humanlike_v1_1.py): the fire_release
wiring fix, explicit version selection, and proof that version 1.0 is unchanged.

Run: python -m unittest ufa.tests.test_humanlike_v1_1   (standard library only)
"""
from __future__ import annotations

import hashlib
import json
import random
import unittest
from pathlib import Path

from ufa.contract import TURN_LEFT_SLOW, Action
from ufa.humanlike import HumanLikeLayer
from ufa.humanlike_v1_1 import (DEFAULT_VERSION, HumanLikeLayerV1_1, LAYERS, layer_class,
                                make_layer, version_from_config)
from ufa.tests.test_aim import FrameAdapter, actor, obs_with

UFA = Path(__file__).resolve().parents[1]
#: the hashes recorded in every census-2026-11-10 plan.json and census.json
PINNED = {"humanlike.py": "2fd97117df9058139a2d8d1765302f349e51ef2bbefb682defc99d85a3bd96c5",
          "aim.py": "4db29cf7e8b6b8580742976fd40a839711dfbbc752346033283e2e3a86ed4390"}


class ReleaseAdapter(FrameAdapter):
    """A scripted adapter that may declare caps["fire_release"]."""

    def __init__(self, frames, *, fire_release=None, look=True):
        super().__init__(frames, look=look)
        self.fire_release = fire_release

    def capabilities(self):
        c = super().capabilities()
        if self.fire_release is not None:
            c["fire_release"] = self.fire_release
        return c


def on_target(n=12, **kw):
    """n frames with one enemy 1.7 deg off the view, inside the 3.0 deg tolerance."""
    return [obs_with([actor(7, (10, 0.3, 0))], **kw)] * n


def run(layer_cls, adapter, actions):
    hl = layer_cls(adapter, aim_kw={"sigma_deg": 0.0})
    hl.launch(1)
    hl.reset(1)
    for a in actions:
        hl.step(a)
    return hl, [a.fire for a in adapter.sent]


def edges(fires):
    """(presses, releases), the 0 to 1 and 1 to 0 changes, from a released trigger."""
    prev, press, rel = 0, 0, 0
    for f in fires:
        press += int(bool(f) and not prev)
        rel += int(bool(prev) and not f)
        prev = f
    return press, rel


class FireReleaseFixTests(unittest.TestCase):
    AIM = [Action(aim=1)] * 10

    def test_v1_1_clicks_when_adapter_declares_fire_release(self) -> None:
        hl, fires = run(HumanLikeLayerV1_1, ReleaseAdapter(on_target(), fire_release=True), self.AIM)
        self.assertTrue(hl.macro.fire_release)
        # perceived from the step 2 obs (delay 2), then press, release, press, release ...
        self.assertEqual(fires, [0, 0, 1, 0, 1, 0, 1, 0, 1, 0])
        self.assertFalse(any(a and b for a, b in zip(fires, fires[1:])))   # never two in a row
        self.assertEqual(edges(fires), (4, 4))      # every press is followed by a release
        self.assertEqual(hl.macro.counters["aim_click_release"], 4)
        caps = hl.capabilities()["humanlike_layer"]
        self.assertEqual(caps["version"], "1.1")
        self.assertTrue(caps["aim_macro"]["fire_release"])

    def test_v1_0_holds_the_trigger_the_documented_fault(self) -> None:
        hl, fires = run(HumanLikeLayer, ReleaseAdapter(on_target(), fire_release=True), self.AIM)
        self.assertFalse(hl.macro.fire_release)     # the flag never reaches the macro in 1.0
        self.assertEqual(fires, [0, 0] + [1] * 8)   # one press, held, so one shot on a semi gun
        self.assertEqual(edges(fires), (1, 0))
        self.assertNotIn("version", hl.capabilities()["humanlike_layer"])

    def test_v1_1_without_the_flag_holds_exactly_as_v1_0(self) -> None:
        for flag in (None, False):
            with self.subTest(flag=flag):
                _, f0 = run(HumanLikeLayer, ReleaseAdapter(on_target(), fire_release=flag), self.AIM)
                _, f1 = run(HumanLikeLayerV1_1, ReleaseAdapter(on_target(), fire_release=flag), self.AIM)
                self.assertEqual(f0, f1)
                self.assertEqual(f0, [0, 0] + [1] * 8)

    def test_per_step_extra_flag_wins_in_both_versions(self) -> None:
        # extra.fire_needs_release is read from the observation, so 1.0 already honoured it
        for flag, want in ((True, [0, 0, 1, 0, 1, 0, 1, 0, 1, 0]), (False, [0, 0] + [1] * 8)):
            frames = [json.loads(json.dumps(f)) for f in on_target()]
            for f in frames:
                f["extra"]["fire_needs_release"] = flag
            for cls in (HumanLikeLayer, HumanLikeLayerV1_1):
                with self.subTest(flag=flag, cls=cls.__name__):
                    # the caps flag says the opposite, and the per step flag must win
                    _, fires = run(cls, ReleaseAdapter(frames, fire_release=not flag), self.AIM)
                    self.assertEqual(fires, want)

    def test_release_also_holds_without_look_support(self) -> None:
        _, fires = run(HumanLikeLayerV1_1, ReleaseAdapter(on_target(), fire_release=True, look=False),
                       self.AIM)
        self.assertEqual(fires, [0, 0, 1, 0, 1, 0, 1, 0, 1, 0])

    def test_reset_clears_the_click_state(self) -> None:
        fa = ReleaseAdapter(on_target(), fire_release=True)
        hl = HumanLikeLayerV1_1(fa, aim_kw={"sigma_deg": 0.0})
        hl.launch(1)
        hl.reset(1)
        for _ in range(3):
            hl.step(Action(aim=1))
        self.assertEqual(fa.sent[-1].fire, 1)       # the last delivered step pressed
        hl.reset(2)
        for _ in range(3):
            hl.step(Action(aim=1))
        self.assertEqual([a.fire for a in fa.sent[3:]], [0, 0, 1])   # a fresh press after reset


class OldLayerUnchangedTests(unittest.TestCase):
    def test_pinned_files_are_byte_identical(self) -> None:
        for name, want in PINNED.items():
            with self.subTest(file=name):
                self.assertEqual(hashlib.sha256((UFA / name).read_bytes()).hexdigest(), want)

    def test_default_selection_is_the_pinned_class_itself(self) -> None:
        self.assertEqual(DEFAULT_VERSION, "1.0")
        self.assertIs(layer_class(), HumanLikeLayer)
        self.assertIs(LAYERS["1.0"], HumanLikeLayer)
        self.assertEqual(version_from_config(None), "1.0")
        self.assertEqual(version_from_config({}), "1.0")
        self.assertEqual(version_from_config({"other": 1}), "1.0")
        self.assertIs(type(make_layer(FrameAdapter(on_target()))), HumanLikeLayer)
        self.assertIs(type(make_layer(FrameAdapter(on_target()), {"humanlike_layer": "1.1"})),
                      HumanLikeLayerV1_1)
        for bad in ("1.2", "", "v1.1", 1.1):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                version_from_config({"humanlike_layer": bad})
        with self.assertRaises(ValueError):
            layer_class("2.0")

    def test_random_action_streams_identical_when_flag_absent(self) -> None:
        """On an adapter without fire_release, 1.1 delivers exactly what 1.0 delivers, with the
        same counters, over random streams of aim, turn, look and fire actions."""
        rng = random.Random(20261114)
        for trial in range(20):
            frames = []
            for _ in range(30):
                acts = [actor(i, (rng.uniform(-20, 20), rng.uniform(-20, 20), 0.0),
                              los=rng.random() < 0.8) for i in range(rng.randint(0, 3))]
                frames.append(obs_with(acts, yaw=rng.uniform(-180, 180)))
            actions = []
            for _ in range(60):
                k = rng.random()
                if k < 0.4:
                    actions.append(Action(aim=1))
                elif k < 0.6:
                    actions.append(Action(turn=rng.randint(0, 4), fire=rng.randint(0, 1)))
                elif k < 0.8:
                    actions.append(Action(look=(rng.uniform(-90, 90), rng.uniform(-30, 30))))
                else:
                    actions.append(Action(move=rng.randint(0, 4), fire=1, turn=TURN_LEFT_SLOW))
            out = []
            for cls in (HumanLikeLayer, HumanLikeLayerV1_1):
                fa = ReleaseAdapter(frames)
                hl = cls(fa, aim_seed=trial)
                hl.launch(trial)
                hl.reset(trial)
                for a in actions:
                    hl.step(a)
                caps = hl.capabilities()["humanlike_layer"]
                caps.pop("version", None)
                caps["aim_macro"].pop("fire_release", None)
                out.append(([a.to_dict() for a in fa.sent], dict(hl.counters),
                            dict(hl.macro.counters), caps))
            with self.subTest(trial=trial):
                self.assertEqual(out[0], out[1])


if __name__ == "__main__":
    unittest.main()
