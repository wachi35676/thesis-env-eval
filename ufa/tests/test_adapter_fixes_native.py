"""Tests for the adapter fixes of 2026-11-14, native engine family (ufa/adapter_fixes.py).

Games: black_shades, bserene_alifegames, enemy_lines_3, ex_astris, monstersmash,
quest_for_nothing, rind, dungeon_of_quake. No game is launched. Each test builds the
adapter without ``launch`` and feeds its own conversion function a hand built hook reply in
the shape the adapter parses.

(a) With every group off the observation, the events and the capabilities must be exactly
what the census adapters produced. ``GOLDEN`` holds sha256 digests of the canonical JSON of
those outputs, computed on 2026-11-14 from the adapter files as they stood before the fixes,
fed the same fixtures as below.
(b) With a group on, the new fields are checked directly, and ``extra.items`` passes
``validate_extra(obs, ("items",), require=True)`` where the adapter claims it.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import unittest

from ufa.adapter_fixes import FIXES_VERSION, GROUPS, enabled_groups
from ufa.contract import declared_extra_keys, validate_extra, validate_obs

#: Edited 2026-11-17 (contract 1.4 branch, noted for the reviewer). The original assertion is KEPT
#: unchanged for every group that existed before (items, scale, events, scale_estimate, aim_target):
#: ALL is exactly the old GROUPS tuple. Only contract_1_4, added on 2026-11-17, is left out, because
#: monstersmash now uses it; that group has its own no-op proofs (ufa/tests/test_contract_1_4_*.py).
ALL = frozenset(GROUPS) - {"contract_1_4"}


def digest(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()


# ---------------------------------------------------------------- hook reply fixtures
def raw_black_shades():
    me = {"pos": [10.0, 1.0, -20.0], "rot": 30.0, "rot2": -5.0, "ammo": 7, "vel": [0.1, 0.0, 0.2],
          "health": 100.0, "gun": 3, "reloads": 4, "anim": 0, "zoom": 0, "eye": [10.0, 7.5, -20.0],
          "facing": [0.0, 0.0, -1.0], "aiming": 1, "aimamount": 0.5, "reloading": 0.0, "firing": 0}
    return {"self": me, "tick": 96,
            "actors": [{"type": "assassin", "id": 3, "pos": [12.0, 1.0, -25.0], "health": 100.0,
                        "existing": 1, "los": 1},
                       {"type": "civilian", "id": 4, "pos": [5.0, 1.0, -22.0], "health": 0.0,
                        "existing": 1, "los": 0}],
            "events": [{"type": "kill", "tick": 90, "source": 0, "target": 4, "amount": 1.0,
                        "detail": "friendly_fire,civilian"},
                       {"type": "damage_dealt", "tick": 91, "source": 0, "target": 3,
                        "amount": 20.0, "detail": "assassin"},
                       {"type": "hit", "tick": 92, "source": 0, "target": 4, "amount": 5.0,
                        "detail": "friendly_fire,corpse,civilian"}],
            "reason": "", "done": 0, "timeremaining": 55.0, "mission": 0, "score": 120,
            "viewdistance": 300.0}


def raw_bserene():
    return {"x": 1.0, "y": 2.0, "z": 3.0, "yaw": 45.0, "tick": 48, "game_time_s": 0.8,
            "actors": [{"n": 1, "x": 5.0, "y": 0.6, "z": 7.0, "hp": 100, "a": 1, "los": 1}],
            "events": [{"type": "weapon_fired", "tick": 40, "source": "self", "target": "",
                        "amount": 1, "detail": ""}],
            "reason": "", "hp": 500.0, "armor": 0.0, "energy": 500.0, "dead": 0, "done": 0,
            "reload": 0.0, "crystals": 0, "credits": 0, "invis_s": 0.0, "invisible": 0,
            "levitating": 0, "falling": 0, "score": 0, "live": 18, "deadm": 0, "mstart": 18,
            "extent": 50.0, "rr": 60.0, "arena": 1, "difficulty": 100}


def raw_enemy_lines_3():
    ents = [[1, 2, 3.0, 0.0, 4.0, 1, 1, 0.0],      # monster
            [2, 5, 6.0, 9.0, 6.0, 1, 0, 0.0],      # falling, not collectable
            [3, 6, 7.0, 0.0, 8.0, 1, 1, 0.0],      # key
            [4, 8, 9.0, 0.0, 9.0, 0, 1, 0.0],      # extra_life, not active
            [5, 12, 2.0, 0.0, 2.0, 1, 0, 0.0],     # extra_poison
            [6, 18, 3.0, 14.0, 3.0, 1, 0, 0.0]]    # skip_time
    ev = [["pickup", 8, "entitytype", -1, 1000], ["hit", 1, "laser:2", 1, 1040]]
    return {"steps": 30, "t": 4000, "p": [20.0, 0.0, 20.0], "rot": [0.0, 90.0, 0.0], "alive": 1,
            "ents": ents, "ev": ev, "life": 80, "life_max": 100, "laser": 5, "level": 1,
            "ltype": 1, "score": 10, "laser_max": 10, "jet": 3, "jet_max": 10, "sc": 0,
            "state": 1, "gticks": 4000}


def raw_ex_astris(perks: int, shots: int):
    player = {"pos": [1.0, 3.25, -2.0], "yaw": 0.5, "pitch": 0.1, "fov": 70.0, "hp": 100.0,
              "hp_max": 100.0, "vel": [0.0, 0.0, 0.0], "mag": 30, "reserve": 90,
              "reserve_max": 300, "reloading": False, "perks": perks, "frozen": False}
    server = {"ticks": 40, "level": 1, "ai": 3, "players": 1, "net_sent": 0, "clock": 1.0,
              "hits_ai": 0, "dmg_ai": 0.0, "hits_spawner": 0, "dmg_spawner": 0.0,
              "hits_player": 0, "dmg_player": 0.0, "headshots": 0, "ai_killed": 0}
    return {"player": player, "state": "game", "server": server, "clock": 1.0 + shots,
            "frame": 80, "pickups": 2, "shots": shots,
            "actors": [{"id": 7, "pos": [4.0, 0.0, -6.0], "hp": 50.0, "los": True}]}


def raw_monstersmash():
    return {"tick": 64, "cam": [200.0, 50.0, 0.0], "dir": [1.0, 0.0, 0.0], "dead": 0,
            "victory": 0, "actors": [[300.0, 0.0, 10.0, 100.0, 1, 1, 0]],
            "events": [["weapon_fired", "self", "", 1.0, None]], "gclock": 1.0, "hp": 100.0,
            "ammo": 10, "frags": 0, "ground": 1, "ms": 1000, "frames": 64, "fi": 0.0167,
            "vy": 0.0, "shot_reach": 2000.0, "weapon_busy": 0, "pick": [0, 1, 0, 0, 0, 0],
            "bby": [[0.0, 60.0]]}


def raw_quest_for_nothing():
    return {"ticks": 33, "steps": 2, "p": [16.0, 0.0, -22.0], "yaw": 0.0, "pitch": 0.0,
            "hp": 9.0, "alive": 150, "total": 160,
            "a": [[16.0, 0.0, -18.0, 3.0, 1, 1, 1, 0.75]],
            "ev": [["weapon_fired", 1, -1, 20], ["damage_taken", 1, -1, 25]],
            "dropped": 0, "gt": 266666.0, "st": 0.0, "ss": 0.0, "dt": 0.008333}


def raw_rind(zones):
    return {"steps": 12, "gt": 1.6, "feet": [0.0, 0.26, 0.0], "eye": [0.0, 1.46, 0.0],
            "fwd": [1.0, 0.0, 0.0], "alive": 1, "vel": [0.0, 0.0, 0.0],
            "ents": [[11, "groundEnemySpawner_walker3", [5.0, 0.7, 5.0], 0.7, 100.0, 100.0,
                      "chase", 1]],
            "ev": [["weapon_fired", 1.0, "", -1, "self", 1500]],
            "hp": 80.0, "hp_max": 100.0, "shots_held": 2, "cooling": 0.0, "fov": 60.0,
            "score": 1, "t": 1600, "grounded": 1, "gren_cd": 0.0, "strength": 1.0,
            "protection": 1.0, "status": "", "heal_zone": 0, "zones": zones,
            "proj": [], "others_died": 0}


def raw_dungeon(death: bool):
    ev = [{"t": "damage_taken", "tick": 100, "s": "world", "g": "player", "a": 10.0,
           "d": "hazard_fall"}]
    if death:
        ev.append({"t": "death", "tick": 101, "s": "world", "g": "player", "a": 1, "d": ""})
        ev.append({"t": "respawn", "tick": 102, "s": "", "g": "player", "a": 1, "d": ""})
    return {"tick": 104, "tp": 1.73, "l": [1.0, 0.0, 0.0], "p": [0.0, 2.25, 0.0], "hp": 10.0,
            "gun": 0, "es": [[0, 0, 30.0, 3.7, 0.0, 1.0, 1, 0.0, 0.0, 0.0, 0]], "ev": ev,
            "fin": 0, "v": [0.0, 0.0, 0.0], "fov": 100.0, "gt": 1, "paused": 0,
            "am": [8, 0, 0], "dead": 0, "ngp": 2, "nhp": 3, "finish": [50.0, 2.0, 0.0],
            "start": [0.0, 2.0, 0.0], "frames": 104}


# ---------------------------------------------------------------- per game runners
def _new(game: str, groups=frozenset(), module=None):
    mod = module or importlib.import_module(f"ufa.adapters.{game}.adapter")
    a = mod.ADAPTER_CLASS()
    if groups:
        a._fix = frozenset(groups)
    return a


def run_black_shades(groups=frozenset(), module=None):
    a = _new("black_shades", groups, module)
    a._time0 = 60.0
    return a._to_canonical(raw_black_shades()), a.capabilities()


def run_bserene(groups=frozenset(), module=None):
    a = _new("bserene_alifegames", groups, module)
    return a._to_canonical(raw_bserene()), a.capabilities()


def run_enemy_lines_3(groups=frozenset(), module=None):
    a = _new("enemy_lines_3", groups, module)
    return a._to_canonical(raw_enemy_lines_3()), a.capabilities()


def run_ex_astris(groups=frozenset(), module=None):
    a = _new("ex_astris", groups, module)
    first = a._to_canonical(raw_ex_astris(0, 0), first=True)
    a._tick = 1
    second = a._to_canonical(raw_ex_astris(1, 2))
    return [first, second], a.capabilities()


def run_monstersmash(groups=frozenset(), module=None):
    a = _new("monstersmash", groups, module)
    return a._to_canonical(raw_monstersmash()), a.capabilities()


def run_quest_for_nothing(groups=frozenset(), module=None):
    a = _new("quest_for_nothing", groups, module)
    return a._to_canonical(raw_quest_for_nothing()), a.capabilities()


def run_rind(groups=frozenset(), module=None):
    a = _new("rind", groups, module)
    zones = [[3.0, 1.2, -4.0], [3.0, 1.2, -4.0], [-7.5, 1.2, 2.25]]
    return a._to_canonical(raw_rind(zones)), a.capabilities()


def run_dungeon(groups=frozenset(), module=None):
    a = _new("dungeon_of_quake", groups, module)
    a._tp0 = 0.0
    return [a._to_canonical(raw_dungeon(False)), a._to_canonical(raw_dungeon(True))], a.capabilities()


RUNNERS = {"black_shades": run_black_shades, "bserene_alifegames": run_bserene,
           "enemy_lines_3": run_enemy_lines_3, "ex_astris": run_ex_astris,
           "monstersmash": run_monstersmash, "quest_for_nothing": run_quest_for_nothing,
           "rind": run_rind, "dungeon_of_quake": run_dungeon}

#: digest of (observation(s), capabilities) from the pre-fix adapters on the fixtures above
GOLDEN: dict[str, str] = {
    "black_shades": "6c1432fc880dead08de727650ae40c81277aa7da939af1e8a8145d23043fc656",
    "bserene_alifegames": "a9fea02912f816d2869a46403edae5461abcc1a093216dae4f85f46f1539ec62",
    "enemy_lines_3": "a526900b089439cb3f7724d7db5ed70c1ea36d2349260055e4f351746e2fd8b5",
    "ex_astris": "3c769f7361d8d9480ea2594ec8162f119ce7469d06bea8acf7e86a9cc0186a34",
    "monstersmash": "157b8d162af15e32800992ddbb0a4c9d490eb0c437227be11146fcf891263896",
    "quest_for_nothing": "88299fcd796cb7f14bb828ce436c5b964c7ddfc5ba7ceaab37b51ba7215fd843",
    "rind": "a5fa05d902cf3c75a5376e588778261c00df367e78ccb3ca0f41f8adc697f6e1",
    "dungeon_of_quake": "c8b1c2d7640f684d613ad43fcd621ea7e3ee3c0c91848d3300c97197b3932bcc",
}

#: the groups each game's fixes use
USED = {"black_shades": {"events", "scale_estimate"}, "bserene_alifegames": {"aim_target"},
        "enemy_lines_3": {"items"}, "ex_astris": {"events", "scale_estimate"},
        "monstersmash": {"scale_estimate"}, "quest_for_nothing": {"scale_estimate"},
        "rind": {"items"}, "dungeon_of_quake": {"events", "scale_estimate"}}


# ---------------------------------------------------------------- tests
class OffIsCensus(unittest.TestCase):
    """(a) groups off reproduce the pinned census behaviour exactly."""

    def test_off_matches_golden(self):
        self.assertEqual(set(GOLDEN), set(RUNNERS))
        for game, run in RUNNERS.items():
            with self.subTest(game=game):
                self.assertEqual(digest(run()), GOLDEN[game])

    def test_unrelated_groups_change_nothing(self):
        """A group a game does not use leaves it byte for byte unchanged (bar the stamp)."""
        for game, run in RUNNERS.items():
            with self.subTest(game=game):
                other = ALL - USED[game]
                obs, caps = run(other)
                self.assertEqual(caps.pop("adapter_fixes")["groups"], sorted(other))
                self.assertEqual(digest((obs, caps)), GOLDEN[game])

    def test_init_has_empty_fix_set(self):
        for game in RUNNERS:
            with self.subTest(game=game):
                a = _new(game)
                self.assertEqual(a._fix, frozenset())
                self.assertNotIn("adapter_fixes", a.capabilities())

    def test_config_switch_values(self):
        self.assertEqual(enabled_groups({"adapter_fixes": False}, environ={}), frozenset())
        self.assertEqual(enabled_groups({"adapter_fixes": ["items"]}, environ={}),
                         frozenset({"items"}))


class Stamp(unittest.TestCase):
    def test_caps_stamped_when_on(self):
        for game, run in RUNNERS.items():
            with self.subTest(game=game):
                _, caps = run(ALL)
                self.assertEqual(caps["adapter_fixes"]["version"], FIXES_VERSION)
                self.assertEqual(caps["adapter_fixes"]["groups"], sorted(ALL))


class BlackShadesFixes(unittest.TestCase):
    def test_friendly_key(self):
        obs, _ = run_black_shades({"events"})
        kill, dmg, hit = obs["events"]
        self.assertTrue(kill["detail"]["friendly"])
        self.assertTrue(kill["detail"]["friendly_fire"])
        self.assertTrue(hit["detail"]["friendly"])
        self.assertEqual(dmg["detail"], "assassin")       # no mark, unchanged string
        off, _ = run_black_shades()
        self.assertNotIn("friendly", off["events"][0]["detail"])

    def test_meter_excludes_friendly_kill(self):
        from ufa.aim import AimMacro
        from ufa.coach.acceptance import EpisodeMeter
        obs, _ = run_black_shades({"events"})
        c = EpisodeMeter(AimMacro(), 1.0)
        c.after(obs)
        self.assertEqual(c.n["friendly_kills"], 1)
        self.assertEqual(c.n["kills"], 0)

    def test_scale_estimate(self):
        _, caps = run_black_shades({"scale_estimate"})
        self.assertAlmostEqual(caps["units_per_m"], 6.532 / 1.6)
        self.assertIn("1.6 m", caps["units_per_m_basis"])
        self.assertIs(caps["adapter_fixes"]["scale_estimate"]["settled"], True)
        _, caps = run_black_shades({"events", "items", "scale"})
        self.assertIsNone(caps["units_per_m"])


class BsereneFixes(unittest.TestCase):
    def test_aim_target(self):
        _, caps = run_bserene({"aim_target"})
        self.assertEqual(caps["humanlike"]["target_height"], 2.0)
        _, caps = run_bserene({"items", "scale", "events", "scale_estimate"})
        self.assertEqual(caps["humanlike"]["target_height"], 0.62)


class EnemyLines3Fixes(unittest.TestCase):
    def test_items(self):
        obs, caps = run_enemy_lines_3({"items"})
        self.assertIn("items", declared_extra_keys(caps))
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])
        rows = obs["extra"]["items"]
        self.assertEqual([r["id"] for r in rows], [3, 4, 5, 6])          # falling dropped
        self.assertEqual([r["kind"] for r in rows],
                         ["key", "extra_life", "extra_poison", "skip_time"])
        self.assertEqual([r["available"] for r in rows], [True, False, True, True])
        self.assertEqual(rows[0]["pos"], [7.0, -8.0, 0.0])
        self.assertEqual(rows[0]["type"], "key")                          # old keys kept
        off, caps = run_enemy_lines_3()
        self.assertNotIn("items", declared_extra_keys(caps))
        self.assertEqual(len(off["extra"]["items"]), 5)


class ExAstrisFixes(unittest.TestCase):
    def test_pickup_source(self):
        (_, obs), _ = run_ex_astris({"events"})
        pk = [e for e in obs["events"] if e["type"] == "pickup"]
        self.assertEqual(len(pk), 1)
        self.assertEqual(pk[0]["source"], "self")
        self.assertEqual(pk[0]["detail"]["kind"], "perk")
        (_, off), _ = run_ex_astris()
        self.assertIsNone([e for e in off["events"] if e["type"] == "pickup"][0]["source"])

    def test_scale_estimate(self):
        _, caps = run_ex_astris({"scale_estimate"})
        self.assertAlmostEqual(caps["units_per_m"], 3.25 / 1.6)


class MonsterSmashFixes(unittest.TestCase):
    def test_items_already_claimed_and_valid(self):
        obs, caps = run_monstersmash()
        self.assertIn("items", declared_extra_keys(caps))
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])

    def test_scale_estimate(self):
        _, caps = run_monstersmash({"scale_estimate"})
        self.assertIsNone(caps["units_per_m"])            # held by ruling H46
        self.assertAlmostEqual(caps["adapter_fixes"]["scale_estimate"]["units_per_m"], 50.0 / 1.6)


class QuestForNothingFixes(unittest.TestCase):
    def test_scale_estimate(self):
        _, caps = run_quest_for_nothing({"scale_estimate"})
        self.assertIsNone(caps["units_per_m"])            # held by ruling H46
        self.assertIs(caps["adapter_fixes"]["scale_estimate"]["settled"], False)


class RindFixes(unittest.TestCase):
    def test_heal_zone_items(self):
        obs, caps = run_rind({"items"})
        self.assertIn("items", declared_extra_keys(caps))
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])
        rows = obs["extra"]["items"]
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["pos"], [3.0, 4.0, 1.2])                  # canonical frame
        self.assertEqual(rows[0]["id"], "heal_zone@3.00,4.00,1.20")
        self.assertEqual(rows[1]["id"], "heal_zone@3.00,4.00,1.20#1")      # unique
        self.assertTrue(all(r["kind"] == "heal_zone" and r["available"] is True for r in rows))
        self.assertEqual(obs["extra"]["heal_zones"][0], [3.0, 4.0, 1.2])   # old key kept

    def test_items_every_step_even_empty(self):
        mod = importlib.import_module("ufa.adapters.rind.adapter")
        a = _new("rind", {"items"})
        obs = a._to_canonical(raw_rind([]))
        self.assertEqual(obs["extra"]["items"], [])
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])
        self.assertEqual(mod.heal_zone_items([]), [])

    def test_coach_reads_heal_zone_as_health(self):
        from ufa.coach.coach_v2 import item_available, item_is_health
        obs, _ = run_rind({"items"})
        r = obs["extra"]["items"][0]
        self.assertTrue(item_is_health(r))
        self.assertTrue(item_available(r))


class DungeonOfQuakeFixes(unittest.TestCase):
    def test_death_latch(self):
        (quiet, died), _ = run_dungeon({"events"})
        self.assertTrue(quiet["self"]["alive"])
        self.assertFalse(quiet["episode"]["done"])
        self.assertFalse(died["self"]["alive"])
        self.assertEqual(died["episode"], {"done": True, "reason": "death"})
        (_, died_off), _ = run_dungeon()
        self.assertTrue(died_off["self"]["alive"])                         # the census miss
        self.assertFalse(died_off["episode"]["done"])

    def test_latched_obs_still_valid(self):
        (_, died), _ = run_dungeon({"events"})
        self.assertEqual(validate_obs(died), [])

    def test_scale_estimate(self):
        _, caps = run_dungeon({"scale_estimate"})
        self.assertIsNone(caps["units_per_m"])            # held by ruling H46
        self.assertAlmostEqual(caps["adapter_fixes"]["scale_estimate"]["units_per_m"], 3.15 / 1.6)


if __name__ == "__main__":
    unittest.main()
