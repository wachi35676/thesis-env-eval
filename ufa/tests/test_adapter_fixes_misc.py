"""Adapter fixes of 2026-11-14, family misc (irr_chung, linkinland, tuer, potato_killer,
g_2_slowa_do_ojca_dyr, sandbox_ursina).

No game is launched. Each adapter is built without launch() and its own conversion
function is fed a hand built hook reply in the shape the adapter parses. With every fix
group off the output must be what it was before the fixes (the old values are written out
here), and with a group on the new fields must be right and contract clean.
"""
from __future__ import annotations

import copy
import unittest

from ufa.adapter_fixes import FIXES_VERSION
from ufa.contract import Action, validate_extra, declared_extra_keys

from ufa.adapters.irr_chung.adapter import IrrChungAdapter
from ufa.adapters.linkinland.adapter import LinkinLandAdapter
from ufa.adapters.tuer_truly_unusual_experience_of_revolut.adapter import TuerAdapter
from ufa.adapters.tuer_truly_unusual_experience_of_revolut import adapter as tuer_mod
from ufa.adapters.potato_killer.adapter import PotatoKillerAdapter
from ufa.adapters.g_2_slowa_do_ojca_dyr.adapter import TwoSlowaAdapter
from ufa.adapters.sandbox_ursina.adapter import SandboxUrsinaAdapter, relabel_fall_damage

ALL = frozenset({"items", "scale", "events", "scale_estimate", "aim_target"})


def _with(adapter, groups):
    adapter._fix = frozenset(groups)
    return adapter


class CapsOffUnchanged(unittest.TestCase):
    """With no group on, no adapter_fixes key and the pinned scale and target height."""

    CASES = [(IrrChungAdapter, 60.0), (LinkinLandAdapter, 343.0), (TuerAdapter, 0.41),
             (PotatoKillerAdapter, 1.0), (TwoSlowaAdapter, -0.21), (SandboxUrsinaAdapter, -0.55)]

    def test_off(self):
        for cls, th in self.CASES:
            c = cls().capabilities()
            self.assertNotIn("adapter_fixes", c, cls.__name__)
            self.assertNotIn("units_per_m_basis", c, cls.__name__)
            self.assertIsNone(c["units_per_m"], cls.__name__)
            self.assertEqual(c["humanlike"]["target_height"], th, cls.__name__)
            self.assertNotIn("extra.items", c["obs"], cls.__name__)

    def test_marked_when_on(self):
        for cls, _ in self.CASES:
            c = _with(cls(), {"events"}).capabilities()
            self.assertEqual(c["adapter_fixes"], {"version": FIXES_VERSION, "groups": ["events"]})

    def test_switch_empty_before_launch(self):
        for cls, _ in self.CASES:
            self.assertEqual(cls()._fix, frozenset())


class ScaleEstimate(unittest.TestCase):
    def test_values(self):
        # ruling H46: settled estimates are declared, held ones declare nothing
        want = {IrrChungAdapter: 145.0 / 1.6, LinkinLandAdapter: 310.0 / 1.6,
                TuerAdapter: None, PotatoKillerAdapter: None, TwoSlowaAdapter: None}
        for cls, v in want.items():
            c = _with(cls(), {"scale_estimate"}).capabilities()
            rec = c["adapter_fixes"]["scale_estimate"]
            self.assertEqual(rec["eye_m_assumed"], 1.6, cls.__name__)
            self.assertIs(rec["settled"], v is not None, cls.__name__)
            if v is None:
                self.assertIsNone(c["units_per_m"], cls.__name__)
                self.assertNotIn("units_per_m_basis", c, cls.__name__)
            else:
                self.assertAlmostEqual(c["units_per_m"], v, places=9, msg=cls.__name__)
                self.assertIn("1.6 m", c["units_per_m_basis"])
            # the default groups never switch an estimate on
            c2 = _with(cls(), {"items", "scale", "events"}).capabilities()
            self.assertIsNone(c2["units_per_m"], cls.__name__)
            self.assertNotIn("units_per_m_basis", c2, cls.__name__)

    def test_sandbox_has_no_estimate(self):
        c = _with(SandboxUrsinaAdapter(), ALL).capabilities()
        self.assertIsNone(c["units_per_m"])


# ------------------------------------------------------------------ irr_chung

def _irr_raw(vie=150, mun=200, weap="axe", snd=None):
    return {"p": [10.0, 145.0, 20.0], "d": [1.0, 0.0, 0.0], "et": 1400, "frame": 30,
            "modal": 0, "dlg": 0, "msgs": 0, "vie": vie, "weap": weap, "mun": mun,
            "snd": snd or [0] * 10, "m": [[100.0, 0.0, 200.0, 50.0, 1], [5.0, 0.0, 5.0, -1.0, 0]]}


def _irr(groups, prev, cur):
    a = _with(IrrChungAdapter(), groups)
    a._prev, a._et0, a._tick, a._fall_rate = prev, 1000, 3, 0.0
    ev = a._events(cur, Action())
    return a._canon(cur, ev)


