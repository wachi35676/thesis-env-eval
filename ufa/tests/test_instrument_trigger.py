"""Instrument check (d), 2026-11-15: click to fire against hold to fire, and what the
layer's trigger handling does to each.

Constructed observations only. The macro presses only when the start-of-step view is within
3 deg of the target (contract 1.2). Its click rule (never two fire steps in a row) comes from
``extra.fire_needs_release`` when the observation carries a bool, otherwise from
``AimMacro.fire_release``, which layer 1.0 never sets from the capabilities and layer 1.1 does.
"""
from __future__ import annotations

import unittest

from ufa.coach.rounds.games import MEASURED, TRIGGER15
from ufa.contract import Action
from ufa.humanlike import HumanLikeLayer
from ufa.humanlike_v1_1 import HumanLikeLayerV1_1

from ufa.tests.test_instrument_bearing import caps_of, make_layer, perceive, scene


def held_run(game: str, cls, n: int = 6, flag=None, aim_pattern=None) -> list[int]:
    layer, caps = make_layer(game, cls)
    o = perceive(layer, scene(layer, caps, yaw0=15.0, bearing=15.0, on_target=True))
    if flag is not None:
        o["extra"]["fire_needs_release"] = flag
    out = []
    for i in range(n):
        layer._last_obs = o
        aim = 1 if aim_pattern is None else aim_pattern[i]
        out.append(layer.resolve_action(Action(aim=aim)).fire)
    return out


class CapsDeclarations(unittest.TestCase):
    def test_the_fifteen_declare_fire_release(self):
        declared = sorted(g for g in MEASURED if caps_of(g).get("fire_release"))
        self.assertEqual(declared, sorted(TRIGGER15))


class LayerVersions(unittest.TestCase):
    def test_layer_1_0_holds_in_every_trigger_game(self):
        for g in TRIGGER15:
            self.assertEqual(held_run(g, HumanLikeLayer), [1] * 6, g)

    def test_layer_1_1_clicks_in_every_trigger_game(self):
        for g in TRIGGER15:
            self.assertEqual(held_run(g, HumanLikeLayerV1_1), [1, 0, 1, 0, 1, 0], g)

    def test_layer_1_1_holds_in_the_other_44(self):
        for g in MEASURED:
            if g in TRIGGER15:
                continue
            self.assertEqual(held_run(g, HumanLikeLayerV1_1), [1] * 6, g)

    def test_per_step_flag_wins_over_caps_in_both_versions(self):
        for g in ("operation_ironhold", "xo_beta", "red_planet_rampage", "openarena"):
            for cls in (HumanLikeLayer, HumanLikeLayerV1_1):
                self.assertEqual(held_run(g, cls, flag=True), [1, 0, 1, 0, 1, 0], (g, cls.__name__))
                self.assertEqual(held_run(g, cls, flag=False), [1] * 6, (g, cls.__name__))

    def test_ceiling_of_the_fire_share_under_click(self):
        # line 1 counts trigger steps over contact steps: a click game caps it at 0.5 even when
        # the view is on the target every step; a hold game at 1.0
        self.assertEqual(sum(held_run("rind", HumanLikeLayerV1_1, n=100)) / 100, 0.5)
        self.assertEqual(sum(held_run("openarena", HumanLikeLayerV1_1, n=100)) / 100, 1.0)


class ClickMemory(unittest.TestCase):
    def test_click_memory_survives_steps_without_aim(self):
        # _fired_last is updated only on steps where the macro had a target. A fire step, then
        # two steps without aim (the trigger really was released in the game), then an aim
        # step on target: the macro still withholds that first press.
        got = held_run("rind", HumanLikeLayerV1_1, n=4, aim_pattern=[1, 0, 0, 1])
        self.assertEqual(got, [1, 0, 0, 0])

    def test_click_memory_survives_a_lost_target(self):
        layer, caps = make_layer("rind", HumanLikeLayerV1_1)
        on = perceive(layer, scene(layer, caps, yaw0=15.0, bearing=15.0, on_target=True))
        layer._last_obs = on
        self.assertEqual(layer.resolve_action(Action(aim=1)).fire, 1)
        lost = dict(on)
        lost["perceived"] = []
        for _ in range(3):
            layer._last_obs = lost
            layer.resolve_action(Action(aim=1))
        layer._last_obs = on
        self.assertEqual(layer.resolve_action(Action(aim=1)).fire, 0)

    def test_click_memory_is_reset_by_episode_reset(self):
        layer, caps = make_layer("rind", HumanLikeLayerV1_1)
        layer.macro._fired_last = True
        layer.macro.reset(5)
        self.assertFalse(layer.macro._fired_last)


class PolicyFireBit(unittest.TestCase):
    def test_policy_fire_passes_unchanged_without_aim(self):
        # the random body's own fire bit (aim 0 steps) is never touched by the click rule
        for cls in (HumanLikeLayer, HumanLikeLayerV1_1):
            got = held_run("rind", cls, n=4, aim_pattern=[0, 0, 0, 0])
            self.assertEqual(got, [0, 0, 0, 0])
            layer, caps = make_layer("rind", cls)
            perceive(layer, scene(layer, caps, yaw0=15.0, bearing=15.0, on_target=True))
            seq = [layer.resolve_action(Action(fire=1)).fire for _ in range(4)]
            self.assertEqual(seq, [1, 1, 1, 1])


if __name__ == "__main__":
    unittest.main()
