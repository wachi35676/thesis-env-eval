"""Instrument check (e), 2026-11-15: does the field of view and the eye height the layer uses
follow zoom and crouch?

Constructed observations through the real layer, plus a source check over every measured
adapter: which ones report a field of view that is a Python constant, and which ones that
offer a crouch also publish the current eye height. Whether a constant field of view is
SAFE depends on whether any contract action can change the game camera, which the check
document answers per game from the adapter's action mapping.
"""
from __future__ import annotations

import math
import re
import unittest

from ufa.coach.rounds.games import MEASURED
from ufa.contract import empty_obs
from ufa.humanlike import HumanLikeLayer, horizontal_fov

from ufa.tests.test_instrument_bearing import ADAPTERS, caps_of, make_layer, perceive, scene


def _src(game: str) -> str:
    """adapter.py plus every text file under hook/ (where hooks build the observation)."""
    parts = [(ADAPTERS / game / "adapter.py").read_text(encoding="utf-8", errors="replace")]
    hook = ADAPTERS / game / "hook"
    if hook.is_dir():
        for p in sorted(hook.rglob("*")):
            if p.is_file() and p.suffix in (".js", ".mjs", ".ts", ".gd", ".cs", ".py", ".c", ".cc",
                                             ".cpp", ".h", ".inc", ".java", ".patch"):
                parts.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


class LayerFollowsTheObservation(unittest.TestCase):
    def test_fov_is_read_every_step(self):
        layer, caps = make_layer("openfire")
        o = scene(layer, caps, yaw0=0.0, bearing=35.0, fov=75.0)
        self.assertEqual(len(perceive(layer, o)["perceived"]), 1)
        o = scene(layer, caps, yaw0=0.0, bearing=35.0, fov=25.0)      # sniper zoom_fov
        self.assertEqual(perceive(layer, o)["perceived"], [])

    def test_eye_height_now_is_used(self):
        # an enemy 1 m away, feet level: with the standing eye 1.6 the torso is below the
        # vertical half angle at pitch 0 only when the eye is high; crouched eye 1.05 sees it
        layer, caps = make_layer("openfire")
        k = 1.0
        o = scene(layer, caps, yaw0=0.0, bearing=0.0, dist_m=0.3, fov=30.0)
        o["self"]["pitch_deg"] = 0.0
        stand = perceive(layer, o)["perceived"]
        o2 = scene(layer, caps, yaw0=0.0, bearing=0.0, dist_m=0.3, fov=30.0)
        o2["extra"]["eye_height_now"] = layer.target_height
        crouch = perceive(layer, o2)["perceived"]
        self.assertEqual((len(stand), len(crouch)), (0, 1))

    def test_crouched_without_eye_is_counted_and_crouched_none_is_not(self):
        layer, caps = make_layer("arena")
        o = scene(layer, caps, yaw0=0.0, bearing=0.0)
        o["self"]["crouched"] = True
        layer._perceive(o)
        self.assertEqual(layer.counters.get("crouched_eye_unknown"), 1)
        o = scene(layer, caps, yaw0=0.0, bearing=0.0)
        o["self"]["crouched"] = None
        layer._perceive(o)
        self.assertEqual(layer.counters.get("crouched_eye_unknown"), 1)

    def test_aspect_is_from_the_capabilities_not_the_observation(self):
        layer, caps = make_layer("vortex_arena")
        self.assertAlmostEqual(layer.aspect, caps["humanlike"].get("aspect") or 16 / 9)

    def test_horizontal_half_angle(self):
        self.assertAlmostEqual(horizontal_fov(73.74, 4 / 3), 90.0, delta=0.05)


class AdapterSources(unittest.TestCase):
    def test_every_crouch_adapter_publishes_eye_height_now(self):
        missing = []
        for g in MEASURED:
            if not (caps_of(g).get("actions") or {}).get("crouch"):
                continue
            if "eye_height_now" not in _src(g):
                missing.append(g)
        self.assertEqual(missing, [])

    def test_crouch_adapters(self):
        crouch = sorted(g for g in MEASURED if (caps_of(g).get("actions") or {}).get("crouch"))
        self.assertEqual(len(crouch), 29, crouch)

    def test_constant_fov_adapters(self):
        # adapters whose observed fov_deg is a module constant (pinned by the exact text)
        const = {
            "bserene_alifegames": '"fov_deg": FOV_V_DEG',
            "enemy_lines_3": '"fov_deg": FOV_V_DEG',
            "et_legacy": '"fov_deg": FOV_V,',
            "g_2_slowa_do_ojca_dyr": '"fov_deg": FOV_DEG',
            "irr_chung": '"fov_deg": FOV_DEG',
            "linkinland": '"fov_deg": round(FOV_V_DEG, 4)',
            "monstersmash": '"fov_deg": FOV_DEG',
            "nquake": "fov_deg=FOV_V",
            "openarena": '"fov_deg": FOV_V,',
            "quest_for_nothing": '"fov_deg": FOV_V_DEG',
            "warsow": '"fov_deg": FOV_V,',
            "world_of_padman": '"fov_deg": FOV_V,',
            "xo_beta": '"fov_deg": FOV_VERTICAL_DEG',
        }
        for g, s in const.items():
            self.assertIn(s, (ADAPTERS / g / "adapter.py").read_text(encoding="utf-8"), g)
        # alien_arena, named by review C, reads the server's ps.fov every step
        aa = (ADAPTERS / "alien_arena" / "adapter.py").read_text(encoding="utf-8")
        self.assertIn('fov = float(src.get("fov") or 90.0)', aa)

    def test_no_adapter_maps_a_contract_field_to_zoom(self):
        # a zoom or aim-down-sights input reached from the contract would make a constant fov
        # wrong; search the action encoders for the words the games use for it
        pat = re.compile(r"(\+zoom|\bzoom\s*\(|AC_SECONDARY|BUTTON_ZOOM|WBUTTON_ZOOM|\"ads\":\s*True|"
                         r"secondary_fire|attack2)", re.I)
        hits = {}
        for g in MEASURED:
            src = (ADAPTERS / g / "adapter.py").read_text(encoding="utf-8")
            m = pat.findall(src)
            if m:
                hits[g] = sorted(set(m))
        self.assertEqual(hits, {})


if __name__ == "__main__":
    unittest.main()
