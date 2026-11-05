"""Every shared gate: one synthetic stream that satisfies it and one that narrowly fails
it (Stage 3 PROTOCOL 1.4). Every shared oracle: one stream with the symptom, one
without. Run: python -m unittest discover -s ufa -t . -p "test_*.py"
"""
from __future__ import annotations

import unittest

from ufa.bugs.gates import chain_parts, evaluate_gate, register_gate
from ufa.bugs.oracles import evaluate_oracle, register_oracle, Firing
from ufa.bugs.params import Params, ParamError
from ufa.bugs.stream import AGENT
from ufa.bugs.tests.helpers import SB, bot, ev, toy_params

P = Params(toy_params())


def G(spec, sb, params=P):
    return evaluate_gate(spec, sb.stream(), params)


def O(spec, sb, params=P):
    return evaluate_oracle(spec, sb.stream(), params)


class TestDMG(unittest.TestCase):
    def test_gate_pass_and_fail(self):
        ok = SB().step(events=[ev("damage_dealt", "self", 1, 10.0)])
        self.assertEqual(G({"type": "DMG"}, ok), [1])
        dead = SB().step(actors=[bot(alive=False)]).step(events=[ev("damage_dealt", "self", 1, 10.0)])
        self.assertEqual(G({"type": "DMG"}, dead), [])
        self.assertEqual(G({"type": "DMG", "min_dist": 20.0}, ok), [])        # bot at 10
        self.assertEqual(G({"type": "DMG", "min_dist": 9.0}, ok), [1])

    def test_gate_min_count_and_window(self):
        sb = SB().step(events=[ev("damage_dealt", "self", 1, 10.0)]).step(n=10) \
            .step(events=[ev("damage_dealt", "self", 1, 10.0)])
        self.assertEqual(G({"type": "DMG", "min_count": 2}, sb), [12])
        self.assertEqual(G({"type": "DMG", "min_count": 2, "window_s": 1.0}, sb), [])

    def test_oracle(self):
        bad = SB().step(events=[ev("damage_dealt", "self", 1, 20.0)])
        f = O({"type": "DMG"}, bad)
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0].body, AGENT)
        self.assertEqual(f[0].detail["expected"], [10.0])
        self.assertEqual(O({"type": "DMG"}, SB().step(events=[ev("damage_dealt", "self", 1, 10.0)])), [])
        clip = SB().step(actors=[bot(hp=10.0)]).step(events=[ev("damage_dealt", "self", 1, 20.0)])
        self.assertEqual(O({"type": "DMG"}, clip), [])                       # overkill excluded
        bot_shot = SB().step(events=[ev("damage_dealt", 7, 1, 20.0)])
        self.assertEqual(O({"type": "DMG"}, bot_shot), [])                   # weapon unknown: skipped

    def test_oracle_hp_drop(self):
        sb = SB().step(actors=[bot(hp=30.0)]).step(actors=[bot(hp=30.0)],
                                                     events=[ev("damage_dealt", "self", 1, 10.0)])
        f = O({"type": "DMG", "checks": ["hp_drop_vs_amount"]}, sb)
        self.assertEqual([x.check for x in f], ["hp_drop_vs_amount"])
        sb2 = SB().step(actors=[bot(hp=30.0)]).step(actors=[bot(hp=20.0)],
                                                      events=[ev("damage_dealt", "self", 1, 10.0)])
        self.assertEqual(O({"type": "DMG", "checks": ["hp_drop_vs_amount"]}, sb2), [])


