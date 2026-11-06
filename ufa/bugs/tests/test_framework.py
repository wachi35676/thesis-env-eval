"""Tests for the contract 1.3 extra keys, the patch controller, the spec format and the
class confirmation rules. Run: python -m unittest discover -s ufa -t . -p "test_*.py"
"""
from __future__ import annotations

import shutil
import unittest
from pathlib import Path

from ufa import CONTRACT_VERSION
from ufa.bugs import patchctl
from ufa.bugs.confirm import ceiling_check, classify_p, classify_r, confirm
from ufa.bugs.spec import SpecError, armed_set_from_dict, composition, resolve_callable
from ufa.bugs.tests.helpers import make_toy_tree, toy_spec
from ufa.contract import EXTRA_KEYS, declared_extra_keys, empty_obs, validate_extra, validate_obs


def good_extra():
    o = empty_obs()
    o["extra"] = {"items": [{"id": "h1", "kind": "health", "pos": [1.0, 2.0, 0.0], "available": True,
                             "respawn_s": 3.0}],
                  "score": {"self": 3, "kills": 2, "teams": {"red": 1.0}},
                  "reload_active": False, "phase": {"name": "live", "index": 2}}
    return o


class TestContractExtra(unittest.TestCase):
    def test_version(self):
        self.assertEqual(CONTRACT_VERSION, "1.3")
        self.assertEqual(EXTRA_KEYS, ("items", "score", "reload_active", "phase"))

    def test_valid(self):
        o = good_extra()
        self.assertEqual(validate_extra(o), [])
        self.assertEqual(validate_obs(o, EXTRA_KEYS), [])
        o["extra"]["score"]["self"] = None
        o["extra"]["reload_active"] = None
        o["extra"]["phase"] = {"name": None, "index": None}
        o["extra"]["items"][0]["available"] = None
        self.assertEqual(validate_extra(o), [])

    def test_invalid_shapes(self):
        cases = [
            ("items", [{"id": 1, "kind": "h", "pos": [0, 0], "available": True}], "pos"),
            ("items", [{"id": True, "kind": "h", "pos": [0, 0, 0], "available": True}], "id"),
            ("items", [{"id": 1, "kind": "h", "pos": [0, 0, 0]}], "available missing"),
            ("items", [{"id": 1, "kind": "h", "pos": [0, 0, 0], "available": 1}], "available must"),
            ("items", [{"id": 1, "kind": "h", "pos": [0, 0, 0], "available": True},
                       {"id": 1, "kind": "h", "pos": [0, 0, 0], "available": True}], "unique"),
            ("score", 3, "dict"),
            ("score", {"self": 1, "kills": 1.5, "teams": None}, "kills"),
            ("score", {"self": 1, "kills": 1}, "teams missing"),
            ("reload_active", 1, "reload_active"),
            ("phase", {"name": "live"}, "index missing"),
            ("phase", {"name": 3, "index": 1}, "name"),
        ]
        for key, val, needle in cases:
            o = good_extra()
            o["extra"][key] = val
            probs = " | ".join(validate_extra(o))
            self.assertIn(needle, probs, (key, val))

    def test_claimed_keys(self):
        caps = {"obs": {"extra.items": "authoritative", "extra.phase": "absent", "self.pos": "authoritative"}}
        self.assertEqual(declared_extra_keys(caps), ("items",))
        o = empty_obs()
        self.assertEqual(validate_obs(o), [])                     # default: nothing claimed
        self.assertIn("extra.items declared but missing", validate_obs(o, ("items",)))
        o["extra"]["score"] = 5                                   # a pre-1.3 private use: still valid
        self.assertEqual(validate_obs(o), [])


