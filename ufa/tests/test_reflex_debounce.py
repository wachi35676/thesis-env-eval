"""The one key debounce of R-1 (ufa/reflex/debounce.py, ufa/reflex/bodies.py). No game is started.

Proves (JUDGEMENT-2026-11-15.md 1.4): the same debounce object sits in front of every arm (coach,
random, network, mix, noise control); with it off the behaviour is byte identical to today; and
its numbers are D's (8 steps after a switch, 16 after a reload, none on a full magazine).
"""
from __future__ import annotations

import hashlib
import json
import random
import tempfile
import unittest
from pathlib import Path

import torch

from ufa.contract import Action
from ufa.reflex import r1_plan as P
from ufa.reflex.bodies import BODIES, DEBOUNCE_OFF_BODIES, Arm, make_arm
from ufa.reflex.debounce import DEBOUNCE, OFF, KeyDebounce
from ufa.reflex.standin import StandIn
from ufa.reflex.aim_v2 import make_layer


def standin_layer(seed: int = 1):
    layer = make_layer(StandIn(), {"humanlike_layer": "1.1"}, aim_seed=seed)
    layer.launch(seed)
    return layer


def tiny_ckpt(path: Path) -> Path:
    """A real track checkpoint of an untrained network, in the trainer's own format."""
    from ufa.reflex.track import HP, RECIPE_ID, SIZES, Net, initial_logit_bias
    net = Net(208, SIZES, initial_logit_bias())
    st = {k: v.clone() for k, v in net.state_dict().items()}
    torch.save({"seed": 1, "sizes": SIZES, "steps": 0, "updates": 0, "net": st, "opt": {}, "hist": [], "init": st,
                "recipe": RECIPE_ID, "hp": HP, "target_steps": 0, "next_episode": 0}, path)
    return path


class TestNumbers(unittest.TestCase):
    def test_switch_window(self):
        d = KeyDebounce(DEBOUNCE)
        passed = [d.filter(Action(next_weapon=1), {}).next_weapon for _ in range(20)]
        self.assertEqual(passed, [1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0])

    def test_reload_window_and_full_magazine(self):
        d = KeyDebounce(DEBOUNCE)
        out = [d.filter(Action(reload=1), {"self": {"weapon": "mg", "ammo_mag": None}}).reload for _ in range(40)]
        self.assertEqual([i for i, x in enumerate(out) if x], [0, 16, 32])
        d = KeyDebounce(DEBOUNCE)
        d.filter(Action(), {"self": {"weapon": "mg", "ammo_mag": 30}})
        self.assertEqual(d.filter(Action(reload=1), {"self": {"weapon": "mg", "ammo_mag": 30}}).reload, 0)
        self.assertEqual(d.counters["reload_full_suppressed"], 1)
        self.assertEqual(d.filter(Action(reload=1), {"self": {"weapon": "mg", "ammo_mag": 12}}).reload, 1)

    def test_other_fields_untouched(self):
        d = KeyDebounce(DEBOUNCE)
        rng = random.Random(3)
        for _ in range(500):
            a = Action.random(rng).replace(turn=0, pitch=0, look=(rng.uniform(-9, 9), rng.uniform(-9, 9)))
            b = d.filter(a, {"self": {"weapon": "mg", "ammo_mag": rng.randrange(30)}})
            for k in ("move", "turn", "pitch", "fire", "jump", "crouch", "use", "aim"):
                self.assertEqual(getattr(a, k), getattr(b, k))
            self.assertEqual(a.look, b.look)
            self.assertLessEqual(b.next_weapon, a.next_weapon)
            self.assertLessEqual(b.reload, a.reload)

    def test_off_is_the_identity(self):
        d = KeyDebounce(OFF)
        rng = random.Random(4)
        for _ in range(1000):
            a = Action.random(rng)
            self.assertIs(d.filter(a, {"self": {"ammo_mag": 5}}), a)
        self.assertEqual(d.counters["steps"], 0)


