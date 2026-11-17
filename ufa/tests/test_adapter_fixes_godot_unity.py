"""Adapter fixes of 2026-11-14 for the Godot and Unity family (no game is launched).

Games: fps2_unfa, godot_small_fps, openfire, phantom_overload, vortex_arena,
red_planet_rampage, system_hazard. battle_of_bottles and keep_firing_3d carry no change.

Each test feeds a hand built hook reply, in the shape the adapter parses, to the adapter's
own conversion function. With every fix group off the observation and the capabilities
must equal those of the adapter as pinned at git HEAD (loaded from ``git show``). With the
groups on, the new fields must be right and ``validate_extra`` clean where items are claimed.
"""
from __future__ import annotations

import copy
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ufa.adapter_fixes import FIXES_VERSION, enabled_groups
from ufa.contract import validate_extra

REPO = Path(__file__).resolve().parents[2]
_TMP = tempfile.mkdtemp(prefix="ufa_fixes_gu_")


def _new(game: str):
    mod = importlib.import_module(f"ufa.adapters.{game}.adapter")
    return mod, mod.ADAPTER_CLASS()


#: The parent of 261bdc5e, the commit that added the 2026-11-14 fixes to the Godot and Unity adapters.
CENSUS_BASE = "261bdc5e^"


def _old(game: str):
    """The adapter class as committed at HEAD (the pinned census behaviour), or None."""
    # Edited 2026-11-17 (contract 1.4 branch, noted for the reviewer, P2-AU): HEAD carries the fixes
    # since 261bdc5e, so the comparison always skipped and proved nothing. It now reads the census
    # adapter at CENSUS_BASE, the parent of the commit that added the fixes to these seven adapters.
    r = subprocess.run(["git", "show", f"{CENSUS_BASE}:ufa/adapters/{game}/adapter.py"], cwd=REPO,
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0 or "adapter_fixes" in r.stdout:
        return None                    # no git, or HEAD already carries the fixes
    p = Path(_TMP) / f"old_{game}.py"
    p.write_text(r.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"ufa_old_{game}", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod.ADAPTER_CLASS()


def _on(*groups: str) -> frozenset[str]:
    return enabled_groups({"adapter_fixes": list(groups)})


ALL = ("items", "scale", "events")


class _Base(unittest.TestCase):
    game = ""

    def run_frames(self, inst, frames):
        raise NotImplementedError

    def check_off_equals_old(self, frames):
        old = _old(self.game)
        _m, new = _new(self.game)
        self.assertEqual(new._fix, frozenset())
        new._fix = enabled_groups({"adapter_fixes": False})
        out_new = self.run_frames(new, copy.deepcopy(frames))
        self.assertNotIn("adapter_fixes", new.capabilities())
        for o in out_new:
            self.assertNotIn("items", o["extra"])
        if old is None:
            self.skipTest("HEAD adapter not available for comparison")
        out_old = self.run_frames(old, copy.deepcopy(frames))
        self.assertEqual(out_new, out_old)
        self.assertEqual(new.capabilities(), old.capabilities())


# ------------------------------------------------------------------ fps2_unfa
def _fps2_raw(tick, pickups):
    return {"tick": tick, "game_t": tick / 60.0, "culled": 0, "enemies": [], "hits": [],
            "player": {"fwd": [0, 0, -1], "cam_angle": 0.0, "eye": [0, 1.5, 0], "pos": [0, 0, 0],
                       "ammo": 10, "alive": True, "health": 100.0, "health_max": 100.0,
                       "vel": [0, 0, 0], "fov": 70.0, "on_floor": True},
            "pickups": pickups}


FPS2 = [_fps2_raw(0, [{"name": "HealthPickup2", "active": True, "pos": [1, 2, 3]},
                      {"name": "Pickup", "active": True, "pos": [4, 5, 6]}]),
        _fps2_raw(8, [{"name": "HealthPickup2", "active": True, "pos": [1, 2, 3]},
                      {"name": "Pickup", "active": False, "pos": [4, 5, 6]}])]


class Fps2Unfa(_Base):
    game = "fps2_unfa"

    def run_frames(self, inst, frames):
        return [inst._to_canonical(r, reset=(i == 0)) for i, r in enumerate(frames)]

    def test_off_equals_old(self):
        self.check_off_equals_old(FPS2)

    def test_items_and_pickup_kind(self):
        _m, a = _new(self.game)
        a._fix = _on(*ALL)
        o0, o1 = self.run_frames(a, copy.deepcopy(FPS2))
        self.assertEqual(o0["extra"]["items"][0],
                         {"id": "HealthPickup2", "kind": "HealthPickup", "pos": [1.0, -3.0, 2.0],
                          "available": True})
        self.assertEqual(o1["extra"]["items"][1]["kind"], "Pickup")
        self.assertIs(o1["extra"]["items"][1]["available"], False)
        for o in (o0, o1):
            self.assertEqual(validate_extra(o, ("items",), require=True), [])
        pk = [e for e in o1["events"] if e["type"] == "pickup"]
        self.assertEqual(pk[0]["detail"], {"kind": "pickup"})
        caps = a.capabilities()
        self.assertEqual(caps["obs"]["extra.items"], "authoritative")
        self.assertEqual(caps["adapter_fixes"]["version"], FIXES_VERSION)

    def test_events_off_keeps_health_label(self):
        _m, a = _new(self.game)
        a._fix = _on("items")
        _o0, o1 = self.run_frames(a, copy.deepcopy(FPS2))
        pk = [e for e in o1["events"] if e["type"] == "pickup"]
        self.assertEqual(pk[0]["detail"], {"kind": "health"})


# ------------------------------------------------------------------ godot_small_fps
def _gsf_raw(tick, packs):
    return {"tick": tick, "physics_frames": 100 + tick, "pps": 60.0, "fired": 0, "ball_hits": [],
            "robots": [], "balls_live": 0,
            "player": {"fwd": [0, 0, -1], "pitch": 0.0, "eye": [0, 1.7, 0], "pos": [0, 0, 0],
                       "dead": False, "health": 50.0, "health_max": 100.0, "vel": [0, 0, 0],
                       "fov": 75.0, "on_floor": True, "crouch_held": False, "paused": False,
                       "last_attack_pos": [0, 0, 0]},
            "healthpacks": packs}


GSF = [_gsf_raw(0, [{"name": "HealthPack", "pos": [2, 0.5, -4]},
                    {"name": "HealthPack2", "pos": [7, 0.5, 1]}]),
       _gsf_raw(8, [{"name": "HealthPack2", "pos": [7, 0.5, 1]}])]


class GodotSmallFps(_Base):
    game = "godot_small_fps"

    def run_frames(self, inst, frames):
        return [inst._to_canonical(r, reset=(i == 0)) for i, r in enumerate(frames)]

    def test_off_equals_old(self):
        self.check_off_equals_old(GSF)

    def test_items(self):
        _m, a = _new(self.game)
        a._fix = _on(*ALL)
        o0, o1 = self.run_frames(a, copy.deepcopy(GSF))
        self.assertEqual(o0["extra"]["items"][0],
                         {"id": "HealthPack", "kind": "HealthPack", "pos": [2.0, 4.0, 0.5],
                          "available": True})
        self.assertEqual([r["id"] for r in o1["extra"]["items"]], ["HealthPack2"])
        self.assertEqual(o0["extra"]["healthpacks"], [{"id": "HealthPack", "pos": [2.0, 4.0, 0.5]},
                                                      {"id": "HealthPack2", "pos": [7.0, -1.0, 0.5]}])
        for o in (o0, o1):
            self.assertEqual(validate_extra(o, ("items",), require=True), [])
        self.assertEqual(a.capabilities()["obs"]["extra.items"], "authoritative")


# ------------------------------------------------------------------ phantom_overload
def _po_raw(tick, world):
    return {"tick": tick, "physics_frames": tick, "world": "res://Worlds/Forest.tscn",
            "world_seed": 1, "phantoms": [], "shot_log": [], "nearest": None, "nearest_dist": None,
            "player": {"fwd": [0, 0, -1], "pitch": 0.0, "eye": [0, 1.66, 0], "pos": [0, 0, 0],
                       "dead": False, "ammo": 8, "shots": 0, "pickups": 0, "time": tick / 60.0,
                       "vel": [0, 0, 0], "fov": 75.0, "on_floor": True, "kills": 0,
                       "gun_ready": True},
            "pickups_world": world}


PO = [_po_raw(0, [{"id": "3", "pos": [30, 1, -40], "ammo": 4}]),
      _po_raw(8, [{"id": "3", "pos": [30, 1.2, -40], "ammo": 4}, {"id": "4", "pos": [-5, 1, 60], "ammo": 6}])]


class PhantomOverload(_Base):
    game = "phantom_overload"

    def run_frames(self, inst, frames):
        return [inst._to_canonical(r, reset=(i == 0)) for i, r in enumerate(frames)]

    def test_off_equals_old(self):
        self.check_off_equals_old(PO)

    def test_items(self):
        _m, a = _new(self.game)
        a._fix = _on(*ALL)
        _o0, o1 = self.run_frames(a, copy.deepcopy(PO))
        self.assertEqual(o1["extra"]["items"][1],
                         {"id": "4", "kind": "ammo", "pos": [-5.0, -60.0, 1.0], "available": True,
                          "ammo": 6})
        self.assertEqual(validate_extra(o1, ("items",), require=True), [])
        self.assertEqual(a.capabilities()["obs"]["extra.items"], "authoritative")


# ------------------------------------------------------------------ openfire
def _of_raw(step, pickups):
    return {"tick": 100 + 8 * step, "step": step, "episode": 1, "mode": "tdm", "done": False,
            "match_active": True, "enemies": [], "events": [],
            "self": {"pos": [0, 1, 0], "yaw": 0.0, "pitch": 0.0, "vel": [0, 0, 0], "hp": 100.0,
                     "weapon": "rifle", "mag": 30, "reserve": 90, "alive": True, "crouch": 0.0,
                     "shots_fired": 0, "shots_hit": 0, "ads": False},
            "pickups": pickups}


def _pk(kind, x, y, z, av=True, rs=18.0):
    return {"kind": kind, "pos": [x, y, z], "dist": 1.0, "available": av, "n": 0, "rs": rs,
            "nav": [x, y, z]}


OF = [_of_raw(0, [_pk("health", 3.1, 0.5, -7.9), _pk("ammo", -12.0, 0.5, 4.0, av=False, rs=25.0)]),
      _of_raw(1, [_pk("ammo", -12.0, 0.4, 4.0), _pk("health", 3.1, 0.2, -7.9),
                  _pk("health", 3.2, 0.2, -7.8)]),
      _of_raw(2, None)]


class OpenFire(_Base):
    game = "openfire"

    def run_frames(self, inst, frames):
        return [inst._to_canonical(r, []) for r in frames]

    def test_off_equals_old(self):
        self.check_off_equals_old(OF)

    def test_items(self):
        _m, a = _new(self.game)
        a._fix = _on(*ALL)
        o0, o1, o2 = self.run_frames(a, copy.deepcopy(OF))
        self.assertEqual(o0["extra"]["items"][0],
                         {"id": "health@3,-8", "kind": "health", "pos": [3.1, 7.9, 0.5],
                          "available": True, "respawn_s": 18.0})
        self.assertIs(o0["extra"]["items"][1]["available"], False)
        # the id survives a vertical settle and a reorder by distance
        self.assertEqual([r["id"] for r in o1["extra"]["items"]],
                         ["ammo@-12,4", "health@3,-8", "health@3,-8#1"])
        self.assertEqual(o2["extra"]["items"], [])
        for o in (o0, o1, o2):
            self.assertEqual(validate_extra(o, ("items",), require=True), [])
        caps = a.capabilities()
        self.assertEqual(caps["obs"]["extra.items"], "authoritative")
        self.assertEqual(caps["units_per_m"], 1.0)
        self.assertFalse(caps["look"])          # the dead band (B7) is not touched here


# ------------------------------------------------------------------ vortex_arena
def _va_raw(tick, events, extra=None):
    return {"tick": tick, "game_time_s": tick / 72.0,
            "self": {"pos": [0, 0, 24], "yaw_deg": 0.0, "pitch_deg": 0.0, "vel": [0, 0, 0],
                     "hp": 100.0, "hp_max": 100.0, "armor": 0.0, "weapon": "blaster",
                     "ammo_mag": None, "ammo_reserve": None, "alive": True, "crouched": False,
                     "fov_deg": 73.7},
            "actors": [], "events": events,
            "episode": {"done": False, "reason": None},
            "extra": {"eye_height_now": 35.0, "map": "stormkeep", **(extra or {})}}


VA = [_va_raw(0, []),
      _va_raw(10, [{"type": "kill", "source": "self", "target": "actor2", "amount": 1.0,
                    "detail": "friendly_fire_not_credited:laser"},
                   {"type": "hit", "source": "self", "target": "actor3", "amount": 20.0,
                    "detail": "blaster"},
                   {"type": "damage_dealt", "source": "self", "target": "actor2", "amount": 20.0,
                    "detail": "friendly_fire:laser"}],
             {"ufa_items": [{"id": 7, "kind": "item_health_mega", "pos": [100, -40, 8],
                             "available": False, "respawn_s": 30.0}]})]


class VortexArena(_Base):
    game = "vortex_arena"

    def run_frames(self, inst, frames):
        return [inst._to_canonical(r, reset=(i == 0)) for i, r in enumerate(frames)]

    def test_off_equals_old(self):
        self.check_off_equals_old(VA)

    def test_scale_events_items(self):
        mod, a = _new(self.game)
        a._fix = _on(*ALL)
        _o0, o1 = self.run_frames(a, copy.deepcopy(VA))
        kill, hit, dmg = o1["events"]
        self.assertEqual(kill["detail"], {"friendly": True, "death_type": "laser",
                                          "hook_detail": "friendly_fire_not_credited:laser"})
        self.assertEqual(hit["detail"], "blaster")
        self.assertIs(dmg["detail"]["friendly"], True)
        from ufa.env import agent_credit_excluded
        self.assertTrue(agent_credit_excluded(dmg))
        self.assertEqual(o1["extra"]["items"],
                         [{"id": 7, "kind": "item_health_mega", "pos": [100.0, -40.0, 8.0],
                           "available": False, "respawn_s": 30.0}])
        self.assertEqual(validate_extra(o1, ("items",)), [])
        caps = a.capabilities()
        self.assertAlmostEqual(caps["units_per_m"], 39.37007874, places=6)
        self.assertTrue(caps["actions"]["next_weapon"])
        self.assertNotIn("extra.items", caps["obs"])       # hook field not shipped yet
        self.assertFalse(mod.HOOK_SENDS_ITEMS)

    def test_scale_alone(self):
        _m, a = _new(self.game)
        a._fix = _on("scale")
        caps = a.capabilities()
        self.assertAlmostEqual(caps["units_per_m"] * 0.0254, 1.0, places=12)
        self.assertFalse(caps["actions"]["next_weapon"])


# ------------------------------------------------------------------ red_planet_rampage
def _rpr_raw(tick, extra):
    return {"tick": tick, "time": tick / 60.0, "pos": [1, 2, 3], "yaw": 0.0, "pitch": 0.0,
            "vel": [0, 0, 0], "hp": 100.0, "hp_max": 100.0, "weapon": "gun", "ammo": 5,
            "alive": True, "crouched": False, "fov": 70.0, "actors": [], "events": [],
            "extra": extra, "eye": [1, 3.8, 3], "mag": 6, "done": False, "reason": None}


RPR = [_rpr_raw(0, {"chips": 0}),
       _rpr_raw(8, {"chips": 2, "ufa_items": [{"id": "chip3", "kind": "Chip", "pos": [5, 1, 9],
                                                "available": True}]})]


class RedPlanetRampage(_Base):
    game = "red_planet_rampage"

    def run_frames(self, inst, frames):
        return [inst._to_canonical(r) for r in frames]

    def test_off_equals_old(self):
        self.check_off_equals_old(RPR)

    def test_scale_and_items_consumer(self):
        mod, a = _new(self.game)
        a._fix = _on(*ALL)
        o0, o1 = self.run_frames(a, copy.deepcopy(RPR))
        self.assertNotIn("items", o0["extra"])
        self.assertEqual(o1["extra"]["items"], [{"id": "chip3", "kind": "Chip",
                                                 "pos": [5.0, 9.0, 1.0], "available": True}])
        caps = a.capabilities()
        self.assertEqual(caps["units_per_m"], 1.0)
        self.assertNotIn("extra.items", caps["obs"])
        self.assertFalse(mod.HOOK_SENDS_ITEMS)


# ------------------------------------------------------------------ system_hazard
def _sh_raw(tick, extra):
    return {"tick": tick, "t": tick / 60.0, "pos": [1, 1, 3], "feet": 0.0, "fwd": [0, 0, 1],
            "vel": [0, 0, 0], "hp": 26.0, "hp_max": 100.0, "ammo": 0.0, "mags": 0,
            "alive": True, "crouched": False, "fov": 60.0, "actors": [], "events": [],
            "extra": extra, "grounded": True, "frames": tick, "eye": [1, 1.783, 3],
            "aspect": 16 / 9, "done": False, "reason": None}


SH = [_sh_raw(0, {"energy_packs": 0}),
      _sh_raw(8, {"energy_packs": 0, "ufa_items": [{"id": 11, "kind": "magazine", "pos": [17, 0.2, -30],
                                                    "available": True}]})]


class SystemHazard(_Base):
    game = "system_hazard"

    def run_frames(self, inst, frames):
        return [inst._to_canonical(r) for r in frames]

    def test_off_equals_old(self):
        self.check_off_equals_old(SH)

    def test_scale_and_items_consumer(self):
        _m, a = _new(self.game)
        a._fix = _on(*ALL)
        _o0, o1 = self.run_frames(a, copy.deepcopy(SH))
        self.assertEqual(o1["extra"]["items"], [{"id": 11, "kind": "magazine",
                                                 "pos": [17.0, -30.0, 0.2], "available": True}])
        self.assertEqual(validate_extra(o1, ("items",)), [])
        caps = a.capabilities()
        self.assertEqual(caps["units_per_m"], 1.0)
        self.assertNotIn("extra.items", caps["obs"])


# ------------------------------------------------------------------ untouched games
class Untouched(unittest.TestCase):
    def test_no_switch_in_unchanged_adapters(self):
        # Edited 2026-11-17 (contract 1.4 branch, noted for the reviewer): keep_firing_3d now imports
        # the switch, filtered to contract_1_4 only, so it is byte identical under every 2026-11-14
        # group (proved in ufa/tests/test_fix_switch_wiring_c14.py).
        # Edited 2026-11-17 (contract 1.4 branch, noted for the reviewer): battle_of_bottles is now
        # wired the same way (proved no-op in ufa/tests/test_fix_switch_wiring_c14_bob.py), so both
        # former members of this loop are wired and the loop now asserts the wiring filter instead:
        # only contract_1_4 is honoured, every census group is dropped.
        for g in ("keep_firing_3d", "battle_of_bottles"):
            src = (REPO / "ufa" / "adapters" / g / "adapter.py").read_text(encoding="utf-8")
            self.assertIn('_FIX_GROUPS = frozenset({"contract_1_4"})', src, g)
            self.assertIn("self._fix = enabled_groups(config) & _FIX_GROUPS", src, g)

    def test_init_has_empty_groups(self):
        for g in ("fps2_unfa", "godot_small_fps", "openfire", "phantom_overload", "vortex_arena",
                  "red_planet_rampage", "system_hazard"):
            _m, a = _new(g)
            self.assertEqual(a._fix, frozenset(), g)
            self.assertNotIn("adapter_fixes", a.capabilities(), g)


if __name__ == "__main__":
    unittest.main()
