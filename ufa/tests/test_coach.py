"""Tests for the generic coach (ufa/coach) and its acceptance measurement.

Expected rule ids below are written out by hand from the ladder's stated order, not taken
from the coach (the Stage 3 integrity rule: explain() is checked against an independent
statement of which rule should fire).
"""
from __future__ import annotations

import json
import math
import random
import tempfile
import unittest
from pathlib import Path

from ufa.adapters._dummy.adapter import DummyAdapter
from ufa.aim import AimMacro
from ufa.coach import RULES, GenericCoach, RandomBody, coach_fingerprint
from ufa.coach.acceptance import (EpisodeMeter, evaluate, load_rules, rules_hash, run_episode,
                                  sign_test_p)
from ufa.contract import (MOVE_BACK, MOVE_FORWARD, MOVE_LEFT, MOVE_NONE, MOVE_RIGHT, TURN_LEFT_FAST,
                          TURN_NONE, TURN_RIGHT_FAST, Action, empty_obs, make_event)
from ufa.humanlike import HumanLikeLayer

CAPS = {"units_per_m": 1.0, "actions": {"use": True, "reload": True, "next_weapon": True, "jump": True}}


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


def foe(pos, los=True, aid=1, hostile=True):
    return {"id": aid, "kind": "bot", "team": 2, "pos": list(pos), "hp": 50.0, "alive": True,
            "hostile": hostile, "los": los}


