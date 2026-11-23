"""Contract 1.4 (ufa/contract_1_4.py and its runtime), plan tests (a) to (e), (g), the pin check, and
the group-off inertness of the three pilot adapters. No game is launched here.

Run: python -m unittest ufa.tests.test_contract_1_4
"""
from __future__ import annotations

import ast
import copy
import json
import random
import subprocess
import unittest
from pathlib import Path
from typing import Any

from ufa.adapter_fixes import DEFAULT_GROUPS, FIXES_VERSION, GROUPS, enabled_groups
from ufa.base import validate_capabilities
from ufa.contract import ACTION_FIELDS, N_ACTIONS, Action, empty_obs, make_event, validate_obs
from ufa.contract_1_4 import (ACTION_FIELDS_1_4, CLAIMS_1_4, N_ACTIONS_1_4, Action14, EpisodeValidator14,
                              claimed_1_4, decode_1_4, encode_1_4, mark_caps_1_4, new_event, split_1_4,
                              strip_1_4, validate_capabilities_1_4, validate_extra_1_4, validate_obs_1_4,
                              validate_outcome, zoom_fov_check)
from ufa.contract_1_4_runtime import C14Adapter, innermost, supported_1_4, take_buttons

REPO = Path(__file__).resolve().parents[2]
#: The commit this branch starts from (master on 2026-11-17).
BASE = "38218335"


def _caps13() -> dict[str, Any]:
    from ufa.base import make_capabilities
    return make_capabilities(tier="T1", engine="x", actions=["move", "turn", "fire"],
                             obs={"self.pos": "authoritative", "self.fov_deg": "authoritative"},
                             speed="lockstep", determinism="expected", headless=True,
                             fov_deg=True, los=True)


def _caps14(zoom: bool = False, drop: bool = False, claims: tuple[str, ...] = CLAIMS_1_4) -> dict[str, Any]:
    c = _caps13()
    cl = {k: "test source" for k in claims}
    if "extra.items.dropped_by" in cl:
        c["obs"]["extra.items"] = "authoritative"
    return mark_caps_1_4(c, claims=cl, zoom=zoom, drop=drop, zoom_fov_live="test" if zoom else None)


def _obs14(done: bool = False, outcome: Any = None) -> dict[str, Any]:
    o = empty_obs()
    o["actors"] = [{"id": 7, "kind": "bot", "pos": [1.0, 2.0, 0.0], "alive": True, "team": "T",
                    "hp": 100.0, "hostile": True, "los": True}]
    o["episode"] = {"done": done, "reason": "x" if done else None, "outcome": outcome}
    o["extra"] = {
        "items": [{"id": 1, "kind": "ak", "pos": [0.0, 0.0, 0.0], "available": True, "dropped_by": 7},
                  {"id": 2, "kind": "medkit", "pos": [1.0, 0.0, 0.0], "available": None, "dropped_by": None}],
        "zone": {"inside": [{"id": "site_A", "kind": "objective", "name": "A"}],
                 "regions": [{"id": "site_A", "kind": "objective", "shape": "box", "center": None,
                              "radius": None, "min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0], "state": None,
                              "damage_per_s": None}]},
        "move_state": {"on_ground": True, "wall_contact": None, "on_ladder": False},
        "objective": [{"id": "bomb", "kind": "bomb", "progress": 0.5, "timer_s": 12.0, "owner": "self",
                       "state": "planted"}],
        "streak": {"life_kills": 2, "death_streak": None, "announced": ["double"]},
    }
    o["events"] = [new_event("pickup", 0, source="self", detail={"via": "buy", "item": "kevlar", "price": 650})]
    return o