class TestPatchText(unittest.TestCase):
    SRC = "a = 1\n    b = 2\nc = 3\n"

    def test_roundtrip(self):
        t = patchctl.insert_block(self.SRC, kind="BUG", bid="X-1", anchor="    b = 2\n", block="    b = 5",
                                  comment="#")
        self.assertIn("    # UFA-BUG X-1 BEGIN\n    b = 5\n    # UFA-BUG X-1 END\nc = 3", t)
        t2 = patchctl.insert_block(t, kind="SAB", bid="S-1", anchor="a = 1", block="a = 9", where="before",
                                   comment="#")
        self.assertTrue(t2.startswith("# UFA-SAB S-1 BEGIN\na = 9\n# UFA-SAB S-1 END\na = 1\n"))
        stripped, found = patchctl.strip_markers(t2)
        self.assertEqual(stripped, self.SRC)
        self.assertEqual(sorted(found), [("BUG", "X-1"), ("SAB", "S-1")])

    def test_crlf_and_formfeed(self):
        src = "x = 1\r\n\x0cy = 2\r\nz = 3\r\n"
        t = patchctl.insert_block(src, kind="BUG", bid="Y", anchor="y = 2", block="y = 3", comment="#")
        self.assertIn("y = 2\r\n# UFA-BUG Y BEGIN\r\ny = 3\r\n# UFA-BUG Y END\r\nz", t)
        self.assertEqual(patchctl.strip_markers(t)[0], src)

    def test_refusals(self):
        with self.assertRaises(patchctl.PatchError):
            patchctl.insert_block("q\nq\n", kind="BUG", bid="Z", anchor="q", block="w", comment="#")
        with self.assertRaises(patchctl.PatchError):
            patchctl.insert_block("q", kind="BUG", bid="Z", anchor="q", block="w", comment="#")
        with self.assertRaises(patchctl.PatchError):
            patchctl.strip_markers("# UFA-BUG A BEGIN\n# UFA-BUG B BEGIN\n# UFA-BUG B END\n# UFA-BUG A END\n")
        with self.assertRaises(patchctl.PatchError):
            patchctl.strip_markers("# UFA-BUG A BEGIN\nx\n")
        with self.assertRaises(patchctl.PatchError):
            patchctl.insert_block("a\n", kind="BUG", bid="Z", anchor="a", block="# UFA-BUG Q END", comment="#")


class TestPatchTree(unittest.TestCase):
    def setUp(self):
        self.root, self.cat = make_toy_tree()
        self.aset = armed_set_from_dict(toy_spec(self.root), catalogue=self.cat)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_apply_strip_revert(self):
        man = patchctl.apply(self.aset)
        self.assertTrue(man["evaluation_safe"])
        self.assertNotIn("SAB", {b["kind"] for b in man["blocks"]})
        r = patchctl.strip_hash(self.aset)
        self.assertTrue(r["pass"], r)
        self.assertEqual(r["files"][0]["blocks"], 6)              # GUARD + 5 causes
        again = patchctl.apply(self.aset)                         # idempotent
        self.assertEqual(again["files"], man["files"])
        # an edit outside the markers is caught
        p = self.root / "patched" / "rules.py"
        p.write_text(p.read_text(encoding="utf-8").replace("BOT_HP = 30", "BOT_HP = 31"), encoding="utf-8")
        self.assertFalse(patchctl.strip_hash(self.aset)["pass"])
        patchctl.revert(self.aset)
        self.assertEqual(p.read_bytes(), (self.root / "hook" / "rules.py").read_bytes())
        self.assertFalse(patchctl.strip_hash(self.aset)["pass"])  # blocks missing after revert

    def test_sabotage_tree_and_stray_markers(self):
        man = patchctl.apply(self.aset, target="sabotage")
        self.assertFalse(man["evaluation_safe"])
        self.assertTrue(patchctl.strip_hash(self.aset, target="sabotage")["pass"])
        patchctl.apply(self.aset)
        (self.root / "patched" / "other.py").write_text("# UFA-BUG Q BEGIN\n# UFA-BUG Q END\n", encoding="utf-8")
        r = patchctl.strip_hash(self.aset)
        self.assertEqual(r["stray_marker_files"], ["other.py"])
        self.assertFalse(r["pass"])

    def test_forbidden_roots(self):
        data = toy_spec(self.root)
        data["copies"]["patched"] = str(patchctl.REPO / "bridges" / "openfire" / "x")
        aset = armed_set_from_dict(data, catalogue=self.cat)
        with self.assertRaises(patchctl.PatchError):
            patchctl.apply(aset)


class TestSpec(unittest.TestCase):
    def setUp(self):
        self.root, self.cat = make_toy_tree()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_composition_and_config(self):
        aset = armed_set_from_dict(toy_spec(self.root), catalogue=self.cat)
        comp = composition(aset)
        self.assertEqual(comp["asserted"], {"R": 2, "P": 1, "RP": 1, "A": 1})
        self.assertEqual(comp["shortfall"], {"R": 2, "P": 3, "RP": 2, "A": 3})
        cfg = aset.config("patched", ["TOY-DMG-01"])
        self.assertEqual(cfg["ufa_bugs"], ["TOY-DMG-01"])
        self.assertEqual(cfg["game_root"], str(self.root / "patched"))
        with self.assertRaises(SpecError):
            aset.config("hook_only", ["TOY-DMG-01"])
        with self.assertRaises(SpecError):
            aset.config("patched", ["SAB-TOY-HAZ"])
        with self.assertRaises(SpecError):
            aset.config("patched", ["NOPE"])
        self.assertEqual(aset.config("sabotage", ["SAB-TOY-HAZ"])["ufa_bugs"], ["SAB-TOY-HAZ"])

    def test_errors(self):
        bad = toy_spec(self.root)
        bad["causes"][0]["catalogue"]["bug_id"] = 999
        bad["causes"][1]["class"] = "X"
        bad["causes"][2]["gate"] = {"type": "nonexistent"}
        bad["causes"][3]["gate"] = {"type": "AMM"}                 # RP must be a chain
        bad["causes"][4]["id"] = "TOY-DMG-01"                      # duplicate
        with self.assertRaises(SpecError) as cm:
            armed_set_from_dict(bad, catalogue=self.cat)
        msg = str(cm.exception)
        for needle in ("not found", "class 'X'", "not registered", "must be a chain", "duplicate"):
            self.assertIn(needle, msg)

    def test_resolve_callable(self):
        self.assertIs(resolve_callable("ufa.bugs.spec:composition"), composition)