class RuleLadder(unittest.TestCase):
    def fire(self, o, coach=None):
        c = coach or GenericCoach(CAPS, seed=1)
        a = c(o)
        return c.explain(), a, c

    def test_rule_ids_are_the_documented_ladder(self):
        self.assertEqual(RULES[0], "R0_DEAD_RESPAWN")
        self.assertEqual(RULES[-1], "R9_EXPLORE")
        self.assertEqual(len(RULES), 11)
        self.assertEqual(RULES[3:5], ("R3_ENGAGE", "R3T_TRACK_LAST_SEEN"))

    def test_dead_presses_jump_on_alternate_steps(self):
        c = GenericCoach(CAPS, seed=1)
        jumps = []
        for _ in range(4):
            a = c(obs(alive=False))
            self.assertEqual(c.explain(), "R0_DEAD_RESPAWN")
            jumps.append(a.jump)
        self.assertEqual(jumps, [1, 0, 1, 0])

    def test_visible_enemy_engages_through_the_macro_and_never_fires_itself(self):
        r, a, _ = self.fire(obs(actors=[foe((40, 0, 0))]))
        self.assertEqual(r, "R3_ENGAGE")
        self.assertEqual((a.aim, a.fire), (1, 0))
        self.assertEqual(a.move, MOVE_FORWARD)             # far (> 25 m): close in
        r, a, _ = self.fire(obs(actors=[foe((15, 0, 0))]))
        self.assertEqual(a.move, MOVE_NONE)
        r, a, _ = self.fire(obs(actors=[foe((5, 0, 0))]))
        self.assertEqual(a.move, MOVE_NONE)                # medium: hold still, never strafe
        r, a, _ = self.fire(obs(actors=[foe((2, 0, 0))]))
        self.assertEqual(a.move, MOVE_BACK)                # very close (< 3 m): back off

    def test_enemy_without_los_or_friendly_is_not_engaged(self):
        r, a, _ = self.fire(obs(actors=[foe((5, 0, 0), los=False)]))
        self.assertNotEqual(r, "R3_ENGAGE")
        r, a, _ = self.fire(obs(actors=[foe((5, 0, 0), hostile=False)]))
        self.assertNotEqual(r, "R3_ENGAGE")
        self.assertEqual(a.aim, 0)

    def test_perceived_list_governs_when_the_layer_is_active(self):
        r, _, _ = self.fire(obs(actors=[foe((5, 0, 0))], perceived=[]))
        self.assertNotEqual(r, "R3_ENGAGE")
        r, _, _ = self.fire(obs(actors=[foe((5, 0, 0))], perceived=[foe((5, 0, 0))]))
        self.assertEqual(r, "R3_ENGAGE")

    def test_empty_magazine_in_fight_reloads_or_switches(self):
        r, a, _ = self.fire(obs(mag=0, reserve=30, actors=[foe((5, 0, 0))]))
        self.assertEqual((r, a.reload, a.aim), ("R1_EMPTY_IN_FIGHT", 1, 1))
        c = GenericCoach(CAPS, seed=1)
        r, a, _ = self.fire(obs(mag=0, reserve=0, actors=[foe((5, 0, 0))]), c)
        self.assertEqual(r, "R1_EMPTY_IN_FIGHT")
        self.assertEqual(a.next_weapon, 1)                 # step 0 is a switch step

    def test_low_health_and_dry_backs_off(self):
        r, a, _ = self.fire(obs(hp=10, mag=0, reserve=0, actors=[foe((5, 0, 0))]))
        self.assertEqual((r, a.move, a.aim), ("R2_EVADE_LOW_HEALTH", MOVE_BACK, 0))

    def test_low_health_seeks_a_listed_health_item(self):
        items = [{"id": 7, "kind": "item_health", "pos": [0, 10, 0]}, {"id": 8, "kind": "ammo", "pos": [3, 0, 0]}]
        r, a, c = self.fire(obs(hp=20, extra={"items": items}))
        self.assertEqual(r, "R4_SEEK_HEALTH")
        self.assertEqual(a.turn, TURN_LEFT_FAST)            # item at +90 deg: turn left

    def test_damage_from_a_listed_attacker_turns_toward_it(self):
        ev = [make_event("damage_taken", 0, source=3, target="self", amount=10.0)]
        r, a, _ = self.fire(obs(actors=[foe((0, -10, 0), los=False, aid=3)], events=ev))
        self.assertEqual(r, "R5_TURN_TO_THREAT")
        self.assertEqual(a.turn, TURN_RIGHT_FAST)           # attacker at -90 deg

    def test_keep_loaded_without_enemy(self):
        r, a, _ = self.fire(obs(mag=0, reserve=10))
        self.assertEqual((r, a.reload), ("R6_KEEP_LOADED", 1))

    def test_reload_active_suppresses_reload(self):
        r, a, _ = self.fire(obs(mag=0, reserve=10, extra={"reload_active": True}))
        self.assertNotEqual(r, "R6_KEEP_LOADED")
        self.assertEqual(a.reload, 0)

    def test_objective_event_with_a_position_is_followed(self):
        ev = [make_event("objective", 0, detail={"pos": [30.0, 0.0, 0.0]})]
        r, a, _ = self.fire(obs(events=ev))
        self.assertEqual((r, a.move), ("R7_FOLLOW_OBJECTIVE", MOVE_FORWARD))

    def test_item_in_range_is_collected_with_use_when_near(self):
        r, a, c = self.fire(obs(extra={"items": [{"id": 1, "pos": [1.0, 0.0, 0.0]}]}))
        self.assertEqual(r, "R8_COLLECT_ITEM")
        self.assertEqual(a.use, 1)
        r, a, _ = self.fire(obs(extra={"items": [{"id": 1, "pos": [1.0, 0.0, 0.0], "available": False}]}))
        self.assertEqual(r, "R9_EXPLORE")

    def test_items_are_remembered_when_a_later_obs_omits_the_list(self):
        c = GenericCoach(CAPS, seed=1)
        c(obs(extra={"items": [{"id": 1, "pos": [6.0, 0.0, 0.0]}]}))
        c(obs())
        self.assertEqual(c.explain(), "R8_COLLECT_ITEM")

    def test_explore_moves_and_escapes_when_blocked(self):
        c = GenericCoach(CAPS, seed=2)
        rules, jumps = [], 0
        for _ in range(12):                                 # never moves: blocked
            a = c(obs())
            rules.append(c.explain())
            jumps += a.jump
        self.assertTrue(all(r == "R9_EXPLORE" for r in rules))
        self.assertGreaterEqual(jumps, 1)

    def test_deterministic_given_seed_and_observations(self):
        rng = random.Random(5)
        seq = [obs(pos=(rng.uniform(-9, 9), rng.uniform(-9, 9), 0), yaw=rng.uniform(-179, 179),
                   hp=rng.choice([10, 100]), mag=rng.choice([0, 5, 10]),
                   actors=[foe((rng.uniform(-9, 9), 3, 0), los=rng.random() < 0.5)]) for _ in range(60)]
        a1 = [GenericCoach(CAPS, seed=3)(o).to_dict() for o in seq[:1]]
        c1, c2 = GenericCoach(CAPS, seed=3), GenericCoach(CAPS, seed=3)
        self.assertEqual([c1(o).to_dict() for o in seq], [c2(o).to_dict() for o in seq])
        self.assertTrue(a1)

    def test_never_sets_fire_and_queries_are_pure(self):
        c = GenericCoach(CAPS, seed=4)
        rng = random.Random(9)
        for _ in range(200):
            o = obs(pos=(rng.uniform(-20, 20), rng.uniform(-20, 20), 0), hp=rng.uniform(0, 100),
                    mag=rng.choice([0, 1, 10]), reserve=rng.choice([0, 30]),
                    actors=[foe((rng.uniform(-20, 20), rng.uniform(-20, 20), 0), los=rng.random() < 0.4)])
            a = c(o)
            self.assertEqual(a.fire, 0)
            self.assertIn(c.explain(), RULES)
            b1 = c.beliefs()
            c.desires()
            c.explain()
            self.assertEqual(b1, c.beliefs())
            json.dumps(c.last_trace)                        # trace is serialisable

    def test_reset_clears_episode_memory(self):
        c = GenericCoach(CAPS, seed=1)
        c(obs(extra={"items": [{"id": 1, "pos": [15.0, 0.0, 0.0]}]}))
        c.reset(1)
        c(obs())
        self.assertEqual(c.explain(), "R9_EXPLORE")

    def test_items_beyond_range_are_not_collected(self):
        r, _, _ = self.fire(obs(extra={"items": [{"id": 1, "pos": [10.0, 0.0, 0.0]}]}))
        self.assertEqual(r, "R9_EXPLORE")                  # 10 m > 8 m item range

    def test_a_reached_item_is_not_retried_for_two_minutes(self):
        c = GenericCoach(CAPS, seed=1)
        items = {"items": [{"id": 1, "pos": [1.0, 0.0, 0.0]}]}
        c(obs(extra=items))
        self.assertEqual(c.explain(), "R8_COLLECT_ITEM")
        c(obs(pos=(1.0, 0.0, 0.0), extra=items))            # reached
        rules = []
        for _ in range(800):
            c(obs(pos=(1.0, 0.0, 0.0), extra=items))
            rules.append(c.explain())
        self.assertNotIn("R8_COLLECT_ITEM", rules)

    def test_move_key_follows_the_travel_bearing_not_the_view(self):
        c = GenericCoach(CAPS, seed=1)
        c(obs())
        self.assertEqual(c._move_key(0.0), MOVE_FORWARD)
        self.assertEqual(c._move_key(90.0), MOVE_LEFT)      # left of a view at yaw 0 is +90
        self.assertEqual(c._move_key(-90.0), MOVE_RIGHT)
        self.assertEqual(c._move_key(180.0), MOVE_BACK)

    def test_periodic_sweep_turns_a_full_circle_and_keeps_moving(self):
        c = GenericCoach(CAPS, seed=2)
        self.assertEqual(c.sweep_steps, 14)                 # ceil(360 / 27.5)
        turns, moves = [], []
        for i in range(16 + 14):                            # scan_every 16, then one sweep
            a = c(obs(pos=(0.3 * i, 0.0, 0.0), yaw=0.0))
            turns.append(a.turn)
            moves.append(a.move)
        sweep = turns[16:30]
        self.assertTrue(all(t == sweep[0] for t in sweep))
        self.assertIn(sweep[0], (TURN_LEFT_FAST, TURN_RIGHT_FAST))
        self.assertTrue(all(m != MOVE_NONE for m in moves[16:30]))

    def test_unseen_hit_starts_a_sweep_and_reads_no_unperceived_position(self):
        ev = [make_event("damage_taken", 0, source=None, target="self", amount=10.0)]
        out = []
        for y in (10.0, -10.0):                             # an unperceived enemy left or right
            c = GenericCoach(CAPS, seed=3)
            a = c(obs(actors=[foe((0, y, 0))], perceived=[], events=ev))
            self.assertEqual((c.explain(), c.last_trace["intention"]), ("R5_TURN_TO_THREAT", "search"))
            out.append(a.to_dict())
        self.assertEqual(out[0], out[1])                   # the hidden actor changes nothing

    def test_track_last_seen_turns_toward_where_the_enemy_was(self):
        c = GenericCoach(CAPS, seed=1)
        e = foe((0, 10, 0))                                 # at +90 deg
        c(obs(actors=[e], perceived=[e]))
        self.assertEqual(c.explain(), "R3_ENGAGE")
        a = c(obs(actors=[e], perceived=[]))
        self.assertEqual(c.explain(), "R3T_TRACK_LAST_SEEN")
        self.assertEqual((a.turn, a.move), (TURN_LEFT_FAST, MOVE_NONE))
        for _ in range(15):
            c(obs(actors=[e], perceived=[]))
        self.assertNotEqual(c.explain(), "R3T_TRACK_LAST_SEEN")   # memory expires after 2 s

    def test_fingerprint_is_sha256(self):
        self.assertEqual(len(coach_fingerprint()), 64)