# ======================================================================= (a) validation
class Validation(unittest.TestCase):
    def test_good_obs_passes(self):
        self.assertEqual(validate_obs_1_4(_obs14(), _caps14(), {7}), [])
        self.assertEqual(validate_obs_1_4(_obs14(True, "won"), _caps14(), {7}), [])

    def test_bad_shapes_rejected(self):
        bad = {
            "zone kind": lambda o: o["extra"]["zone"]["inside"][0].update(kind="room"),
            "zone dup": lambda o: o["extra"]["zone"]["inside"].append({"id": "site_A", "kind": "buy", "name": None}),
            "zone missing regions": lambda o: o["extra"]["zone"].pop("regions"),
            "zone center": lambda o: o["extra"]["zone"]["regions"][0].update(center=[1, 2]),
            "zone shape": lambda o: o["extra"]["zone"]["regions"][0].update(shape="blob"),
            "move missing": lambda o: o["extra"]["move_state"].pop("on_ladder"),
            "move type": lambda o: o["extra"]["move_state"].update(on_ground=1),
            "obj progress": lambda o: o["extra"]["objective"][0].update(progress=1.5),
            "obj kind": lambda o: o["extra"]["objective"][0].update(kind="cake"),
            "obj dup": lambda o: o["extra"]["objective"].append(dict(o["extra"]["objective"][0])),
            "obj not list": lambda o: o["extra"].update(objective={}),
            "streak neg": lambda o: o["extra"]["streak"].update(life_kills=-1),
            "streak announced": lambda o: o["extra"]["streak"].update(announced="x"),
            "streak missing": lambda o: o["extra"]["streak"].pop("death_streak"),
            "buy price": lambda o: o["events"][0]["detail"].update(price="650"),
            "buy item": lambda o: o["events"][0]["detail"].update(item=None),
            "buy type": lambda o: o["events"][0].update(type="hit"),
            "dropped_by unseen": lambda o: o["extra"]["items"][0].update(dropped_by=99),
            "dropped_by missing": lambda o: o["extra"]["items"][1].pop("dropped_by"),
            "claimed key missing": lambda o: o["extra"].pop("streak"),
        }
        for name, f in bad.items():
            o = _obs14()
            f(o)
            self.assertNotEqual(validate_obs_1_4(o, _caps14(), {7}), [], name)

    def test_outcome_rules(self):
        self.assertNotEqual(validate_outcome(_obs14(True, None)), [])            # done needs a value
        self.assertNotEqual(validate_outcome(_obs14(True, "draw")), [])          # closed set
        self.assertNotEqual(validate_outcome(_obs14(False, "won")), [])          # null while running
        self.assertEqual(validate_outcome(_obs14(True, "unknown")), [])
        o = _obs14()
        o["episode"].pop("outcome")
        self.assertNotEqual(validate_obs_1_4(o, _caps14(), {7}), [])

    def test_unclaimed_keys_not_required(self):
        caps = _caps14(claims=("extra.move_state", "extra.items.dropped_by", "events.pickup.via_buy",
                               "episode.outcome"))
        o = _obs14()
        for k in ("zone", "objective", "streak"):
            o["extra"].pop(k)
        self.assertEqual(validate_obs_1_4(o, caps, {7}), [])

    def test_unclaimed_1_4_key_in_a_1_4_record_is_a_problem(self):
        # review P2: an unclaimed 1.4 key would pass stripping into the policy's 1.3 observation
        caps = _caps14(claims=("extra.move_state",))
        o = _obs14()
        p = validate_obs_1_4(o, caps, {7})
        for k in ("extra.zone", "extra.objective", "extra.streak", "episode.outcome", "dropped_by"):
            self.assertTrue(any(k in x for x in p), k)
        o13 = _obs14()
        o13["extra"]["zone"] = "an adapter's own meaning"      # a 1.3 record: its own name, no problem
        o13["episode"].pop("outcome")
        self.assertEqual([x for x in validate_obs(o13) if "zone" in x], [])

    def test_episode_validator_tracks_outcome_step(self):
        v = EpisodeValidator14(_caps14())
        v(_obs14())
        v(_obs14())
        v(_obs14(True, "lost"))
        self.assertEqual((v.outcome, v.outcome_step, v.problems), ("lost", 2, []))

    def test_validate_extra_unknown_key(self):
        self.assertNotEqual(validate_extra_1_4(_obs14(), ["weather"]), [])


# ======================================================================= (b) index stability
class Indices(unittest.TestCase):
    def test_sizes_and_order(self):
        self.assertEqual(N_ACTIONS_1_4, 38400)
        self.assertEqual(list(ACTION_FIELDS_1_4)[:2], ["zoom", "drop"])
        self.assertEqual(list(ACTION_FIELDS_1_4)[2:], list(ACTION_FIELDS))
        self.assertEqual(N_ACTIONS, 9600)

    def test_every_1_3_index_means_the_same(self):
        for i in range(N_ACTIONS):
            a = decode_1_4(i)
            self.assertEqual((a.zoom, a.drop), (0, 0))
            self.assertEqual(a.to_action_1_3(), Action.decode(i))
            self.assertEqual(Action14.from_action_1_3(Action.decode(i)).encode(), i)

    def test_encode_inverts_decode_over_all(self):
        for i in range(N_ACTIONS_1_4):
            a = decode_1_4(i)
            self.assertEqual(a.encode(), i)
            z, d, lo = split_1_4(i)
            self.assertEqual((a.zoom, a.drop, a.to_action_1_3().encode()), (z, d, lo))
            self.assertEqual(encode_1_4(lo, z, d), i)

    def test_out_of_range(self):
        for bad in (-1, N_ACTIONS_1_4):
            with self.assertRaises(ValueError):
                decode_1_4(bad)
        with self.assertRaises(ValueError):
            Action14(zoom=2)
        with self.assertRaises(ValueError):
            Action14(move=5)