class TestSameObjectInEveryArm(unittest.TestCase):
    """Amended 2026-11-15 (review P1-4, coordinator ruling): the judgement's assignment. Every network
    body and the network half of the mix and the noise control carry the ONE object DEBOUNCE; the
    coach arms of the aim swap, random, holdaim and h8blind_raw run with none."""

    NETWORK = ("track_trained", "track_untrained", "track_rule_aim", "track_rule_aim_range", "track_rule_aim_open")

    def test_assignment_follows_the_judgement(self):
        layer = standin_layer()
        caps = layer.capabilities()
        with tempfile.TemporaryDirectory() as td:
            ck = tiny_ckpt(Path(td) / "resume.pt")
            arms = {n: make_arm(n, caps, 5, ckpt=ck if BODIES[n].needs_ckpt else None) for n in BODIES}
        for n, arm in arms.items():
            self.assertIsInstance(arm, Arm)
            self.assertIs(type(arm.debounce), KeyDebounce)
        for n in self.NETWORK + ("h8blind", "coach_helper_db", "coach_lead3_db"):
            self.assertIs(arms[n].debounce.spec, DEBOUNCE, msg=n)
        for n in ("coach_helper", "coach_lead3", "coach_lead_range", "random", "holdaim", "h8blind_raw"):
            self.assertIs(arms[n].debounce.spec, OFF, msg=n)
        # the mix and the noise control: no filter on the whole action, DEBOUNCE on the network half
        for n in ("mix", "noise_control"):
            self.assertIs(arms[n].debounce.spec, OFF)
            half = arms[n].policy.net
            self.assertIsInstance(half, Arm)
            self.assertIs(half.debounce.spec, DEBOUNCE)
            self.assertIs(half.policy.body.deb, half.debounce)
        # one object in M, in Z and in every network arm
        specs = {id(arms[n].debounce.spec) for n in self.NETWORK} | {id(arms[n].policy.net.debounce.spec)
                                                                     for n in ("mix", "noise_control")}
        self.assertEqual(specs, {id(DEBOUNCE)})
        for n in self.NETWORK:
            self.assertIs(arms[n].policy.body.deb, arms[n].debounce)

    def test_off_bodies_are_exactly_these(self):
        self.assertEqual(set(DEBOUNCE_OFF_BODIES),
                         {"coach_helper", "coach_lead3", "coach_lead_range", "random", "holdaim", "h8blind_raw"})
        for k in ("a", "b"):
            self.assertIs(BODIES[P.P1A[k]].debounce, OFF)              # coach_v2 as shipped (judgement)
        self.assertIs(BODIES[P.P1B["body"]].debounce, DEBOUNCE)
        self.assertIs(BODIES[P.P1B["reference"]].debounce, OFF)
        for c in [P.P2["a"], P.P2["b"]] + list(P.P2["c"]):
            self.assertIs(BODIES[c["a"]].debounce, DEBOUNCE)
        for c in list(P.P2["c"]):
            self.assertIs(BODIES[c["b"]].debounce, DEBOUNCE)          # (c) compares like with like


class TestOffIsByteIdentical(unittest.TestCase):
    def _trace(self, policy_factory, steps: int = 600) -> str:
        layer = standin_layer(9)
        caps = layer.capabilities()
        pol = policy_factory(caps)
        pol.reset(90)
        obs = layer.reset(90)
        out = [json.dumps(obs, sort_keys=True)]
        for _ in range(steps):
            obs, ev = layer.step(pol(obs))
            out.append(json.dumps(obs, sort_keys=True, default=str))
            out.append(json.dumps(layer.last_applied.to_dict(), sort_keys=True))
        return hashlib.sha256("\n".join(out).encode()).hexdigest()

    def test_random_and_coach(self):
        from ufa.coach.coach import RandomBody
        from ufa.coach.coach_v2 import GenericCoachV2
        from ufa.reflex.bodies import H8Blind
        self.assertEqual(self._trace(lambda c: RandomBody(c, seed=5)), self._trace(lambda c: make_arm("random", c, 5)))
        self.assertEqual(self._trace(lambda c: GenericCoachV2(c, seed=5)),
                         self._trace(lambda c: make_arm("coach_helper", c, 5)))
        raw = self._trace(lambda c: H8Blind())
        self.assertEqual(raw, self._trace(lambda c: make_arm("h8blind", c, 5, spec_override=OFF)))
        self.assertEqual(raw, self._trace(lambda c: make_arm("h8blind_raw", c, 5)))
        self.assertNotEqual(raw, self._trace(lambda c: make_arm("h8blind", c, 5)))


class TestRecordedActionIsAfterTheDebounce(unittest.TestCase):
    """Audit C2: each stream row stores the action as APPLIED, after the debounce and the aim macro."""

    def test_stream_action_equals_what_the_adapter_received(self):
        import gzip
        from ufa.reflex import r1 as R
        received = []
        layer = make_layer(StandIn(), {"humanlike_layer": "1.1", "aim_helper": "2.0"}, aim_seed=4)
        layer.launch(4)
        inner_step = layer.inner.step

        def spy(a):
            received.append(a.to_dict())
            return inner_step(a)
        layer.inner.step = spy

        class Press:
            def reset(self, seed):
                self.t = 0

            def __call__(self, obs):
                self.t += 1
                return Action(next_weapon=1, aim=1 if self.t % 2 else 0)
        arm = Arm("press", Press(), DEBOUNCE, "2.0")
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "s.jsonl.gz"
            R.play_episode(layer, arm, "_r1_standin", "u", 1, 0, 11, 120, sp, "test")
            with gzip.open(sp, "rt", encoding="utf-8") as fh:
                rows = [json.loads(x) for x in fh][2:]
        stored = [r["action"] for r in rows]
        self.assertEqual(stored, received)
        self.assertLess(sum(a["next_weapon"] for a in stored), 120 // 8 + 2)   # the debounce acted before storing
        self.assertTrue(all(not a.get("aim") for a in stored))                # the macro resolved before storing
        self.assertTrue(any(a.get("look") is not None for a in stored))


class TestEffectOnTheStandIn(unittest.TestCase):
    def test_debounce_lets_more_shots_leave(self):
        from ufa.reflex.measure import own_events
        res = {}
        for name in ("h8blind", "h8blind_raw"):
            layer = standin_layer(2)
            arm = make_arm(name, layer.capabilities(), 2)
            arm.reset(20)
            obs = layer.reset(20)
            shots = 0
            for _ in range(3000):
                obs, ev = layer.step(arm(obs))
                shots += sum(1 for e in own_events(ev) if e.get("type") == "weapon_fired")
            res[name] = shots
        self.assertGreater(res["h8blind"], 3 * res["h8blind_raw"])


if __name__ == "__main__":
    unittest.main()
