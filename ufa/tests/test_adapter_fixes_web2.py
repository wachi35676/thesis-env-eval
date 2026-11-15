"""Adapter fixes of 2026-11-14 for the web2 family (browser and Node games).

Games: ironsight, last_line, operation_ironhold, sandstorm_cla_go, survive_the_night, theasis,
turf_war_taipei, xo_beta, zombie_survival_fps. No game is launched. Each adapter is built
without ``launch`` and its own conversion is fed a hand built hook reply in the shape it parses.
For every fix two things are checked. With all fix groups off the output carries none of the
new keys and the capabilities carry no ``adapter_fixes`` stamp. With the group on the new field
is correct and the claimed contract 1.3 keys validate.
"""
from __future__ import annotations

import copy
import unittest

from ufa.adapter_fixes import enabled_groups
from ufa.contract import declared_extra_keys, validate_extra, validate_obs


def groups(*names: str) -> frozenset[str]:
    return enabled_groups({"adapter_fixes": list(names) if names else False}, environ={})


def make(mod_name: str, cls: str, config: dict | None = None, fix: frozenset[str] = frozenset()):
    mod = __import__(f"ufa.adapters.{mod_name}.adapter", fromlist=[cls])
    a = getattr(mod, cls)()
    if config is not None:
        a.config = dict(config)
    a._fix = fix
    return a


# ------------------------------------------------------------------ hand built hook replies

def raw_ironsight() -> dict:
    return {
        "tick": 40, "simTime": 0.6667, "aspect": 1.7778, "fov": 75.0, "ended": False,
        "player": {"pos": [1.0, 0.0, -2.0], "vel": [0.0, 0.0, 0.0], "yaw": 0.0, "pitch": 0.0, "hp": 90,
                   "alive": True, "downed": False, "team": 0, "stance": "Stand", "grounded": True,
                   "move": "Walk", "stamina": 1.0, "suppression": 0.0, "eye": 1.6},
        "weapon": {"def": "rifle", "ammo": 12, "reserve": 60, "reloading": True, "heat": 0},
        "actors": [{"id": "b1", "entity": 7, "name": "Bot", "team": 0, "pos": [3.0, 0.0, -4.0],
                    "forward": [0.0, 0.0, -1.0], "vis": 0.9, "hp": 0, "alive": False, "hostile": False,
                    "stance": "Stand", "behaviour": "Patrol", "squad": 1, "target": None, "downed": False,
                    "aim_height": 1.36}],
        "events": [
            {"type": "kill", "tick": 39, "source": "friendly_fire", "target": "b1", "amount": None,
             "detail": {"weapon": "rifle", "headshot": False, "victim": "Bot", "friendly_fire": True}},
            {"type": "hit", "tick": 39, "source": "friendly_fire", "target": "b1", "amount": 30,
             "detail": {"weapon": "rifle", "zone": "Torso", "kind": "bullet", "friendly_fire": True}},
            {"type": "kill", "tick": 40, "source": "player", "target": "b2", "amount": None,
             "detail": {"weapon": "rifle", "headshot": True, "victim": "Enemy"}},
            {"type": "damage_taken", "tick": 40, "source": "ally:b3", "target": "player", "amount": 5,
             "detail": {"friendly_fire": True}},
        ],
        "match": {"phase": "Live", "time": 100, "tickets": [100, 100], "winner": None, "points": [], "score": 0},
    }


def raw_last_line() -> dict:
    return {
        "tick": 12, "sim_t": 70.4, "done": False, "reason": None, "phase": "combat",
        "me": {"p": [10.0, 1.76, 20.0], "v": [0.0, 0.0, 0.0], "yaw": 0.0, "pitch": 0.0, "hp": 100,
               "hpmax": 100, "armor": 0, "weapon": "pistol", "mag": 8, "reserve": 0, "alive": True,
               "dep": "grounded", "reloading": False, "kills": 0, "slot": 0, "fov": 1.2},
        "actors": [{"id": 3, "p": [30.0, 1.76, 20.0], "hp": 100, "alive": True, "los": True, "ar": 0,
                    "dep": "grounded", "yaw": 0.0}],
        "events": [],
        "extra": {"map_id": "island", "map_seed": 1, "alive_count": 50, "stats": {},
                  "prelude": {"ticks": 1}, "ufa_render": True,
                  "safe_zone": {"cx": 0.0, "cz": 0.0, "r": 500.0, "status": "idle", "dps": 1.0, "stage": 0},
                  "loot": [{"id": "L7", "item": "medkit", "p": [12.0, 0.5, 22.0]},
                           {"id": "L9", "item": "ammo_rifle", "p": [14.0, 0.25, 18.0]}]},
    }