class TestKIL(unittest.TestCase):
    def test_gate(self):
        self.assertEqual(G({"type": "KIL"}, SB().step(events=[ev("kill", "self", 1)])), [1])
        self.assertEqual(G({"type": "KIL"}, SB().step(events=[ev("kill", 2, 1)])), [])

    def test_oracle(self):
        unscored = SB().step(events=[ev("kill", "self", 1)], extra={"score": {"self": 0, "kills": 1, "teams": None}})
        f = O({"type": "KIL"}, unscored)
        self.assertEqual([x.check for x in f], ["kill_credit"])
        scored = SB().step(events=[ev("kill", "self", 1)], extra={"score": {"self": 1, "kills": 1, "teams": None}})
        self.assertEqual(O({"type": "KIL"}, scored), [])
        confound = SB().step(events=[ev("kill", "self", 1), ev("death", 1, "self")],
                             extra={"score": {"self": 0, "kills": 1, "teams": None}})
        self.assertEqual(O({"type": "KIL"}, confound), [])

    def test_lag(self):
        late = SB().step(events=[ev("kill", "self", 1)]).step(extra={"score": {"self": 1, "kills": 1, "teams": None}})
        self.assertEqual(len(O({"type": "KIL"}, late)), 1)
        self.assertEqual(O({"type": "KIL", "event_lag_steps": 1}, late), [])

    def test_needs_per_kill(self):
        with self.assertRaises(ParamError):
            O({"type": "KIL"}, SB().step(events=[ev("kill", "self", 1)]), Params({}))


class TestFIR(unittest.TestCase):
    def test_gate(self):
        sb = SB().step(action={"fire": 1}, n=3)
        self.assertEqual(G({"type": "FIR", "k": 3}, sb), [3])
        self.assertEqual(G({"type": "FIR", "k": 4}, sb), [])
        nolos = SB().step(actors=[bot(los=False)]).step(action={"fire": 1}, n=3)
        self.assertEqual(G({"type": "FIR", "k": 3}, nolos), [])

    def test_oracle_slow_and_fast(self):
        jam = SB().step(action={"fire": 1}, n=4)                                 # no shot for 0.53 s
        self.assertEqual([f.check for f in O({"type": "FIR"}, jam)], ["refire_slow"])
        fast = SB()
        for _ in range(3):
            fast.step(action={"fire": 1}, events=[ev("weapon_fired", "self", amount=1)])
        self.assertIn("refire_fast", [f.check for f in O({"type": "FIR"}, fast)])
        ok = SB()
        for _ in range(3):
            ok.step(action={"fire": 1}, events=[ev("weapon_fired", "self", amount=1)])
            ok.step(action={"fire": 1})
        self.assertEqual(O({"type": "FIR"}, ok), [])


class TestAMM(unittest.TestCase):
    def empty_then_reload(self, reserve=15, refill=True):
        sb = SB(ammo_mag=1, ammo_reserve=reserve)
        sb.step(ammo_mag=0, events=[ev("weapon_fired", "self", amount=1)], action={"fire": 1})
        sb.step(action={"reload": 1}, extra={"reload_active": True})
        sb.step(n=2)
        if refill:
            sb.step(ammo_mag=5, ammo_reserve=reserve - 5, extra={"reload_active": False})
        else:
            sb.step(n=4)
        return sb

    def test_gate(self):
        self.assertEqual(G({"type": "AMM"}, self.empty_then_reload()), [2])
        self.assertEqual(G({"type": "AMM"}, self.empty_then_reload(reserve=0)), [])

    def test_oracle_reload_stuck(self):
        f = O({"type": "AMM"}, self.empty_then_reload(refill=False))
        self.assertEqual([x.check for x in f], ["reload_stuck"])
        self.assertEqual(O({"type": "AMM"}, self.empty_then_reload()), [])

    def test_oracle_empty_shot_negative_over(self):
        sb = SB(ammo_mag=0).step(ammo_mag=0, events=[ev("weapon_fired", "self", amount=1)], action={"fire": 1})
        self.assertEqual([x.check for x in O({"type": "AMM"}, sb)], ["empty_shot"])
        self.assertEqual([x.check for x in O({"type": "AMM"}, SB().step(ammo_mag=-1))], ["negative"])
        self.assertEqual([x.check for x in O({"type": "AMM"}, SB().step(ammo_mag=6))], ["over_capacity"])


