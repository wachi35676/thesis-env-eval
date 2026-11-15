"""Adapter fixes of 2026-11-14, family web1 (browser and three.js games).

Games: arena, ashworth_station, astra_floor, ballpoint_breach, claude_of_duty,
dead_signal_exclusion_zone, dust_corridor, forest_chung, greywatch.

No game is launched. Each adapter is built without ``launch`` and its own conversion code is
fed a hand built hook reply in the shape the adapter parses. With every fix group off, the
output is compared with the output of the adapter file as committed at git HEAD (loaded
from ``git show``), as Python values and as JSON text in key order, so "off" is proven to be
the old behaviour byte for byte. With a group on, the new fields are checked and a claimed
``extra.items`` must pass ``validate_extra(obs, ("items",), require=True)``.
"""
from __future__ import annotations

import copy
import importlib
import json
import subprocess
import sys
import types
import unittest
from pathlib import Path

from ufa.adapter_fixes import FIXES_VERSION, enabled_groups
from ufa.contract import declared_extra_keys, validate_extra

REPO = Path(__file__).resolve().parents[2]
_OLD: dict[str, types.ModuleType | None] = {}


def new_mod(game: str) -> types.ModuleType:
    return importlib.import_module(f"ufa.adapters.{game}.adapter")


def old_mod(game: str) -> types.ModuleType | None:
    """The adapter module exactly as committed at HEAD, or None when git cannot give it."""
    if game in _OLD:
        return _OLD[game]
    rel = f"ufa/adapters/{game}/adapter.py"
    try:
        src = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=REPO, capture_output=True,
                             check=True).stdout.decode("utf-8")
    except Exception:
        _OLD[game] = None
        return None
    mod = types.ModuleType(f"_old_web1_{game}")
    mod.__file__ = str(REPO / rel)
    sys.modules[mod.__name__] = mod
    exec(compile(src, str(REPO / rel), "exec"), mod.__dict__)
    _OLD[game] = mod
    return mod


def adapter(mod: types.ModuleType, groups=(), **attrs):
    a = mod.ADAPTER_CLASS()
    a._fix = frozenset(groups)
    for k, v in attrs.items():
        setattr(a, k, v)
    return a


def js(x) -> str:
    return json.dumps(x, sort_keys=False, default=str)


class OffEqualsOld:
    """Mixin. ``convert(adapter, raw)`` runs the adapter's conversion on a deep copy."""

    game = ""
    attrs: dict = {}

    def raw(self):  # pragma: no cover - overridden
        raise NotImplementedError

    def convert(self, a, raw):  # pragma: no cover - overridden
        raise NotImplementedError

    def run_both(self, groups=()):
        new = adapter(new_mod(self.game), groups, **copy.deepcopy(self.attrs))
        return new, self.convert(new, copy.deepcopy(self.raw()))

    def test_off_matches_head(self):
        old = old_mod(self.game)
        if old is None:
            self.skipTest("git HEAD copy not available")
        a_old = old.ADAPTER_CLASS()
        for k, v in copy.deepcopy(self.attrs).items():
            setattr(a_old, k, v)
        want = self.convert(a_old, copy.deepcopy(self.raw()))
        _, got = self.run_both(())
        self.assertEqual(got, want)
        self.assertEqual(js(got), js(want))
        self.assertEqual(js(adapter(new_mod(self.game), (), **copy.deepcopy(self.attrs)).capabilities()),
                         js(a_old.capabilities()))


# ---------------------------------------------------------------------------- arena