# ======================================================================= (c) hook shape
class HookShape(unittest.TestCase):
    def test_to_dict_equals_1_3_dict_at_zero(self):
        rng = random.Random(5)
        for _ in range(3000):
            a = Action.random(rng)
            if rng.random() < 0.3:
                a = a.replace(turn=0, pitch=0, look=(rng.uniform(-30, 30), rng.uniform(-9, 9)))
            self.assertEqual(Action14.from_action_1_3(a).to_dict(), a.to_dict())
        self.assertEqual(Action14(zoom=1, drop=1).to_dict()["zoom"], 1)
        self.assertNotIn("drop", Action14(zoom=1).to_dict())

    def test_from_dict_round_trip(self):
        a = Action14(move=1, fire=1, zoom=1, drop=0)
        self.assertEqual(Action14.from_dict(a.to_dict()), a)
        with self.assertRaises(ValueError):
            Action14.from_dict({"sprint": 1})
        with self.assertRaises(ValueError):            # the 1.3 type still refuses the new keys
            Action.from_dict({"zoom": 1})


# ======================================================================= (d) offline no-op proof
def _stream13(n: int = 60, seed: int = 3) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    out = []
    for t in range(n):
        o = empty_obs()
        o["tick"] = t
        o["self"].update(pos=[rng.uniform(-9, 9), rng.uniform(-9, 9), 0.0], yaw_deg=rng.uniform(-179, 179),
                         hp=rng.uniform(1, 100), fov_deg=90.0, crouched=False, vel=[0.0, 0.0, 0.0])
        o["actors"] = [{"id": j, "kind": "bot", "team": "T", "pos": [rng.uniform(-20, 20), rng.uniform(-20, 20), 0.0],
                        "alive": True, "hp": 100.0, "hostile": True, "los": rng.random() < 0.5} for j in range(3)]
        o["events"] = [make_event("pickup", t, "self", 1, 25.0, {"kind": "health"})] if t % 7 == 0 else []
        o["extra"] = {"items": [{"id": 1, "kind": "hp", "pos": [0.0, 0.0, 0.0], "available": True}],
                      "phase": {"name": "live", "index": 1}}
        out.append(o)
    return out


def _add14(o: dict[str, Any]) -> dict[str, Any]:
    f = copy.deepcopy(o)
    f["extra"]["move_state"] = {"on_ground": True, "wall_contact": False, "on_ladder": None}
    f["extra"]["zone"] = {"inside": [], "regions": None}
    f["extra"]["objective"] = [{"id": "clock", "kind": "match_clock", "progress": None, "timer_s": 9.0,
                                "owner": None, "state": "live"}]
    f["extra"]["streak"] = {"life_kills": 0, "death_streak": None, "announced": []}
    f["extra"]["c14_zoom"] = {"scoped": 0}
    for r in f["extra"]["items"]:
        r["dropped_by"] = None
    f["episode"]["outcome"] = None
    f["events"].append(new_event("pickup", f["tick"], "self", None, None, {"via": "buy", "item": "x", "price": 1}))
    for e in f["events"]:
        if e["type"] == "pickup" and isinstance(e.get("detail"), dict) and "c14" not in e["detail"]:
            e["detail"]["via"] = "walk_over"
            e["detail"]["c14"] = ["via"]
    return f


class OfflineNoOp(unittest.TestCase):
    def test_strip_restores_the_1_3_stream_exactly(self):
        caps = _caps14(claims=tuple(CLAIMS_1_4))
        for o in _stream13():
            full = _add14(o)
            self.assertEqual(json.dumps(strip_1_4(full, caps), sort_keys=True), json.dumps(o, sort_keys=True))
            self.assertEqual(strip_1_4(o, caps), o)            # a 1.3 observation is a fixed point
            self.assertEqual(strip_1_4(o, _caps13()), o)

    def test_strip_leaves_unclaimed_names_alone(self):
        o = _stream13(1)[0]
        o["extra"]["zone"] = "own meaning"
        self.assertEqual(strip_1_4(o, _caps13()), o)                       # 1.3 record: nothing claimed
        self.assertEqual(strip_1_4(o, _caps14(claims=("episode.outcome",))), o)

    def test_policy_input_identical(self):
        try:
            from ufa.env import vectorise
        except ImportError:
            self.skipTest("gymnasium/numpy not installed")
        import numpy as np
        caps = _caps14()
        for o in _stream13():
            full = _add14(o)
            self.assertTrue(np.array_equal(vectorise(o), vectorise(strip_1_4(full, caps))))
            self.assertTrue(np.array_equal(vectorise(o), vectorise(full)))   # vectorise ignores them anyway

    def test_coach_decisions_identical(self):
        from ufa.coach.coach_v2 import GenericCoachV2
        caps13 = _caps13()
        caps = _caps14()
        a = GenericCoachV2(caps13, seed=11)
        b = GenericCoachV2(caps13, seed=11)
        c = GenericCoachV2(caps13, seed=11)
        for o in _stream13(120):
            full = _add14(o)
            x = a(o)
            self.assertEqual(x, b(strip_1_4(full, caps)))     # what the coach is given under 1.4
            self.assertEqual(x, c(full))                      # and even the full observation

    def test_random_body_reproduces_by_seed(self):
        from ufa.coach.coach import RandomBody
        from ufa.random_body_1_4 import RandomBody14
        for seed in (0, 1, 917, 300001):
            r13, r14 = RandomBody(None, seed), RandomBody14(None, seed)
            zs, ds = [], []
            for _ in range(2000):
                a14 = r14(None)
                self.assertEqual(a14.to_action_1_3(), r13(None))
                zs.append(a14.zoom)
                ds.append(a14.drop)
            self.assertTrue(0.45 < sum(zs) / 2000 < 0.55 and 0.45 < sum(ds) / 2000 < 0.55)
            r14.reset(seed)
            r13.reset(seed)
            self.assertEqual(r14(None).to_action_1_3(), r13(None))


