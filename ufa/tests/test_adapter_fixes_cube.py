"""Adapter fixes of 2026-11-14 for the Cube engine family (cube, cube_2_sauerbraten, inexor,
blue_nebula, red_eclipse, assaultcube).

No game is launched. Each test builds an adapter without ``launch`` and feeds its conversion a
hand built hook reply in the shape the adapter parses. With every group off the observation and
the capabilities must equal the census path. With groups on the new fields must be right.
"""
from __future__ import annotations

import copy
import inspect
import json
import unittest

from ufa.adapter_fixes import FIXES_VERSION
from ufa.adapters.assaultcube.adapter import AssaultCubeAdapter
from ufa.adapters.blue_nebula.adapter import BlueNebulaAdapter
from ufa.adapters.cube.adapter import CubeAdapter
from ufa.adapters.cube_2_sauerbraten.adapter import SauerbratenAdapter
from ufa.adapters.inexor.adapter import InexorAdapter
from ufa.adapters.red_eclipse.adapter import RedEclipseAdapter
from ufa.contract import validate_extra

ALL = frozenset({"items", "scale", "events"})


def j(x):
    return json.dumps(x, sort_keys=True)


# ------------------------------------------------------------------ hand built hook replies
def raw_cube(gun=0, items=True):
    r = {"p": {"o": [10.0, 20.0, 5.2], "state": 0, "gun": gun, "yaw": 30.0, "pitch": 2.0,
               "vel": [1.0, 2.0, 0.0], "health": 100, "armour": 0, "ammo": 1, "frags": 0,
               "ammo_all": [1, 10, 0, 0, 0, 0, 0, 0, 0], "armourtype": 0, "onfloor": 1,
               "inwater": 0, "eyeheight": 3.2},
         "fovy": 75.0, "mon": [], "intermission": 0, "tick": 8, "millis": 1000,
         "map": "metl3", "mode": -1, "numkilled": 0, "monstertotal": 30, "spawnremain": 30,
         "events": [{"type": "pickup", "tick": 8, "source": "player", "target": None,
                     "detail": {"item_type": 8, "ent": 7}},
                    {"type": "damage_taken", "tick": 8, "source": "player", "target": "player",
                     "amount": 10, "detail": {"self_damage": True}}]}
    if items:
        r["items"] = [{"id": 7, "kind": "boost", "o": [1.0, 2.0, 3.0], "sp": 0},
                      {"id": 8, "kind": "health", "o": [4.0, 5.0, 6.0], "sp": 1}]
    return r


def raw_sauer(gun="fist", inexor=False):
    r = {"p": {"state": 0, "eyeheight": 14.0, "o": [100.0, 200.0, 30.0], "yaw": 10.0,
               "pitch": 0.0, "vel": [0.0, 0.0, 0.0], "health": 100, "maxhealth": 100,
               "armour": 0, "gunname": gun, "ammo": 1, "cn": 0, "frags": 0, "deaths": 0,
               "ammo_all": [1, 0, 0, 0, 0, 0, 40], "armourtype": 0, "quad": 0,
               "totaldamage": 0, "totalshots": 0, "physstate": 1},
         "fovy": 80.0, "fovx": 100.0, "others": [], "intermission": 0, "tick": 8,
         "millis": 1000, "map": "complex", "mode": 0, "timeleft_ms": 600000,
         "events": [{"type": "pickup", "tick": 8, "source": 0, "target": None,
                     "detail": {"ent": 85, "id": 85, "item_type": 10, "kind": "RL"}}],
         "items": [{"id": 85, "kind": "RL", "o": [1.0, 2.0, 3.0], "sp": 0},
                   {"id": 86, "kind": "H", "o": [4.0, 5.0, 6.0], "sp": 1},
                   {"id": 87, "kind": "MH", "o": [7.0, 8.0, 9.0], "sp": 1}]}
    if inexor:
        r.update({"server_gamemillis": 1000, "rng": 1, "sync_misses": 0, "map": "star", "mode": 1})
        r["items"].append({"id": 88, "kind": "BO", "o": [0.0, 0.0, 0.0], "sp": 1})
    return r


