"""Tests for the generic coach v2 (ufa/coach/coach_v2.py) and its acceptance driver.

Expected behaviour is written out by hand from COACH-V2-DIAGNOSIS.md (the Stage 3 integrity
rule: the test states independently what the coach should do, it is not read off the coach).
"""
from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path

from ufa.adapters._dummy.adapter import DummyAdapter
from ufa.aim import AimMacro
from ufa.coach import acceptance as A
from ufa.coach import acceptance_v2 as AV2
from ufa.coach.coach import GenericCoach, RandomBody
from ufa.coach.coach import coach_fingerprint as v1_fingerprint
from ufa.coach.coach_v2 import COACH_VERSION, PARAMS, RULES, GenericCoachV2, coach_fingerprint
from ufa.contract import MOVE_BACK, MOVE_NONE, TURN_NONE, empty_obs, make_event
from ufa.humanlike import HumanLikeLayer

CAPS = {"units_per_m": 1.0, "actions": {"use": True, "reload": True, "next_weapon": True,
                                        "jump": True, "crouch": True}}


def obs(pos=(0.0, 0.0, 0.0), yaw=0.0, *, hp=100.0, alive=True, mag=10, reserve=50, actors=(),
        events=(), extra=None, perceived=None):
    o = empty_obs()
    o["self"].update(pos=list(pos), yaw_deg=yaw, hp=hp, hp_max=100.0, alive=alive, ammo_mag=mag,
                     ammo_reserve=reserve, weapon="gun")
    o["actors"] = [dict(a) for a in actors]
    o["events"] = list(events)
    o["extra"] = dict(extra or {})
    if perceived is not None:
        o["perceived"] = [dict(a) for a in perceived]
    return o


def foe(pos, los=True, aid=1):
    return {"id": aid, "kind": "bot", "team": 2, "pos": list(pos), "hp": 50.0, "alive": True,
            "hostile": True, "los": los}


class Identity(unittest.TestCase):
    def test_new_file_new_class_same_ladder(self):
        self.assertIsNot(GenericCoachV2, GenericCoach)
        self.assertTrue(COACH_VERSION.startswith("generic-coach-v2"))
        self.assertNotEqual(coach_fingerprint(), v1_fingerprint())
        self.assertEqual(RULES[0], "R0_DEAD_RESPAWN")
        self.assertEqual(RULES[-1], "R9_EXPLORE")

    def test_parameters_named_in_the_diagnosis(self):
        self.assertIsNone(PARAMS["approach_m"])
        self.assertEqual(PARAMS["backoff_m"], 8.0)
        self.assertEqual(PARAMS["crouch_m"], 10.0)
        self.assertEqual(PARAMS["item_gap_steps"], 60)
        self.assertEqual(PARAMS["scan_every"], 32)

    def test_no_game_is_named_in_the_coach(self):
        src = Path(__file__).resolve().parents[1].joinpath("coach", "coach_v2.py").read_text(encoding="utf-8")
        for slug in ("openarena", "sandstorm", "assaultcube", "warsow", "red_eclipse", "usp", "machinegun"):
            self.assertNotIn(slug, src.lower())


class Engage(unittest.TestCase):
    def test_never_walks_in_and_crouches_while_holding_at_range(self):
        c = GenericCoachV2(CAPS, seed=1)
        a = c(obs(actors=[foe((40, 0, 0))]))
        self.assertEqual(c.explain(), "R3_ENGAGE")
        self.assertEqual((a.aim, a.fire, a.move, a.crouch), (1, 0, MOVE_NONE, 1))
        c = GenericCoachV2(CAPS, seed=1)
        a = c(obs(actors=[foe((9, 0, 0))]))
        self.assertEqual((a.move, a.crouch), (MOVE_NONE, 0))     # 8 to 10 m: hold, standing

    def test_no_crouch_when_the_game_has_none(self):
        caps = {"units_per_m": 1.0, "actions": {"crouch": False}}
        c = GenericCoachV2(caps, seed=1)
        a = c(obs(actors=[foe((40, 0, 0))]))
        self.assertEqual((a.move, a.crouch), (MOVE_NONE, 0))

    def test_backs_straight_away_when_near_and_holds_when_blocked(self):
        c = GenericCoachV2(CAPS, seed=1)
        a = c(obs(actors=[foe((5, 0, 0))]))
        self.assertEqual((a.move, a.crouch), (MOVE_BACK, 0))
        # pinned against a wall: the position never changes while it backs
        moves = [c(obs(actors=[foe((5, 0, 0))])).move for _ in range(PARAMS["stuck_window"] + 2)]
        self.assertEqual(moves[-1], MOVE_NONE)
        self.assertIn(MOVE_BACK, moves[:PARAMS["stuck_window"] - 1])

    def test_backing_that_moves_is_not_blocked(self):
        c = GenericCoachV2(CAPS, seed=1)
        moves = []
        for k in range(12):
            moves.append(c(obs(pos=(-0.5 * k, 0, 0), actors=[foe((4 - 0.5 * k, 0, 0))])).move)
        self.assertEqual(set(moves), {MOVE_BACK})

    def test_hold_then_close_enemy_still_backs(self):
        # holding still for many steps must not count as being blocked when backing starts
        c = GenericCoachV2(CAPS, seed=1)
        for _ in range(10):
            c(obs(actors=[foe((15, 0, 0))]))
        a = c(obs(actors=[foe((5, 0, 0))]))
        self.assertEqual(a.move, MOVE_BACK)