def raw_ironhold() -> dict:
    return {
        "frame": 30, "elapsed": 0.5, "over": False, "kills": 0, "weapon": "rifle", "ammo": 20,
        "reserve": 90, "time": 179.5, "grace": 0.0, "headshots": 0, "shots": 1, "hits": 0,
        "reloading": True,
        "player": {"pos": [0.0, 1.0, 0.0], "vel": [0.0, 0.0, 0.0], "yaw": 0.0, "pitch": 0.0, "hp": 100,
                   "armor": 50, "dead": False, "crouch": False, "fov": 75.0, "eye": 1.7,
                   "onGround": True, "sprint": False, "ads": False},
        "enemies": [{"pos": [5.0, 0.0, -5.0], "id": 1, "hp": 100, "dead": False, "los": True,
                     "name": "s1", "state": "patrol", "yaw": 0.0}],
        "events": [],
    }


def raw_sandstorm() -> dict:
    return {
        "frame": 60, "gtime": 1.0, "over": False, "reason": None, "weapon": "usp", "ammo": 12,
        "reserve": 24, "mode": "comp", "phase": "live", "round": 1, "timeLeft": 100, "frozen": False,
        "inSite": False, "inBuyZone": True, "bomb": None, "kills": 1, "deaths": 0,
        "score": {"CT": 0, "T": 0}, "items": [],
        "player": {"pos": [0.0, 0.0, 0.0], "vel": [0.0, 0.0, 0.0], "team": "CT", "yaw": 0.0, "pitch": 0.0,
                   "hp": 100, "armor": 0, "alive": True, "ducked": False, "fov": 90.0, "eye": 1.6256,
                   "money": 800, "helmet": False, "sliding": False, "onGround": True, "scoped": False,
                   "planting": False, "defusing": False, "sprinting": False, "slot": 1,
                   "needsRelease": True, "hasC4": False, "hasDefuser": False, "reloading": False,
                   "aspect": 1.7778},
        "actors": [],
        "events": [
            {"type": "kill", "frame": 59, "source": "self", "target": 4, "amount": None,
             "detail": {"head": False, "wallbang": False, "team_kill": True, "weapon": "usp"}},
            {"type": "damage_dealt", "frame": 58, "source": "self", "target": 4, "amount": 40,
             "detail": {"raw": 40, "group": "chest", "head": False, "team_hit": True, "friendly_fire": True}},
            {"type": "kill", "frame": 60, "source": "self", "target": 6, "amount": None,
             "detail": {"head": True, "wallbang": False, "team_kill": False, "weapon": "usp"}},
        ],
    }


def raw_turf() -> dict:
    return {
        "frame": 90, "time": 1.5, "weapon": "rifle", "fov": 75.0, "ammo": 30, "reserve": 90,
        "reloading": False, "slot": 0, "melee": False, "auto": True, "srv": None,
        "stats": {"kills": 0, "headshots": 0, "shots": 3, "hits": 2, "dmg": 50},
        "player": {"pos": [0.0, 0.0, 0.0], "vel": [0.0, 0.0, 0.0], "yaw": 0.0, "pitch": 0.0, "crouch": 0.0,
                   "eye": 1.62, "ads": 0.0, "grounded": True, "sprint": False},
        "me": {"team": 0, "alive": True, "hp": 100, "kills": 0, "money": 0},
        "st": {"roundPhase": "live", "phase": "playing", "map": "m", "mode": "elim", "round": 1,
               "scores": [0, 0], "phaseLeft": 90.0},
        "actors": [],
        "events": [
            {"type": "kill", "source": "friendly", "target": 5, "amount": None,
             "detail": {"weapon": "rifle", "head": False, "team_kill": True}},
            {"type": "damage_dealt", "source": "friendly", "target": 5, "amount": 25,
             "detail": {"zone": "body", "friendly_fire": True}},
            {"type": "damage_taken", "source": "friendly", "target": 0, "amount": 10,
             "detail": {"zone": "body", "self_damage": False, "friendly_fire": True, "hazard": False}},
            {"type": "kill", "source": "self", "target": 8, "amount": None,
             "detail": {"weapon": "rifle", "head": True, "team_kill": False}},
        ],
    }