def row(body, group, gates, fires_agent=None):
    return {"body": body, "group": group, "gate": gates, "fires_agent": fires_agent or {}}


class TestConfirmRules(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(classify_r(0.6, 0.0, 6, 0)[0], "A")
        self.assertEqual(classify_r(0.0, 0.6, 6, 6)[0], "P")
        self.assertEqual(classify_r(0.0, 0.3, 6, 6)[0], "R-borderline")
        self.assertEqual(classify_r(0.0, 0.1, 2, 1)[0], "R")
        self.assertEqual(classify_r(0.0, 0.0, 0, 0)[0], "dropped")
        self.assertEqual(classify_r(0.0, 0.1, 1, 1)[0], "unconfirmed")
        self.assertEqual(classify_p(0.0, 0.5)[0], "P")
        self.assertEqual(classify_p(0.3, 0.5)[0], "P-borderline")
        self.assertEqual(classify_p(0.0, 0.2)[0], "dropped")
        self.assertEqual(classify_p(0.0, 0.3)[0], "unconfirmed")

    def test_confirm_and_ceiling(self):
        root, cat = make_toy_tree()
        try:
            aset = armed_set_from_dict(toy_spec(root), catalogue=cat)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        rows = []
        for g in range(1, 7):
            rows.append(row("random", g, {}))
            # coach: reaches the plan gates and the RP prefix, never the reflex ones
            rows.append(row("coach", g, {"TOY-PKR-01": 5, "TOY-AMM-RP#prefix": 3, "TOY-HAZ-01": 0}))
            # pilot: reaches the reflex gates and the RP R link
            rows.append(row("pilot", g, {"TOY-DMG-01": 2, "TOY-KIL-01": 9, "TOY-AMM-RP#rlink": 4}))
        r = confirm(aset, rows)
        st = {k: v["status"] for k, v in r["per_cause"].items()}
        self.assertEqual(st, {"TOY-DMG-01": "R", "TOY-KIL-01": "R", "TOY-PKR-01": "P", "TOY-AMM-RP": "RP",
                              "TOY-HAZ-01": "A"})
        self.assertFalse(r["provisional"])
        self.assertEqual(r["confirmed_counts"], {"R": 2, "P": 1, "RP": 1, "A": 1})
        self.assertFalse(r["meets_minimum"])
        self.assertTrue(r["ceiling"]["pass"])
        self.assertEqual(r["ceiling"]["from_gate_passes"]["mean"], 0.0)
        # a coach that reaches the whole RP gate in every group reclassifies it P
        rows2 = [x if x["body"] != "coach" else row("coach", x["group"], {**x["gate"], "TOY-AMM-RP": 7})
                 for x in rows]
        self.assertEqual(confirm(aset, rows2)["per_cause"]["TOY-AMM-RP"]["status"], "P")
        self.assertIn("error", confirm(aset, [x for x in rows if x["body"] != "pilot"]))

    def test_rp_unconfirmed_reclassified_by_whole_gate(self):
        # BOB-RP-01 shape: coach 0.42 on the whole gate, pilot in all 6 groups. Addendum M:
        # reclassified by whichever body reaches it, so the R rule gives BORDERLINE-R, not dropped.
        root, cat = make_toy_tree()
        try:
            aset = armed_set_from_dict(toy_spec(root), catalogue=cat)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        rows = []
        for g in range(1, 7):
            rows.append(row("random", g, {}))
            for e in range(12):                              # coach reaches the whole in 5 of 12 = 0.42
                rows.append(row("coach", g, {"TOY-AMM-RP": 1} if e < 5 else {}))
            rows.append(row("pilot", g, {"TOY-AMM-RP": 2}))
        rec = confirm(aset, rows)["per_cause"]["TOY-AMM-RP"]
        self.assertEqual(rec["status"], "R-borderline")
        self.assertEqual(rec["confirmed_class"], "R")
        self.assertIn("reclassified by whichever body reaches the whole", rec["why"])
        self.assertIn("0.25 <= g_coach < 0.50", rec["why"])
        # pilot only, coach never: R; neither body: dropped; pilot in 1 group: unconfirmed
        def st(coach_hit, pilot_groups):
            rs = []
            for g in range(1, 7):
                rs.append(row("random", g, {}))
                rs.append(row("coach", g, {"TOY-AMM-RP": 1} if coach_hit else {}))
                rs.append(row("pilot", g, {"TOY-AMM-RP": 1} if g <= pilot_groups else {}))
            return confirm(aset, rs)["per_cause"]["TOY-AMM-RP"]["status"]
        self.assertEqual(st(False, 6), "R")
        self.assertEqual(st(False, 0), "dropped")
        self.assertEqual(st(False, 1), "unconfirmed")
        self.assertEqual(st(True, 0), "P")

    def test_foreclosure_compares_common_bodies_only(self):
        from ufa.bugs.verify import foreclosing_report
        root, cat = make_toy_tree()
        try:
            aset = armed_set_from_dict(toy_spec(root), catalogue=cat)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        minus = [dict(row("random", 1, {}), config="minus_TOY-DMG-01"),
                 dict(row("random", 1, {"TOY-KIL-01": 1}), config="minus_TOY-DMG-01")]
        armed = [row("random", 1, {"TOY-KIL-01": 1}), row("random", 1, {"TOY-KIL-01": 1}),
                 row("pilot", 1, {}), row("pilot", 1, {}), row("pilot", 1, {}), row("pilot", 1, {}),
                 row("pilot", 1, {}), row("pilot", 1, {})]
        r = foreclosing_report(minus, armed, aset)
        self.assertTrue(r["pass"], r)                        # 0.5 / 1.0 on random alone
        self.assertEqual(r["bodies_compared"], ["random"])
        self.assertEqual(r["bodies_excluded"], {"minus_only": [], "armed_only": ["pilot"]})
        # a real violation on a common body is still reported
        minus2 = [dict(row("random", 1, {"TOY-KIL-01": 1}), config="minus_TOY-DMG-01")]
        armed2 = [row("random", 1, {"TOY-KIL-01": 1})] + [row("random", 1, {}) for _ in range(3)]
        self.assertFalse(foreclosing_report(minus2, armed2, aset)["pass"])

    def test_ceiling(self):
        c = ceiling_check(["a", "b"], [row("coach", 1, {"a": 1, "b": 2}), row("coach", 2, {"a": 1})])
        self.assertEqual(c["from_gate_passes"]["mean"], 1.5)
        self.assertFalse(c["pass"])                            # 1.5 > 2 / 2
        c2 = ceiling_check(["a", "b"], [row("coach", 1, {"a": 1})],
                           armed_coach=[row("coach", 1, {}, {"a": 1, "b": 1})])
        self.assertTrue(c2["from_gate_passes"]["pass"])
        self.assertFalse(c2["from_discoveries"]["pass"])
        self.assertFalse(c2["pass"])


if __name__ == "__main__":
    unittest.main()


class TestPolicies(unittest.TestCase):
    def test_load_factory_forms(self):
        from ufa.bugs.policies import RandomPolicy, check_policy, load_factory
        from ufa.contract import Action
        p = load_factory("random")({})
        p.reset(3)
        a = p({})
        self.assertIsInstance(a, Action)
        self.assertEqual(check_policy(p), [])
        p2 = load_factory("ufa.bugs.policies:RandomPolicy")({"x": 1})
        self.assertIsInstance(p2, RandomPolicy)
        f = load_factory("ufa.bugs.tests.toygame.adapter:ToyCoach@route=items")
        self.assertEqual(f({}).route, "items")
        r = load_factory("replay_v5")({"actions": {}})
        r.reset(1)
        self.assertIsInstance(r(None), Action)


class TestSmokeChecksClaimedKeys(unittest.TestCase):
    def test_smoke_records_and_checks_claims(self):
        from ufa.smoke import run_smoke
        from ufa.bugs.tests.helpers import TOY
        from ufa.bugs.tests.toygame.adapter import ToyAdapter
        rep = run_smoke(ToyAdapter, episodes=1, steps=30, det_steps=10, seed=1, config={"game_root": str(TOY)})
        self.assertEqual(rep["extra_keys_claimed"], ["items", "score", "reload_active", "phase"])
        self.assertEqual(rep["validation"]["obs_invalid"], 0)

        class Broken(ToyAdapter):
            def _obs(self, evs):
                o = super()._obs(evs)
                o["extra"]["score"] = 3                     # claimed but in the pre-1.3 shape
                return o
        rep2 = run_smoke(Broken, episodes=1, steps=10, det_steps=5, seed=1, config={"game_root": str(TOY)})
        self.assertGreater(rep2["validation"]["obs_invalid"], 0)