def arena_obs():
    """A step reply of arena_hook.mjs run with --bugs-obs 1 (the items fix starts it so)."""
    return {
        "tick": 40, "game_time_s": 5.3,
        "self": {"pos": [1.0, 2.0, 0.0], "yaw_deg": 10.0, "pitch_deg": 0.0, "vel": [0, 0, 0],
                 "hp": 80, "hp_max": 100, "armor": None, "weapon": "rifle", "ammo_mag": 20,
                 "ammo_reserve": None, "alive": True, "crouched": False, "fov_deg": 80.0},
        "actors": [],
        "events": [
            {"type": "hit", "tick": 40, "source": "self", "target": "Bot1", "amount": 20,
             "detail": {"weapon": "rifle", "headshot": False, "hp_before": 100, "hp_after": 80}},
            {"type": "pickup", "tick": 40, "source": "self", "target": "self", "amount": 25,
             "detail": {"kind": "health_pack", "index": 2, "item_id": 2}},
        ],
        "episode": {"done": False, "reason": None},
        "extra": {"map": "warehouse", "score": 3, "kills": 3, "reloading": True,
                  "ufa_x": {"items": [{"id": 2, "kind": "health_pack", "pos": [4.0, -5.0, 0.2],
                                       "available": False, "respawn_s": 20.0},
                                      {"id": 3, "kind": "health_pack", "pos": [9.0, 1.0, 0.2],
                                       "available": True, "respawn_s": 20.0}],
                            "overlap": False, "spawn_protected_until": 0, "clock_ms": 5300}},
    }


def arena_plain_obs():
    """The same step on the hook's default path (no --bugs-obs)."""
    o = arena_obs()
    o["events"][0]["detail"] = {"weapon": "rifle", "headshot": False}
    o["events"][1]["source"] = None
    o["events"][1]["detail"] = {"kind": "health_pack", "index": 2}
    del o["extra"]["ufa_x"]
    return o


class ArenaTests(unittest.TestCase):
    def test_off_caps_match_head(self):
        old = old_mod("arena")
        if old is None:
            self.skipTest("git HEAD copy not available")
        self.assertEqual(js(adapter(new_mod("arena")).capabilities()), js(old.ADAPTER_CLASS().capabilities()))
        a_old = old.ADAPTER_CLASS()
        a_old.config = {"bugs_obs": True}
        self.assertEqual(js(adapter(new_mod("arena"), (), config={"bugs_obs": True}).capabilities()),
                         js(a_old.capabilities()))

    def test_items_strip_back_to_default_path(self):
        a = adapter(new_mod("arena"), ("items",))
        got = a._apply_fixes(arena_obs())
        want = arena_plain_obs()
        want["extra"]["items"] = arena_obs()["extra"]["ufa_x"]["items"]
        self.assertEqual(js(got), js(want))
        caps = a.capabilities()
        self.assertIn("items", declared_extra_keys(caps))
        self.assertEqual(caps["adapter_fixes"]["version"], FIXES_VERSION)
        self.assertEqual(validate_extra(got, ("items",), require=True), [])

    def test_events_reload_and_pickup_source(self):
        a = adapter(new_mod("arena"), ("events",))
        got = a._apply_fixes(arena_plain_obs())
        self.assertIs(got["extra"]["reload_active"], True)
        self.assertEqual(got["events"][1]["source"], "self")
        self.assertIn("reload_active", declared_extra_keys(a.capabilities()))
        self.assertNotIn("items", declared_extra_keys(a.capabilities()))
        self.assertEqual(validate_extra(got, ("reload_active",), require=True), [])

    def test_bugs_obs_path_untouched_by_fixes(self):
        a = adapter(new_mod("arena"), ("items", "events"), config={"bugs_obs": True})
        caps = a.capabilities()
        old = old_mod("arena")
        if old is not None:
            a_old = old.ADAPTER_CLASS()
            a_old.config = {"bugs_obs": True}
            want = a_old.capabilities()
            caps.pop("adapter_fixes")
            self.assertEqual(js(caps), js(want))


# ---------------------------------------------------------------------------- ashworth_station

def ashworth_raw():
    return {
        "frame": 120, "gameT": 2.0, "gameState": "playing",
        "player": {"pos": [1.0, 0.0, -3.0], "vel": [0.0, 0.0, 0.0], "y": 0.0, "yaw": 0.1,
                   "pitch": 0.0, "hp": 64, "fov": 75, "onGround": True, "eye": 1.68},
        "enemies": [{"id": 7, "pos": [2.0, 0.0, -9.0], "hp": 50, "dead": False, "los": True,
                     "type": "walker", "max": 100, "yaw": 0.0}],
        "events": [{"type": "pickup", "frame": 119, "source": "self", "detail": {"kind": "med"}}],
        "weapon": "pistol", "ammo": 8, "reserve": 40,
        "wave": {"state": "fighting", "num": 2}, "score": 300, "kills": 3, "shots": 10,
        "hits": 4, "train": None, "reloading": False, "casual": False,
        "pickups": [{"kind": "med", "pos": [4.0, 0.21, -6.0]},
                    {"kind": "ammo", "pos": [-2.5, 0.17, 10.0]},
                    {"kind": "ammo", "pos": [-2.5, 0.2, 10.0]}],
        "suspends": 0, "waveCleared": 1, "fireNeedsRelease": True,
    }