def raw_bnre(weap_name="claw", weap=0, re=False):
    r = {"p": {"state": 0, "vel": [8.0, 16.0, 0.0], "falling": [0.0, 0.0, 0.0],
               "o": [80.0, 160.0, 14.0 + 8.0], "height": 14.0, "yaw": 0.0, "pitch": 0.0,
               "health": 100, "maxhealth": 100, "weapname": weap_name, "weap": weap, "ammo": 1,
               "crouch": 0, "team": 0, "frags": 0, "deaths": 0, "points": 0, "zoom": 0},
         "fovy": 70.0, "actors": [{"actortype": 1, "state": 0, "cn": 3, "team": 0,
                                   "o": [160.0, 80.0, 22.0], "height": 14.0, "health": 100,
                                   "los": 1, "name": "bot", "frags": 0}],
         "intermission": 0, "tick": 8, "millis": 1000, "map": "abuse", "gamemode": 2,
         "mutators": 0, "gamestate": 5, "timeremaining_s": 600, "curfov": 90, "step": 1,
         "events": [{"type": "pickup", "tick": 8, "source": "player", "target": None,
                     "detail": {"ent": 16, "id": 16, "kind": "none", "weapon": "none"}}],
         "items": [{"i": 16, "w": "grenade", "o": [8.0, 8.0, 8.0], "s": 0},
                   {"i": 17, "w": "rocket", "o": [16.0, 16.0, 16.0], "s": 1}]}
    if re:
        r["p"]["store"] = 20
        r["reload"] = 0
        r["events"][0]["detail"] = {"ent": 16, "weapon": "none"}
    return r


def raw_ac(gun="knife", item_kind=False):
    det = {"item": 3}
    if item_kind:
        det["kind"] = "health"
    return {"p": {"o": [10.0, 20.0, 4.5], "state": 0, "eyeheight": 4.5, "yaw": 0.0, "pitch": 0.0,
                  "vel": [0.0, 0.0, 0.0], "health": 100, "armour": 0, "gunname": gun, "mag": 1,
                  "ammo": 0, "crouching": 0, "team": 0, "frags": 0, "deaths": 0, "shots": 0,
                  "onfloor": 1, "needs_release": 0},
            "teammode": 0, "others": [], "intermission": 0, "tick": 8, "millis": 1000,
            "map": "ac_complex", "mode": 8, "fovy": 70.0, "fovh": 90.0,
            "events": [{"type": "pickup", "tick": 8, "source": "player", "target": None,
                        "amount": 25, "detail": det},
                       {"type": "damage_taken", "tick": 8, "source": "c2", "target": "player",
                        "amount": 10, "detail": {"gun": "assault", "friendly_fire": 1}}],
            "items": [{"id": 1, "kind": "health", "o": [1.0, 2.0, 3.0], "sp": 1}]}


def make(cls, groups=frozenset()):
    a = cls()
    a._fix = frozenset(groups)
    return a


CASES = [(CubeAdapter, raw_cube), (SauerbratenAdapter, raw_sauer),
         (InexorAdapter, lambda: raw_sauer(inexor=True)), (BlueNebulaAdapter, raw_bnre),
         (RedEclipseAdapter, lambda: raw_bnre(re=True)), (AssaultCubeAdapter, raw_ac)]


class OffIsCensus(unittest.TestCase):
    """(a) With every group off the output is the census output."""

    def test_default_fix_is_empty_before_launch(self):
        for cls, _ in CASES:
            self.assertEqual(cls()._fix, frozenset(), cls.__name__)

    def test_launch_reads_the_switch(self):
        for cls, _ in CASES:
            self.assertIn("self._fix = enabled_groups(config)", inspect.getsource(cls.launch),
                          cls.__name__)

    def test_obs_off_equals_census_path(self):
        for cls, mk in CASES:
            raw = mk()
            a = make(cls)
            self.assertEqual(j(a._to_canonical(copy.deepcopy(raw))),
                             j(a._to_canonical_census(copy.deepcopy(raw))), cls.__name__)

    def test_caps_off_unchanged(self):
        for cls, _ in CASES:
            self.assertNotIn("adapter_fixes", make(cls).capabilities(), cls.__name__)
        expect = {BlueNebulaAdapter: 8.0, RedEclipseAdapter: 8.0, CubeAdapter: 2.17,
                  SauerbratenAdapter: 8.33, InexorAdapter: 8.33, AssaultCubeAdapter: 2.8}
        for cls, upm in expect.items():
            self.assertEqual(make(cls).capabilities()["units_per_m"], upm, cls.__name__)
        for cls in (CubeAdapter, SauerbratenAdapter, InexorAdapter, BlueNebulaAdapter,
                    AssaultCubeAdapter):
            self.assertNotIn("extra.items", make(cls).capabilities()["obs"], cls.__name__)
        self.assertIn("extra.items", make(RedEclipseAdapter).capabilities()["obs"])

    def test_raw_not_mutated_when_on(self):
        for cls, mk in CASES:
            raw = mk()
            keep = copy.deepcopy(raw)
            make(cls, ALL)._to_canonical(raw)
            self.assertEqual(j(raw), j(keep), cls.__name__)

    def test_caps_on_are_stamped_and_claim_items(self):
        for cls, mk in CASES:
            a = make(cls, ALL)
            caps = a.capabilities()
            self.assertEqual(caps["adapter_fixes"],
                             {"version": FIXES_VERSION, "groups": sorted(ALL)})
            self.assertIn("extra.items", caps["obs"], cls.__name__)
            obs = a._to_canonical(mk())
            self.assertEqual(validate_extra(obs, ("items",), require=True), [], cls.__name__)