class TestWSW(unittest.TestCase):
    def test_gate_and_oracle(self):
        sb = SB().step(action={"next_weapon": 1}).step(weapon="pistol") \
            .step(events=[ev("weapon_fired", "self", amount=1, detail={"weapon": "rifle"})])
        self.assertEqual(G({"type": "WSW"}, sb), [3])
        self.assertEqual([f.check for f in O({"type": "WSW"}, sb)], ["fired_not_selected"])
        nopress = SB().step().step(weapon="pistol").step(events=[ev("weapon_fired", "self", amount=1)])
        self.assertEqual(G({"type": "WSW"}, nopress), [])
        good = SB().step(weapon="pistol", events=[ev("weapon_fired", "self", detail={"weapon": "pistol"})])
        self.assertEqual(O({"type": "WSW"}, good), [])


def items(avail: bool, pos=(6.0, 0.0, 0.0)):
    return {"items": [{"id": "h1", "kind": "health", "pos": list(pos), "available": avail}]}


class TestPKR(unittest.TestCase):
    def take(self, back_after: int | None, stay=True):
        sb = SB(pos=[6.0, 0.0, 0.0])
        sb.recs[0]["obs"]["extra"].update(items(True))
        sb.step(extra=items(False), events=[ev("pickup", "self", "h1", detail={"kind": "health"})])
        n = 0
        while n < 30:
            n += 1
            back = back_after is not None and n >= back_after
            sb.step(extra=items(back), pos=[6.0, 0.0, 0.0] if stay else [50.0, 0.0, 0.0])
        return sb

    def test_gate(self):
        g = G({"type": "PKR", "reach": 1.5}, self.take(None))
        self.assertEqual(g[:1], [24])                         # 3 s / 0.1333 s, first step at or past
        self.assertEqual(G({"type": "PKR", "reach": 1.5}, self.take(None, stay=False)), [])

    def test_oracle(self):
        f = O({"type": "PKR", "reach": 1.5}, self.take(None))
        self.assertEqual([(x.check, x.body, x.step) for x in f], [("not_respawned", AGENT, 24)])
        self.assertEqual(O({"type": "PKR", "reach": 1.5}, self.take(20)), [])

    def test_retake_inside_one_step_is_a_respawn(self):
        sb = SB(pos=[6.0, 0.0, 0.0])
        sb.recs[0]["obs"]["extra"].update(items(True))
        sb.step(extra=items(False), events=[ev("pickup", "self", "h1", detail={"kind": "health"})])
        for n in range(1, 60):
            evs = [ev("pickup", "self", "h1", detail={"kind": "health"})] if n == 23 else []
            sb.step(extra=items(False), events=evs)
        f = O({"type": "PKR", "reach": 1.5}, sb)
        self.assertEqual([x.step for x in f], [47])          # only the second take, never seen back


class TestLAT(unittest.TestCase):
    def test_armor(self):
        sb = SB().step(armor=20.0).step(hp=97.0, armor=20.0, events=[ev("damage_taken", 1, "self", 5.0)])
        self.assertEqual(G({"type": "LAT"}, sb), [2])
        self.assertEqual([f.check for f in O({"type": "LAT"}, sb)], ["armor_not_absorbed"])
        ok = SB().step(armor=20.0).step(hp=97.0, armor=18.0, events=[ev("damage_taken", 1, "self", 5.0)])
        self.assertEqual(O({"type": "LAT"}, ok), [])
        no_gain = SB(armor=20.0).step(hp=97.0, armor=18.0, events=[ev("damage_taken", 1, "self", 5.0)])
        self.assertEqual(G({"type": "LAT"}, no_gain), [])

    def test_effect_duration(self):
        params = Params({**toy_params(), "items": {"quad": {"duration_s": 1.0}}})
        spec = {"mode": "effect_duration", "kinds": ["quad"],
                "effect": {"path": "extra.quad", "op": ">", "value": 0}}
        sb = SB().step(events=[ev("pickup", "self", "q", detail={"kind": "quad"})], extra={"quad": 1})
        sb.step(n=12)
        self.assertEqual(G({"type": "LAT", **spec}, sb, params), [9])
        self.assertEqual([f.check for f in O({"type": "LAT", **spec}, sb, params)], ["effect_not_expired"])
        ok = SB().step(events=[ev("pickup", "self", "q", detail={"kind": "quad"})], extra={"quad": 1})
        ok.step(n=7).step(extra={"quad": 0}, n=5)
        self.assertEqual(O({"type": "LAT", **spec}, ok, params), [])


