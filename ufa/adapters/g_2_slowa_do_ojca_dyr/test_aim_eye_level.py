"""Tests for the g_2_slowa_do_ojca_dyr aim point repair of 2026-11-15 (launch key ``aim_eye_level``).

The same repair as ufa/adapters/bserene_alifegames (test_aim_eye_level.py there). This game is
held out, so NO game is launched, now or in development. Every test builds the adapter without
``launch`` and feeds its own conversion ``_to_canonical`` a hand built hook reply in the exact
shape hook/UfaHook.cs State() writes:

  self   [x, y, z, xy, lz, life, score]        xy in radians, forward = (sin xy, cos xy);
                                                lz in radians, pi/2 level, clamped 0..pi
  actors [[id, type, x, y, z, xy, life, los]]  z = floor block height + 0.5 while alive
  gifts  [[x, y, z, owner]]   events [[type, tick, source, target, amount, detail]]

Canonical yaw is 90 - deg(xy) and canonical pitch is deg(lz) - 90 (adapter.py _to_canonical).
Run: python -m unittest ufa.adapters.g_2_slowa_do_ojca_dyr.test_aim_eye_level -v
"""
from __future__ import annotations

import hashlib
import json
import math
import unittest

from ufa.aim import AIM_FIRE_TOL_DEG, AimMacro
from ufa.coach.acceptance import aim_error_deg
from ufa.contract import Action, validate_obs
from ufa.humanlike import HumanLikeLayer, in_frustum
from ufa.adapters.g_2_slowa_do_ojca_dyr import adapter as mod

#: The old sums break below this horizontal distance from a level view: atan(0.21 / d) > 3 deg.
BREAK = 0.21 / math.tan(math.radians(AIM_FIRE_TOL_DEG))      # 4.0071 units


def digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()


def golden_raw(ticks: int = 16, x: float = 3.5) -> dict:
    return {"ticks": ticks, "gtime": 0.26666672, "self": [x, -5.5, 0.5, 0.7, 1.5707964, 5, 2],
            "actors": [[1, "PlayerHunter", 5.25, -4.0, 0.5, 2.1, 2, 1],
                       [2, "PlayerThief", 10.0, 3.0, 1.5, -0.4, 1, 0],
                       [3, "PlayerThief", 7.0, 7.0, 0.31, 0.0, 0, 1]],
            "gifts": [[10.5, 10.5, 0.3, -1], [11.0, 10.0, 0.3, 2]],
            "events": [["weapon_fired", 9, 0, -1, None, None], ["hit", 9, 0, 1, 1, None]],
            "ended": False, "reason": "", "map": "data/level1.xml"}


#: (conversion of a second reply after a first, capabilities) per fix group set, computed from
#: adapter.py BEFORE this repair (sha256 5797edf8...c668). Off must stay byte identical.
GOLDEN = {(): "a26f751fa12bc590dfa16a03101a8854ab86a51a64b2320ba46a254ee3a77d58",
          ("aim_target",): "c8ed1ae14003e63efc454cddf62ecaed471b3fe9fdfcc740919154afd3699ae8",
          ("scale_estimate",): "168cac57001ce41924b2bc78b31dd8d3dcfe2290ef881b1a0d067b10cd458380"}


def golden_digest(a) -> str:
    a._to_canonical(golden_raw())
    return digest((a._to_canonical(golden_raw(24, 3.6)), a.capabilities()))


def raw_scene(dist: float, yaw_deg: float = 30.0, *, view_yaw_off: float = 0.0, view_pitch: float = 0.0,
              self_z: float = 0.5, enemy_z: float = 0.5, typ: str = "PlayerHunter", life: int = 2,
              los: int = 1, extra_actors=()) -> dict:
    """One enemy ``dist`` units (horizontal) away along canonical bearing ``yaw_deg``; the view
    looks ``view_yaw_off`` degrees left of it and ``view_pitch`` degrees up."""
    px, py = 10.5, 10.5
    t = math.radians(yaw_deg)
    view_yaw = yaw_deg + view_yaw_off
    xy = math.radians(90.0 - view_yaw)
    lz = math.radians(view_pitch + 90.0)
    actors = [[1, typ, px + dist * math.cos(t), py + dist * math.sin(t), enemy_z, 0.0, life, los]]
    actors += [list(e) for e in extra_actors]
    return {"ticks": 8, "gtime": 0.13333, "self": [px, py, self_z, xy, lz, 5, 0], "actors": actors,
            "gifts": [], "events": [], "ended": False, "reason": "", "map": "data/level1.xml"}