class Acceptance(unittest.TestCase):
    def test_sign_test(self):
        self.assertAlmostEqual(sign_test_p(6, 0), 1 / 64)
        self.assertAlmostEqual(sign_test_p(5, 1), 7 / 64)
        self.assertEqual(sign_test_p(0, 0), 1.0)

    def test_rules_file_is_hashed_and_carries_stage3_bars(self):
        r = load_rules()
        self.assertEqual(len(rules_hash()), 64)
        th = r["thresholds"]
        self.assertEqual(th["fire_given_los"]["value"], 0.20)
        self.assertEqual(th["discrimination_D"]["value"], 0.20)
        self.assertEqual(th["aim_within_20"]["value"], 0.50)
        self.assertEqual(th["kills_per_episode"]["value"], 0.5)
        self.assertEqual(th["kd_ge_1_groups"]["value"], 4)
        self.assertEqual(th["coverage_ratio_vs_random"]["value"], 2.0)

    def test_meter_counts_contact_fire_aim_kills_deaths(self):
        m = EpisodeMeter(AimMacro(eye_height=1.6, target_height=1.6), 1.0)
        m.prev_alive = True
        o = obs(actors=[foe((10, 0, 0))])
        m.before(o, 1)
        m.after(obs(events=[make_event("kill", 1, source="self", target=1)]))
        m.before(obs(), 0)
        m.after(obs(alive=False))
        r = m.result()
        self.assertEqual((r["contact"], r["fire_contact"], r["aim20"], r["kills"], r["deaths"]), (1, 1, 1, 1, 1))
        self.assertEqual(r["nocontact"], 1)

    def test_evaluate_on_synthetic_episodes(self):
        rules = load_rules()
        eps = []
        for g in rules["design"]["seed_groups"]:
            for k in range(3):
                base = dict(group=g, episode=k, contact=50, aim_measured=50, nocontact=500,
                            pcontact=20, fire_pcontact=10, deaths=1)
                eps.append({**base, "arm": "coach", "fire_contact": 30, "fire_nocontact": 0, "aim20": 40,
                            "kills": 2, "coverage_cells": 30})
                eps.append({**base, "arm": "random", "fire_contact": 25, "fire_nocontact": 250, "aim20": 5,
                            "kills": 0, "coverage_cells": 10})
        ev = evaluate(eps, rules)
        self.assertEqual(ev["verdict"], "ACCEPTED")
        eps2 = [dict(e, kills=0) if e["arm"] == "coach" else e for e in eps]
        ev2 = evaluate(eps2, rules)
        self.assertIn("kills_per_episode", ev2["failing_rows"])
        self.assertIn("kd_ge_1_groups", ev2["failing_rows"])

    def test_run_episode_on_the_dummy_through_the_layer(self):
        for body_cls in (GenericCoach, RandomBody):
            layer = HumanLikeLayer(DummyAdapter(), aim_seed=1)
            layer.launch(1, {"transport": "inproc", "target": True})
            try:
                caps = layer.capabilities()
                with tempfile.TemporaryDirectory() as td:
                    tp = Path(td) / "t.jsonl.gz" if body_cls is GenericCoach else None
                    r = run_episode(layer, body_cls(caps, seed=11), 11, 150, AimMacro().configure(caps), 1.0, tp)
                    if tp is not None:
                        self.assertTrue(tp.exists())
                self.assertEqual(r["steps"], 150)
                self.assertGreater(r["coverage_cells"], 0)
                if body_cls is GenericCoach:
                    self.assertGreater(r["contact"], 0)
                    self.assertGreater(r["fire_contact"], 0)   # the macro fires for the coach
                    self.assertEqual(r["fire_nocontact"], 0)   # and never blind
            finally:
                layer.close()


if __name__ == "__main__":
    unittest.main()
