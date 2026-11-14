"""Instrument check (b), 2026-11-15: angle units and sign conventions, enemy at a known bearing.

Two parts, constructed observations only, no game is started.

1. Per adapter, the REAL human-like layer (``ufa.humanlike.HumanLikeLayer`` 1.0 and
   ``ufa.humanlike_v1_1`` 1.1) configured from the adapter's own ``capabilities()`` (loaded
   without a launch) is fed contract-frame observations with one enemy at a known bearing.
   It must perceive the enemy only inside the frustum and after the delay, the aim macro
   must turn LEFT for an enemy on the left, RIGHT for one on the right, UP for one above,
   across the +/-180 seam, and press the trigger when the view is already on the enemy.
   This exercises each adapter's eye height, target height, look support and turn sizes.
2. Per engine family, the yaw formula an adapter applies (pinned by an exact source snippet,
   so the test fails if the line changes) is checked against the engine's forward vector as
   the adapter's own docstring states it: an enemy placed straight ahead in GAME
   coordinates must come out at zero bearing error in the contract frame.

What this cannot check: whether the docstring's statement of the game's own convention is
true of the game. That needs the game source or a live run.
"""
from __future__ import annotations

import math
import re
import unittest
from pathlib import Path
from typing import Any

from ufa.base import Adapter
from ufa.contract import (TURN_LEFT_FAST, TURN_LEFT_SLOW, TURN_RIGHT_FAST, TURN_RIGHT_SLOW, Action,
                          empty_obs, wrap_deg)
from ufa.coach.rounds.games import MEASURED
from ufa.humanlike import HumanLikeLayer
from ufa.humanlike_v1_1 import HumanLikeLayerV1_1
from ufa.registry import load_adapter_class

REPO = Path(__file__).resolve().parents[2]
ADAPTERS = REPO / "ufa" / "adapters"

_CAPS: dict[str, dict[str, Any]] = {}


def caps_of(game: str) -> dict[str, Any]:
    if game not in _CAPS:
        cls = load_adapter_class(str(ADAPTERS / game / "adapter.py"))
        _CAPS[game] = cls().capabilities()
    return _CAPS[game]


class StubAdapter(Adapter):
    """Carries an adapter's capabilities; never launches anything."""

    def __init__(self, caps: dict[str, Any]) -> None:
        self._caps = caps

    def launch(self, seed, config=None):  # pragma: no cover - never called
        raise AssertionError("no launch in instrument tests")

    def reset(self, seed):  # pragma: no cover
        raise AssertionError

    def step(self, action):  # pragma: no cover
        raise AssertionError

    def close(self):
        pass

    def capabilities(self):
        return dict(self._caps)


#: Adapters whose ``self.pos`` is the eye, not the feet: (eye above the feet, game units).
#: The constructed enemy then stands with its feet that far below the agent's pos.
EYE_IS_POS: dict[str, float] = {"irr_chung": 145.0}   # irr_chung adapter.py EYE_ABOVE_FEET


def units_per_metre(caps: dict[str, Any], game: str = "") -> float:
    if game in EYE_IS_POS:
        return EYE_IS_POS[game] / 1.6
    upm = caps.get("units_per_m")
    if isinstance(upm, (int, float)) and upm > 0:
        return float(upm)
    eye = (caps.get("humanlike") or {}).get("eye_height") or 1.6
    return max(float(eye), 0.1) / 1.6     # the H46 convention, eye over 1.6 m


def make_layer(game: str, cls=HumanLikeLayer):
    caps = dict(caps_of(game))
    caps["_game"] = game
    layer = cls(StubAdapter(caps), aim_seed=0, aim_kw={"sigma_deg": 0.0})
    layer._configure(caps)
    return layer, caps


def scene(layer, caps, *, yaw0: float, bearing: float, dz_m: float = 0.0, dist_m: float = 10.0,
          on_target: bool = False, fov: float = 70.0) -> dict[str, Any]:
    """Self at the origin with view (yaw0, pitch), one hostile bot at ``bearing`` degrees from
    +x (contract frame), ``dist_m`` metres away, ``dz_m`` metres higher (feet to feet)."""
    game = caps.get("_game", "")
    k = units_per_metre(caps, game)
    d = dist_m * k
    ax, ay = d * math.cos(math.radians(bearing)), d * math.sin(math.radians(bearing))
    az = dz_m * k - EYE_IS_POS.get(game, 0.0)
    o = empty_obs()
    pitch = 0.0
    if on_target:
        eye_z = layer.eye_height
        th = layer.target_height if layer.target_height is not None else layer.eye_height
        pitch = math.degrees(math.atan2(az + th - eye_z, d))
    o["self"].update(pos=[0.0, 0.0, 0.0], yaw_deg=wrap_deg(yaw0), pitch_deg=pitch, hp=100.0,
                     alive=True, fov_deg=fov)
    o["actors"] = [{"id": "b1", "kind": "bot", "team": 2, "pos": [ax, ay, az], "hp": 100.0,
                    "alive": True, "hostile": True, "los": True}]
    return o