class ContractCorrection(unittest.TestCase):
    def test_named_attacker_position_is_not_read(self):
        # the attacker is listed in actors but NOT perceived: the coach must not turn to it
        hidden = foe((0, 30, 0), aid=7)
        o = obs(actors=[hidden], perceived=[], events=[make_event("damage_taken", 1, source=7, amount=10)])
        c = GenericCoachV2(CAPS, seed=1)
        c(o)
        self.assertIsNone(c.beliefs()["threat_bearing"])
        self.assertEqual(c.explain(), "R5_TURN_TO_THREAT")
        self.assertEqual(c.last_trace["intention"], "search")   # a sweep, not a turn to the bearing

    def test_unperceived_actor_never_changes_the_action(self):
        # identical observations except for an unperceived actor's position give identical actions
        for seed in range(5):
            a = GenericCoachV2(CAPS, seed=seed)
            b = GenericCoachV2(CAPS, seed=seed)
            for t in range(40):
                o1 = obs(pos=(t * 0.3, 0, 0), actors=[foe((5, 5, 0))], perceived=[])
                o2 = obs(pos=(t * 0.3, 0, 0), actors=[foe((-50, 20, 0))], perceived=[])
                self.assertEqual(a(o1).to_dict(), b(o2).to_dict())


NOSWITCH = {"units_per_m": 1.0, "actions": {"use": True, "reload": True, "next_weapon": False,
                                            "jump": True, "crouch": True}}


class Items(unittest.TestCase):
    def test_gap_after_an_item_detour(self):
        items = [{"id": 1, "kind": "ammo", "pos": [3.0, 0.0, 0.0]}, {"id": 2, "kind": "ammo", "pos": [0.0, 3.0, 0.0]}]
        c = GenericCoachV2(NOSWITCH, seed=1)
        c(obs(extra={"items": items}))
        self.assertEqual(c.explain(), "R8_COLLECT_ITEM")
        c(obs(pos=(3.0, 0.0, 0.0), extra={"items": items}))      # reached item 1
        rules = [c.explain() for _ in range(5) if c(obs(pos=(3.0, 0.0, 0.0), extra={"items": items}))]
        self.assertNotIn("R8_COLLECT_ITEM", rules)               # item 2 is near but the gap holds
        c.t = c.next_item_t
        c(obs(pos=(3.0, 0.0, 0.0), extra={"items": items}))
        self.assertEqual(c.explain(), "R8_COLLECT_ITEM")

    def test_health_seek_ignores_the_gap(self):
        items = [{"id": 1, "kind": "health", "pos": [3.0, 0.0, 0.0]}]
        c = GenericCoachV2(NOSWITCH, seed=1)
        c.next_item_t = 10 ** 6
        c(obs(hp=10.0, extra={"items": items}))
        self.assertEqual(c.explain(), "R4_SEEK_HEALTH")


def wobs(weapon, **kw):
    o = obs(**kw)
    o["self"]["weapon"] = weapon
    return o