def raw_xo(weapon: str | None = "fists") -> dict:
    gun = weapon not in (None, "fists")
    return {
        "tick": 16, "time": 0.2667, "phase": "live", "finished": False, "alive": True,
        "pos": [0.0, 0.0, 0.0], "vel": [0.0, 0.0, 0.0], "yaw": 0.0, "pitch": 0.0, "eye_h": 1.72,
        "health": 100, "shield": 50, "crouched": False, "weapon": weapon,
        "ammo": 10 if gun else None, "mag": 30 if gun else None, "reserve": 60 if gun else None,
        "reloading": weapon == "ar",
        "move_state": "ground", "deployed": True, "grounded": True, "slots": [None, None],
        "actors": [], "alive_count": 10, "gate_open": True, "map": "neocity", "difficulty": "hard",
        "stats": {}, "pre_roll_steps": 0, "winner": None, "agent_won": False, "placement": None,
        "events": [
            {"type": "kill", "tick": 15, "source": "self", "target": 3, "amount": None,
             "detail": {"weapon": "ar", "headshot": False, "hostile": False}},
            {"type": "hit", "tick": 14, "source": "self", "target": 3, "amount": 20,
             "detail": {"region": "chest", "friendly_fire": True, "hostile": False}},
            {"type": "kill", "tick": 16, "source": "self", "target": 4, "amount": None,
             "detail": {"weapon": "ar", "headshot": False, "hostile": True}},
        ],
    }


CASES = [
    ("ironsight", "IronsightAdapter", {}),
    ("last_line", "LastLineAdapter", {}),
    ("operation_ironhold", "OperationIronholdAdapter", {}),
    ("sandstorm_cla_go", "SandstormClaGoAdapter", {}),
    ("survive_the_night", "SurviveTheNightAdapter", {}),
    ("theasis", "TheasisAdapter", {}),
    ("turf_war_taipei", "TurfWarTaipeiAdapter", {}),
    ("xo_beta", "XoBetaAdapter", {}),
    ("zombie_survival_fps", "ZombieSurvivalAdapter", {"width": 1280, "height": 720}),
]


# ------------------------------------------------------------------ tests

class OffIsCensus(unittest.TestCase):
    """With every group off no new key appears and no capabilities stamp is added."""

    def test_caps_unstamped_when_off(self):
        for mod, cls, cfg in CASES:
            caps = make(mod, cls, cfg).capabilities()
            self.assertNotIn("adapter_fixes", caps, mod)
            self.assertNotIn("extra.items", caps["obs"], mod)

    def test_init_has_empty_fix(self):
        for mod, cls, _ in CASES:
            if mod == "zombie_survival_fps":
                continue                      # adapter not changed, nothing to switch
            m = __import__(f"ufa.adapters.{mod}.adapter", fromlist=[cls])
            self.assertEqual(getattr(m, cls)()._fix, frozenset(), mod)

    def test_obs_off(self):
        o = make("ironsight", "IronsightAdapter", {})._to_canonical(raw_ironsight())
        self.assertNotIn("reload_active", o["extra"])
        self.assertEqual(o["events"][0]["source"], "friendly_fire")
        self.assertNotIn("friendly", o["events"][0]["detail"])
        o = make("last_line", "LastLineAdapter", {})._to_canonical(raw_last_line())
        self.assertNotIn("items", o["extra"])
        self.assertNotIn("reload_active", o["extra"])
        o = make("operation_ironhold", "OperationIronholdAdapter", {})._to_canonical(raw_ironhold())
        self.assertNotIn("reload_active", o["extra"])
        o = make("sandstorm_cla_go", "SandstormClaGoAdapter", {})._to_canonical(raw_sandstorm())
        self.assertNotIn("friendly", o["events"][0]["detail"])
        o = make("turf_war_taipei", "TurfWarTaipeiAdapter", {})._to_canonical(raw_turf())
        self.assertEqual(o["events"][0]["source"], "friendly")
        o = make("xo_beta", "XoBetaAdapter", {})._to_canonical(raw_xo())
        self.assertNotIn("armed", o["extra"])
        self.assertNotIn("reload_active", o["extra"])
        self.assertNotIn("friendly", o["events"][0]["detail"])
        a = make("survive_the_night", "SurviveTheNightAdapter", {"bug_obs": False})
        obs = {"extra": {"reloading": True}}
        a._bug_obs(obs)
        self.assertEqual(obs, {"extra": {"reloading": True}})
        self.assertIsNone(make("theasis", "TheasisAdapter", {}).capabilities()["units_per_m"])

    def test_existing_bug_obs_path_unchanged(self):
        # the pre-existing opt-in keys keep working exactly as before when the fixes are off
        a = make("last_line", "LastLineAdapter", {"bug_obs": True})
        o = a._to_canonical(raw_last_line())
        self.assertIs(o["extra"]["reload_active"], False)
        self.assertNotIn("adapter_fixes", a.capabilities())

    def test_raw_not_mutated(self):
        for mod, cls, raw in (("ironsight", "IronsightAdapter", raw_ironsight()),
                              ("turf_war_taipei", "TurfWarTaipeiAdapter", raw_turf()),
                              ("sandstorm_cla_go", "SandstormClaGoAdapter", raw_sandstorm()),
                              ("xo_beta", "XoBetaAdapter", raw_xo())):
            before = copy.deepcopy(raw)
            make(mod, cls, {}, groups("events"))._to_canonical(raw)
            self.assertEqual(raw, before, mod)


