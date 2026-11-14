"""Adapter fixes of 2026-11-14, quake family (ufa/adapter_fixes.py).

Pure conversion tests, no game is launched. Each adapter is built with its constructor only
and fed hand built hook replies in the shape its own ``_to_canonical`` and ``_events`` parse.
For every game two things are checked: with no fix group on, the observation, the events and
the capabilities keep the census shape (no new key, the old values), and with the groups on
the new fields are right and ``validate_extra`` is clean wherever ``extra.items`` is claimed.

The fixture builders (``FIXTURES``) are also used by a one off comparison against the pinned
adapter files, so they only touch attributes the old adapters already had.
"""
from __future__ import annotations

import copy
import unittest
from typing import Any, Callable

from ufa.adapter_fixes import FIXES_VERSION, enabled_groups
from ufa.contract import declared_extra_keys, validate_extra

ALL = ["items", "scale", "events", "scale_estimate", "aim_target"]


def _fix(a: Any, groups: list[str] | None) -> None:
    """Set the groups as ``launch`` would, without launching."""
    a._fix = enabled_groups({"adapter_fixes": groups} if groups is not None else {}, environ={})


# ------------------------------------------------------------------ fixtures, one per game
# Each returns a list of observations from a fresh adapter: (adapter, [obs, ...]).