class Scale(unittest.TestCase):
    def test_bn_re_declare_metres_under_scale(self):
        for cls, mk in ((BlueNebulaAdapter, raw_bnre),
                        (RedEclipseAdapter, lambda: raw_bnre(re=True))):
            a = make(cls, {"scale"})
            caps = a.capabilities()
            self.assertEqual(caps["units"], "m")
            self.assertEqual(caps["units_per_m"], 1.0)
            # every other length is already metres and is untouched by the group
            off = make(cls).capabilities()
            self.assertEqual(caps["humanlike"]["eye_height"], off["humanlike"]["eye_height"])
            self.assertEqual(caps["humanlike"]["target_height"], off["humanlike"]["target_height"])
            obs_on, obs_off = a._to_canonical(mk()), make(cls)._to_canonical(mk())
            self.assertEqual(j(obs_on), j(obs_off))
            self.assertEqual(obs_on["self"]["pos"], [-10.0, 20.0, 1.0])
            self.assertEqual(obs_on["self"]["vel"], [-1.0, 2.0, 0.0])
            self.assertEqual(obs_on["extra"]["eye_height_now"], 14.0 / 8.0)
            self.assertEqual(obs_on["actors"][0]["pos"], [-20.0, 10.0, 1.0])
            self.assertEqual(obs_on["extra"]["items"][0]["pos"], [-1.0, 1.0, 1.0])

    def test_estimated_scales_unchanged_by_scale_group(self):
        for cls, upm in ((CubeAdapter, 2.17), (SauerbratenAdapter, 8.33), (InexorAdapter, 8.33),
                         (AssaultCubeAdapter, 2.8)):
            self.assertEqual(make(cls, ALL).capabilities()["units_per_m"], upm, cls.__name__)


class Items(unittest.TestCase):
    def test_sauer_kinds_plain(self):
        from ufa.coach.coach_v2 import item_is_health
        obs = make(SauerbratenAdapter, {"items"})._to_canonical(raw_sauer())
        rows = {r["id"]: r for r in obs["extra"]["items"]}
        self.assertEqual((rows[85]["kind"], rows[85]["code"]), ("ammo_rocketlauncher", "RL"))
        self.assertEqual(rows[86]["kind"], "health")
        self.assertEqual(rows[87]["kind"], "health_boost")
        self.assertIs(rows[85]["available"], False)
        self.assertTrue(item_is_health(rows[86]))
        self.assertTrue(item_is_health(rows[87]))
        self.assertFalse(item_is_health(rows[85]))

    def test_no_plain_kind_is_misread_as_health(self):
        from ufa.adapters.cube_2_sauerbraten import adapter as sa
        from ufa.adapters.inexor import adapter as ia
        from ufa.coach.coach_v2 import item_is_health
        for table in (sa.ITEM_PLAIN_KINDS, ia.ITEM_PLAIN_KINDS):
            for code, kind in table.items():
                self.assertEqual(item_is_health({"kind": kind}), code in ("H", "MH"), kind)

    def test_inexor_kinds_plain_with_bomb_items(self):
        obs = make(InexorAdapter, {"items"})._to_canonical(raw_sauer(inexor=True))
        kinds = [r["kind"] for r in obs["extra"]["items"]]
        self.assertEqual(kinds, ["ammo_rocketlauncher", "health", "health_boost", "ammo_bomb"])

    def test_cube_boost_is_health(self):
        obs = make(CubeAdapter, {"items"})._to_canonical(raw_cube())
        r = obs["extra"]["items"][0]
        self.assertEqual((r["kind"], r["code"]), ("health_boost", "boost"))
        self.assertEqual(obs["extra"]["items"][1]["kind"], "health")

    def test_items_group_does_not_touch_events(self):
        a = make(SauerbratenAdapter, {"items"})
        self.assertEqual(a._to_canonical(raw_sauer())["events"][0]["detail"]["kind"], "RL")