class AshworthTests(OffEqualsOld, unittest.TestCase):
    game = "ashworth_station"

    def raw(self):
        return ashworth_raw()

    def convert(self, a, raw):
        return a._to_canonical(raw)

    def test_items(self):
        a, obs = self.run_both(("items",))
        items = obs["extra"]["items"]
        self.assertEqual([i["kind"] for i in items], ["medkit", "ammo", "ammo"])
        self.assertEqual(items[0]["pos"], [4.0, 6.0, 0.21])          # contract frame (x, -z, y)
        self.assertEqual(items[0]["game_kind"], "med")
        self.assertEqual(items[2]["id"], items[1]["id"] + "#1")      # same ground spot, bob only
        self.assertEqual(obs["extra"]["pickups"], self.convert(adapter(new_mod(self.game)), self.raw())["extra"]["pickups"])
        self.assertIn("items", declared_extra_keys(a.capabilities()))
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])

    def test_item_id_stable_across_bob(self):
        m = new_mod(self.game)
        r1 = m.pickup_items([{"kind": "ammo", "pos": [1.0, -2.0, 0.135]}])
        r2 = m.pickup_items([{"kind": "ammo", "pos": [1.0, -2.0, 0.225]}])
        self.assertEqual(r1[0]["id"], r2[0]["id"])


# ---------------------------------------------------------------------------- astra_floor

def astra_raw():
    return {
        "frame": 300, "pos": [0.0, 0.0, 5.0], "vel": [0.0, 0.0, 0.0], "mode": "playing",
        "enemies": [{"id": 1, "pos": [3.0, 0.0, 1.0], "kind": 0, "hp": 20, "dead": False,
                     "los": True, "aim": 1.2, "max": 40, "yaw": 0.0}],
        "events": [{"type": "weapon_fired", "frame": 299, "source": "player"}],
        "clock": 12.5, "yaw": 0.0, "pitch": 0.0, "health": 90, "armor": None,
        "weapon": "pistol", "ammo": 0, "reserve": 24, "fov": 70, "wave": 1, "cash": 300,
        "kills": 2, "remaining": 5, "pending": 0, "stamina": 1.0, "grenades": 0,
        "medicalKits": 3, "owned": ["pistol"], "reloading": True, "eye_y": 1.7,
        "fireNeedsRelease": True, "errors": [],
    }


class AstraTests(OffEqualsOld, unittest.TestCase):
    game = "astra_floor"

    def raw(self):
        return astra_raw()

    def convert(self, a, raw):
        return a._to_canonical(raw)

    def test_events_reload_active(self):
        a, obs = self.run_both(("events",))
        self.assertIs(obs["extra"]["reload_active"], True)
        self.assertIn("reload_active", declared_extra_keys(a.capabilities()))
        self.assertEqual(validate_extra(obs, ("reload_active",), require=True), [])

    def test_bug_obs_unchanged_with_events(self):
        a = adapter(new_mod(self.game), ("events",), config={"bug_obs": True})
        b = adapter(new_mod(self.game), (), config={"bug_obs": True})
        self.assertEqual(js(a._to_canonical(astra_raw())), js(b._to_canonical(astra_raw())))


# ---------------------------------------------------------------------------- ballpoint_breach

