"""Contract 1.4, astra_floor: canned telemetry diff test (no game, no browser, no dev server).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned page replies
(field names from the hook's own ``state()``, hook/ufa_hook.js) through a fake CDP object that records
every ``call`` and every ``eval``. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations,
events, capabilities and every message sent byte equal. Group on: capabilities valid, the messages are
the old ones plus exactly one evaluation of ``hook/ufa_c14.js`` per page load (after the boot wait,
before ``__ufa.reset``), observations equal after ``strip_1_4`` (the buy events are added whole and
marked), every observation valid under ``EpisodeValidator14``, and the outcome per end. The page script
itself is checked by ufa/tests/js/test_c14_astra_floor.js (run here through node when node is found).
"""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, REPO, _load_new, _load_old, j

GAME = "astra_floor"
C14_MARK = "window.__ufaC14"


def af_raw(n: int, *, mode: str = "playing", wave: int = 1, remaining: int = 9, pending: int = 6, cash: int = 500,
           ev: list | None = None) -> dict[str, Any]:
    return {"frame": 100 + 8 * n, "mode": mode, "wave": wave, "health": 0 if mode == "dead" else 100 - n,
            "armor": 0, "maxArmor": 100, "stamina": 100, "cash": cash, "kills": n // 2, "remaining": remaining,
            "pending": pending, "weapon": "Pistol", "weaponIndex": 0, "ammo": 12 - n % 4, "reserve": 60,
            "reloading": False, "grenades": 2, "medicalKits": 1, "owned": [True, False, False, False],
            "pos": [0.5 * n, 0.0, -1.0], "vel": [0.0, 0.0, 0.0], "eye_y": 1.7, "clock": 2.0 + n * 8 / 60,
            "yaw": 0.1 * n, "pitch": 0.0, "fov": 70.0, "aspect": 1.7778,
            "enemies": [{"id": 1, "kind": 0, "pos": [5.0, 0.0, 5.0], "hp": 40, "max": 40, "dead": False, "los": True,
                         "yaw": 0.3, "aim": 1.1}],
            "fireNeedsRelease": True, "events": ev or [], "errors": 0}


def script(end: str) -> list[dict[str, Any]]:
    return [af_raw(0, remaining=9, pending=9),
            af_raw(1, remaining=9, pending=7),
            af_raw(2, remaining=8, pending=5,
                   ev=[{"type": "kill", "frame": 114, "source": "player", "target": 1, "amount": None,
                        "detail": {"kind": 0}}]),
            af_raw(3, wave=2, remaining=12, pending=12, cash=650,
                   ev=[{"type": "round_start", "frame": 124, "source": None, "target": None, "amount": None,
                        "detail": {"wave": 2}}]),
            af_raw(4, wave=2, remaining=12, pending=11, cash=650),
            af_raw(5, wave=7, mode="won", remaining=0, pending=0) if end == "won" else
            af_raw(5, wave=2, mode="dead", remaining=12, pending=10) if end == "death" else
            af_raw(5, wave=2, remaining=12, pending=10)]


#: the page script's purchase block per state (index = reset 0, steps 1..5); the sale is in the shop
#: step between wave 1 and wave 2 (step 3)
BUYS = {3: [{"item": "ammo", "price": 100}]}


class FakeCDP:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = iter(enumerate(rows))
        self.sent: list[Any] = []
        self.installed = False

    def call(self, method: str, params: Any = None, timeout: float = 60.0) -> dict[str, Any]:
        self.sent.append(["call", method, params])
        return {}

    def eval(self, expr: str, timeout: float = 60.0) -> Any:
        self.sent.append(["eval", expr])
        if expr.startswith("location.search"):
            return True
        if C14_MARK in expr:
            r = "already" if self.installed else "installed"
            self.installed = True
            return r
        i, r = next(self.rows)
        if self.installed:
            r = dict(r, c14={"buys": BUYS.get(i, [])})
        return json.dumps(r)


def run(mod, groups, end: str):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"difficulty": "normal", "buy": ["ammo"], "max_steps": 5 if end == "cap" else 0, "width": 960,
                "height": 540, "boot_timeout": 5.0, "bug_obs": False}
    a._shop_ammo = False
    a._http_port = 40100
    a._cdp = FakeCDP(script(end))
    obs = [a.reset(8801771)]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2, turn=1)
        o, _ = a.step(act)
        obs.append(o)
    return obs, a._cdp.sent, a.capabilities()


class AstraFloorDiff(unittest.TestCase):
    ENDS = {"won": "won", "death": "lost", "cap": "unknown"}

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _load_new(GAME)
        for g in GROUP_SETS:
            for end, want in self.ENDS.items():
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run(old, g, end)
                    o_new, s_new, c_new = run(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(j(s_old), j(s_new))
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    self.assertFalse(any(C14_MARK in str(x) for x in s_new))
                    o_on, s_on, c_on = run(new, g | {"contract_1_4"}, end)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    # the old messages plus exactly one page script evaluation, after the boot wait and
                    # before __ufa.reset
                    inst = [k for k, x in enumerate(s_on) if C14_MARK in str(x)]
                    self.assertEqual(len(inst), 1)
                    self.assertEqual(j(s_old), j(s_on[:inst[0]] + s_on[inst[0] + 1:]))
                    self.assertTrue(s_on[inst[0] - 1][1].startswith("location.search"))
                    self.assertIn("__ufa.reset", s_on[inst[0] + 1][1])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["outcome"], want)
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))

    def test_buy_events_and_wave_row(self):
        o, _s, c = run(_load_new(GAME), frozenset({"contract_1_4"}), "death")
        self.assertIn("events.pickup.via_buy", c["obs"])
        self.assertNotIn("extra.move_state", c["obs"])
        buys = [(k, e) for k, x in enumerate(o) for e in x["events"]
                if isinstance(e.get("detail"), dict) and e["detail"].get("via") == "buy"]
        self.assertEqual(len(buys), 1)
        k, e = buys[0]
        self.assertEqual(k, 3)
        self.assertEqual((e["type"], e["source"], e["tick"]), ("pickup", "self", o[3]["tick"]))
        self.assertEqual(e["detail"], {"via": "buy", "item": "ammo", "price": 100.0, "c14": "event"})
        rows = [x["extra"]["objective"][0] for x in o]
        self.assertEqual([r["count"] for r in rows], [1, 1, 1, 2, 2, 2])
        self.assertEqual([r["enemies_left"] for r in rows], [9, 9, 8, 12, 12, 12])
        self.assertEqual([r["spawn_pending"] for r in rows], [9, 7, 5, 12, 11, 10])
        self.assertTrue(all(r["goal"] == 7 and r["kind"] == "wave" and r["timer_s"] is None for r in rows))
        self.assertEqual(rows[-1]["state"], "dead")

    def test_install_refuses_a_page_without_the_hook(self):
        from ufa.adapters.astra_floor import c14

        class NotReady:
            def eval(self, expr, timeout=30):
                return "not_ready"
        with self.assertRaises(RuntimeError):
            c14.install(NotReady())

    def test_page_script_offline_in_node(self):
        node = shutil.which("node") or (r"C:\Program Files\nodejs\node.exe"
                                        if Path(r"C:\Program Files\nodejs\node.exe").exists() else None)
        if node is None:
            self.skipTest("node not found")
        r = subprocess.run([node, str(REPO / "ufa" / "tests" / "js" / "test_c14_astra_floor.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("ALL_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