def fx_alien_arena(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.cfg = {"map": "dm-deathray", "tickrate": 100, "max_steps": 0}
    _fix(a, groups)
    st = {"f": 100, "t": 1000.0, "inter": 0, "cn": 1, "spawned": 1, "alive": 1,
          "pos": [1.0, 2.0, 3.0], "vel": [0.0, 0.0, 0.0], "ang": [10.0, 5.0], "hp": 100,
          "hpmax": 100, "armor": 0, "ammo": 10, "ammo_ok": 1, "ducked": 0, "vh": 22, "fov": 90.0,
          "ground": 1, "score": 0, "weapon": "weapon_blaster", "shots": 0, "hits": 0,
          "dmg_out": 0, "dmg_in": 0, "dmg_self": 0, "dmg_world": 0, "d_kills": 0, "d_deaths": 0,
          "d_pick": 0, "victim": 0, "killer": 0, "mod": 0, "attacker": 0, "pick": "",
          "p": [{"cn": 2, "name": "Cyborg", "team": 2, "pos": [5.0, 5.0, 5.0], "hp": 100,
                 "alive": 1, "los": 1, "score": 0}]}
    a._items = [{"c": "item_health", "pos": [10.0, 20.0, 30.0]},
                {"c": "weapon_rocketlauncher", "pos": [-5.0, 0.0, 8.0]}]
    a._last, a._fresh, a._boot_seed = st, True, 7
    out = [a.reset(7)]
    st2 = dict(st, f=113, t=1130.0, shots=-93, d_pick=1, pick="item_health")
    st3 = dict(st, f=126, t=1260.0, shots=3)
    for s in (st2, st3):
        a._tick = int(s["f"]) - a._f0
        out.append(a._to_canonical(s, a._events(s)))
    return a, out


def _quake_self(**kw: Any) -> dict:
    s = {"deadflag": 0, "health": 100, "v_angle": [0.0, 90.0, 0.0], "weapon": 1,
         "pos": [0.0, 0.0, 24.0], "vel": [0.0, 0.0, 0.0], "max_health": 100, "armor": 0,
         "currentammo": 25, "view_ofs": 22.0, "items": 4097, "ammo": [25, 0, 0, 0], "frags": 0}
    s.update(kw)
    return s


def _pick_ev(frame: int, detail: Any = None) -> dict:
    return {"type": "pickup", "tick": frame, "source": "self", "target": None, "amount": 0,
            "detail": detail}


def fx_audioquake(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.config = {"map": "agdm01", "mode": "deathmatch 1", "max_steps": 0}
    _fix(a, groups)
    r1 = {"frame": 8, "sv_time": 1.0, "map": "agdm01", "self": _quake_self(), "actors": [],
          "events": []}
    r2 = {"frame": 16, "sv_time": 1.133, "map": "agdm01",
          "self": _quake_self(items=4097 | 2, ammo=[30, 0, 0, 0], health=125),
          "actors": [{"id": 3, "client": 1, "bot": 1, "team": 0, "pos": [9.0, 9.0, 9.0],
                      "health": 100, "deadflag": 0, "los": 1, "name": "b"}],
          "events": [_pick_ev(15)]}
    out = []
    for r in (r1, r2):
        out.append(a._to_canonical(r))
    return a, out


def fx_open_quartz(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.config = {"map": "void1", "max_steps": 0}
    a._t0 = 1.0
    _fix(a, groups)
    r1 = {"frame": 8, "sv_time": 1.0, "map": "void1", "self": _quake_self(cn="player"),
          "actors": [], "events": []}
    r2 = {"frame": 16, "sv_time": 1.133, "map": "void1",
          "self": _quake_self(cn="player", items=4097 | 32, ammo=[25, 0, 5, 0], armor=50),
          "actors": [], "events": [_pick_ev(15)]}
    return a, [a._to_canonical(r1), a._to_canonical(r2)]


def fx_librequake(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.config = {"map": "lq_e0m6", "max_steps": 0}
    _fix(a, groups)
    r1 = {"frame": 8, "sv_time": 1.0, "map": "lq_e0m6", "self": _quake_self(),
          "actors": [], "events": [], "counts": [0, 10, 0, 2]}
    r2 = {"frame": 16, "sv_time": 1.133, "map": "lq_e0m6",
          "self": _quake_self(ammo=[45, 0, 0, 0]),
          "actors": [{"id": 41, "pos": [1.0, 1.0, 1.0], "health": 200, "deadflag": 0, "los": 1,
                      "name": "monster_ogre"}],
          "events": [_pick_ev(15, "items_0")], "counts": [0, 10, 0, 2]}
    return a, [a._to_canonical(r1), a._to_canonical(r2)]


def _xon_self(**kw: Any) -> dict:
    s = {"num": 1, "cn": "player", "pos": [0.0, 0.0, 24.0], "vel": [0.0, 0.0, 0.0],
         "v_angle": [5.0, 90.0, 0.0], "cl_angle": [6.0, 91.0], "view_ofs": 35.0,
         "health": 100.0, "health_limit": 200.0, "armor": 0.0, "wid": 3, "swid": 3,
         "clip_load": 0, "clip_size": 0, "ammo": [10, 0, 0, 0, 0], "items": 0,
         "weapons": [6, 0, 0], "deadflag": 0, "frags": 0, "crouch": 0, "flags": 0, "team": 0,
         "hit_total": 0, "wname": "shotgun", "aname": "shells", "name": "ufa"}
    s.update(kw)
    return s


def fx_xonotic(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.config = {"map": "stormkeep", "max_steps": 0}
    a._t0 = 1.0
    _fix(a, groups)
    r1 = {"frame": 8, "sv_time": 1.0, "map": "stormkeep", "self": _xon_self(), "actors": [],
          "events": []}
    r2 = {"frame": 16, "sv_time": 1.133, "map": "stormkeep",
          "self": _xon_self(weapons=[6 | 64, 0, 0], ammo=[10, 0, 15, 0, 0], health=125.0),
          "actors": [], "events": [_pick_ev(15)]}
    return a, [a._to_canonical(r1), a._to_canonical(r2)]


def fx_nquake(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.cfg = {}
    _fix(a, groups)
    s = {"weapon": "shotgun", "pos": [0.0, 0.0, 24.0], "vel": [0.0, 0.0, 0.0], "yaw": 90.0,
         "pitch": 0.0, "hp": 100, "hpmax": 100, "armor": 0, "ammo": 25, "alive": 1,
         "eye": 22.0, "frags": 0, "shells": 25, "nails": 0, "rockets": 0, "cells": 0,
         "items": 4097, "armortype": 0, "ground": 1, "water": 0}
    r = {"s": s, "tick": 10, "t": 0.13, "actors": [], "events": [], "done": False,
         "map": "aerowalk", "name": "agent"}
    return a, [a._to_canonical(r)]


def fx_nazi_zombies_portable(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.config = {"map": "nzp_warehouse", "max_steps": 0}
    _fix(a, groups)
    me = {"v_angle": [0.0, 0.0, 0.0], "weapon": 1, "origin": [0.0, 0.0, 0.0],
          "velocity": [0.0, 0.0, 0.0], "health": 150, "max_health": 150, "currentmag": 8,
          "currentammo": 32, "downed": 0, "stance": 0, "view_ofs": [0.0, 0.0, 32.0],
          "points": 500, "score": 0, "kills": 0, "perks": 0, "zoom": 0, "buttons": [0, 0]}
    it = [[12, "buy_weapon", 100.0, 200.0, 40.0, 1, 0, 200, 0],
          [13, "weapon_wall", 100.0, 200.0, 40.0, 0, 0, 200, 0],
          [20, "buy_weapon", -50.0, 0.0, 40.0, 1, 0, 1000, 0],
          [30, "door", 0.0, 50.0, 0.0, 3, 0, 750, 0]]
    raw = {"tick": 8, "sv_time": 1.0, "map": "nzp_warehouse", "active": 1, "me": me, "z": [],
           "it": it, "g": {"rounds": 1}, "hl": {}}
    return a, [a._to_canonical(raw)]


def fx_et_legacy(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.cfg = {"map": "oasis", "kticks": 4, "max_steps": 0}
    _fix(a, groups)
    ag = {"cn": 0, "pos": [0.0, 0.0, 0.0], "alive": 1, "ang": [0.0, 0.0], "hp": 125,
          "hpmax": 125, "weapon": 1, "clip": 0, "ammo": 1, "pmf": 0, "vel": [0.0, 0.0, 0.0],
          "team": 1, "vh": 40, "class": 1}
    objs = [{"n": 156, "pos": [8577, 5696, -120], "team": 0, "spawnflags": 64, "count": 0,
             "name": "Axis Command Post"},
            {"n": 328, "pos": [4182, 7470, -456], "team": 10, "spawnflags": 35, "count": 0,
             "name": "Health and Ammo Cabinets"}]
    st1 = {"time": 1000, "agents": [ag], "players": [], "objectives": objs, "gamestate": 0}
    st2 = dict(st1, agents=[dict(ag, weapon=3, clip=30, ammo=0)])
    return a, [a._to_canonical(st1, []), a._to_canonical(st2, [])]


def fx_world_of_padman(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.cfg = {"map": "wop_backyard", "kticks": 7, "max_steps": 0, "spawn_steps": 5}
    _fix(a, groups)
    a._items = [{"class": "weapon_boaster", "pos": [-300.0, -1466.0, -208.9]},
                {"class": "item_health", "pos": [0.0, 10.0, 0.0]}]
    a._v13 = False
    a._item_rows = [{"id": n, "kind": it.get("class"), "pos": list(it["pos"]), "respawn_s": None}
                    for n, it in enumerate(a._items)]
    a._item_kind = {r["id"]: r["kind"] for r in a._item_rows}
    ag = {"cn": 0, "pos": [0.0, 0.0, 0.0], "alive": 1, "ang": [0.0, 0.0], "hp": 100,
          "hpmax": 100, "weapon": 2, "ammo": 10, "pmf": 0, "vel": [0.0, 0.0, 0.0], "vh": 26}
    st = {"time": 1000, "agent": ag, "players": [], "items_up": "10"}
    a._last, a._fresh, a._boot_seed = st, True, 3
    out = [a.reset(3)]
    st2 = {"time": 1133, "players": [], "items_up": "01",
           "agent": dict(ag, weapon=3, dmg_recs=[[1, 10.0, 2, 1], [2, 5.0, 2, 0]])}
    a._tick += 7
    out.append(a._to_canonical(st2, a._events(st2)))
    return a, out


def fx_unvanquished(mod: Any, groups: list[str] | None) -> tuple[Any, list[dict]]:
    a = mod.ADAPTER_CLASS()
    a.cfg = {"map": "plat23", "kticks": 7, "max_steps": 0}
    _fix(a, groups)
    ag = {"pos": [0.0, 0.0, 0.0], "alive": 1, "spawned": 1, "ang": [0.0, 0.0], "hp": 100,
          "hpmax": 100, "weapon": "rifle", "ammo": 30, "clips": 3, "maxammo": 30, "pmf": 0,
          "team": 2, "vh": 24}
    st = {"time": 1000, "agent": ag, "players": [], "buildables": [],
          "ev": [{"e": "out", "tgt": 5, "kind": "client", "rel": "team", "amt": 10.0, "mod": 1},
                 {"e": "out", "tgt": 6, "kind": "client", "rel": "enemy", "amt": 5.0, "mod": 1},
                 {"e": "in", "src": 6, "kind": "client", "rel": "enemy", "amt": 7.0, "mod": 1}]}
    return a, [a._to_canonical(st, a._events(st))]


FIXTURES: dict[str, Callable[[Any, list[str] | None], tuple[Any, list[dict]]]] = {
    "alien_arena": fx_alien_arena, "audioquake": fx_audioquake, "open_quartz": fx_open_quartz,
    "librequake": fx_librequake, "xonotic": fx_xonotic, "nquake": fx_nquake,
    "nazi_zombies_portable": fx_nazi_zombies_portable, "et_legacy": fx_et_legacy,
    "world_of_padman": fx_world_of_padman, "unvanquished": fx_unvanquished,
}


def _mod(game: str) -> Any:
    import importlib
    return importlib.import_module(f"ufa.adapters.{game}.adapter")


def _run(game: str, groups: list[str] | None) -> tuple[Any, list[dict]]:
    return FIXTURES[game](_mod(game), groups)


def _ev(obs: dict, t: str) -> list[dict]:
    return [e for e in obs["events"] if e["type"] == t]


class OffIsCensus(unittest.TestCase):
    """With no group on (default, explicit off, or an empty list) nothing new appears."""

    def test_off_equals_default_and_empty_list(self):
        for game in FIXTURES:
            with self.subTest(game=game):
                a0, o0 = _run(game, None)
                a1, o1 = _run(game, [])
                self.assertEqual(o0, o1)
                self.assertEqual(a0.capabilities(), a1.capabilities())
                self.assertNotIn("adapter_fixes", a0.capabilities())

    def test_off_keeps_old_shapes(self):
        _, o = _run("alien_arena", None)
        self.assertEqual(o[0]["extra"]["items"][0], {"c": "item_health", "pos": [10.0, 20.0, 30.0]})
        self.assertNotIn("items", o[1]["extra"])
        self.assertEqual(_ev(o[1], "weapon_fired")[0]["amount"], -93.0)
        for game in ("audioquake", "open_quartz", "librequake", "xonotic", "nquake"):
            with self.subTest(game=game):
                _, o = _run(game, None)
                self.assertIsInstance(o[-1]["extra"]["items"], int)
                self.assertNotIn("item_bits", o[-1]["extra"])
        _, o = _run("audioquake", None)
        self.assertIsNone(_ev(o[1], "pickup")[0]["detail"])
        _, o = _run("librequake", None)
        self.assertEqual(_ev(o[1], "pickup")[0]["detail"], "items_0")
        a, o = _run("xonotic", None)
        self.assertEqual(o[0]["self"]["hp_max"], 200.0)
        self.assertEqual(o[0]["self"]["yaw_deg"], 90.0)
        _, o = _run("nazi_zombies_portable", None)
        self.assertNotIn("items", o[0]["extra"])
        _, o = _run("et_legacy", None)
        self.assertEqual((o[0]["self"]["ammo_mag"], o[0]["self"]["ammo_reserve"]), (0, 1))
        self.assertNotIn("items", o[0]["extra"])
        _, o = _run("world_of_padman", None)
        self.assertEqual(o[0]["extra"]["items"][0], {"class": "weapon_boaster",
                                                     "pos": [-300.0, -1466.0, -208.9]})
        self.assertNotIn("items", o[1]["extra"])
        self.assertNotIn("fire_needs_release", o[1]["extra"])
        self.assertNotIn("friendly", _ev(o[1], "damage_dealt")[0]["detail"])
        a, o = _run("unvanquished", None)
        self.assertEqual(a.capabilities()["units_per_m"], 40.0)
        d = _ev(o[0], "damage_dealt")[0]["detail"]
        self.assertEqual(d["kind"], "client")
        self.assertNotIn("friendly", d)

    def test_capabilities_claims_unchanged_when_off(self):
        for game in FIXTURES:
            with self.subTest(game=game):
                a, _ = _run(game, None)
                self.assertEqual(declared_extra_keys(a.capabilities()),
                                 declared_extra_keys(_mod(game).ADAPTER_CLASS().capabilities()))


class OnIsFixed(unittest.TestCase):
    def _items_ok(self, game: str, groups: list[str] | None = None) -> tuple[Any, list[dict]]:
        a, o = _run(game, groups or ["items"])
        caps = a.capabilities()
        self.assertEqual(caps["adapter_fixes"]["version"], FIXES_VERSION)
        self.assertIn("extra.items", caps["obs"])
        for obs in o:
            self.assertEqual(validate_extra(obs, ("items",), require=True), [])
        return a, o

    def test_alien_arena(self):
        a, o = self._items_ok("alien_arena")
        self.assertEqual([r["kind"] for r in o[1]["extra"]["items"]],
                         ["item_health", "weapon_rocketlauncher"])
        self.assertEqual(o[0]["extra"]["items"], o[2]["extra"]["items"])
        self.assertEqual(o[1]["extra"]["items"][0]["id"], "s0")
        self.assertIsNone(o[1]["extra"]["items"][0]["available"])
        _, o = _run("alien_arena", ["events"])
        self.assertEqual(_ev(o[1], "weapon_fired"), [])
        self.assertEqual(_ev(o[2], "weapon_fired")[0]["amount"], 3.0)

    def test_item_bits_move(self):
        for game in ("audioquake", "open_quartz", "librequake", "xonotic", "nquake"):
            with self.subTest(game=game):
                _, o = _run(game, ["events"])
                ex = o[-1]["extra"]
                self.assertNotIn("items", ex)
                self.assertIsInstance(ex["item_bits"], int)
                self.assertEqual(validate_extra(o[-1]), [])

    def test_pickup_kinds(self):
        _, o = _run("audioquake", ["events"])
        d = _ev(o[1], "pickup")[0]["detail"]
        self.assertEqual(d["kinds"], ["weapon_super_shotgun", "health", "ammo_shells"])
        self.assertEqual(d["kind"], "weapon_super_shotgun")
        _, o = _run("open_quartz", ["events"])
        self.assertEqual(_ev(o[1], "pickup")[0]["detail"]["kinds"],
                         ["weapon_rocket_launcher", "armor", "ammo_rockets"])
        _, o = _run("librequake", ["events"])
        d = _ev(o[1], "pickup")[0]["detail"]
        self.assertEqual((d["kind"], d["hook"]), ("ammo_shells", "items_0"))
        _, o = _run("xonotic", ["events"])
        self.assertEqual(_ev(o[1], "pickup")[0]["detail"]["kinds"],
                         ["weapon", "health", "ammo_rockets"])

    def test_xonotic_hp_max_and_view(self):
        _, o = _run("xonotic", ["events"])
        self.assertEqual(o[0]["self"]["hp_max"], 100.0)
        self.assertEqual(o[0]["self"]["yaw_deg"], 90.0)
        _, o = _run("xonotic", ["aim_target"])
        self.assertEqual((o[0]["self"]["yaw_deg"], o[0]["self"]["pitch_deg"]), (91.0, -6.0))
        self.assertEqual(o[0]["self"]["hp_max"], 200.0)
        _, o = _run("xonotic", ALL)
        self.assertEqual(validate_extra(o[-1]), [])

    def test_nazi_zombies_portable(self):
        _, o = self._items_ok("nazi_zombies_portable")
        rows = o[0]["extra"]["items"]
        self.assertEqual([(r["id"], r["kind"], r["available"], r["cost"]) for r in rows],
                         [(12, "buy_weapon", True, 200.0), (20, "buy_weapon", False, 1000.0)])
        self.assertEqual(rows[0]["pos"], [100.0, 200.0, 40.0])
        self.assertEqual(o[0]["extra"]["interactables"][0][0], 12)

    def test_et_legacy(self):
        _, o = self._items_ok("et_legacy")
        self.assertEqual(o[0]["extra"]["items"],
                         [{"id": 328, "kind": "health_and_ammo_cabinets",
                           "pos": [4182.0, 7470.0, -456.0], "available": None,
                           "name": "Health and Ammo Cabinets"}])
        _, o = _run("et_legacy", ["events"])
        self.assertEqual((o[0]["self"]["weapon"], o[0]["self"]["ammo_mag"],
                          o[0]["self"]["ammo_reserve"]), ("knife", None, None))
        self.assertEqual((o[1]["self"]["ammo_mag"], o[1]["self"]["ammo_reserve"]), (30, 0))

    def test_world_of_padman(self):
        _, o = self._items_ok("world_of_padman")
        self.assertEqual([r["available"] for r in o[0]["extra"]["items"]], [True, False])
        self.assertEqual([r["available"] for r in o[1]["extra"]["items"]], [False, True])
        self.assertEqual(o[1]["extra"]["items"][1]["kind"], "item_health")
        _, o = _run("world_of_padman", ["events"])
        team, enemy = _ev(o[1], "damage_dealt")
        self.assertTrue(team["detail"]["friendly"])
        self.assertTrue(team["detail"]["friendly_fire"])
        self.assertNotIn("friendly", enemy["detail"])
        self.assertTrue(o[0]["extra"]["fire_needs_release"])       # weapon 2, the Nipper
        self.assertFalse(o[1]["extra"]["fire_needs_release"])      # weapon 3, the Pumper

    def test_world_of_padman_nipper(self):
        mod = _mod("world_of_padman")
        self.assertEqual(mod.WEAPONS[2], "nipper")
        _, o = _run("world_of_padman", ["events"])
        # the reset observation holds weapon 2, the Nipper
        self.assertEqual(o[0]["self"]["weapon"], "nipper")

    def test_unvanquished(self):
        a, o = _run("unvanquished", ["events"])
        team, enemy = _ev(o[0], "damage_dealt")
        self.assertEqual((team["detail"]["kind"], team["detail"]["target_kind"]), ("team", "client"))
        self.assertTrue(team["detail"]["friendly"])
        self.assertEqual((enemy["detail"]["kind"], enemy["detail"]["target_kind"]), ("enemy", "client"))
        self.assertNotIn("friendly", enemy["detail"])
        from ufa.env import agent_credit_excluded
        self.assertTrue(agent_credit_excluded(team))
        self.assertFalse(agent_credit_excluded(enemy))
        self.assertEqual(a.capabilities()["units_per_m"], 40.0)
        a, _ = _run("unvanquished", ["scale_estimate"])
        self.assertAlmostEqual(a.capabilities()["units_per_m"], 30.0, places=9)   # 48 / 1.6, ruling H46

    def test_all_groups_validate(self):
        for game in FIXTURES:
            with self.subTest(game=game):
                a, o = _run(game, ALL)
                keys = declared_extra_keys(a.capabilities())
                for obs in o:
                    self.assertEqual(validate_extra(obs, keys, require=True), [])

    def test_fixture_isolation(self):
        # a fixture run must not leak state into the next one
        _, o1 = _run("audioquake", ["events"])
        _, o2 = _run("audioquake", ["events"])
        self.assertEqual(copy.deepcopy(o1), o2)


if __name__ == "__main__":
    unittest.main()