def adapter(eye_level: bool, groups=frozenset()):
    a = mod.ADAPTER_CLASS()
    a._eye_level = eye_level
    a._fix = frozenset(groups)
    return a


def macro(a, sigma: float = 0.0) -> AimMacro:
    return AimMacro(seed=1, sigma_deg=sigma).configure(a.capabilities())


def resolve(a, r):
    obs = a._to_canonical(r)
    m = macro(a)
    return m.resolve(Action(aim=1), obs), m


def fires(a, r) -> int:
    return resolve(a, r)[0].fire


# ===================================================================== off is the census
class OffIsUnchanged(unittest.TestCase):
    def test_default_and_explicit_off_match_pre_repair_golden(self):
        for groups, gold in GOLDEN.items():
            self.assertEqual(golden_digest(adapter(False, groups)), gold, groups)
            fresh = mod.ADAPTER_CLASS()
            fresh._fix = frozenset(groups)
            self.assertEqual(golden_digest(fresh), gold, groups)

    def test_constructor_default_is_off(self):
        self.assertIs(mod.ADAPTER_CLASS()._eye_level, False)

    def test_switch_parsing(self):
        p = mod.parse_eye_level
        self.assertFalse(p(None))
        self.assertFalse(p({}))
        self.assertFalse(p({"adapter_fixes": ["aim_target"]}))
        for v in (False, 0, "off", "false", "0", "no", ""):
            self.assertFalse(p({"aim_eye_level": v}), v)
        for v in (True, 1, "on", "true", "1", "yes", " ON "):
            self.assertTrue(p({"aim_eye_level": v}), v)
        for v in ("maybe", 2, 0.5, [True]):
            with self.assertRaises(ValueError):
                p({"aim_eye_level": v})

    def test_key_name_is_the_bserene_key(self):
        from ufa.adapters.bserene_alifegames import adapter as bs
        self.assertEqual(mod.AIM_EYE_LEVEL_KEY, bs.AIM_EYE_LEVEL_KEY)
        self.assertEqual(mod.AIM_EYE_LEVEL_KEY, "aim_eye_level")

    def test_aim_target_group_unchanged(self):
        a = adapter(False, {"aim_target"})
        self.assertEqual(a.capabilities()["humanlike"]["target_height"], 0.0)
        self.assertNotIn("aim_height", a._to_canonical(raw_scene(2.0))["actors"][0])
        self.assertNotIn("aim_eye_level", a.capabilities())


# ===================================================================== the defect, off
class TheDefect(unittest.TestCase):
    """Crosshair dead on in yaw, view level: no fire nearer than 4.007 units."""

    def test_break_distance(self):
        self.assertAlmostEqual(BREAK, 4.0071, places=3)

    def test_cut_at_4_units_from_a_level_view(self):
        a = adapter(False)
        for d in (0.3, 0.55, 0.8, 1.0, 1.5, 2.0, 3.0, 3.9, 4.0):
            self.assertEqual(fires(a, raw_scene(d)), 0, d)
        for d in (4.02, 4.5, 6.0, 10.0, 20.0):
            self.assertEqual(fires(a, raw_scene(d)), 1, d)

    def test_old_sums_need_the_view_pitched_onto_the_low_point(self):
        """Off, the view must sit at -atan(0.21/d); the coach's levelling undoes that."""
        a = adapter(False)
        d = 1.0
        on_point = -math.degrees(math.atan2(0.21, d))
        self.assertEqual(fires(a, raw_scene(d, view_pitch=on_point)), 1)
        # the view still aims at the old point of an enemy at 1.5 units
        lag = -math.degrees(math.atan2(0.21, 1.5))
        self.assertEqual(fires(a, raw_scene(d, view_pitch=lag)), 0)


