"""End to end on the in-process toy arena: apply guarded patches, then every proof the
pilot games must pass (strip hash, disarmed replay hash, clean suite, sabotage, k-only
placement, cross-trigger, agent share, shared-code lines) and the CLI.
Run: python -m unittest discover -s ufa -t . -p "test_*.py"
"""
from __future__ import annotations

import io
import json
import shutil
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from ufa.bugs import patchctl
from ufa.bugs.attribution import evaluate_episode
from ufa.bugs.confirm import confirm
from ufa.bugs.loc import share_report
from ufa.bugs.runner import Cache, Runner, memory_state
from ufa.bugs.spec import armed_set_from_dict
from ufa.bugs.stream import load_stream
from ufa.bugs.tests.helpers import make_toy_tree, toy_spec
from ufa.bugs.tests.toygame.adapter import ItemsCoach, ToyAdapter, ToyCoach
from ufa.bugs.verify import Legs, crosstrigger_markdown, disarmed_replay, report


class TestToyEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root, cls.cat = make_toy_tree()
        cls.aset = armed_set_from_dict(toy_spec(cls.root), catalogue=cls.cat)
        patchctl.apply(cls.aset)
        patchctl.apply(cls.aset, target="sabotage")
        cls.runner = Runner(cls.aset, adapter_factory=ToyAdapter, check_memory=False, steps=300)
        cls.legs = Legs(cls.aset, cls.runner, cls.root / "out", save_streams=True)
        bodies = {"random": "random", "coach": ToyCoach}
        cls.legs.pristine({**bodies, "pilot": ItemsCoach}, [1, 2], 1)
        cls.legs.armed(bodies, [1, 2], 1)
        cls.legs.only(bodies, [1, 2])
        cls.legs.minus(bodies, [1])
        cls.legs.sabotage("coach", ToyCoach, [1])
        cls.rep = report(cls.legs)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_strip_hash(self):
        self.assertTrue(patchctl.strip_hash(self.aset)["pass"])
        self.assertTrue(patchctl.strip_hash(self.aset, target="sabotage")["pass"])

    def test_disarmed_replay(self):
        r = disarmed_replay(self.aset, self.runner, seeds=(1, 2), steps=150)
        self.assertTrue(r["pass"], r)
        self.assertTrue(r["baseline_deterministic"])
        self.assertGreater(r["seeds"]["1"]["combat_events"], 0)

    def test_disarmed_replay_catches_a_leaky_guard(self):
        data = toy_spec(self.root)
        data["causes"][0]["patch"]["block"] = ('        if "TOY-DMG-01" in UFA_BUGS or len(UFA_BUGS) == 0:\n'
                                               '            dmg = dmg * 2')
        leaky = armed_set_from_dict(data, catalogue=self.cat)
        try:
            patchctl.apply(leaky)
            self.assertTrue(patchctl.strip_hash(leaky)["pass"])      # the text proof cannot see it
            r = disarmed_replay(leaky, Runner(leaky, adapter_factory=ToyAdapter, check_memory=False), seeds=(1,),
                                steps=150)
            self.assertFalse(r["pass"])                              # the run proof does
        finally:
            patchctl.apply(self.aset)

    def test_clean_suite(self):
        cs = self.rep["clean_suite"]
        self.assertTrue(cs["pass"], cs)
        self.assertEqual(cs["bodies"], ["coach", "pilot", "random"])
        self.assertEqual(cs["episodes_with_obs_problems"], 0)

    def test_sabotage(self):
        sab = self.rep["sabotage"]
        self.assertTrue(sab["pass"], sab)
        self.assertEqual({k: v["route"] for k, v in sab["per_cause"].items()},
                         {"TOY-DMG-01": "patch", "TOY-KIL-01": "callable", "TOY-PKR-01": "config",
                          "TOY-AMM-RP": "patch", "TOY-HAZ-01": "patch"})
        for r in self.legs.rows("sabotage"):              # the cause itself is never armed
            self.assertNotIn(r["config"][4:], r["armed"])

    def test_placement_and_crosstrigger(self):
        self.assertTrue(self.rep["gate_placement"]["pass"], self.rep["gate_placement"])
        ct = self.rep["crosstrigger"]
        self.assertEqual(ct["cross_triggered"], [])
        self.assertEqual(ct["not_defect_exclusive"], [])
        md = crosstrigger_markdown(ct, self.aset.ids())
        self.assertIn("| TOY-DMG-01 | . |", md)

    def test_armed_discoveries_and_share(self):
        A = self.legs.rows("armed")
        coach = [r for r in A if r["body"] == "coach"]
        for cid in ("TOY-DMG-01", "TOY-KIL-01", "TOY-AMM-RP", "TOY-HAZ-01"):
            self.assertTrue(any(r["fires_agent"][cid] > 0 for r in coach), cid)
        sh = self.rep["agent_share"]["gated"]
        self.assertIsNotNone(sh["share"])
        self.assertGreaterEqual(sh["share"], 0.5)

    def test_placement_violation_is_caught(self):
        """A defect that fires on any reload, while the gate asks for an emptied
        magazine first, must show placement violations under the random body."""
        data = toy_spec(self.root)
        data["causes"][3]["patch"]["block"] = ('            if "TOY-AMM-RP" in UFA_BUGS:\n'
                                               '                a["reload_left"] = 1e9')
        bad = armed_set_from_dict(data, catalogue=self.cat)
        try:
            patchctl.apply(bad)
            legs = Legs(bad, Runner(bad, adapter_factory=ToyAdapter, check_memory=False, steps=300),
                        self.root / "out_bad")
            legs.only({"random": "random"}, [1, 2], ids=["TOY-AMM-RP"])
            rows = legs.rows("only")
            self.assertGreater(sum(r["violations"]["TOY-AMM-RP"] for r in rows), 0)
        finally:
            patchctl.apply(self.aset)

    def test_confirm_runs_on_rows(self):
        c = confirm(self.aset, self.legs.rows("pristine"), armed=self.legs.rows("armed"))
        self.assertTrue(c["provisional"])                 # 2 groups, not 6
        self.assertEqual(set(c["per_cause"]), set(self.aset.ids()))
        self.assertIn("from_discoveries", c["ceiling"])

    def test_loc_share(self):
        paths = [r["stream"] for r in self.legs.rows("armed")][:2]
        r = share_report(self.aset, [load_stream(p) for p in paths])
        self.assertGreater(r["shared_lines"], 100)
        self.assertEqual(r["per_game_lines"], 0)          # the toy set uses only shared code
        self.assertTrue(r["pass"])
        files = {Path(f["file"]).name for f in r["files"]}
        self.assertIn("oracles.py", files)
        self.assertNotIn("threading.py", files)

    def test_loc_cli_json_out_and_cached_is_counted(self):
        from ufa.bugs import loc
        from ufa.bugs.__main__ import main
        paths = [r["stream"] for r in self.legs.rows("armed")][:2]
        loc._is_counted.cache_clear()
        ref = share_report(self.aset, [load_stream(p) for p in paths])
        self.assertGreater(loc._is_counted.cache_info().hits, 0)
        loc._is_counted.cache_clear()
        fresh = {f: loc._is_counted.__wrapped__(f) for f in [__file__, loc.__file__, "<string>", "x.txt"]}
        self.assertEqual(fresh, {f: loc._is_counted(f) for f in fresh})
        spec = self.root / "armed_set_cli.json"
        spec.write_text(json.dumps(toy_spec(self.root)), encoding="utf-8")
        out = self.root / "locout" / "loc.json"
        with redirect_stdout(io.StringIO()):
            rc = main(["loc", "--spec", str(spec), "--catalogue", str(self.cat), "--no-memory-check",
                       "--streams", *paths, "--out", str(out)])
        self.assertEqual(rc, 0)
        self.assertTrue(out.is_file())
        got = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual((got["shared_lines"], got["per_game_lines"]), (ref["shared_lines"], ref["per_game_lines"]))
        d = self.root / "locdir"
        with redirect_stdout(io.StringIO()):
            main(["loc", "--spec", str(spec), "--catalogue", str(self.cat), "--no-memory-check",
                  "--streams", *paths, "--out", str(d)])
        self.assertTrue(d.is_dir())
        self.assertTrue((d / "loc.json").is_file())

    def test_stream_roundtrip_and_reeval(self):
        row = self.legs.rows("armed")[0]
        s = load_stream(row["stream"])
        again = evaluate_episode(self.aset, s)
        self.assertEqual(again["fires"], row["fires"])
        self.assertEqual(s.meta["seed"], row["seed"])

    def test_cache_resumes(self):
        n = len(self.legs.rows("pristine"))
        self.legs.pristine({"random": "random"}, [1], 1)  # already cached: nothing new
        self.assertEqual(len(self.legs.rows("pristine")), n)
        c = Cache(self.root / "c.jsonl")
        c.put("k", {"a": 1})
        with (self.root / "c.jsonl").open("a") as f:
            f.write('{"torn": ')
        self.assertTrue(Cache(self.root / "c.jsonl").has("k"))

    def test_memory_state(self):
        st = memory_state()
        self.assertIn("avail_gb", st)
        self.assertIn("commit_avail_gb", st)


class TestCLI(unittest.TestCase):
    def test_validate_apply_strip(self):
        from ufa.bugs.__main__ import main
        root, cat = make_toy_tree()
        try:
            spec = root / "armed_set.json"
            spec.write_text(json.dumps(toy_spec(root)), encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["validate", "--spec", str(spec), "--catalogue", str(cat)]), 0)
                self.assertEqual(main(["strip-hash", "--spec", str(spec), "--catalogue", str(cat)]), 1)
                self.assertEqual(main(["apply", "--spec", str(spec), "--catalogue", str(cat)]), 0)
                self.assertEqual(main(["strip-hash", "--spec", str(spec), "--catalogue", str(cat),
                                       "--out", str(root / "strip.json")]), 0)
            self.assertTrue(json.loads((root / "strip.json").read_text())["pass"])
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