class TestSTK(unittest.TestCase):
    def test_gate_and_oracle(self):
        params = Params({**toy_params(), "streak": {"k": 2, "award": 5}})
        sc = lambda v: {"score": {"self": v, "kills": None, "teams": None}}
        sb = SB().step(events=[ev("kill", "self", 1)], extra=sc(1)).step(events=[ev("kill", "self", 1)], extra=sc(2))
        self.assertEqual(G({"type": "STK"}, sb, params), [2])
        self.assertEqual([f.check for f in O({"type": "STK"}, sb, params)], ["streak_award"])
        ok = SB().step(events=[ev("kill", "self", 1)], extra=sc(1)).step(events=[ev("kill", "self", 1)], extra=sc(7))
        self.assertEqual(O({"type": "STK"}, ok, params), [])
        died = SB().step(events=[ev("kill", "self", 1)]).step(alive=False).step(alive=True) \
            .step(events=[ev("kill", "self", 1)])
        self.assertEqual(G({"type": "STK"}, died, params), [])


class TestOBJ(unittest.TestCase):
    def ph(self, i, name="live"):
        return {"phase": {"name": name, "index": i}}

    def test_gate(self):
        sb = SB().step(events=[ev("objective", "self", detail={"kind": "wave_cleared"})])
        self.assertEqual(G({"type": "OBJ", "kinds": ["wave_cleared"]}, sb), [1])
        self.assertEqual(G({"type": "OBJ", "kinds": ["flag"]}, sb), [])
        self.assertEqual(G({"type": "OBJ"}, SB().step(events=[ev("objective", 3, detail={"kind": "x"})])), [])

    def test_oracle(self):
        skip = SB().step(extra=self.ph(3), events=[ev("objective", "self", detail={"kind": "x"})])
        f = O({"type": "OBJ"}, skip)
        self.assertEqual([(x.check, x.body) for x in f], [("phase_skip", AGENT)])
        rep = SB().step(extra=self.ph(2)).step(extra=self.ph(1))
        self.assertEqual([x.check for x in O({"type": "OBJ"}, rep)], ["phase_repeat"])
        stall = SB().step(events=[ev("objective", "self", detail={"kind": "wave_cleared"})]).step(n=4)
        self.assertEqual([(x.check, x.body) for x in O({"type": "OBJ"}, stall)], [("phase_stall", AGENT)])
        ok = SB().step(events=[ev("objective", "self", detail={"kind": "wave_cleared"})]).step(extra=self.ph(2))
        self.assertEqual(O({"type": "OBJ"}, ok), [])


class TestSPW(unittest.TestCase):
    def test_gate_and_oracle(self):
        bad = SB().step(alive=False, hp=0.0).step(alive=True, hp=50.0)
        self.assertEqual(G({"type": "SPW"}, bad), [2])
        self.assertEqual([f.check for f in O({"type": "SPW"}, bad)], ["spawn_hp"])
        ok = SB().step(alive=False, hp=0.0).step(alive=True, hp=100.0)
        self.assertEqual(O({"type": "SPW"}, ok), [])
        self.assertEqual(G({"type": "SPW"}, SB().step(n=3)), [])
        self.assertEqual(G({"type": "SPW", "include_initial": True}, SB().step()), [0])