# ======================================================================= (e) capabilities
class Capabilities(unittest.TestCase):
    def test_stored_1_3_records_still_validate(self):
        n = 0
        for f in sorted((REPO / "ufa" / "adapters").glob("*/smoke.json")):
            try:
                caps = json.loads(f.read_text(encoding="utf-8")).get("capabilities")
            except Exception:
                continue
            if not isinstance(caps, dict):
                continue
            self.assertEqual(validate_capabilities_1_4(caps), validate_capabilities(caps), str(f))
            self.assertEqual(claimed_1_4(caps), ())
            n += 1
        self.assertGreater(n, 40) if n else self.skipTest("the recorded smoke runs are not in this repository")

    def test_1_4_record(self):
        self.assertEqual(validate_capabilities_1_4(_caps14(zoom=True, drop=True)), [])
        self.assertEqual(validate_capabilities(_caps14()), [])           # the pinned validator passes
        c = _caps14()
        c["actions_1_4"] = {"zoom": False}
        self.assertNotEqual(validate_capabilities_1_4(c), [])
        c = _caps14()
        c.pop("actions_1_4")
        self.assertNotEqual(validate_capabilities_1_4(c), [])
        c = _caps14(zoom=True)
        c["contract_1_4"]["zoom_fov_live"] = None
        self.assertNotEqual(validate_capabilities_1_4(c), [])
        c = _caps14(zoom=True)
        c["obs"]["self.fov_deg"] = "absent"
        self.assertNotEqual(validate_capabilities_1_4(c), [])
        with self.assertRaises(ValueError):
            mark_caps_1_4(_caps13(), claims={}, zoom=True)
        c = _caps14(claims=("extra.items.dropped_by",))
        c["obs"].pop("extra.items")
        self.assertNotEqual(validate_capabilities_1_4(c), [])

    def test_zoom_fov_check(self):
        s = [({"zoom": 0}, {"self": {"fov_deg": 73.7}}), ({"zoom": 1}, {"self": {"fov_deg": 73.7}}),
             ({"zoom": 1}, {"self": {"fov_deg": 31.0}}), ({"zoom": 0}, {"self": {"fov_deg": 77.0}})]
        self.assertTrue(zoom_fov_check(s)["ok"])
        self.assertFalse(zoom_fov_check([(a, {"self": {"fov_deg": 73.7}}) for a, _ in s])["ok"])


# ======================================================================= (g) recorded no-op and transport
class _FakeAdapter:
    name = "fake"

    def __init__(self, caps: dict[str, Any]) -> None:
        self._caps = caps
        self.received: list[tuple[dict[str, Any], dict[str, int]]] = []
        self.c14_buttons = None
        self.t = 0

    def capabilities(self):
        return self._caps

    def launch(self, seed, config=None):
        pass

    def close(self):
        pass

    def reset(self, seed):
        self.t = 0
        return _add14(_stream13(1)[0]) if self._caps.get("contract") else _stream13(1)[0]

    def step(self, action):
        assert isinstance(action, Action) and not isinstance(action, Action14)
        self.received.append((action.to_dict(), take_buttons(self)))
        self.t += 1
        o = _stream13(self.t + 1)[self.t]
        return (_add14(o) if self._caps.get("contract") else o), []


class _Layer:
    """Stands for HumanLikeLayer: rebuilds a 1.3 Action and calls inner.step."""

    def __init__(self, inner):
        self.inner = inner

    def capabilities(self):
        return dict(self.inner.capabilities())

    def reset(self, seed):
        return self.inner.reset(seed)

    def step(self, action):
        return self.inner.step(Action.from_dict(action.to_dict()))