def ballpoint_raw():
    return {
        "tick": 50, "game_time_s": 3.0, "mode": "playing",
        "self": {"pos": [0.0, 0.0, 0.0], "vel": [0.0, 0.0, 0.0], "yaw": 0.0, "pitch": 0.0,
                 "hp": 70, "hp_max": 100, "weapon": "shotgun", "mag": 2, "reserve": 10,
                 "fov": 75, "grounded": True, "phase": "reloading", "cam_yaw": 0.0,
                 "cam_pitch": 0.0, "eye": [0.0, 1.58, 0.0], "aspect": 1.77},
        "actors": [{"id": "e1", "pos": [1.0, 0.0, -4.0], "hp": 30, "alive": True, "los": True,
                    "kind": "doodle", "state": "chase", "hp_max": 30}],
        "events": [{"type": "pickup", "tick": 49, "source": "player", "target": "ammo",
                    "detail": {"health": 0, "ammo": 28}}],
        "extra": {},
    }


class BallpointTests(OffEqualsOld, unittest.TestCase):
    game = "ballpoint_breach"
    attrs = {"_t0_tick": 10, "_t0_time": 1.0}

    def raw(self):
        return ballpoint_raw()

    def convert(self, a, raw):
        return a._to_canonical(raw)

    def test_events(self):
        a, obs = self.run_both(("events",))
        self.assertIs(obs["extra"]["reload_active"], True)
        self.assertEqual(obs["events"][0]["detail"]["kind"], "ammo")
        self.assertIn("reload_active", declared_extra_keys(a.capabilities()))
        self.assertEqual(validate_extra(obs, ("reload_active",), require=True), [])

    def test_items_not_claimed_without_a_source(self):
        a, obs = self.run_both(("items",))
        self.assertNotIn("items", obs["extra"])
        self.assertNotIn("items", declared_extra_keys(a.capabilities()))

    def test_items_from_future_hook_field(self):
        raw = ballpoint_raw()
        raw["supplies"] = [{"id": "ammo-crate", "kind": "ammo", "p": [3.0, 0.5, -2.0], "cd": 0, "rs": 25},
                           {"id": "mix-1", "kind": "mixed", "p": [1.0, 0.5, 4.0], "cd": 7.5, "rs": 30}]
        a = adapter(new_mod(self.game), ("items",), **self.attrs)
        obs = a._to_canonical(raw)
        items = obs["extra"]["items"]
        self.assertEqual(items[0]["pos"], [3.0, 2.0, 0.5])
        self.assertEqual([i["available"] for i in items], [True, False])
        self.assertEqual(items[1]["kind"], "health_ammo_mixed")
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])

    def test_items_with_bug_obs(self):
        a = adapter(new_mod(self.game), ("items",), config={"bug_obs": True}, _bug_obs=True, **self.attrs)
        a._call = lambda msg: {"grapple": False, "supplies": [
            {"id": "hp-1", "kind": "health", "p": [2.0, 0.4, 2.0], "cd": 0, "rs": 20}]}
        obs = a._to_canonical(ballpoint_raw())
        a._add_bug_obs(obs)
        self.assertEqual(obs["extra"]["items"][0]["kind"], "health")
        self.assertIn("items", declared_extra_keys(a.capabilities()))
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])


# ---------------------------------------------------------------------------- claude_of_duty

def cod_state():
    return {
        "tick": 100, "elapsed": 10.0, "dead": False, "events": [],
        "actors": [{"id": "s1", "pos": [5.0, 0.0, -5.0], "hp": 100, "alive": True, "team": 2, "los": False}],
        "pos": [0.0, 0.0, 0.0], "yaw": 0.0, "pitch": 0.0, "vel": [0.0, 0.0, 0.0],
        "hp": 100, "hp_max": 100, "weapon": "rifle", "mag": 0, "reserve": 90,
        "stance": "stand", "fov": 70, "reloading": True, "reloads": 1, "ai_on_ai_hits": 0,
        "fire_mode": "auto", "frame": 800, "eye": 1.62, "score_us": 1,
    }