def perceive(layer, o, steps: int = 3):
    layer._seen.clear()
    out = None
    for _ in range(steps):
        out = layer._perceive({**o, "actors": [dict(a) for a in o["actors"]]})
    layer._last_obs = out
    return out


def delivered_yaw_sign(a: Action) -> int:
    if a.look is not None:
        return (a.look[0] > 1e-9) - (a.look[0] < -1e-9)
    return {TURN_LEFT_SLOW: 1, TURN_LEFT_FAST: 1, TURN_RIGHT_SLOW: -1, TURN_RIGHT_FAST: -1}.get(a.turn, 0)


class LayerBearingAllAdapters(unittest.TestCase):
    """Part 1: every measured adapter's capabilities through the real layer."""

    def test_capabilities_load_for_all_59(self):
        self.assertEqual(len(MEASURED), 59)
        for g in MEASURED:
            hl = caps_of(g).get("humanlike") or {}
            self.assertTrue(hl.get("fov_deg") and hl.get("los"), g)

    def test_left_right_up_and_seam(self):
        for g in MEASURED:
            for cls in (HumanLikeLayer, HumanLikeLayerV1_1):
                layer, caps = make_layer(g, cls)
                for yaw0 in (0.0, 90.0, 170.0, -170.0):
                    for rel, want in ((25.0, 1), (-25.0, -1)):
                        o = perceive(layer, scene(layer, caps, yaw0=yaw0, bearing=yaw0 + rel))
                        self.assertEqual(len(o["perceived"]), 1, (g, yaw0, rel))
                        a = layer.resolve_action(Action(aim=1))
                        self.assertEqual(delivered_yaw_sign(a), want, (g, cls.__name__, yaw0, rel, a))
                # an enemy 3 m higher at 10 m: the view must pitch up (bserene has no pitch at all)
                o = perceive(layer, scene(layer, caps, yaw0=0.0, bearing=0.0, dz_m=3.0))
                a = layer.resolve_action(Action(aim=1))
                up = a.look[1] if a.look is not None else {1: 1.0, 2: -1.0}.get(a.pitch, 0.0)
                self.assertGreater(up, 0.0, (g, a))

    def test_behind_is_never_perceived_and_never_fired_at(self):
        for g in MEASURED:
            layer, caps = make_layer(g)
            o = perceive(layer, scene(layer, caps, yaw0=0.0, bearing=180.0))
            self.assertEqual(o["perceived"], [], g)
            a = layer.resolve_action(Action(aim=1, move=1))
            self.assertEqual((a.fire, a.move), (0, 1), g)

    def test_delay_two_steps(self):
        for g in MEASURED:
            layer, caps = make_layer(g)
            o = scene(layer, caps, yaw0=0.0, bearing=10.0)
            layer._seen.clear()
            seen = [len(layer._perceive({**o, "actors": [dict(a) for a in o["actors"]]})["perceived"])
                    for _ in range(4)]
            self.assertEqual(seen, [0, 0, 1, 1], g)

    def test_trigger_when_view_is_on_target(self):
        for g in MEASURED:
            layer, caps = make_layer(g)
            o = perceive(layer, scene(layer, caps, yaw0=37.0, bearing=37.0, on_target=True))
            a = layer.resolve_action(Action(aim=1))
            self.assertEqual(a.fire, 1, g)


class DiscreteOnlyAdapter(unittest.TestCase):
    """openfire is the one adapter without ``look`` (Round 0 and 1, smooth_look off)."""

    def test_only_openfire_lacks_look(self):
        self.assertEqual([g for g in MEASURED if not caps_of(g).get("look")], ["openfire"])

    def test_openfire_static_target_between_lattice_points_is_never_fired_at(self):
        layer, caps = make_layer("openfire")
        # 4.5 deg left of the view, level: the nearest discrete turn is none (9.17 is farther),
        # and 4.5 deg is outside the 3 deg trigger, so a still target there is never shot.
        o = perceive(layer, scene(layer, caps, yaw0=0.0, bearing=4.5, on_target=False))
        o["self"]["pitch_deg"] = math.degrees(math.atan2(
            layer.target_height - layer.eye_height, 10.0 * units_per_metre(caps, "openfire")))
        layer._last_obs = o
        a = layer.resolve_action(Action(aim=1))
        self.assertEqual((a.turn, a.fire), (0, 0))

    def test_openfire_lattice_share(self):
        # Share of yaw offsets in [0, 9.17) from which the macro can fire within one step on a
        # still target, under sigma 0: offsets within 3 deg of a lattice point.
        slow = caps_of("openfire")["humanlike"]["turn_deg"]["slow"]
        share = (2 * 3.0) / slow
        self.assertAlmostEqual(share, 0.6545, places=3)