class TestCOLHAZ(unittest.TestCase):
    def test_col(self):
        params = Params({**toy_params(), "bounds": {"min": [-20, -20, -5], "max": [20, 20, 10], "floor_z": -1},
                         "max_speed": 5.0})
        sb = SB().step(pos=[0.5, 0.0, 0.0]).step(pos=[30.0, 0.0, 0.0])
        self.assertEqual(G({"type": "COL"}, sb, params), [1])
        checks = sorted(f.check for f in O({"type": "COL"}, sb, params))
        self.assertEqual(checks, ["out_of_bounds", "over_speed"])
        ok = SB().step(pos=[0.5, 0.0, 0.0]).step(pos=[1.0, 0.0, 0.0])
        self.assertEqual(O({"type": "COL"}, ok, params), [])
        self.assertEqual(G({"type": "COL"}, SB().step(n=2), params), [])

    def test_haz(self):
        loss = SB().step(hp=99.0)
        self.assertEqual([f.check for f in O({"type": "HAZ"}, loss)], ["unexplained_loss"])
        hit = SB().step(hp=95.0, events=[ev("damage_taken", 1, "self", 5.0)])
        self.assertEqual(O({"type": "HAZ"}, hit), [])
        regen = Params({**toy_params(), "regen": {"per_s": 10.0}})
        self.assertEqual(O({"type": "HAZ"}, SB(hp=50.0).step(hp=51.0), regen), [])
        self.assertEqual(len(O({"type": "HAZ"}, SB(hp=50.0).step(hp=53.0), regen)), 1)
        self.assertEqual(G({"type": "HAZ"}, SB()), [0])


class TestCombinators(unittest.TestCase):
    def test_chain_order_and_parts(self):
        spec = {"type": "chain", "links": [{"type": "OBJ"}, {"type": "KIL"}]}
        good = SB().step(events=[ev("objective", "self")]).step(events=[ev("kill", "self", 1)])
        self.assertEqual(G(spec, good), [2])
        wrong = SB().step(events=[ev("kill", "self", 1)]).step(events=[ev("objective", "self")])
        self.assertEqual(G(spec, wrong), [])
        same = SB().step(events=[ev("objective", "self"), ev("kill", "self", 1)])
        self.assertEqual(G(spec, same), [1])
        self.assertEqual(G({**spec, "strict": True}, same), [])
        pre, rl = chain_parts(spec)
        self.assertEqual(pre, {"type": "OBJ"})
        self.assertEqual(rl, {"type": "KIL"})
        pre3, _ = chain_parts({"type": "chain", "same_life": True,
                               "links": [{"type": "OBJ"}, {"type": "SPW"}, {"type": "KIL"}]})
        self.assertEqual(pre3["type"], "chain")
        self.assertEqual(len(pre3["links"]), 2)
        self.assertTrue(pre3["same_life"])

    def test_chain_same_life(self):
        spec = {"type": "chain", "same_life": True, "links": [{"type": "OBJ"}, {"type": "KIL"}]}
        sb = SB().step(events=[ev("objective", "self")]).step(alive=False).step(alive=True) \
            .step(events=[ev("kill", "self", 1)])
        self.assertEqual(G(spec, sb), [])

    def test_custom_registration(self):
        register_gate("TEST_custom_gate", lambda s, P, cfg: [len(s) - 1], replace=True)
        register_oracle("TEST_custom_oracle",
                        lambda s, P, cfg: [Firing(1, s.time(1), "self", "custom")], replace=True)
        sb = SB().step(n=2)
        self.assertEqual(G({"type": "TEST_custom_gate"}, sb), [2])
        self.assertEqual(O({"type": "TEST_custom_oracle"}, sb)[0].check, "custom")
        with self.assertRaises(ValueError):
            register_gate("TEST_custom_gate", lambda s, P, cfg: [])
        with self.assertRaises(KeyError):
            G({"type": "no_such_gate"}, sb)


class TestParams(unittest.TestCase):
    def test_sources_and_unwrap(self):
        self.assertEqual(P.weapon("rifle")["damage"], 10)
        src = P.sources()
        self.assertEqual(src["weapons.rifle.damage"], "rules.py WEAPONS")
        self.assertEqual(src["weapons"], "rules.py WEAPONS")
        with self.assertRaises(ParamError):
            Params({}).need("score.per_kill")


if __name__ == "__main__":
    unittest.main()
