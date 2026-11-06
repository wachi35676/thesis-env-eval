import tempfile
import unittest
from pathlib import Path

from ufa.bugs import Stream, load_stream, safe_filename, save_stream, unsafe_filename
from ufa.bugs.runner import maybe_save


class FilenameTests(unittest.TestCase):
    def test_illegal_chars_removed_and_reversible(self):
        n = 'cause:7|leg*a?"x"<y>%'
        s = safe_filename(n)
        for c in ':*?"<>|':
            self.assertNotIn(c, s)
        self.assertEqual(unsafe_filename(s), n)
        self.assertEqual(safe_filename(n), s)
        self.assertEqual(safe_filename("plain_name-1"), "plain_name-1")

    def test_colon_name_writes_plain_file_and_round_trips(self):
        st = Stream([{"obs": {"a": 1}}, {"obs": {"a": 2}}], meta={"k": "v"})
        with tempfile.TemporaryDirectory() as d:
            p = save_stream(Path(d) / "leg:armed_c:3.jsonl.gz", st)
            self.assertNotIn(":", p.name)
            self.assertTrue(p.is_file())
            self.assertEqual([f.name for f in Path(d).iterdir()], [p.name])
            back = load_stream(p)
            self.assertEqual(back.meta, {"k": "v"})
            self.assertEqual(len(back.records), 2)
            q = maybe_save(st, d, "x:y")
            self.assertTrue(Path(q).is_file())
            self.assertNotIn(":", Path(q).name)


if __name__ == "__main__":
    unittest.main()