# ===================================================================== the repair, on
class TheRepair(unittest.TestCase):
    QUADRANTS = (0.0, 30.0, 45.0, 90.0, 135.0, 179.0, -180.0, -135.0, -90.0, -45.0, -1.0)
    DISTS = (0.25, 0.5, 0.8, 1.0, 2.0, 3.0, 3.99, 4.0, 4.01, 4.5, 8.0, 15.0, 30.0)

    def test_fires_at_every_distance_and_bearing_from_a_level_view(self):
        a = adapter(True)
        for yaw in self.QUADRANTS:
            for d in self.DISTS:
                act, m = resolve(a, raw_scene(d, yaw))
                self.assertEqual(act.fire, 1, (yaw, d))
                self.assertLess(m.last["error_deg"], 1e-3, (yaw, d))

    def test_levels_a_pitched_view_and_waits_one_step(self):
        a = adapter(True)
        for vp in (-30.0, -10.0, -3.5, 3.5, 10.0, 30.0):
            act, m = resolve(a, raw_scene(2.0, view_pitch=vp))
            self.assertEqual(act.fire, 0, vp)                    # pitch error over 3 deg
            self.assertAlmostEqual(act.look[1], -vp, places=5)   # the look levels the view
            self.assertAlmostEqual(act.look[0], 0.0, places=5)
        for vp in (-2.5, 2.5):
            self.assertEqual(fires(a, raw_scene(2.0, view_pitch=vp)), 1, vp)

    def test_still_needs_yaw_on_target(self):
        a = adapter(True)
        for yaw in self.QUADRANTS:
            for off in (3.1, -3.1, 10.0, -10.0, 90.0, 179.0):
                act, _ = resolve(a, raw_scene(2.0, yaw, view_yaw_off=off))
                self.assertEqual(act.fire, 0, (yaw, off))
            for off in (2.9, -2.9):
                self.assertEqual(fires(a, raw_scene(2.0, yaw, view_yaw_off=off)), 1, (yaw, off))

    def test_turn_direction_in_every_quadrant(self):
        """View 20 deg left of the target: the look turns right (negative dyaw), and back."""
        a = adapter(True)
        for yaw in self.QUADRANTS:
            act, _ = resolve(a, raw_scene(3.0, yaw, view_yaw_off=20.0))
            self.assertAlmostEqual(act.look[0], -20.0, places=5, msg=yaw)
            act, _ = resolve(a, raw_scene(3.0, yaw, view_yaw_off=-20.0))
            self.assertAlmostEqual(act.look[0], 20.0, places=5, msg=yaw)

    def test_floors_of_different_height(self):
        """Blocks carry their own floor z; the eye level point follows the eye, not the floor."""
        a = adapter(True)
        for self_z, enemy_z in ((0.5, 1.5), (1.5, 0.5), (0.5, 0.0), (2.5, 0.5)):
            r = raw_scene(1.5, self_z=self_z, enemy_z=enemy_z)
            self.assertAlmostEqual(a._to_canonical(r)["actors"][0]["aim_height"], self_z - enemy_z)
            self.assertEqual(fires(a, r), 1, (self_z, enemy_z))
        # off, an enemy one unit up and 6 units away is refused too (atan(0.79 / 6) = 7.5 deg)
        self.assertEqual(fires(adapter(False), raw_scene(6.0, enemy_z=1.5)), 0)

    def test_thief_and_wounded_and_nearest_choice(self):
        a = adapter(True)
        self.assertEqual(fires(a, raw_scene(1.2, typ="PlayerThief", life=1)), 1)
        # a nearer enemy off to the side is chosen first, as before: selection is by distance
        side = [2, "PlayerThief", 10.5, 10.5 + 0.9, 0.5, 0.0, 2, 1]
        act, m = resolve(a, raw_scene(3.0, 0.0, extra_actors=[side]))
        self.assertEqual(m.last["target"], 2)
        self.assertEqual(act.fire, 0)                         # 90 deg off in yaw

    def test_dead_or_hidden_enemies_are_not_targets(self):
        a = adapter(True)
        act, m = resolve(a, raw_scene(2.0, life=0))
        self.assertIsNone(m.last.get("target"))
        self.assertEqual(act.fire, 0)
        act, m = resolve(a, raw_scene(2.0, los=0))
        self.assertIsNone(m.last.get("target"))

    def test_aim_height_on_every_enemy_contract_clean_and_caps(self):
        a = adapter(True)
        obs = a._to_canonical(golden_raw())
        for actor, z in zip(obs["actors"], (0.5, 1.5, 0.31)):
            self.assertAlmostEqual(actor["aim_height"], 0.5 - z)
        self.assertEqual(validate_obs(obs), [])
        self.assertEqual(obs["extra"]["eye_height_now"], 0.0)
        caps = a.capabilities()
        self.assertIs(caps["aim_eye_level"]["on"], True)
        self.assertEqual(caps["humanlike"]["target_height"], -0.21)   # view test point unchanged
        self.assertNotIn("adapter_fixes", caps)
        self.assertIs(caps["fire_release"], True)

    def test_only_actor_keys_and_caps_change(self):
        """On differs from off only by actors[].aim_height and caps.aim_eye_level."""
        off, on = adapter(False), adapter(True)
        o0, o1 = off._to_canonical(golden_raw()), on._to_canonical(golden_raw())
        for a in o1["actors"]:
            a.pop("aim_height")
        self.assertEqual(o0, o1)
        c1 = on.capabilities()
        c1.pop("aim_eye_level")
        self.assertEqual(off.capabilities(), c1)

    def test_with_aim_target_also_on(self):
        a = adapter(True, {"aim_target"})
        self.assertEqual(fires(a, raw_scene(0.8)), 1)
        self.assertEqual(a.capabilities()["humanlike"]["target_height"], 0.0)

    def test_acceptance_aim_row_uses_the_same_point(self):
        r = raw_scene(2.0)
        off = aim_error_deg(adapter(False)._to_canonical(r), macro(adapter(False)))
        on = aim_error_deg(adapter(True)._to_canonical(r), macro(adapter(True)))
        self.assertAlmostEqual(off, math.degrees(math.atan2(0.21, 2.0)), places=4)   # 5.99 deg
        self.assertLess(on, 1e-6)


