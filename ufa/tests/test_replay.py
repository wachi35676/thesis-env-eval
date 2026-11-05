"""Tests for ufa.replay: a fresh adapter process per seed, and combat policy v5.

Run: python -m unittest discover -s ufa -t . -p "test_*.py"   (standard library only)
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

from ufa.adapters._dummy.adapter import DummyAdapter
from ufa.contract import (MOVE_FORWARD, MOVE_LEFT, MOVE_RIGHT, PITCH_DOWN, PITCH_NONE, TURN_LEFT_FAST,
                          TURN_NONE, TURN_RIGHT_FAST, Action, empty_obs)
from ufa.replay import (DEFAULT_POLICY, CombatPolicy, CombatPolicyV5, make_policy, near_item, run_replay,
                        seeded_unit)

REPO = Path(__file__).resolve().parents[2]
INPROC_TARGET = {"transport": "inproc", "target": True}


def obs_at(pos=(0.0, 0.0, 0.0), *, actors=(), pitch=0.0, alive=True, mag=10, reserve=50, extra=None):
    o = empty_obs()
    o["self"].update(pos=list(pos), pitch_deg=pitch, hp=100.0, alive=alive, ammo_mag=mag,
                     ammo_reserve=reserve)
    o["actors"] = [dict(a) for a in actors]
    o["extra"] = dict(extra or {})
    return o


def foe(pos, los=True):
    return {"id": 1, "kind": "bot", "team": 2, "pos": list(pos), "hp": 50.0, "alive": True,
            "hostile": True, "los": los}


def caps(use=True, units_per_m=1.0):
    return {"actions": {"use": use}, "units_per_m": units_per_m}


# ----------------------------------------------------------------- process layout

def recording_adapter(log):
    """A dummy whose every instance records its launch seed and its reset seeds."""

    class Recording(DummyAdapter):
        def launch(self, seed, config=None):
            self._rec = {"launch_seed": seed, "resets": []}
            log.append(self._rec)
            super().launch(seed, config)

        def reset(self, seed):
            self._rec["resets"].append(seed)
            return super().reset(seed)
    return Recording


class ProcessLayoutTests(unittest.TestCase):
    def test_fresh_process_per_seed(self) -> None:
        log: list[dict] = []
        rep = run_replay(recording_adapter(log), steps=40, seeds=[1, 2], config=INPROC_TARGET, timeout_s=60)
        # Reference process then fresh process for seed 1, then the same for seed 2.
        self.assertEqual([r["resets"] for r in log], [[1, 1], [1], [2, 2], [2]])
        self.assertEqual([r["launch_seed"] for r in log], [1, 1, 2, 2])
        self.assertEqual(rep["process_layout"], "per_seed")
        self.assertEqual([p["role"] for p in rep["processes"]], ["reference", "fresh", "reference", "fresh"])
        self.assertEqual([p["launch_seed"] for p in rep["processes"]], [1, 1, 2, 2])
        self.assertEqual(rep["processes"][2]["completed"], ["2:first", "2:second_in_process"])
        self.assertEqual(rep["seeds"]["2"]["processes"],
                         {"first": 3, "second_in_process": 3, "fresh_launch": 4})
        self.assertEqual(rep["args"]["launch_seeds"], {"1": 1, "2": 2})
        self.assertIsNone(rep["args"]["launch_seed"])
        self.assertTrue(rep["args"]["process_per_seed"])
        self.assertEqual(set(rep["aim_macro"]["per_seed"]), {"1", "2"})
        self.assertEqual(set(rep["aim_macro"]["per_seed"]["2"]), {"reference", "fresh_launch"})
        # process_1 and process_2 stay, summed over the reference and the fresh processes.
        ref = sum(p["aim_macro"]["aim_steps"] for p in rep["processes"] if p["role"] == "reference")
        self.assertEqual(rep["aim_macro"]["process_1"]["aim_steps"], ref)
        self.assertIn("process_2", rep["aim_macro"])
        for s in ("1", "2"):
            self.assertEqual(set(rep["seeds"][s]["comparisons"]), {"in_process", "fresh_launch"})
        self.assertEqual(rep["verdict"]["runs_completed"], 6)

    def test_forced_launch_seed(self) -> None:
        log: list[dict] = []
        rep = run_replay(recording_adapter(log), steps=10, seeds=[1, 2], config=INPROC_TARGET,
                         launch_seed=9, timeout_s=60)
        self.assertEqual([r["launch_seed"] for r in log], [9, 9, 9, 9])
        self.assertEqual(rep["args"]["launch_seed"], 9)

    def test_shared_process_keeps_old_layout(self) -> None:
        log: list[dict] = []
        rep = run_replay(recording_adapter(log), steps=40, seeds=[1, 2], config=INPROC_TARGET,
                         process_per_seed=False, timeout_s=60)
        self.assertEqual([r["resets"] for r in log], [[1, 1, 2, 2], [1, 2]])
        self.assertEqual([r["launch_seed"] for r in log], [1, 1])
        self.assertEqual(rep["process_layout"], "shared")
        self.assertEqual(rep["args"]["launch_seed"], 1)
        self.assertNotIn("per_seed", rep["aim_macro"])
        self.assertEqual(rep["seeds"]["2"]["processes"],
                         {"first": 1, "second_in_process": 1, "fresh_launch": 2})

    def test_carry_over_is_reported_per_comparison(self) -> None:
        """A game that keeps state from one episode to the next (the et_legacy case)."""

        class CarryOver(DummyAdapter):
            def launch(self, seed, config=None):
                self._episodes = 0
                super().launch(seed, config)

            def reset(self, seed):
                self._episodes += 1
                return self._tag(super().reset(seed))

            def step(self, action):
                obs, ev = super().step(action)
                return self._tag(obs), ev

            def _tag(self, obs):
                obs["self"]["hp"] = obs["self"]["hp"] - (self._episodes - 1)    # unchanged in a process's first episode
                return obs

        rep = run_replay(CarryOver, steps=30, seeds=[1, 2], config=INPROC_TARGET, timeout_s=60)
        for s in ("1", "2"):
            comps = rep["seeds"][s]["comparisons"]
            # Seed 2's first run is now a fresh process's first episode, like fresh_launch.
            self.assertTrue(comps["fresh_launch"]["identical"], (s, comps["fresh_launch"]))
            self.assertFalse(comps["in_process"]["identical"])
            self.assertEqual(comps["in_process"]["first_divergence_step"], 0)
            self.assertEqual(comps["in_process"]["diverging_fields"], ["self.hp"])
        old = run_replay(CarryOver, steps=30, seeds=[1, 2], config=INPROC_TARGET,
                         process_per_seed=False, timeout_s=60)
        # The old layout ran seed 2 as the third episode, so its fresh_launch diverged too.
        self.assertFalse(old["seeds"]["2"]["comparisons"]["fresh_launch"]["identical"])

    def test_failed_seed_does_not_stop_the_others(self) -> None:
        class FailsForSeed1(DummyAdapter):
            def launch(self, seed, config=None):
                if seed == 1:
                    raise RuntimeError("no server")
                super().launch(seed, config)

        rep = run_replay(FailsForSeed1, steps=20, seeds=[1, 2], config=INPROC_TARGET, timeout_s=60)
        self.assertEqual(rep["seeds"]["1"]["runs"], {})
        self.assertEqual(set(rep["seeds"]["2"]["runs"]), {"first", "second_in_process", "fresh_launch"})
        self.assertEqual(rep["verdict"]["deterministic_in_combat"], "not measured")
        self.assertTrue(any("seed 1" in e and "no server" in e for e in rep["errors"]), rep["errors"])


# ----------------------------------------------------------------- policy v5

def scripted_observations(n=120):
    """A fixed observation sequence that visits every v5 branch."""
    seq = []
    for t in range(n):
        if t < 20:                                   # exploring, moving
            seq.append(obs_at((t * 0.5, 0.0, 0.0)))
        elif t < 35:                                 # blocked against a wall
            seq.append(obs_at((10.0, 0.0, 0.0), pitch=20.0))
        elif t < 50:                                 # a far target
            seq.append(obs_at((10.0, 0.0, 0.0), actors=[foe((30.0, 0.0, 0.0))]))
        elif t < 65:                                 # a near target, dry magazine
            seq.append(obs_at((10.0, 0.0, 0.0), actors=[foe((13.0, 0.0, 0.0))], mag=0, reserve=None))
        elif t < 75:                                 # dead
            seq.append(obs_at((10.0, 0.0, 0.0), alive=False))
        else:                                        # a pickup nearby
            seq.append(obs_at((10.0 + (t - 75) * 0.5, 0.0, 0.0),
                              extra={"pickups": [{"id": "h", "pos": [11.0, 0.5, 0.0], "available": True}]}))
    return seq


class PolicyV5Tests(unittest.TestCase):
    def test_default_is_v5(self) -> None:
        self.assertEqual(DEFAULT_POLICY, "v5")
        self.assertIsInstance(make_policy("v5", 1), CombatPolicyV5)
        self.assertIsInstance(make_policy("v4", 1), CombatPolicy)
        with self.assertRaises(ValueError):
            make_policy("v6", 1)

    def test_same_seed_same_observations_same_actions(self) -> None:
        seq = scripted_observations()
        a = make_policy("v5", 7, caps())
        b = make_policy("v5", 7, caps())
        acts_a = [a(o) for o in seq]
        acts_b = [b(o) for o in seq]
        self.assertEqual(acts_a, acts_b)
        a.reset()                                    # reset restores the start state
        self.assertEqual([a(o) for o in seq], acts_a)
        c = make_policy("v5", 8, caps())
        self.assertNotEqual([c(o) for o in seq], acts_a)

    def test_seeded_unit_is_process_independent(self) -> None:
        code = "from ufa.replay import seeded_unit; print(repr(seeded_unit(5, 'burst_dir', 3)))"
        vals = set()
        for hashseed in ("1", "2"):
            env = dict(os.environ, PYTHONHASHSEED=hashseed)
            out = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env, capture_output=True,
                                 text=True, timeout=60, check=True)
            vals.add(float(out.stdout.strip()))
        self.assertEqual(vals, {seeded_unit(5, "burst_dir", 3)})
        self.assertTrue(0.0 <= seeded_unit(5, "x") < 1.0)

    def test_explores_without_a_target(self) -> None:
        pol = CombatPolicyV5(3, caps())
        acts = [pol(obs_at((t * 1.0, 0.0, 0.0))) for t in range(60)]
        self.assertTrue(all(a.move == MOVE_FORWARD and a.aim == 1 for a in acts))
        turns = [a.turn for a in acts]
        self.assertTrue(any(t in (TURN_LEFT_FAST, TURN_RIGHT_FAST) for t in turns))
        self.assertGreater(turns.count(TURN_NONE), 30)          # bursts, not a constant sweep
        self.assertTrue(all(a.jump == 0 for a in acts))         # never blocked

    def test_blocked_turns_and_jumps(self) -> None:
        pol = CombatPolicyV5(3, caps())
        acts = [pol(obs_at((5.0, 5.0, 0.0))) for _ in range(12)]
        first = next(i for i, a in enumerate(acts) if a.jump)
        self.assertEqual(first, 4)                              # after the 4 step window fills
        esc = acts[first]
        self.assertIn(esc.turn, (TURN_LEFT_FAST, TURN_RIGHT_FAST))
        self.assertEqual(acts[first + 1].turn, esc.turn)        # escape lasts at least 2 steps
        self.assertEqual(acts[first + 1].jump, 0)

    def test_units_per_m_scales_the_blocked_check(self) -> None:
        # 0.2 game units per step is 0.8 over 4 steps: blocked at 32 units per metre, not at 1.
        quake = CombatPolicyV5(3, caps(units_per_m=32.0))
        metric = CombatPolicyV5(3, caps(units_per_m=1.0))
        seq = [obs_at((t * 0.2, 0.0, 0.0)) for t in range(10)]
        self.assertTrue(any(quake(o).jump for o in seq))
        self.assertFalse(any(metric(o).jump for o in seq))

    def test_levels_the_view(self) -> None:
        pol = CombatPolicyV5(3, caps())
        self.assertEqual(pol(obs_at(pitch=25.0)).pitch, PITCH_DOWN)
        self.assertEqual(pol(obs_at((1.0, 0, 0), pitch=5.0)).pitch, PITCH_NONE)

    def test_target_far_approach_near_strafe(self) -> None:
        pol = CombatPolicyV5(3, caps())
        far = pol(obs_at(actors=[foe((20.0, 0.0, 0.0))]))
        self.assertEqual((far.move, far.turn, far.aim, far.fire), (MOVE_FORWARD, TURN_NONE, 1, 0))
        near = [pol(obs_at(actors=[foe((3.0, 0.0, 0.0))])) for _ in range(20)]
        self.assertTrue(all(a.move in (MOVE_LEFT, MOVE_RIGHT) and a.aim == 1 and a.fire == 0
                            and a.turn == TURN_NONE for a in near))
        # an occluded actor is not a target: explore instead
        hidden = pol(obs_at((50.0, 0, 0), actors=[foe((3.0, 0.0, 0.0), los=False)]))
        self.assertEqual(hidden.move, MOVE_FORWARD)

    def test_use_only_when_declared_and_near(self) -> None:
        extra = {"items": [{"id": 1, "type": "ammo", "pos": [1.0, 1.0, 0.0]}]}
        self.assertTrue(near_item(obs_at(extra=extra), 2.0))
        self.assertFalse(near_item(obs_at(extra={"pickups": [{"pos": [1.0, 1.0, 0.0], "available": False}]}), 2.0))
        self.assertFalse(near_item(obs_at(extra={"items": 7}), 2.0))       # Quake item bitmask: ignored
        self.assertFalse(near_item(obs_at(extra=extra), 1.0))
        with_use = CombatPolicyV5(3, caps(use=True))
        uses = [with_use(obs_at((t * 0.01, 0, 0), extra=extra)).use for t in range(6)]
        self.assertEqual(uses, [0, 1, 0, 1, 0, 1])
        without = CombatPolicyV5(3, caps(use=False))
        self.assertEqual([without(obs_at(extra=extra)).use for _ in range(6)], [0] * 6)

    def test_dead_clicks_jump_and_dry_switches(self) -> None:
        pol = CombatPolicyV5(3, caps())
        dead = [pol(obs_at(alive=False)) for _ in range(4)]
        self.assertEqual([a.jump for a in dead], [0, 1, 0, 1])
        self.assertTrue(all(a.aim == 0 and a.move == 0 for a in dead))
        pol = CombatPolicyV5(3, caps())
        dry = [pol(obs_at((t * 1.0, 0, 0), mag=0, reserve=None)) for t in range(16)]
        self.assertEqual([i + 1 for i, a in enumerate(dry) if a.next_weapon], [8, 16])
        pol = CombatPolicyV5(3, caps())
        self.assertEqual(pol(obs_at(mag=0, reserve=30)).reload, 1)


class ReplayPolicyTests(unittest.TestCase):
    def test_policy_version_labelled(self) -> None:
        for version in ("v4", "v5"):
            rep = run_replay(DummyAdapter, steps=120, seeds=[1, 2], config=INPROC_TARGET,
                             policy=version, timeout_s=60)
            self.assertEqual(rep["policy_version"], version)
            self.assertEqual(rep["args"]["policy"], version)
            self.assertIn(version, rep["policy"])
            self.assertIs(rep["verdict"]["deterministic_in_combat"], True, (version, rep["verdict"]))
        self.assertEqual(run_replay(DummyAdapter, steps=5, seeds=[1], config=INPROC_TARGET,
                                    timeout_s=60)["policy_version"], "v5")
        with self.assertRaises(ValueError):
            run_replay(DummyAdapter, steps=5, seeds=[1], config=INPROC_TARGET, policy="v9")

    def test_v5_deterministic_over_tcp(self) -> None:
        """Real separate game processes, so the fresh-process path is exercised end to end."""
        rep = run_replay(DummyAdapter, steps=60, seeds=[1, 2], config={"target": True}, timeout_s=120)
        self.assertEqual(len(rep["processes"]), 4, rep.get("errors"))
        self.assertIs(rep["verdict"]["deterministic"], True, rep["verdict"])


if __name__ == "__main__":
    unittest.main()