class Events(unittest.TestCase):
    def test_cube_pickup_kind_self_and_fist(self):
        obs = make(CubeAdapter, {"events"})._to_canonical(raw_cube(gun=0))
        self.assertEqual(obs["events"][0]["detail"]["kind"], "boost")       # from the item list
        self.assertIs(obs["events"][1]["detail"]["self"], True)
        self.assertIsNone(obs["self"]["ammo_mag"])
        no_items = make(CubeAdapter, {"events"})._to_canonical(raw_cube(items=False))
        self.assertEqual(no_items["events"][0]["detail"]["kind"], "boost")  # from the item type
        gun = make(CubeAdapter, {"events"})._to_canonical(raw_cube(gun=1))
        self.assertEqual(gun["self"]["ammo_mag"], 1)

    def test_sauer_inexor_pickup_kind_and_fist(self):
        for cls, mk in ((SauerbratenAdapter, raw_sauer),
                        (InexorAdapter, lambda **k: raw_sauer(inexor=True, **k))):
            obs = make(cls, {"events"})._to_canonical(mk())
            d = obs["events"][0]["detail"]
            self.assertEqual((d["kind"], d["code"]), ("ammo_rocketlauncher", "RL"), cls.__name__)
            self.assertIsNone(obs["self"]["ammo_mag"])
            self.assertEqual(make(cls, {"events"})._to_canonical(mk(gun="pistol"))["self"]["ammo_mag"], 1)

    def test_bn_re_pickup_kind_from_item_list(self):
        bn = make(BlueNebulaAdapter, {"events"})._to_canonical(raw_bnre())
        d = bn["events"][0]["detail"]
        self.assertEqual((d["kind"], d["kind_hook"], d["weapon"]), ("grenade", "none", "none"))
        re = make(RedEclipseAdapter, {"events"})._to_canonical(raw_bnre(re=True))
        d = re["events"][0]["detail"]
        self.assertEqual(d["kind"], "grenade")
        self.assertNotIn("kind_hook", d)
        self.assertIsNone(bn["self"]["ammo_mag"])
        self.assertIsNone(re["self"]["ammo_mag"])
        gun = make(RedEclipseAdapter, {"events"})._to_canonical(raw_bnre("smg", 4, re=True))
        self.assertEqual(gun["self"]["ammo_mag"], 1)

    def test_ac_pickup_kind_friendly_knife(self):
        obs = make(AssaultCubeAdapter, {"events"})._to_canonical(raw_ac())
        self.assertEqual(obs["events"][0]["detail"]["kind"], "health")
        self.assertIs(obs["events"][1]["detail"]["friendly"], True)
        self.assertIsNone(obs["self"]["ammo_mag"])
        self.assertIsNone(obs["self"]["ammo_reserve"])
        gun = make(AssaultCubeAdapter, {"events"})._to_canonical(raw_ac(gun="assault"))
        self.assertEqual((gun["self"]["ammo_mag"], gun["self"]["ammo_reserve"]), (1, 0))
        kept = make(AssaultCubeAdapter, {"events"})._to_canonical(raw_ac(item_kind=True))
        self.assertEqual(kept["events"][0]["detail"]["kind"], "health")

    def test_events_off_keeps_detail(self):
        obs = make(AssaultCubeAdapter, {"items"})._to_canonical(raw_ac())
        self.assertNotIn("friendly", obs["events"][1]["detail"])
        self.assertEqual(obs["self"]["ammo_mag"], 1)


if __name__ == "__main__":
    unittest.main()