class Transport(unittest.TestCase):
    def test_undeclared_fields_are_zeroed_and_counted(self):
        inner = _FakeAdapter(_caps13())
        sh = C14Adapter(_Layer(inner))
        sh.reset(1)
        sh.step(Action14(move=1, zoom=1, drop=1))
        sh.step(Action14(move=2))
        self.assertEqual(inner.received[0], (Action(move=1).to_dict(), {"zoom": 0, "drop": 0}))
        self.assertEqual(sh.zeroed, {"zoom": 1, "drop": 1})
        self.assertEqual(sh.last_zeroed, [])
        self.assertIsNone(inner.c14_buttons)

    def test_declared_fields_reach_the_innermost_adapter_through_a_layer(self):
        inner = _FakeAdapter(_caps14(zoom=True, drop=False))
        sh = C14Adapter(_Layer(inner))
        self.assertIs(innermost(sh), inner)
        sh.reset(1)
        o, _ = sh.step(Action14(fire=1, zoom=1, drop=1))
        self.assertEqual(inner.received[0], (Action(fire=1).to_dict(), {"zoom": 1, "drop": 0}))
        self.assertEqual(sh.last_zeroed, ["drop"])
        self.assertIsNone(inner.c14_buttons)                       # cleared after the step
        self.assertNotIn("move_state", o["extra"])                 # the caller gets the 1.3 observation
        self.assertIn("move_state", sh.last_full["extra"])
        self.assertEqual(supported_1_4(_caps13()), {"zoom": False, "drop": False})

    def test_env_1_4(self):
        try:
            from ufa.env_1_4 import UfaEnv14
            from ufa.env import UfaEnv
        except ImportError:
            self.skipTest("gymnasium/numpy not installed")
        import numpy as np
        for caps in (_caps13(), _caps14(zoom=True, drop=True)):
            e14 = UfaEnv14(_FakeAdapter(caps), max_steps=50)
            e13 = UfaEnv(_FakeAdapter(_caps13()), max_steps=50)
            v14, i14 = e14.reset(seed=4)
            v13, i13 = e13.reset(seed=4)
            self.assertTrue(np.array_equal(v14, v13))
            self.assertEqual(i14["obs"], i13["obs"])
            self.assertEqual(e14.action_space.n, 38400)
            rng = random.Random(2)
            for _ in range(30):
                i = rng.randrange(N_ACTIONS)
                z, d = rng.randrange(2), rng.randrange(2)
                r14 = e14.step(encode_1_4(i, z, d))
                r13 = e13.step(i)
                self.assertTrue(np.array_equal(r14[0], r13[0]))
                self.assertEqual(r14[1:4], r13[1:4])
                self.assertEqual(r14[4]["obs"], r13[4]["obs"])
                self.assertEqual(r14[4]["applied_action"], r13[4]["applied_action"])
                self.assertEqual(r14[4]["delivered_1_4"],
                                 {"zoom": z, "drop": d} if caps.get("contract") else {"zoom": 0, "drop": 0})


# ======================================================================= fix group switch
class FixGroup(unittest.TestCase):
    def test_group_off_by_default(self):
        self.assertIn("contract_1_4", GROUPS)
        self.assertNotIn("contract_1_4", DEFAULT_GROUPS)
        self.assertEqual(DEFAULT_GROUPS, ("items", "scale", "events"))
        self.assertEqual(FIXES_VERSION, "adapter-fixes-2026-11-14")
        self.assertNotIn("contract_1_4", enabled_groups({"adapter_fixes": True}, {}))
        self.assertNotIn("contract_1_4", enabled_groups({}, {"UFA_ADAPTER_FIXES": "1"}))
        self.assertEqual(enabled_groups({"adapter_fixes": ["contract_1_4"]}, {}), frozenset({"contract_1_4"}))