class WeaponReview(unittest.TestCase):
    """V2-3, behaviour stated in COACH-V2-RECORD.md pass B."""

    def drive(self, c, cycle, start, steps, events_at=None):
        """A fake game: next_weapon advances ``cycle`` one place on the following step."""
        held, out, pending = start, [], False
        for k in range(steps):
            if pending:
                held = cycle[(cycle.index(held) + 1) % len(cycle)]
            ev = (events_at or {}).get(k, [])
            a = c(wobs(held, events=ev))
            out.append((c.explain(), held, a.next_weapon))
            pending = bool(a.next_weapon)
        return held, out

    def test_first_review_keeps_the_start_weapon(self):
        c = GenericCoachV2(CAPS, seed=1)
        held, out = self.drive(c, ["rifle", "knife", "pistol"], "rifle", 40)
        self.assertEqual(held, "rifle")
        self.assertEqual(out[0][0], "R6W_REVIEW_WEAPON")
        self.assertEqual(c.kit, {"rifle", "knife", "pistol"})
        self.assertIsNone(c.review)

    def test_a_weapon_that_appears_after_a_pickup_is_tried(self):
        c = GenericCoachV2(CAPS, seed=1)
        held, _ = self.drive(c, ["mg", "melee"], "mg", 30)
        self.assertEqual(held, "mg")
        pick = make_event("pickup", 1, source="self")
        held, out = self.drive(c, ["mg", "melee", "rockets"], "mg", 40, {0: [pick]})
        self.assertEqual(held, "rockets")

    def test_own_damage_record_decides(self):
        c = GenericCoachV2(CAPS, seed=1)
        c.wstat = {"a": {"eng": 20, "dmg": 20.0}, "b": {"eng": 20, "dmg": 100.0}}
        c.kit = {"a", "b"}
        self.assertEqual(c._choose_weapon(["a", "b"], "a"), "b")
        c.wstat["b"]["dmg"] = 22.0                              # not 1.25 times better
        self.assertEqual(c._choose_weapon(["a", "b"], "a"), "a")
        c.wstat["b"]["eng"] = 5                                 # not yet evaluated
        self.assertEqual(c._choose_weapon(["a", "b"], "a"), "a")

    def test_damage_is_credited_to_the_weapon_held(self):
        c = GenericCoachV2(NOSWITCH, seed=1)
        c(wobs("a", actors=[foe((15, 0, 0))]))
        c(wobs("b", actors=[foe((15, 0, 0))], events=[make_event("damage_dealt", 1, source="self", amount=30)]))
        self.assertEqual(c.wstat["a"]["dmg"], 30.0)
        self.assertEqual(c.wstat["a"]["eng"], 1)
        self.assertEqual(c.wstat["b"]["eng"], 1)

    def test_useless_weapon_is_swapped_while_aiming(self):
        c = GenericCoachV2(CAPS, seed=1)
        c.wstat = {"knife": {"eng": 30, "dmg": 0.0}, "rifle": {"eng": 30, "dmg": 50.0}}
        presses = [c(wobs("knife", actors=[foe((15, 0, 0))])).next_weapon for _ in range(8)]
        self.assertEqual(c.explain(), "R3_ENGAGE")
        self.assertIn(1, presses)
        c.wstat["knife"]["dmg"] = 5.0
        presses = [c(wobs("knife", actors=[foe((15, 0, 0))])).next_weapon for _ in range(8)]
        self.assertNotIn(1, presses)

    def test_an_enemy_ends_a_review(self):
        c = GenericCoachV2(CAPS, seed=1)
        c(wobs("a"))
        self.assertIsNotNone(c.review)
        c(wobs("a", actors=[foe((15, 0, 0))]))
        self.assertIsNone(c.review)
        self.assertTrue(c.review_pending)


class WatchLane(unittest.TestCase):
    """V2-5: the view watches where the coach itself perceived enemies."""

    def test_watches_the_remembered_lane_between_sweeps(self):
        c = GenericCoachV2(NOSWITCH, seed=1)
        for _ in range(5):                                      # an enemy seen to the north, 20 m
            c(obs(actors=[foe((0, 20, 0))], perceived=[foe((0, 20, 0))]))
        for _ in range(20):                                     # gone (track memory expires)
            c(obs(perceived=[]))
        self.assertIsNotNone(c.beliefs()["watch_bearing"])
        self.assertAlmostEqual(c.beliefs()["watch_bearing"], 90.0, delta=12.0)

    def test_only_perceived_enemies_make_a_lane(self):
        c = GenericCoachV2(NOSWITCH, seed=1)
        for _ in range(30):
            c(obs(actors=[foe((0, 20, 0))], perceived=[]))
        self.assertIsNone(c.beliefs()["watch_bearing"])
        self.assertEqual(c.sightings, {})

    def test_sightings_decay(self):
        c = GenericCoachV2(NOSWITCH, seed=1)
        c.sightings[(0, 5)] = (4.0, 0)
        c.t = PARAMS["sight_half_life"]
        self.assertAlmostEqual(c._decay(4.0, 0), 2.0)