# --------------------------------------------------------------------- part 2, formulas

def _ahead_bearing(pos_map, yaw_formula, forward, game_yaw_deg: float) -> float:
    """Bearing error (deg) of an enemy placed straight ahead in game coordinates."""
    fx, fy, fz = forward(math.radians(game_yaw_deg))
    tgt = pos_map((10.0 * fx, 10.0 * fy, 10.0 * fz))
    org = pos_map((0.0, 0.0, 0.0))
    bearing = math.degrees(math.atan2(tgt[1] - org[1], tgt[0] - org[0]))
    return abs(wrap_deg(bearing - yaw_formula(game_yaw_deg)))


THREE = lambda r: (-math.sin(r), 0.0, -math.cos(r))          # three.js / Godot: y up, -z ahead at 0
BABYLON = lambda r: (math.sin(r), 0.0, math.cos(r))           # Babylon / Unity / Ursina: LH, +z at 0
CUBE2 = lambda r: (-math.sin(r), math.cos(r), 0.0)            # Cube 2: yaw 0 +y, yaw 90 -x
CUBE1 = lambda r: (math.sin(r), -math.cos(r), 0.0)            # Cube / AssaultCube: (cos(y-90), sin(y-90))
QUAKE = lambda r: (math.cos(r), math.sin(r), 0.0)             # id Tech: z up, yaw CCW from +x

Y_UP_RH = lambda v: (v[0], -v[2], v[1])
Y_UP_LH = lambda v: (v[0], v[2], v[1])
FLIP_Y = lambda v: (v[0], -v[1], v[2])
FLIP_X = lambda v: (-v[0], v[1], v[2])
IDENT = lambda v: (v[0], v[1], v[2])