class IrrChung(unittest.TestCase):
    def test_off_is_old(self):
        obs = _irr(frozenset(), _irr_raw(vie=140, mun=190), _irr_raw())
        self.assertEqual(obs["self"]["ammo_mag"], 200)                 # stale pool kept, as before
        pk = [e for e in obs["events"] if e["type"] == "pickup"]
        self.assertEqual(len(pk), 1)
        self.assertIsNone(pk[0]["detail"])
        self.assertEqual(pk[0]["amount"], 10)

    def test_events_on(self):
        obs = _irr({"events"}, _irr_raw(vie=140, mun=190), _irr_raw())
        self.assertIsNone(obs["self"]["ammo_mag"])                    # melee in hand
        pk = [e for e in obs["events"] if e["type"] == "pickup"]
        self.assertEqual(pk[0]["detail"], {"kind": "health"})
        obs = _irr({"events"}, _irr_raw(mun=190, weap="gun2"), _irr_raw(weap="gun2"))
        self.assertEqual(obs["self"]["ammo_mag"], 200)                 # the gun keeps its pool
        pk = [e for e in obs["events"] if e["type"] == "pickup"]
        self.assertEqual(pk[0]["detail"], {"kind": "ammo"})

    def test_other_groups_do_not_touch_obs(self):
        prev, cur = _irr_raw(vie=140, mun=190), _irr_raw()
        self.assertEqual(_irr({"items", "scale", "scale_estimate", "aim_target"}, prev, cur),
                         _irr(frozenset(), prev, cur))


# ------------------------------------------------------------------ linkinland

def _lk_raw():
    return {"tick": 40, "x": 100.0, "y": 200.0, "z": 0.0, "life": 80, "dead": 0, "m": [],
            "it": [[7, 18, 10.0, 20.0, 0.0, 1], [9, 19, 30.0, 40.0, 0.0, 0], [11, 19, 5.0, 6.0, 0.0, 1]],
            "ev": [], "melee": 0, "vd": 0.0, "sl": 0.0, "life_max": 100, "weapon": "Revolver",
            "mag": 6, "res": 30, "crouch": 0, "map": "arena", "eye": 310.0, "slot": 2, "auto": 0,
            "kills": 0, "destroyed": 0, "shots": 0, "props": 3}


def _lk(groups):
    a = _with(LinkinLandAdapter(), groups)
    a.config = {"difficulty": "easy", "max_steps": 0}
    return a, a._to_canonical(_lk_raw())


class LinkinLand(unittest.TestCase):
    def test_off_is_old(self):
        _, obs = _lk(frozenset())
        self.assertEqual(obs["extra"]["items"], [
            {"id": 7, "type": "ammo", "pos": [10.0, 20.0, 0.0], "active": True},
            {"id": 9, "type": "first_aid_kit", "pos": [30.0, 40.0, 0.0], "active": False},
            {"id": 11, "type": "first_aid_kit", "pos": [5.0, 6.0, 0.0], "active": True}])

    def test_items_on(self):
        a, obs = _lk({"items"})
        caps = a.capabilities()
        self.assertEqual(declared_extra_keys(caps), ("items",))
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])
        rows = obs["extra"]["items"]
        self.assertEqual([r["kind"] for r in rows], ["ammo", "health", "health"])
        self.assertEqual([r["available"] for r in rows], [True, False, True])
        self.assertEqual([r["type"] for r in rows], ["ammo", "first_aid_kit", "first_aid_kit"])
        self.assertEqual(rows[0]["pos"], [10.0, 20.0, 0.0])

    def test_items_seen_by_coach_as_health(self):
        from ufa.coach.coach_v2 import item_is_health, item_available
        _, off = _lk(frozenset())
        _, on = _lk({"items"})
        self.assertFalse(any(item_is_health(r) for r in off["extra"]["items"]))
        self.assertEqual([item_is_health(r) for r in on["extra"]["items"]], [False, True, True])
        self.assertEqual([item_available(r) for r in on["extra"]["items"]], [True, False, True])

    def test_rest_of_obs_unchanged(self):
        _, off = _lk(frozenset())
        _, on = _lk(ALL)
        off2, on2 = copy.deepcopy(off), copy.deepcopy(on)
        off2["extra"].pop("items")
        on2["extra"].pop("items")
        self.assertEqual(off2, on2)


# ------------------------------------------------------------------ tuer

def _tuer_raw(items=None):
    r = {"loc": [1.0, 0.5, -2.0], "dir": [1.0, 0.0, 0.0], "tick": 16, "gt": 0.25, "hp": 100,
         "fov": 45.0, "enemies": [{"id": "soldier_0", "x": 3.0, "z": -4.0, "hp": 100, "alive": True,
                                   "los": True}],
         "events": [{"t": "pickup", "tick": 15, "src": "self", "tgt": "Mag 60", "amt": 1, "fatal": False}],
         "weapon": None, "mag": None, "reserve": None, "status": None, "level": "museum",
         "pstate": "IDLE", "state": "GameState", "killed": 0, "shots": 0, "hits": 0, "enemy_shots": 0}
    if items is not None:
        r["items"] = items
    return r