class EventsGroup(unittest.TestCase):
    def test_ironsight_friendly_and_reload(self):
        a = make("ironsight", "IronsightAdapter", {}, groups("events"))
        o = a._to_canonical(raw_ironsight())
        k, h, k2, dt = o["events"]
        self.assertEqual((k["source"], k["detail"]["friendly"]), ("self", True))
        self.assertEqual(h["source"], "friendly_fire")          # a hit keeps its source
        self.assertTrue(h["detail"]["friendly"])
        self.assertEqual(k2["source"], "self")
        self.assertNotIn("friendly", k2["detail"])
        self.assertEqual(dt["source"], "ally:b3")               # damage taken untouched
        self.assertNotIn("friendly", dt["detail"])
        self.assertIs(o["extra"]["reload_active"], True)
        caps = a.capabilities()
        self.assertIn("reload_active", declared_extra_keys(caps))
        self.assertEqual(caps["adapter_fixes"]["groups"], ["events"])
        self.assertEqual(validate_extra(o, declared_extra_keys(caps), require=True), [])

    def test_ironsight_meter_counts_team_kill_as_friendly(self):
        from ufa.coach.acceptance import EpisodeMeter
        for fix, kills, fk in ((frozenset(), 1, 0), (groups("events"), 1, 1)):
            o = make("ironsight", "IronsightAdapter", {}, fix)._to_canonical(raw_ironsight())
            m = EpisodeMeter(None, 1.0)
            m.after(o)
            self.assertEqual((m.n["kills"], m.n["friendly_kills"]), (kills, fk))
            self.assertEqual(m.n["hits"], 0)                    # the team hit never counts as a hit

    def test_ironsight_reward(self):
        from ufa.env import default_reward
        kills = lambda o: {"events": [e for e in o["events"] if e["type"] == "kill"]}
        off = make("ironsight", "IronsightAdapter", {})._to_canonical(raw_ironsight())
        on = make("ironsight", "IronsightAdapter", {}, groups("events"))._to_canonical(raw_ironsight())
        self.assertAlmostEqual(default_reward(None, kills(off)), 1.0)   # team kill invisible
        self.assertAlmostEqual(default_reward(None, kills(on)), 0.0)    # team kill -1, enemy kill +1

    def test_last_line_reload(self):
        a = make("last_line", "LastLineAdapter", {}, groups("events"))
        o = a._to_canonical(raw_last_line())
        self.assertIs(o["extra"]["reload_active"], False)
        caps = a.capabilities()
        self.assertIn("reload_active", declared_extra_keys(caps))
        self.assertNotIn("extra.items", caps["obs"])
        self.assertEqual(validate_extra(o, declared_extra_keys(caps), require=True), [])

    def test_ironhold_reload(self):
        a = make("operation_ironhold", "OperationIronholdAdapter", {}, groups("events"))
        o = a._to_canonical(raw_ironhold())
        self.assertIs(o["extra"]["reload_active"], True)
        self.assertIs(o["extra"]["reloading"], True)             # the old key stays beside it
        caps = a.capabilities()
        self.assertTrue(caps["fire_release"])
        self.assertIn("reload_active", declared_extra_keys(caps))
        self.assertEqual(validate_extra(o, declared_extra_keys(caps), require=True), [])

    def test_sandstorm_team_kill(self):
        a = make("sandstorm_cla_go", "SandstormClaGoAdapter", {}, groups("events"))
        o = a._to_canonical(raw_sandstorm())
        k, d, k2 = o["events"]
        self.assertTrue(k["detail"]["friendly"])
        self.assertTrue(d["detail"]["friendly"])
        self.assertNotIn("friendly", k2["detail"])
        self.assertEqual({k["source"], d["source"], k2["source"]}, {"self"})
        from ufa.coach.acceptance import EpisodeMeter
        m = EpisodeMeter(None, 1.0)
        m.after(o)
        self.assertEqual((m.n["kills"], m.n["friendly_kills"]), (1, 1))

    def test_survive_reload(self):
        a = make("survive_the_night", "SurviveTheNightAdapter", {"bug_obs": False}, groups("events"))
        obs = {"extra": {"reloading": 1}}
        a._bug_obs(obs)
        self.assertIs(obs["extra"]["reload_active"], True)
        self.assertIn("reload_active", declared_extra_keys(a.capabilities()))

    def test_turf_friendly(self):
        a = make("turf_war_taipei", "TurfWarTaipeiAdapter", {}, groups("events"))
        k, dd, dt, k2 = a._to_canonical(raw_turf())["events"]
        self.assertEqual((k["source"], k["detail"]["friendly"]), ("self", True))
        self.assertEqual(dd["source"], "friendly")
        self.assertTrue(dd["detail"]["friendly"])
        self.assertEqual(dt["source"], "friendly")
        self.assertNotIn("friendly", dt["detail"])
        self.assertNotIn("friendly", k2["detail"])

    def test_xo_armed_reload_friendly(self):
        a = make("xo_beta", "XoBetaAdapter", {}, groups("events"))
        o = a._to_canonical(raw_xo("fists"))
        self.assertIs(o["extra"]["armed"], False)
        self.assertIs(o["extra"]["reload_active"], False)
        k, h, k2 = o["events"]
        self.assertTrue(k["detail"]["friendly"])
        self.assertTrue(h["detail"]["friendly"])
        self.assertNotIn("friendly", k2["detail"])
        ar = a._to_canonical(raw_xo("ar"))
        self.assertIs(ar["extra"]["armed"], True)
        self.assertIs(ar["extra"]["reload_active"], True)
        self.assertIs(a._to_canonical(raw_xo(None))["extra"]["armed"], False)
        caps = a.capabilities()
        self.assertEqual(validate_extra(o, declared_extra_keys(caps), require=True), [])