# game: (file under the adapter dir, exact snippet, forward, pos map, yaw formula on game deg)
FORMULAS: dict[str, tuple[str, str, Any, Any, Any]] = {
    "ashworth_station": ("adapter.py", 'wrap_deg(90.0 + math.degrees(p["yaw"]))', THREE, Y_UP_RH, lambda y: 90 + y),
    "astra_floor": ("adapter.py", 'wrap_deg(90.0 + math.degrees(raw["yaw"]))', THREE, Y_UP_RH, lambda y: 90 + y),
    "ballpoint_breach": ("adapter.py", 'wrap_deg(math.degrees(float(s["yaw"])) + 90.0)', THREE, Y_UP_RH, lambda y: 90 + y),
    "claude_of_duty": ("adapter.py", 'wrap_deg(90.0 + math.degrees(float(st["yaw"])))', THREE, Y_UP_RH, lambda y: 90 + y),
    "dead_signal_exclusion_zone": ("adapter.py", 'wrap_deg(math.degrees(raw["yaw"]) + 90.0)', THREE, Y_UP_RH, lambda y: 90 + y),
    "ironsight": ("adapter.py", 'wrap_deg(90.0 + math.degrees(p["yaw"]))', THREE, Y_UP_RH, lambda y: 90 + y),
    "operation_ironhold": ("adapter.py", 'wrap_deg(90.0 + math.degrees(p["yaw"]))', THREE, Y_UP_RH, lambda y: 90 + y),
    "sandstorm_cla_go": ("adapter.py", 'wrap_deg(90.0 + math.degrees(p["yaw"]))', THREE, Y_UP_RH, lambda y: 90 + y),
    "turf_war_taipei": ("adapter.py", 'wrap_deg(90.0 + math.degrees(p["yaw"]))', THREE, Y_UP_RH, lambda y: 90 + y),
    "xo_beta": ("adapter.py", 'wrap_deg(90.0 + math.degrees(float(raw["yaw"])))', THREE, Y_UP_RH, lambda y: 90 + y),
    "zombie_survival_fps": ("adapter.py", 'wrap_deg(math.degrees(raw["yaw"]) + 90.0)', THREE, Y_UP_RH, lambda y: 90 + y),
    "openfire": ("adapter.py", 'wrap_deg(math.degrees(float(s.get("yaw", 0.0))) + 90.0)', THREE, Y_UP_RH, lambda y: 90 + y),
    "arena": ("hook/arena_hook.mjs", "yaw_deg: wrapDeg(lp.yaw / DEG + 90)", THREE, Y_UP_RH, lambda y: 90 + y),
    "dust_corridor": ("hook/ufa_hook.js", "yaw_deg: wrapDeg(p.yaw * R2D + 90)", THREE, Y_UP_RH, lambda y: 90 + y),
    "survive_the_night": ("hook/stn_hook.mjs", "yaw_deg: wrapDeg(s.yaw * DEG + 90)", THREE, Y_UP_RH, lambda y: 90 + y),
    "linkinland": ("adapter.py", 'wrap_deg(math.degrees(raw["vd"]) + 90.0)', THREE, Y_UP_RH, lambda y: 90 + y),
    "greywatch": ("adapter.py", 'wrap_deg(90.0 - math.degrees(raw["yaw"]))', BABYLON, Y_UP_LH, lambda y: 90 - y),
    "last_line": ("adapter.py", 'wrap_deg(90.0 - math.degrees(me["yaw"]))', BABYLON, Y_UP_LH, lambda y: 90 - y),
    "theasis": ("adapter.py", 'wrap_deg(90.0 - math.degrees(p["rot"][1]))', BABYLON, Y_UP_LH, lambda y: 90 - y),
    "keep_firing_3d": ("adapter.py", "wrap_deg(90.0 - yaw_u)", BABYLON, Y_UP_LH, lambda y: 90 - y),
    "red_planet_rampage": ("adapter.py", 'wrap_deg(90.0 - raw["yaw"])', BABYLON, Y_UP_LH, lambda y: 90 - y),
    "system_hazard": ("adapter.py", "wrap_deg(90.0 - yaw_u)", BABYLON, Y_UP_LH, lambda y: 90 - y),
    "sandbox_ursina": ("hook/driver.py", "_wrap180(90.0 - player.rotation_y)", BABYLON, Y_UP_LH, lambda y: 90 - y),
    "black_shades": ("adapter.py", 'wrap_deg(90.0 - float(s["rot"]))',
                     lambda r: (math.sin(r), 0.0, -math.cos(r)), Y_UP_RH, lambda y: 90 - y),
    "blue_nebula": ("adapter.py", 'wrap_deg(90.0 - float(p["yaw"]))', CUBE2, FLIP_X, lambda y: 90 - y),
    "red_eclipse": ("adapter.py", 'wrap_deg(90.0 - float(p["yaw"]))', CUBE2, FLIP_X, lambda y: 90 - y),
    "cube_2_sauerbraten": ("adapter.py", 'wrap_deg(-90.0 - p["yaw"])', CUBE2, FLIP_Y, lambda y: -90 - y),
    "inexor": ("adapter.py", 'wrap_deg(-90.0 - p["yaw"])', CUBE2, FLIP_Y, lambda y: -90 - y),
    "assaultcube": ("adapter.py", 'wrap_deg(90.0 - p["yaw"])', CUBE1, FLIP_Y, lambda y: 90 - y),
    "cube": ("adapter.py", 'wrap_deg(90.0 - p["yaw"])', CUBE1, FLIP_Y, lambda y: 90 - y),
    "alien_arena": ("adapter.py", '"yaw_deg": wrap_deg(float(yaw))', QUAKE, IDENT, lambda y: y),
    "et_legacy": ("adapter.py", '"yaw_deg": wrap_deg(float(yaw))', QUAKE, IDENT, lambda y: y),
    "openarena": ("adapter.py", '"yaw_deg": wrap_deg(float(yaw))', QUAKE, IDENT, lambda y: y),
    "world_of_padman": ("adapter.py", '"yaw_deg": wrap_deg(float(yaw))', QUAKE, IDENT, lambda y: y),
    "unvanquished": ("adapter.py", '"yaw_deg": wrap_deg(float(yaw))', QUAKE, IDENT, lambda y: y),
    "audioquake": ("adapter.py", '"yaw_deg": wrap_deg(float(ang[1]))', QUAKE, IDENT, lambda y: y),
    "librequake": ("adapter.py", '"yaw_deg": wrap_deg(float(ang[1]))', QUAKE, IDENT, lambda y: y),
    "open_quartz": ("adapter.py", '"yaw_deg": wrap_deg(float(ang[1]))', QUAKE, IDENT, lambda y: y),
    "nazi_zombies_portable": ("adapter.py", '"yaw_deg": wrap_deg(float(ang[1]))', QUAKE, IDENT, lambda y: y),
    "nquake": ("adapter.py", 'yaw_deg=wrap_deg(float(s["yaw"]))', QUAKE, IDENT, lambda y: y),
    "forest_chung": ("hook/ufa_hook.js", "yaw_deg: wrapDeg(o1)", QUAKE, IDENT, lambda y: y),
}