class ClaudeOfDutyTests(OffEqualsOld, unittest.TestCase):
    game = "claude_of_duty"
    attrs = {"_tick0": 90, "_t0": 9.0, "_made": 6}

    def raw(self):
        return cod_state()

    def convert(self, a, raw):
        return a._to_canonical(raw)

    def test_events_reload_active(self):
        a, obs = self.run_both(("events",))
        self.assertIs(obs["extra"]["reload_active"], True)
        self.assertIn("reload_active", declared_extra_keys(a.capabilities()))
        self.assertEqual(validate_extra(obs, ("reload_active",), require=True), [])

    def test_bug_obs_unchanged_with_events(self):
        a = adapter(new_mod(self.game), ("events",), config={"bug_obs": True}, **self.attrs)
        b = adapter(new_mod(self.game), (), config={"bug_obs": True}, **self.attrs)
        self.assertEqual(js(a._to_canonical(cod_state())), js(b._to_canonical(cod_state())))
        ca, cb = a.capabilities(), b.capabilities()
        ca.pop("adapter_fixes")
        self.assertEqual(js(ca), js(cb))


# ---------------------------------------------------------------------------- dead_signal

def ds_raw():
    return {
        "tick": 400, "events": [{"type": "pickup", "tick": 399, "source": "self", "detail": {"item": "crate"}},
                                {"type": "pickup", "tick": 399, "source": "self", "amount": 6,
                                 "detail": {"item": "ammo_drop"}}],
        "weaponStats": {"shots": 12, "hits": 5},
        "actors": [{"id": "z1", "x": 3.0, "y": 0.0, "z": -4.0, "hp": 40, "alive": True, "los": True}],
        "state": "playing", "mission": {"time": 33.0, "outcome": None},
        "pos": {"x": 0.0, "y": 0.0, "z": 0.0}, "yaw": 0.0, "pitch": 0.0,
        "vel": {"x": 0.0, "y": 0.0, "z": 0.0}, "health": 90, "maxHealth": 100, "armor": 10,
        "weapon": "rifle", "mag": 10, "reserve": 60, "alive": True, "crouched": False, "fov": 70,
        "eyeY": 1.6, "cash": 0, "grenades": 1, "plates": 0, "stats": {}, "grounded": True,
        "sprinting": False,
    }


class DeadSignalTests(OffEqualsOld, unittest.TestCase):
    game = "dead_signal_exclusion_zone"
    attrs = {"_t0": 100, "_prev_ws": {"shots": 10, "hits": 5}, "_mt0": 1.0}

    def raw(self):
        return ds_raw()

    def convert(self, a, raw):
        return a._to_canonical(raw)

    def test_events_pickup_kind(self):
        a, obs = self.run_both(("events",))
        kinds = [e["detail"]["kind"] for e in obs["events"] if e["type"] == "pickup"]
        self.assertEqual(kinds, ["crate", "ammo_drop"])
        self.assertNotIn("reload_active", obs["extra"])            # queued hook change
        self.assertNotIn("reload_active", declared_extra_keys(a.capabilities()))


# ---------------------------------------------------------------------------- dust_corridor

def dust_obs():
    return {
        "tick": 16, "game_time_s": 0.13,
        "self": {"pos": [0, 0, 0], "yaw_deg": 0.0, "pitch_deg": 0.0, "vel": [0, 0, 0], "hp": 90,
                 "hp_max": 100, "armor": None, "weapon": "rifle", "ammo_mag": 0, "ammo_reserve": 60,
                 "alive": True, "crouched": False, "fov_deg": 70.0},
        "actors": [],
        "events": [{"type": "damage_taken", "tick": 16, "source": "7", "target": "self", "amount": 10,
                    "detail": {"kind": "bullet", "self_damage": False, "friendly_fire": False, "hazard": False}}],
        "episode": {"done": False, "reason": None},
        "extra": {"reloading": True},
    }


class DustCorridorTests(unittest.TestCase):
    def test_off_is_identity(self):
        a = adapter(new_mod("dust_corridor"))
        self.assertEqual(js(a._apply_fixes(dust_obs())), js(dust_obs()))
        old = old_mod("dust_corridor")
        if old is not None:
            self.assertEqual(js(a.capabilities()), js(old.ADAPTER_CLASS().capabilities()))

    def test_events(self):
        a = adapter(new_mod("dust_corridor"), ("events",))
        obs = a._apply_fixes(dust_obs())
        self.assertIs(obs["extra"]["reload_active"], True)
        self.assertIs(obs["events"][0]["detail"]["friendly"], False)
        self.assertIn("reload_active", declared_extra_keys(a.capabilities()))
        self.assertEqual(validate_extra(obs, ("reload_active",), require=True), [])