class ItemsGroup(unittest.TestCase):
    def test_last_line_items(self):
        a = make("last_line", "LastLineAdapter", {}, groups("items"))
        o = a._to_canonical(raw_last_line())
        items = o["extra"]["items"]
        self.assertEqual([r["id"] for r in items], ["L7", "L9"])
        self.assertEqual(items[0]["kind"], "medkit")
        self.assertEqual(items[0]["pos"], [12.0, 22.0, 0.5])      # (x, z, y) of the game frame
        self.assertTrue(all(r["available"] is True for r in items))
        self.assertEqual(o["extra"]["loot_nearby"][0]["pos"], items[0]["pos"])
        caps = a.capabilities()
        self.assertIn("items", declared_extra_keys(caps))
        self.assertNotIn("extra.reload_active", caps["obs"])
        self.assertEqual(validate_extra(o, ("items",), require=True), [])
        self.assertEqual(validate_obs(o, declared_extra_keys(caps)), [])

    def test_last_line_empty_loot_still_present(self):
        a = make("last_line", "LastLineAdapter", {}, groups("items"))
        raw = raw_last_line()
        raw["extra"]["loot"] = []
        o = a._to_canonical(raw)
        self.assertEqual(o["extra"]["items"], [])
        self.assertEqual(validate_extra(o, ("items",), require=True), [])

    def test_coach_sees_health_item(self):
        from ufa.coach.coach_v2 import item_is_health
        o = make("last_line", "LastLineAdapter", {}, groups("items"))._to_canonical(raw_last_line())
        self.assertTrue(item_is_health(o["extra"]["items"][0]))
        self.assertFalse(item_is_health(o["extra"]["items"][1]))


class ScaleEstimateGroup(unittest.TestCase):
    def test_theasis_scale_only_under_estimate_group(self):
        a = make("theasis", "TheasisAdapter", {}, groups("items", "scale", "events"))
        self.assertIsNone(a.capabilities()["units_per_m"])
        a = make("theasis", "TheasisAdapter", {}, groups("scale_estimate"))
        caps = a.capabilities()
        self.assertIsNone(caps["units_per_m"])            # held by ruling H46
        self.assertAlmostEqual(caps["adapter_fixes"]["scale_estimate"]["units_per_m"], 1.25)
        self.assertEqual(caps["units"], "game_units")
        self.assertEqual(caps["adapter_fixes"]["groups"], ["scale_estimate"])


if __name__ == "__main__":
    unittest.main()