class Exploration(unittest.TestCase):
    """V2-6 and V2-7 (COACH-V2-RECORD.md pass C)."""

    def test_a_go_to_without_progress_is_dropped_early_and_penalised(self):
        c = GenericCoachV2(NOSWITCH, seed=1)
        c(obs(pos=(0.0, 0.0, 0.0)))
        cell = tuple(c.intention["cell"])
        # the body slides sideways, never closer to the target: no progress
        for k in range(PARAMS["progress_steps"] + 3):
            c(obs(pos=(0.0, 0.0, 0.0)))
        self.assertGreaterEqual(c.drops.get("no_progress", 0), 1)
        self.assertGreaterEqual(c.blocked.get(cell, 0), 3)
        self.assertLess(PARAMS["progress_steps"] + 3, PARAMS["nav_timeout_steps"])

    def test_progress_keeps_the_intention(self):
        c = GenericCoachV2(NOSWITCH, seed=1)
        c(obs(pos=(0.0, 0.0, 0.0)))
        tgt = c.intention["pos"]
        d = math.hypot(tgt[0], tgt[1])
        for k in range(1, 20):
            f = min(1.0, 0.5 * k / d)
            c(obs(pos=(tgt[0] * f * 0.9, tgt[1] * f * 0.9, 0.0)))
        self.assertEqual(c.drops.get("no_progress", 0), 0)

    def test_tracking_keeps_travelling(self):
        c = GenericCoachV2(NOSWITCH, seed=1)
        c(obs(actors=[foe((10, 0, 0))], perceived=[foe((10, 0, 0))]))
        a = c(obs(perceived=[]))
        self.assertEqual(c.explain(), "R3T_TRACK_LAST_SEEN")
        self.assertNotEqual(a.move, MOVE_NONE)


class Determinism(unittest.TestCase):
    def test_same_seed_same_actions(self):
        seq = [obs(pos=(k * 0.2, 0, 0), actors=[foe((20 - k, 0, 0))] if k % 7 < 3 else []) for k in range(60)]
        r1 = [GenericCoachV2(CAPS, seed=3)]
        r2 = [GenericCoachV2(CAPS, seed=3)]
        self.assertEqual([r1[0](o).to_dict() for o in seq], [r2[0](o).to_dict() for o in seq])


class Driver(unittest.TestCase):
    def test_install_swaps_only_the_coach(self):
        AV2.install()
        try:
            self.assertIsInstance(A.make_body("coach", CAPS, 5), GenericCoachV2)
            self.assertIsInstance(A.make_body("random", CAPS, 5), RandomBody)
            self.assertEqual(A.coach_fingerprint(), coach_fingerprint())
        finally:
            import importlib
            importlib.reload(A)

    def test_episode_on_the_dummy_through_the_layer(self):
        layer = HumanLikeLayer(DummyAdapter(), aim_seed=1)
        layer.launch(1, {})
        try:
            caps = layer.capabilities()
            geo = AimMacro().configure(caps)
            r = A.run_episode(layer, GenericCoachV2(caps, seed=11, keep_trace=True), 11, 120, geo, 1.0)
        finally:
            layer.close()
        self.assertEqual(r["steps"], 120)
        self.assertGreaterEqual(r["coverage_cells"], 1)

    def test_random_records_are_reused_with_a_mark(self):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "a", Path(d) / "b"
            (src / "g").mkdir(parents=True)
            eps = [{"arm": "random", "group": 9101, "episode": 0}, {"arm": "coach", "group": 9101, "episode": 0}]
            (src / "g" / "episodes.json").write_text(json.dumps(
                {"rules_sha256": A.rules_hash(), "episodes": eps, "launches": [{"arm": "random"}]}), encoding="utf-8")
            self.assertEqual(AV2.seed_random_from("g", dst, src), 1)
            rec = json.loads((dst / "g" / "episodes.json").read_text(encoding="utf-8"))
            self.assertEqual([e["arm"] for e in rec["episodes"]], ["random"])
            self.assertEqual(rec["coach_sha256"], coach_fingerprint())
            self.assertIn("random_reused_from", rec)
            self.assertEqual(AV2.seed_random_from("g", dst, src), 0)   # never overwrites

    def test_diag_refuses_panel_groups(self):
        with self.assertRaises(SystemExit):
            AV2.main(["diag", "--game", "x", "--out", "unused", "--groups", "9101"])


if __name__ == "__main__":
    unittest.main()