# ===================================================================== the view test side effect
class ViewTest(unittest.TestCase):
    """target_height is unchanged, so the layer still tests the point 0.21 below pos. With the
    view level (what the repair asks for), that point leaves the 45 deg vertical frustum when the
    enemy is nearer than 0.21 / tan(22.5 deg) = 0.507 units. Recorded as a live difference."""

    def test_close_frustum_edge(self):
        edge = 0.21 / math.tan(math.radians(22.5))
        self.assertAlmostEqual(edge, 0.507, places=3)
        eye = (0.0, 0.0, 0.5)
        for d, inside in ((0.52, True), (0.6, True), (0.49, False), (0.3, False)):
            self.assertEqual(in_frustum(eye, 0.0, 0.0, 45.0, mod.ASPECT, (d, 0.0, 0.5 - 0.21)), inside, d)
        # pitched down onto the old point, as the unrepaired macro would, it stays inside
        self.assertTrue(in_frustum(eye, 0.0, -math.degrees(math.atan2(0.21, 0.3)), 45.0, mod.ASPECT,
                                   (0.3, 0.0, 0.29)))


# ===================================================================== closed loop through the layer
class FakeInner:
    """Stands in for the game: the adapter's own conversion, the hook's look arithmetic
    (xy -= dyaw, lz += dpitch, lz clamped 0..pi) and a hunter walking straight at the agent at
    the shipped 1 unit/s (Player.getSpeed, 8 ticks of 16 ms = 0.128 units per step), stopping
    at its 0.8 unit attack distance (PlayerHunter.update)."""

    name, tier, engine = "fake_g2", "T1", "fake"

    def __init__(self, eye_level: bool, start: float = 7.0, bearing: float = 40.0, yaw_off: float = 25.0):
        self.a = adapter(eye_level)
        self.start, self.bearing, self.yaw_off = start, bearing, yaw_off

    def capabilities(self):
        return self.a.capabilities()

    def launch(self, seed, config=None):
        pass

    def _raw(self):
        r = raw_scene(self.d, self.bearing)
        r["ticks"] = self.ticks
        r["self"][3], r["self"][4] = self.xy, self.lz
        return r

    def reset(self, seed):
        self.d, self.ticks = self.start, 0
        self.xy = math.radians(90.0 - (self.bearing + self.yaw_off))   # default 25 deg off, inside the cone
        self.lz = math.radians(90.0)
        self.a._prev_pos = None
        return self.a._to_canonical(self._raw())

    def step(self, action):
        dyaw, dpitch = action.look if action.look is not None else (0.0, 0.0)
        self.xy -= math.radians(dyaw)
        self.lz = min(math.pi, max(0.0, self.lz + math.radians(dpitch)))
        self.d = max(0.8, self.d - 0.128)
        self.ticks += 8
        obs = self.a._to_canonical(self._raw())
        return obs, obs["events"]


