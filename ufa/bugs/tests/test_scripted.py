"""Tests for ufa.bugs.scripted (the scripted trigger policy of the bug proof of concept, H467). Standard library only.
  python -m unittest ufa.bugs.tests.test_scripted"""
import json, os, tempfile, unittest

from ufa.bugs.scripted import ScriptedPolicy, ScriptError, check_script, evaluate, resolve
from ufa.contract import Action


def obs(**kw):
    o = {"self": {"hp": 100, "weapon": "shotgun"}, "events": [], "extra": {}}
    for k, v in kw.items():
        cur = o
        parts = k.split("__")
        for p in parts[:-1]:
            cur = cur.setdefault(p, {})
        cur[parts[-1]] = v
    return o


class T(unittest.TestCase):
    def test_for_segments(self):
        p = ScriptedPolicy(script=[{"do": {"move": 1}, "for": 2}, {"do": {"fire": 1}, "for": 1}])
        acts = [p(obs()) for _ in range(5)]
        self.assertEqual([a.move for a in acts], [1, 1, 0, 0, 0])
        self.assertEqual([a.fire for a in acts], [0, 0, 1, 0, 0])

    def test_until_and_max(self):
        p = ScriptedPolicy(script=[{"do": {"fire": 1}, "until": {"path": "events", "has": "hit"}, "max": 10}, {"do": {"reload": 1}, "for": 1}])
        self.assertEqual(p(obs()).fire, 1)
        self.assertEqual(p(obs()).fire, 1)
        a = p({"self": {}, "events": [{"type": "hit"}], "extra": {}})
        self.assertEqual((a.fire, a.reload), (0, 1))
        q = ScriptedPolicy(script=[{"do": {"fire": 1}, "until": {"path": "events", "has": "hit"}, "max": 3}])
        self.assertEqual([q(obs()).fire for _ in range(5)], [1, 1, 1, 0, 0])

    def test_then_edge_press(self):
        p = ScriptedPolicy(script=[{"do": {"jump": 1}, "for": 1, "then": {"move": 2}, "then_for": 2}])
        acts = [p(obs()) for _ in range(4)]
        self.assertEqual([(a.jump, a.move) for a in acts], [(1, 0), (0, 2), (0, 2), (0, 0)])

    def test_repeat_and_loop(self):
        p = ScriptedPolicy(script=[{"repeat": [{"do": {"fire": 1}, "for": 1}, {"do": {}, "for": 1}], "times": 2}])
        self.assertEqual([p(obs()).fire for _ in range(6)], [1, 0, 1, 0, 0, 0])
        q = ScriptedPolicy(script=[{"do": {"fire": 1}, "for": 1}, {"do": {}, "for": 1}], loop=True)
        self.assertEqual([q(obs()).fire for _ in range(5)], [1, 0, 1, 0, 1])

    def test_changed_and_compare(self):
        p = ScriptedPolicy(script=[{"do": {"next_weapon": 1}, "until": {"path": "self.weapon", "changed": True}, "max": 5}])
        self.assertEqual(p(obs()).next_weapon, 1)
        self.assertEqual(p(obs()).next_weapon, 1)
        self.assertEqual(p({"self": {"weapon": "nailgun"}, "events": []}).next_weapon, 0)
        self.assertTrue(evaluate({"path": "self.hp", "lt": 101}, obs(), {}))
        self.assertFalse(evaluate({"path": "self.nope", "gt": 0}, obs(), {}))
        self.assertTrue(evaluate({"path": "self.nope", "exists": False}, obs(), {}))
        self.assertTrue(evaluate({"any": [{"path": "self.hp", "eq": 5}, {"path": "self.hp", "eq": 100}]}, obs(), {}))

    def test_labels_and_trace(self):
        p = ScriptedPolicy(script=[{"label": "start"}, {"do": {"move": 1}, "for": 1, "label": "walk"}])
        p(obs()); p(obs())
        self.assertIn("walk", [x[2] for x in p.trace])

    def test_reset_restarts(self):
        p = ScriptedPolicy(script=[{"do": {"fire": 1}, "for": 1}])
        self.assertEqual(p(obs()).fire, 1); self.assertEqual(p(obs()).fire, 0)
        p.reset(7)
        self.assertEqual(p(obs()).fire, 1)

    def test_bad_scripts_refused(self):
        for bad in ({"do": {}}, [{"do": {}}], [{"do": {}, "for": 0}], [{"do": {"fly": 1}, "for": 1}],
                    [{"do": {}, "until": {"path": "x", "eq": 1}}], [{"do": {}, "for": 1, "until": {"path": "x", "eq": 1}, "max": 2}],
                    [{"do": {}, "for": 1, "then": {}}], [{"repeat": [], "times": 0}], [{"do": {}, "until": {"path": "x"}, "max": 2}]):
            with self.assertRaises(ScriptError):
                check_script(bad)

    def test_file_and_wrapped(self):
        d = tempfile.mkdtemp()
        f = os.path.join(d, "s.json")
        json.dump({"script": [{"do": {"fire": 1}, "for": 1}]}, open(f, "w"))
        p = ScriptedPolicy(script=f)
        self.assertEqual(p(obs()).fire, 1)
        self.assertIsInstance(p(obs()), Action)

    def test_loop_of_empty_segments_returns(self):
        q = ScriptedPolicy(script=[{"label": "x"}, {"do": {"fire": 1}, "until": {"path": "self.hp", "gt": 0}, "max": 3}], loop=True)
        self.assertEqual(q(obs()).fire, 0)

    def test_resolve_lists(self):
        self.assertEqual(resolve({"a": [{"b": 3}]}, "a.0.b"), 3)


if __name__ == "__main__":
    unittest.main()