# ======================================================================= pilot adapters, no game
class PilotAdaptersOffline(unittest.TestCase):
    def test_caps_identical_with_group_off(self):
        from ufa.adapters.godot_small_fps.adapter import GodotSmallFpsAdapter
        from ufa.adapters.sandstorm_cla_go.adapter import SandstormClaGoAdapter
        from ufa.adapters.unvanquished.adapter import UnvanquishedAdapter
        for cls in (GodotSmallFpsAdapter, SandstormClaGoAdapter, UnvanquishedAdapter):
            for groups in (frozenset(), frozenset(DEFAULT_GROUPS),
                           frozenset(DEFAULT_GROUPS) | {"scale_estimate"}):
                a = cls()
                a._fix = groups
                caps = a.capabilities()
                self.assertNotIn("contract", caps, cls.__name__)
                self.assertNotIn("actions_1_4", caps)
                a._fix = groups | {"contract_1_4"}
                c14 = a.capabilities()
                self.assertEqual(validate_capabilities_1_4(c14), [], cls.__name__)
                stripped = {k: v for k, v in c14.items() if k not in ("contract", "actions_1_4", "contract_1_4")}
                stripped["obs"] = {k: v for k, v in c14["obs"].items() if k not in CLAIMS_1_4}
                caps_on = copy.deepcopy(caps)
                if "adapter_fixes" in caps_on or "adapter_fixes" in stripped:
                    caps_on.pop("adapter_fixes", None)
                    stripped.pop("adapter_fixes", None)
                self.assertEqual(stripped, caps_on, cls.__name__)

    def test_godot_post_obs(self):
        from ufa.adapters.godot_small_fps import c14
        o = empty_obs()
        o["episode"] = {"done": True, "reason": "all_robots_down"}
        c14.post_obs({"player": {"on_floor": True, "on_wall": False, "dead": False}}, o)
        self.assertEqual(o["episode"]["outcome"], "unknown")
        self.assertEqual(o["extra"]["move_state"], {"on_ground": True, "wall_contact": False, "on_ladder": None})
        o["episode"] = {"done": True, "reason": "death"}
        c14.post_obs({"player": {"on_floor": False, "dead": True}}, o)
        self.assertEqual(o["episode"]["outcome"], "lost")
        self.assertIsNone(o["extra"]["move_state"]["wall_contact"])

    def test_unvanquished_post_obs(self):
        from ufa.adapters.unvanquished import c14
        from ufa.adapters.unvanquished.adapter import TEAMS
        def run(st, done, reason, team="humans"):
            o = empty_obs()
            o["extra"]["team"] = team
            o["episode"] = {"done": done, "reason": reason}
            return c14.post_obs(st, o, TEAMS)
        ag = {"agent": {"spawned": 1, "ground": 1}}
        self.assertEqual(run({**ag, "intermission": 1, "lastwin": 2}, True, "intermission")["episode"]["outcome"], "won")
        self.assertEqual(run({**ag, "intermission": 1, "lastwin": 1}, True, "intermission")["episode"]["outcome"], "lost")
        self.assertEqual(run({**ag, "intermission": 1, "lastwin": 0}, True, "intermission")["episode"]["outcome"], "unknown")
        self.assertEqual(run({**ag, "intermission": 0, "lastwin": 2}, True, "max_steps")["episode"]["outcome"], "unknown")
        o = run({**ag}, False, None)
        self.assertIsNone(o["episode"]["outcome"])
        self.assertTrue(o["extra"]["move_state"]["on_ground"])
        self.assertIsNone(run({"agent": {"spawned": 0, "alive": 0}}, False, None)["extra"]["move_state"]["on_ground"])


# ======================================================================= pinned files
def _consts(path: Path, names: tuple[str, ...]) -> dict[str, Any]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: dict[str, Any] = {}
    for node in tree.body:
        tgt = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            tgt, val = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            tgt, val = node.target.id, node.value
        if tgt in names:
            try:
                out[tgt] = ast.literal_eval(val)
            except ValueError:
                pass
    return out


def pinned_files() -> list[str]:
    """Every file named by a pin list this branch must not change: the R-1 pin, the H8 and H9 recipe
    lists, the round driver's registered, driver, evaluator, ufa.bugs module and reported lists, plus
    the core files the plan names. ``ufa/adapter_fixes.py`` (driver STATE_ONLY, hashed and reported,
    never VOID) is the one file the build changes on purpose and is listed apart."""
    u = REPO / "ufa"
    r1 = _consts(u / "reflex" / "r1.py", ("EXTERNAL_PIN", "REFLEX_PIN"))
    files = set(r1["EXTERNAL_PIN"]) | {f"ufa/reflex/{f}" for f in r1["REFLEX_PIN"]}
    for f in ("sequence_h8.py", "sequence_h9.py"):
        files |= set(_consts(u / "pilot" / f, ("RECIPE_FILES",))["RECIPE_FILES"])
    d = _consts(u / "coach" / "rounds" / "driver.py",
                ("REGISTERED_PINS", "DRIVER_FILES", "REPORTED_CODE", "EVALUATOR_FILES", "BUGS_MODULE_FILES",
                 "STATE_ONLY"))
    files |= set(d["REGISTERED_PINS"]) | set(d["DRIVER_FILES"]) | set(d["REPORTED_CODE"])
    files |= set(d["EVALUATOR_FILES"]) | set(d["BUGS_MODULE_FILES"]) | set(d["STATE_ONLY"])
    files |= {"ufa/__init__.py", "ufa/contract.py", "ufa/env.py", "ufa/base.py", "ufa/aim.py",
              "ufa/humanlike.py", "ufa/humanlike_v1_1.py", "ufa/registry.py", "ufa/replay.py",
              "ufa/smoke.py", "ufa/pilot/ppo.py", "ufa/coach/coach.py", "ufa/coach/coach_v2.py",
              "ufa/coach/coach_v3.py", "ufa/coach/mixture_body.py"}
    return sorted(files)


CHANGED_ON_PURPOSE = {"ufa/adapter_fixes.py"}


