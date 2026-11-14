"""Handicap fix of 2026-11-15 for Greywatch: aim down sights, opt in key ``ads_on_aim``.

No game is launched. The adapter is built without ``launch`` and fed a fake CDP that records
what would be sent to the page and answers with a hand built hook reply. The page side
wrapper ``hook/ufa_ads.js`` is run in Node against a stub of the frozen hook's input wrapper.

    bridges/piqueserver/.venv/Scripts/python.exe -m unittest ufa.adapters.greywatch.tests.test_ads_on_aim -v
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import types
import unittest
from pathlib import Path

from ufa.contract import Action
from ufa.adapters.greywatch import adapter as gw

REPO = Path(__file__).resolve().parents[4]
HOOK = Path(gw.__file__).resolve().parent / "hook"


def raw_reply() -> dict:
    return {
        "tick": 8, "pos": [10.0, 2.0, 20.0], "clock": 0.1333, "state": "playing", "winner": None,
        "bots": [], "events": [],
        "yaw": 0.0, "pitch": 0.0, "hp": 100, "hpMax": 100, "weapon": "rifle", "ammo": 30,
        "alive": True, "crouched": False, "fov": 0.95, "map": "hollowmere", "team": 0,
        "tickets": [100, 100], "points": [], "grounded": True, "fireNeedsRelease": False,
        "eye": [10.0, 3.55, 20.0], "reloading": False, "mag": 30, "floorY": 2.0, "seat": 0,
        "rendered": 8, "renderErrors": 0, "renderError": None,
    }


class FakeCDP:
    def __init__(self, answer="ok"):
        self.sent: list[str] = []
        self.answer = answer

    def eval(self, expr, timeout=60.0):
        self.sent.append(expr)
        if expr.startswith("__ufa.step("):
            return json.dumps(raw_reply())
        return self.answer


def git_head(rel: str) -> bytes | None:
    try:
        return subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=REPO, capture_output=True,
                              check=True).stdout
    except Exception:
        return None


def head_module() -> types.ModuleType | None:
    """adapter.py exactly as committed at git HEAD, or None when git cannot give it."""
    src = git_head("ufa/adapters/greywatch/adapter.py")
    if src is None:
        return None
    mod = types.ModuleType("greywatch_adapter_head")
    mod.__file__ = gw.__file__
    exec(compile(src.decode("utf-8"), "greywatch_adapter_head", "exec"), mod.__dict__)
    return mod


def make(mod, config=None):
    a = mod.GreywatchAdapter()
    a.config = {"max_steps": 0, "width": 1280, "height": 720, **(config or {})}
    a._cdp = FakeCDP()
    if config and config.get("ads_on_aim"):
        a._ads = True                     # what launch() sets from the same key
    return a


def sent_step(a, action):
    a.step(action)
    expr = a._cdp.sent[-1]
    assert expr.startswith("__ufa.step(") and expr.endswith(")")
    return expr, json.loads(expr[len("__ufa.step("):-1])


ACTIONS = [Action(), Action(look=(4.0, -1.5), fire=1), Action(turn=1, move=1),
           Action(look=(0.0, 0.0))]


class OffIsOld(unittest.TestCase):
    """With the key absent or false the adapter sends and claims exactly what HEAD does."""

    def setUp(self):
        self.old = head_module()
        if self.old is None:
            self.skipTest("git HEAD copy not available")

    def test_step_payload_identical(self):
        for cfg in (None, {"ads_on_aim": False}):
            for act in ACTIONS:
                new_expr, new = sent_step(make(gw, cfg), act)
                old_expr, _ = sent_step(make(self.old, cfg), act)
                self.assertEqual(new_expr, old_expr)
                self.assertNotIn("ads", new)

    def test_capabilities_identical(self):
        for cfg in (None, {"ads_on_aim": False}):
            self.assertEqual(json.dumps(make(gw, cfg).capabilities()),
                             json.dumps(make(self.old, cfg).capabilities()))

    def test_default_flag_off(self):
        self.assertFalse(gw.GreywatchAdapter()._ads)

    def test_page_hook_files_unchanged(self):
        # The served page and the hook manifest hash only ufa_init.js and ufa_hook.js.
        norm = lambda b: b.replace(b"\r\n", b"\n")
        for name in ("ufa_hook.js", "ufa_init.js", "apply_hook.py"):
            head = git_head(f"ufa/adapters/greywatch/hook/{name}")
            if head is None:
                self.skipTest("git HEAD copy not available")
            self.assertEqual(hashlib.sha256(norm((HOOK / name).read_bytes())).hexdigest(),
                             hashlib.sha256(norm(head)).hexdigest(), name)


class On(unittest.TestCase):
    def test_flag_follows_look(self):
        a = make(gw, {"ads_on_aim": True})
        self.assertIs(sent_step(a, Action(look=(4.0, -1.5), fire=1))[1]["ads"], True)
        self.assertIs(sent_step(a, Action(look=(0.0, 0.0)))[1]["ads"], True)  # on target, aiming
        self.assertIs(sent_step(a, Action())[1]["ads"], False)
        self.assertIs(sent_step(a, Action(turn=1, move=1, fire=1))[1]["ads"], False)

    def test_other_fields_unchanged(self):
        a, b = make(gw, {"ads_on_aim": True}), make(gw)
        for act in ACTIONS:
            on, off = sent_step(a, act)[1], sent_step(b, act)[1]
            on.pop("ads")
            self.assertEqual(on, off)

    def test_capabilities_mark(self):
        caps = make(gw, {"ads_on_aim": True}).capabilities()
        self.assertIs(caps["ads_on_aim"], True)
        self.assertIn("ads_on_aim is on", caps["notes"])
        off = make(gw).capabilities()
        self.assertEqual(caps["obs"], off["obs"])          # no new observation key is claimed
        self.assertEqual(caps["actions"], off["actions"])

    def test_wire_raises_on_missing_hook(self):
        gw.GreywatchAdapter._wire_ads(FakeCDP("ok"))
        with self.assertRaises(RuntimeError):
            gw.GreywatchAdapter._wire_ads(FakeCDP("no_hook"))


STUB = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const out = {};
function run() { return eval(src); }
global.window = {};
out.no_hook = run();
// A stub of what ufa_hook.js installs: its wrapper writes i.ads = false every tick.
const i = { ads: true, update() { this.ads = false; } };
const p = { alive: true, boltHeld: false };
const g = { input: i, player: p, driving: null };
const U = { g: g, act: null };
window.__ufa = U;
out.first = run();
const wrapped = i.update;
out.second = run();
out.single_wrap = (i.update === wrapped);
const tick = (act) => { U.act = act; i.update(); return i.ads; };
out.null_act = tick(null);
out.no_flag = tick({ move: 0 });
out.flag_false = tick({ ads: false });
out.flag_true = tick({ ads: true });
out.flag_truthy_not_true = tick({ ads: 1 });
p.boltHeld = true; out.bolt = tick({ ads: true }); p.boltHeld = false;
g.driving = {}; out.driving = tick({ ads: true }); g.driving = null;
p.alive = false; out.dead = tick({ ads: true }); p.alive = true;
out.again = tick({ ads: true });
console.log(JSON.stringify(out));
"""


class PageWrapper(unittest.TestCase):
    def test_wrapper_in_node(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node not on PATH")
        with tempfile.TemporaryDirectory() as d:
            stub = Path(d) / "stub.js"
            stub.write_text(STUB, encoding="utf-8")
            r = subprocess.run([node, str(stub), str(HOOK / "ufa_ads.js")], capture_output=True,
                               text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["no_hook"], "no_hook")
        self.assertEqual(out["first"], "ok")
        self.assertEqual(out["second"], "ok")
        self.assertIs(out["single_wrap"], True)
        for k in ("null_act", "no_flag", "flag_false", "flag_truthy_not_true", "bolt", "driving",
                  "dead"):
            self.assertIs(out[k], False, k)
        self.assertIs(out["flag_true"], True)
        self.assertIs(out["again"], True)


if __name__ == "__main__":
    unittest.main()