# ---------------------------------------------------------------------------- forest_chung

class ForestChungTests(unittest.TestCase):
    def test_off_caps_match_head(self):
        a = adapter(new_mod("forest_chung"))
        self.assertIsNone(a.capabilities()["units_per_m"])
        old = old_mod("forest_chung")
        if old is not None:
            self.assertEqual(js(a.capabilities()), js(old.ADAPTER_CLASS().capabilities()))

    def test_default_groups_do_not_estimate(self):
        g = enabled_groups({"adapter_fixes": True}, environ={})
        a = adapter(new_mod("forest_chung"), g)
        self.assertIsNone(a.capabilities()["units_per_m"])

    def test_scale_estimate(self):
        a = adapter(new_mod("forest_chung"), ("scale_estimate",))
        caps = a.capabilities()
        self.assertIsNone(caps["units_per_m"])            # held by ruling H46
        self.assertNotIn("units_per_m_basis", caps)
        self.assertIn("9088", caps["adapter_fixes"]["scale_estimate"]["eye_source"])
        self.assertIs(caps["fire_release"], True)
        self.assertEqual(caps["adapter_fixes"]["groups"], ["scale_estimate"])


# ---------------------------------------------------------------------------- greywatch

def gw_raw():
    return {
        "tick": 480, "pos": [10.0, 2.0, 20.0], "clock": 8.0, "state": "playing", "winner": None,
        "bots": [{"id": 0, "team": 0, "pos": [12.0, 2.0, 22.0], "center": [12.0, 3.0, 22.0], "hp": 0,
                  "alive": False, "hostile": False, "los": False},
                 {"id": 3, "team": 1, "pos": [30.0, 2.0, 40.0], "center": [30.0, 3.0, 40.0], "hp": 0,
                  "alive": False, "hostile": True, "los": False}],
        "events": [{"type": "kill", "tick": 479, "source": "self", "target": "bot0", "detail": None},
                   {"type": "kill", "tick": 479, "source": "self", "target": "bot3", "detail": None},
                   {"type": "kill", "tick": 479, "source": "self", "target": "bot9", "detail": None},
                   {"type": "objective", "tick": 479, "source": None, "target": "A",
                    "detail": {"point": "A", "owner": 0, "was": None}}],
        "yaw": 0.0, "pitch": 0.0, "hp": 100, "hpMax": 100, "weapon": "rifle", "ammo": 30,
        "alive": True, "crouched": False, "fov": 1.0, "map": "hollowmere", "team": 0,
        "tickets": [100, 100], "points": [{"id": "A", "owner": 0, "pos": [-50.0, 4.0, 60.0]}],
        "grounded": True, "fireNeedsRelease": False, "eye": [10.0, 3.55, 20.0], "reloading": False,
        "mag": 30, "floorY": 2.0, "seat": 0, "rendered": 8, "renderErrors": 0, "renderError": None,
    }


class GreywatchTests(OffEqualsOld, unittest.TestCase):
    game = "greywatch"
    attrs = {"_last": None}

    def raw(self):
        return gw_raw()

    def convert(self, a, raw):
        return a._to_canonical(raw)

    def test_events(self):
        a, obs = self.run_both(("events",))
        kills = [e for e in obs["events"] if e["type"] == "kill"]
        self.assertEqual(kills[0]["detail"], {"friendly": True})
        self.assertEqual(kills[1]["detail"], {"friendly": False})
        self.assertIsNone(kills[2]["detail"])                       # victim not listed this step
        p = obs["extra"]["points"][0]
        self.assertEqual(p["pos"], [-50.0, 60.0, 4.0])
        self.assertEqual(p["game_pos"], [-50.0, 4.0, 60.0])
        self.assertEqual(a.capabilities()["adapter_fixes"]["groups"], ["events"])


if __name__ == "__main__":
    unittest.main()