class Pins(unittest.TestCase):
    def test_pinned_files_unchanged_against_base(self):
        r = subprocess.run(["git", "rev-parse", "--verify", BASE + "^{commit}"], cwd=REPO,
                           capture_output=True, text=True)
        if r.returncode != 0:
            self.skipTest("base commit not available")
        files = [f for f in pinned_files() if f not in CHANGED_ON_PURPOSE]
        self.assertGreater(len(files), 40)
        # working tree (and index) against the base commit, by content (git normalises line ends)
        d = subprocess.run(["git", "diff", "--name-only", BASE, "--", *files], cwd=REPO,
                           capture_output=True, text=True)
        self.assertEqual(d.returncode, 0, d.stderr)
        self.assertEqual(d.stdout.strip(), "", "pinned files changed: " + d.stdout)
        missing = subprocess.run(["git", "ls-tree", "--name-only", BASE, "--", *files], cwd=REPO,
                                 capture_output=True, text=True).stdout.split()
        self.assertEqual(sorted(set(files) - set(missing)), [], "pin list names a file not in the base")


if __name__ == "__main__":
    unittest.main()


class SandstormPageScriptOffline(unittest.TestCase):
    """ufa/tests/js/test_c14_sandstorm.js runs the c14 page script against a fake page under node."""

    def test_page_script(self):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = Path(__file__).resolve().parent / "js" / "test_c14_sandstorm.js"
        r = subprocess.run([node, str(js)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ALL_OK", r.stdout)


class ReviewFixes(unittest.TestCase):
    """Fixes of the blind review of a986b0b8 (no game)."""

    def test_c14_adapter_validates_every_observation(self):
        inner = _FakeAdapter(_caps14(zoom=True))
        bad = _add14(_stream13(1)[0])
        bad["extra"]["move_state"]["on_ground"] = "yes"
        inner.reset = lambda seed: bad
        with self.assertRaises(Exception) as cm:
            C14Adapter(inner).reset(1)
        self.assertIn("move_state", str(cm.exception))
        sh = C14Adapter(inner, strict=False)
        sh.reset(1)
        self.assertTrue(sh.validator.problems)
        sh13 = C14Adapter(_FakeAdapter(_caps13()))                 # a 1.3 record is not validated as 1.4
        sh13.reset(1)
        self.assertIsNone(sh13.validator)

    def test_unvanquished_adapter_end_during_intermission_is_unknown(self):
        from ufa.adapters.unvanquished import c14
        from ufa.adapters.unvanquished.adapter import TEAMS
        o = empty_obs()
        o["extra"]["team"] = "humans"
        o["episode"] = {"done": True, "reason": "max_steps"}
        c14.post_obs({"agent": {"spawned": 1, "ground": 1}, "intermission": 1, "lastwin": 2}, o, TEAMS)
        self.assertEqual(o["episode"]["outcome"], "unknown")

    def test_sandstorm_buy_carries_its_step_tick(self):
        from ufa.adapters.sandstorm_cla_go import c14

        class A:
            pass
        a = A()
        c14.reset_state(a)
        o = empty_obs()
        o["tick"] = 96
        o["extra"]["team"] = "CT"
        c14.post_obs(a, {"c14": {"buys": [{"item": "kevlar", "price": 650}], "regions": []}}, o)
        buys = [e for e in o["events"] if e["detail"].get("via") == "buy"]
        self.assertEqual([e["tick"] for e in buys], [96])

    def test_godot_private_copy_hashed_recopied_and_tree_refused(self):
        import tempfile
        from ufa.adapters.godot_small_fps import c14

        class A:
            config: dict = {}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            shared = td / "work" / "game"
            (shared / "Scripts").mkdir(parents=True)
            (shared / "project.godot").write_text("p")
            (shared / "Scripts" / "Robot.gd").write_text("r1")
            old_root = c14.C14_ROOT
            c14.C14_ROOT = td / "work-c14"
            try:
                a = A()
                gd, script = c14.prepare(a, shared, "res://ufa_hook.gd", shared)
                self.assertEqual(script, "res://ufa_hook_c14.gd")
                r = a._c14_copy
                self.assertTrue(r["recopied"])
                self.assertEqual(r["shared_digest"], r["private_digest"])
                self.assertTrue((gd / "ufa_hook_c14.gd").exists())
                self.assertFalse((shared / "ufa_hook_c14.gd").exists())       # the shared copy gains nothing
                c14.prepare(a, shared, "res://ufa_hook.gd", shared)
                self.assertFalse(a._c14_copy["recopied"])                    # equal: no recopy
                (shared / "Scripts" / "Robot.gd").write_text("r2")             # the shared copy moved on
                (gd / "stray.txt").write_text("x")                              # and the private one drifted
                c14.prepare(a, shared, "res://ufa_hook.gd", shared)
                r = a._c14_copy
                self.assertTrue(r["recopied"])
                self.assertNotEqual(r["private_digest_before"], r["shared_digest"])
                self.assertEqual(r["private_digest"], r["shared_digest"])
                self.assertFalse((gd / "stray.txt").exists())
                inside = td / "work" / "bugs" / "copy1"
                inside.mkdir(parents=True)
                with self.assertRaises(ValueError):
                    c14.prepare(a, inside, "res://ufa_hook.gd", shared)
                outside = td / "elsewhere"
                outside.mkdir()
                gd2, _ = c14.prepare(a, outside, "res://ufa_hook.gd", shared)
                self.assertEqual(gd2, outside)
                self.assertTrue((outside / "ufa_hook_c14.gd").exists())
            finally:
                c14.C14_ROOT = old_root


class PilotCompare(unittest.TestCase):
    """The batch's checks (the reviewer's seven among them) on synthetic run records (no game)."""

    def test_checks(self):
        import tempfile
        from ufa import c14_pilot as P
        h = ["a", "b", "c"]
        recs: dict[str, dict] = {}
        for g, b in P.BASEG.items():
            for grp in ("off", b):
                for suf in ("base", "off", "on"):
                    groups = ["contract_1_4"] if suf == "on" else []
                    recs[f"{g}_noop_{grp}_{suf}"] = {"obs_hashes": h, "groups": groups, "shared_unchanged": True,
                                                     "steps": 2, "actions13_sha256": "A",
                                                     "zoom_presses_total": 0, "c14_block_steps": 2}
        for k, r in recs.items():
            g = k.split("_")[0]
            if "contract_1_4" in r["groups"]:
                r.update(validator_problem_count=0, caps_problems_1_4=[], claims=sorted(P.EXPECTED_CLAIMS[g]),
                         caps={"actions_1_4": P.DECLARES[g], "contract_1_4": {"private_copy": {
                             "private_digest": 1, "shared_digest": 1, "recopied": False}}},
                         done=True, outcome={"last_episode": {"done": True, "reason": "max_steps", "outcome": "unknown"}})
        for g in ("gsf", "unv"):
            recs[f"{g}_press_{P.BASEG[g]}_on"] = dict(recs[f"{g}_noop_{P.BASEG[g]}_on"], zeroed_counts={"zoom": 5, "drop": 7})
        recs["ssc_press_def_on"] = dict(recs["ssc_noop_def_on"], examples={"buy_event_step": {"step": 3}})
        recs["ssc_round_def_on"] = dict(recs["ssc_noop_def_on"], outcome={"last_episode": {"reason": "victory", "outcome": "won"}})
        recs["ssc_press_def_on"]["zoom_presses_total"] = 9
        z = {"scoped": 0}
        recs["ssc_fov_def_on"] = dict(recs["ssc_noop_def_on"], fov_check={"ok": True}, steps=6, c14_block_steps=6,
                                      fov_trace=[
            {"weapon": "awp", "zoom": 0, "drop": 0, "events": [], "fov": 73.7, "c14_zoom": z},
            {"weapon": "awp", "zoom": 1, "drop": 0, "events": [], "fov": 31.0, "c14_zoom": z},
            {"weapon": "awp", "zoom": 0, "drop": 0, "events": [], "fov": 73.7, "c14_zoom": z},
            # 2026-11-21 (H301): the game's knife is "butterfly"; was "knife"
            {"weapon": "butterfly", "zoom": 1, "drop": 0, "events": [], "fov": 73.7, "c14_zoom": z},
            {"weapon": "awp", "zoom": 0, "drop": 1, "events": [], "fov": 73.7, "c14_zoom": z},
            {"weapon": "usp", "zoom": 0, "drop": 0, "events": [], "fov": 73.7, "c14_zoom": z}])
        recs["astra_noop_def_off"] = {"obs_hashes": h, "groups": [], "shared_unchanged": True, "steps": 2}
        recs["astra_noop_def_on"] = dict(recs["ssc_noop_def_on"], obs_hashes=h, buy_events_total=0, config={},
                                         claims=sorted(P.EXPECTED_CLAIMS["astra"]),
                                         caps={"actions_1_4": P.DECLARES["astra"]})
        with tempfile.TemporaryDirectory() as td:
            for k, r in recs.items():
                Path(td, k + ".json").write_text(json.dumps(r))
            res = P.compare(Path(td))
            self.assertEqual(res["verdicts"]["FAIL"], 0, [c for c in res["checks"] if c["verdict"] != "PASS"])
            self.assertEqual(res["verdicts"]["MISSING"], 0)
            self.assertEqual({c["check"] for c in res["checks"]}, set(range(1, 12)))
            bad = dict(recs["gsf_noop_off_on"], obs_hashes=["a", "x", "c"])
            Path(td, "gsf_noop_off_on.json").write_text(json.dumps(bad))
            res = P.compare(Path(td))
            self.assertTrue(any(c["verdict"] == "FAIL" and c["check"] == 2 for c in res["checks"]))