class Tuer(unittest.TestCase):
    ITEMS = [{"id": "c0", "kind": "ammunition", "x": 1.5, "z": -2.0},
             {"id": "c1", "kind": "medikit", "x": 4.0, "z": 3.0, "label": "Medikit"}]

    def test_off_is_old_even_with_a_future_hook(self):
        a = _with(TuerAdapter(), frozenset())
        obs = a._to_canonical(_tuer_raw(self.ITEMS))
        self.assertNotIn("items", obs["extra"])
        self.assertEqual(obs, _with(TuerAdapter(), frozenset())._to_canonical(_tuer_raw()))

    def test_items_on_today_sends_nothing_and_claims_nothing(self):
        a = _with(TuerAdapter(), {"items"})
        self.assertNotIn("items", a._to_canonical(_tuer_raw())["extra"])
        self.assertNotIn("extra.items", a.capabilities()["obs"])

    def test_consumer_ready_for_the_rebuilt_hook(self):
        a = _with(TuerAdapter(), {"items"})
        obs = a._to_canonical(_tuer_raw(self.ITEMS))
        self.assertEqual(validate_extra(obs, ("items",), require=True), [])
        rows = obs["extra"]["items"]
        self.assertEqual(rows[0]["pos"], [1.5, 2.0, 0.0])         # game (x, z) -> (x, -z, 0)
        self.assertEqual([r["kind"] for r in rows], ["ammunition", "medikit"])
        self.assertTrue(all(r["available"] is True for r in rows))
        old = tuer_mod.HOOK_SENDS_ITEMS
        try:
            tuer_mod.HOOK_SENDS_ITEMS = True
            self.assertEqual(declared_extra_keys(a.capabilities()), ("items",))
        finally:
            tuer_mod.HOOK_SENDS_ITEMS = old


# ------------------------------------------------------------------ potato_killer

class PotatoKiller(unittest.TestCase):
    def test_notes(self):
        off = PotatoKillerAdapter().capabilities()["notes"]
        on = _with(PotatoKillerAdapter(), {"events"}).capabilities()["notes"]
        self.assertIn("fire is press+release per step.", off)
        self.assertNotIn("fire is press+release per step.", on)
        self.assertIn("the knife leaves on the release step", on)
        self.assertEqual(off.split("fov_deg is")[1], on.split("fov_deg is")[1])


# ------------------------------------------------------------------ g_2_slowa_do_ojca_dyr

class TwoSlowa(unittest.TestCase):
    def test_aim_target(self):
        self.assertEqual(TwoSlowaAdapter().capabilities()["humanlike"]["target_height"], -0.21)
        self.assertEqual(_with(TwoSlowaAdapter(), {"items", "scale", "events"})
                         .capabilities()["humanlike"]["target_height"], -0.21)
        self.assertEqual(_with(TwoSlowaAdapter(), {"aim_target"})
                         .capabilities()["humanlike"]["target_height"], 0.0)


# ------------------------------------------------------------------ sandbox_ursina

def _sb_raw():
    return {"tick": 8, "self": {}, "actors": [], "episode": {"done": True, "reason": "death"},
            "extra": {}, "events": [
                {"type": "damage_taken", "tick": 8, "source": "enemy_ai", "target": "self", "amount": 1.0,
                 "detail": {"self_damage": False, "team_hit": False, "friendly_fire": False,
                            "cause": "enemy_bullet"}},
                {"type": "damage_taken", "tick": 8, "source": "enemy_ai", "target": "self", "amount": 5,
                 "detail": {"self_damage": False, "team_hit": False, "friendly_fire": False,
                            "cause": "enemy_bullet"}},
                {"type": "death", "tick": 8, "source": "enemy_ai", "target": "self", "amount": None,
                 "detail": {"self_damage": False}}]}


class Sandbox(unittest.TestCase):
    def test_off_is_old(self):
        a = _with(SandboxUrsinaAdapter(), frozenset())
        a.config = {}
        self.assertEqual(a._to_canonical(_sb_raw()), _sb_raw())

    def test_events_on(self):
        a = _with(SandboxUrsinaAdapter(), {"events"})
        a.config = {}
        ev = a._to_canonical(_sb_raw())["events"]
        self.assertEqual(ev[0], _sb_raw()["events"][0])              # a bullet stays a bullet
        self.assertEqual(ev[1]["source"], "world")
        self.assertEqual(ev[1]["detail"]["cause"], "fall")
        self.assertIs(ev[1]["detail"]["self_damage"], True)
        self.assertEqual(ev[2]["source"], "world")
        self.assertIs(ev[2]["detail"]["self_damage"], True)

    def test_death_without_fall_untouched(self):
        evs = _sb_raw()["events"]
        evs.pop(1)
        self.assertEqual(relabel_fall_damage(copy.deepcopy(evs)), evs)


if __name__ == "__main__":
    unittest.main()
