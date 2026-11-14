"""Instrument check (c), 2026-11-15: can the random body be degenerate?

Constructed observations only. The random arm is ``ufa.coach.coach.RandomBody``: every
discrete field drawn uniformly and independently on every step, no hold. These tests pin
the rates that follow from that, what the aim macro does to the random body through the
real layer, and the one adapter (openfire) whose action mapping drops most of the random
body's verbs. Per adapter consequences (which field does what in which game) are in the
INSTRUMENT-CHECKS-2026-11-15.md table, from each adapter's capabilities and notes.
"""
from __future__ import annotations

import math
import unittest

from ufa.coach.coach import RandomBody
from ufa.coach.rounds.games import MEASURED
from ufa.contract import ACTION_FIELDS, Action
from ufa.registry import load_adapter_class

from ufa.tests.test_instrument_bearing import ADAPTERS, caps_of, make_layer, perceive, scene

N = 40000


def draws(seed: int = 7, n: int = N) -> list[Action]:
    body = RandomBody(None, seed=seed)
    return [body(None) for _ in range(n)]


class RandomRates(unittest.TestCase):
    def test_every_field_uniform_and_independent_per_step(self):
        acts = draws()
        for f, k in ACTION_FIELDS.items():
            for v in range(k):
                share = sum(1 for a in acts if getattr(a, f) == v) / N
                self.assertAlmostEqual(share, 1.0 / k, delta=0.012, msg=(f, v))

    def test_no_hold(self):
        # lag one agreement equals chance for every field: the body never holds an input
        acts = draws()
        for f, k in ACTION_FIELDS.items():
            same = sum(1 for a, b in zip(acts, acts[1:]) if getattr(a, f) == getattr(b, f)) / (N - 1)
            self.assertAlmostEqual(same, 1.0 / k, delta=0.012, msg=f)

    def test_edge_style_fields_pressed_every_other_step(self):
        # jump, reload, use and next_weapon are presses: half of all steps press each one,
        # so a game that switches weapon on next_weapon switches about 3.75 times a second.
        acts = draws()
        for f in ("jump", "reload", "use", "next_weapon"):
            self.assertAlmostEqual(sum(getattr(a, f) for a in acts) / N, 0.5, delta=0.01, msg=f)

    def test_crouch_state_flips_on_half_of_steps(self):
        acts = draws()
        flips = sum(1 for a, b in zip(acts, acts[1:]) if a.crouch != b.crouch) / (N - 1)
        self.assertAlmostEqual(flips, 0.5, delta=0.01)

    def test_fire_rising_edges_quarter_of_steps(self):
        # In a hook that presses on the 0 to 1 edge (the 15 trigger games and the edge hooks),
        # the random body presses on a quarter of all steps without any release rule.
        acts = draws()
        edges = sum(1 for a, b in zip(acts, acts[1:]) if a.fire == 0 and b.fire == 1) / (N - 1)
        self.assertAlmostEqual(edges, 0.25, delta=0.01)

    def test_net_displacement_is_a_random_walk(self):
        # move relative to a view that itself random-walks: about sqrt(0.8 n) strides
        acts = draws(n=1000)
        x = y = 0.0
        yaw = 0.0
        turn = {0: 0.0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5}
        for a in acts:
            yaw += turn[a.turn]
            mv = {0: None, 1: 0.0, 2: 180.0, 3: 90.0, 4: -90.0}[a.move]
            if mv is not None:
                x += math.cos(math.radians(yaw + mv))
                y += math.sin(math.radians(yaw + mv))
        self.assertLess(math.hypot(x, y), 120.0)     # a held forward walk would give 1,000


class RandomThroughTheLayer(unittest.TestCase):
    def test_aim_takes_over_half_of_random_steps_with_a_target(self):
        # With a perceived enemy on the view, aim=1 steps fire (macro) and aim=0 steps fire on
        # a coin: about 0.75 of contact steps carry the trigger. Off target by more than 3 deg:
        # about 0.25. The random body is therefore not a body that ignores enemies.
        for g in ("openarena", "arena", "rind", "cube_2_sauerbraten"):
            layer, caps = make_layer(g)
            body = RandomBody(None, seed=3)
            on = perceive(layer, scene(layer, caps, yaw0=10.0, bearing=10.0, on_target=True))
            fires_on = 0
            for _ in range(4000):
                layer._last_obs = on
                fires_on += layer.resolve_action(body(on)).fire
            off = perceive(layer, scene(layer, caps, yaw0=0.0, bearing=20.0))
            fires_off = 0
            for _ in range(4000):
                layer._last_obs = off
                fires_off += layer.resolve_action(body(off)).fire
            self.assertAlmostEqual(fires_on / 4000, 0.75, delta=0.03, msg=g)
            self.assertAlmostEqual(fires_off / 4000, 0.25, delta=0.03, msg=g)

    def test_aim_discards_random_turn_and_pitch_on_target_steps(self):
        layer, caps = make_layer("openarena")
        o = perceive(layer, scene(layer, caps, yaw0=0.0, bearing=20.0))
        a = layer.resolve_action(Action(aim=1, turn=4, pitch=2))
        self.assertEqual((a.turn, a.pitch), (0, 0))
        self.assertGreater(a.look[0], 0.0)


class OpenfireVerbs(unittest.TestCase):
    def test_verbs_only_on_idle_core_steps(self):
        of = load_adapter_class(str(ADAPTERS / "openfire" / "adapter.py"))()
        body = RandomBody(None, seed=11)
        n = 20000
        verb = 0
        pitch_applied = 0
        for _ in range(n):
            a = body(None)
            i = of.map_action(a)
            if i >= 50:
                verb += 1
                pitch_applied += i in (50, 51)
            # keep the adapter's crouch latch in step with what the step would do
            if i == 52:
                of._latch = not of._latch
        # a verb is sent only when move, turn and fire are all 0: 1/5 * 1/5 * 1/2 = 1/50
        self.assertAlmostEqual(verb / n, 0.02, delta=0.004)
        self.assertLess(pitch_applied / n, 0.02)

    def test_macro_pitch_is_dropped_when_moving_or_firing(self):
        of = load_adapter_class(str(ADAPTERS / "openfire" / "adapter.py"))()
        self.assertEqual(of.map_action(Action(move=1, pitch=1, fire=1)), 11)     # pitch lost
        self.assertEqual(of.map_action(Action(turn=1, pitch=1)), 2)              # pitch lost
        self.assertEqual(of.map_action(Action(pitch=1)), 50)


class SupportedFields(unittest.TestCase):
    def test_every_measured_adapter_supports_move_turn_fire(self):
        for g in MEASURED:
            acts = caps_of(g).get("actions") or {}
            for f in ("move", "turn", "fire"):
                self.assertTrue(acts.get(f), (g, f))

    def test_adapters_without_pitch(self):
        no_pitch = sorted(g for g in MEASURED if not (caps_of(g).get("actions") or {}).get("pitch"))
        self.assertEqual(no_pitch, ["bserene_alifegames"])


if __name__ == "__main__":
    unittest.main()