def run_closed_loop(eye_level: bool, seed: int, steps: int = 60, **kw):
    """Aim on every step, as the coach's R3 engage does. Returns (fire steps nearer than
    BREAK with a target, such steps, fire on the first step with a target, the layer)."""
    lay = HumanLikeLayer(FakeInner(eye_level, **kw), aim_seed=seed)
    lay.launch(seed)
    lay.reset(seed)
    near_fire = near_steps = 0
    first = None
    for _ in range(steps):
        d = lay.inner.d
        lay.step(Action(aim=1))
        has = lay.macro.last.get("target") is not None
        if has and first is None:
            first = lay.last_applied.fire
        if d < BREAK and has:
            near_steps += 1
            near_fire += lay.last_applied.fire
    return near_fire, near_steps, first, lay


class ClosedLoop(unittest.TestCase):
    def test_layer_passes_aim_height_through_perceived(self):
        lay = HumanLikeLayer(FakeInner(True), aim_seed=1)
        lay.launch(1)
        obs = lay.reset(1)
        for _ in range(3):
            obs, _ = lay.step(Action())
        self.assertTrue(obs["perceived"])
        self.assertIn("aim_height", obs["perceived"][0])

    def test_hunter_walk_in(self):
        """Steady tracking: the macro pitches every step, so off it follows the low point and
        both forms fire alike (this is where g_2 differs from bSerene, whose view cannot pitch)."""
        on_f = on_n = off_f = off_n = 0
        for seed in range(1, 9):
            f, n, _, _ = run_closed_loop(True, seed)
            on_f, on_n = on_f + f, on_n + n
            f, n, _, _ = run_closed_loop(False, seed)
            off_f, off_n = off_f + f, off_n + n
        self.assertEqual(on_n, off_n)
        self.assertGreater(on_n, 100)
        self.assertGreater(on_f / on_n, 0.9)
        self.assertGreater(off_f / off_n, 0.9)
        # Not asserted: the click. caps fire_release is True, but HumanLikeLayer._configure does
        # not pass it to its macro (shared code, coach review fix 1), so the layer fires every step.

    def test_first_engagement_step_from_a_level_view(self):
        """Enemy first perceived at about 3 units with the view level: off refuses the first
        check, on fires on it. Start 3.4 units out and dead ahead in yaw, so the enemy is first a
        target after the layer's perception delay with no turn yet made."""
        on = [run_closed_loop(True, s, steps=8, start=3.4, yaw_off=0.0)[2] for s in range(1, 9)]
        off = [run_closed_loop(False, s, steps=8, start=3.4, yaw_off=0.0)[2] for s in range(1, 9)]
        self.assertEqual(off, [0] * 8)
        self.assertGreaterEqual(sum(on), 6)       # sigma 1 deg noise can still miss the 3 deg cone

    def test_coach_levelled_view_each_engagement(self):
        """Every engagement that begins from a level view: on fires on its first check, off not."""
        for d in (1.0, 2.0, 3.5):
            self.assertEqual(fires(adapter(True), raw_scene(d)), 1)
            self.assertEqual(fires(adapter(False), raw_scene(d)), 0)


if __name__ == "__main__":
    unittest.main()