# Adapters whose yaw is computed from the game's own forward vector: the check is that the
# atan2 expression and the position map use the same axes (the pinned pair below).
FORWARD_VECTOR: dict[str, tuple[str, str]] = {
    "battle_of_bottles": ("math.atan2(-fz, fx)", "return [float(v[0]), float(-v[2]), float(v[1])]"),
    "fps2_unfa": ("math.atan2(-fz, fx)", "return [float(v[0]), float(-v[2]), float(v[1])]"),
    "godot_small_fps": ("math.atan2(-fz, fx)", "return [float(v[0]), float(-v[2]), float(v[1])]"),
    "phantom_overload": ("math.atan2(-fz, fx)", "return [float(v[0]), float(-v[2]), float(v[1])]"),
    "dungeon_of_quake": ("math.atan2(-ld[2], ld[0])", "return [v[0], -v[2], v[1]]"),
    "rind": ("math.atan2(-fz, fx)", "return [round(v[0], 4), round(-v[2], 4), round(v[1], 4)]"),
    "monstersmash": ("math.atan2(-dz, dx)", "return [float(x), float(-z), float(y)]"),
    "irr_chung": ("math.atan2(d[2], d[0])", '"pos": [p[0], p[2], p[1]]'),
}

# The rest: formula reads a game angle whose convention the adapter code does not state in a
# form this test can pin, or the hook builds the contract yaw itself. Listed so the table is
# complete; their sign was checked only through part 1 and the adapter's own notes.
NOT_PINNED = {"bserene_alifegames", "enemy_lines_3", "ex_astris", "g_2_slowa_do_ojca_dyr",
              "potato_killer", "quest_for_nothing", "tuer_truly_unusual_experience_of_revolut",
              "vortex_arena", "warsow", "xonotic"}


class FormulaConsistency(unittest.TestCase):
    def test_every_measured_adapter_is_classified(self):
        got = set(FORMULAS) | set(FORWARD_VECTOR) | NOT_PINNED
        self.assertEqual(got, set(MEASURED))

    def test_pinned_snippets_exist(self):
        for g, (f, snip, *_rest) in FORMULAS.items():
            self.assertIn(snip, (ADAPTERS / g / f).read_text(encoding="utf-8"), g)
        for g, (yaw_snip, pos_snip) in FORWARD_VECTOR.items():
            src = (ADAPTERS / g / "adapter.py").read_text(encoding="utf-8")
            self.assertIn(yaw_snip, src, g)
            self.assertIn(pos_snip, src, g)

    def test_ahead_in_game_is_ahead_in_contract(self):
        for g, (_f, _s, fwd, pmap, yawf) in FORMULAS.items():
            for gy in (0.0, 30.0, 90.0, 135.0, 200.0, -60.0):
                self.assertLess(_ahead_bearing(pmap, yawf, fwd, gy), 1e-6, (g, gy))

    def test_forward_vector_pairs_share_axes(self):
        # atan2(-fz, fx) with pos (x, -z, y), atan2(d[2], d[0]) with pos (x, z, y): the
        # canonical y axis of the bearing is the canonical y axis of the position.
        for g, (yaw_snip, pos_snip) in FORWARD_VECTOR.items():
            neg = "-" in yaw_snip.split("(")[1].split(",")[0]
            pos_neg = re.search(r"-\s*(v\[2\]|z\)|z\b)", pos_snip) is not None
            self.assertEqual(neg, pos_neg, g)

    def test_quake_family_pitch_is_negated(self):
        # id Tech pitch grows DOWN; the contract's grows UP.
        snips = {"audioquake": '-float(ang[0])', "librequake": '-float(ang[0])',
                 "open_quartz": '-float(ang[0])', "nazi_zombies_portable": '-float(ang[0])',
                 "xonotic": '-wrap_deg(float(ang[0]))', "openarena": '-wrap_deg(float(pitch))',
                 "et_legacy": '-wrap_deg(float(pitch))', "world_of_padman": '-wrap_deg(float(pitch))',
                 "unvanquished": '-wrap_deg(float(pitch))', "alien_arena": '-wrap_deg(float(pitch))',
                 "warsow": '-wrap_deg(float(s.get("pitch", 0.0)))', "nquake": '-float(s["pitch"])'}
        for g, s in snips.items():
            self.assertIn(s, (ADAPTERS / g / "adapter.py").read_text(encoding="utf-8"), g)


if __name__ == "__main__":
    unittest.main()
