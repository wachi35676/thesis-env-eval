"""Contract 1.4, Cube 2: Sauerbraten: canned telemetry diff test (no game, no WSL, no build).

The adapter.py of the base commit 38218335 and the dated revision ``adapter_c14_r20261124`` of this
branch are fed the same canned hook replies (field names from the hook's own state writer,
hook/ufa_hook.cpp 320 to 334) through a fake channel set on the instance, which records every line sent
to the game. Group ``contract_1_4`` off, under every GROUP_SETS entry: observations, events,
capabilities and sent lines byte equal. Group on: equal after ``strip_1_4``, the same sent lines, every
observation valid under ``EpisodeValidator14``, on_ground the game's own floor test on physstate, and
episode.outcome never present (not claimed).

The static items declaration (decision H400 ruling 2) is tested in both branches, declared and not
declared, with a reply that agrees and a reply that contradicts, and it is shown that the claim never
follows a reply. ``adapter.py`` itself must be byte equal to the base commit, because the reflex trial
R-1d pins it. Written 2026-11-24 for the planting rollout.
"""
from __future__ import annotations

import copy
import importlib
import subprocess
import unittest
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import BASE, GROUP_SETS, REPO, _load_new, _load_old, j

GAME = "cube_2_sauerbraten"
REVISION = "ufa.adapters.cube_2_sauerbraten.adapter_c14_r20261124"
ITEMS = [{"id": 3, "kind": "H", "o": [100.0, 50.0, 24.0], "sp": 1},
         {"id": 7, "kind": "RL", "o": [10.0, -5.0, 30.0], "sp": 0}]


def c2_raw(t: int, *, physstate: Any = 4, intermission: int = 0, items: bool = False,
           events: list | None = None) -> dict[str, Any]:
    p: dict[str, Any] = {"cn": 0, "state": 0, "o": [10.0 + t, 20.0, 38.0], "yaw": 30.0 + t, "pitch": 5.0,
                         "vel": [80.0, 0.0, 0.0], "health": 100 - t, "maxhealth": 100, "armour": 25,
                         "gunname": "fist" if t == 3 else "pistol", "ammo": 40 - t, "frags": 0, "deaths": 0,
                         "eyeheight": 14.0, "ammo_all": [1, 0, 0, 0, 0, 0, 40], "armourtype": 0, "quad": 0,
                         "totaldamage": 0, "totalshots": t}
    if physstate is not None:
        p["physstate"] = physstate
    r: dict[str, Any] = {"tick": 100 + 8 * t, "step": t, "millis": 1000 + 133 * t, "map": "complex", "mode": 0,
                         "intermission": intermission, "timeleft_ms": 600000 - 133 * t, "mainmenu": 0, "p": p,
                         "others": [{"cn": 1, "ai": 1, "team": "", "o": [100.0, 50.0, 38.0], "eyeheight": 14.0,
                                     "health": 100, "state": 0, "teammate": 0, "los": 1, "name": "bot1",
                                     "skill": 60, "frags": 0, "armour": 0, "yaw": 90.0}],
                         "events": events or [], "fovx": 100.0, "fovy": 83.6, "aspect": 1.33333}
    if items:
        r["items"] = copy.deepcopy(ITEMS)
    return r


def _seq(end: str, items: bool = False) -> tuple[list[dict[str, Any]], int]:
    pick = [{"type": "pickup", "tick": 116, "source": 0, "target": None, "amount": None, "detail": {"kind": "H"}}]
    raws = [c2_raw(0, items=items), c2_raw(1, physstate=1, items=items),
            c2_raw(2, physstate=3, events=pick, items=items), c2_raw(3, physstate=0, items=items),
            c2_raw(4, physstate=2, items=items)]
    if end == "intermission":
        return raws + [c2_raw(5, intermission=1, items=items)], 0
    if end == "cap":
        return raws + [c2_raw(5, physstate=5, items=items)], 5
    raise ValueError(end)


ENDS = ("intermission", "cap")


class FakeChannel:
    """sock.sendall / sock.settimeout and recv, as ``_send_raw`` and ``_call`` use them."""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.sent: list[bytes] = []
        self._it = iter(replies)
        self.sock = self

    def settimeout(self, t: float) -> None:
        pass

    def sendall(self, b: bytes) -> None:
        self.sent.append(bytes(b))

    def recv(self, timeout: float = 0) -> dict[str, Any]:
        return copy.deepcopy(next(self._it))


def _new():
    return importlib.import_module(REVISION)


def make(mod, groups, replies, max_steps: int = 0, claim_items: bool = False):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"map": "complex", "mode": 0, "bots": 3, "skill": 60, "autorespawn": 0, "render_every": 0,
                "width": 640, "height": 480, "connect_timeout": 90.0, "max_steps": max_steps,
                "memory_guard": True, "binary": "./bin_unix/linux_64_client_ufa", "home_dir": "/tmp/h",
                "ufa_bugs": [], "claim_items": claim_items}
    a._ch = FakeChannel(replies)
    return a


def run_c2(mod, groups, end: str, *, items: bool = False, claim_items: bool = False):
    replies, max_steps = _seq(end, items)
    a = make(mod, groups, replies, max_steps, claim_items)
    obs = [copy.deepcopy(a.reset(8803105))]
    for i in range(5):
        act = Action(move=1, fire=i % 2, look=(1.5, -0.5)) if i == 2 else Action(move=1 + i % 4, fire=i % 2,
                                                                                    jump=int(i == 0), turn=1)
        o, _ = a.step(act)
        obs.append(copy.deepcopy(o))
    return obs, a._ch.sent, a.capabilities()


class Cube2Diff(unittest.TestCase):
    def test_adapter_py_is_untouched(self):
        """The reflex trial R-1d pins adapter.py and __init__.py: both must equal the base commit."""
        for f in ("adapter.py", "__init__.py"):
            rel = f"ufa/adapters/{GAME}/{f}"
            base = subprocess.run(["git", "rev-parse", f"{BASE}:{rel}"], cwd=REPO, capture_output=True, text=True)
            if base.returncode != 0:
                self.skipTest("base commit not available")
            now = subprocess.run(["git", "hash-object", rel], cwd=REPO, capture_output=True, text=True)
            self.assertEqual(base.stdout.strip(), now.stdout.strip(), rel)

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _new()
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_c2(old, g, end)
                    o_new, s_new, c_new = run_c2(new, g, end)
                    self.assertEqual(j(o_old), j(o_new))
                    self.assertEqual(s_old, s_new)
                    self.assertEqual(j(c_old), j(c_new))
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_c2(new, g | {"contract_1_4"}, end)
                    self.assertEqual(s_old, s_on)
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertNotIn("episode.outcome", c_on["obs"])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                        self.assertNotIn("outcome", o["episode"])
                        self.assertEqual(set(o["extra"]) - set(o_old[0]["extra"]), {"move_state"})
                    self.assertTrue(o_on[-1]["episode"]["done"])

    def test_on_ground_is_the_game_floor_test(self):
        o, _s, _c = run_c2(_new(), frozenset({"contract_1_4"}), "cap")
        # physstate 4, 1, 3, 0, 2, 5 against PHYS_SLOPE 3
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, False, True, False, False, True])
        for x in o:
            self.assertIsNone(x["extra"]["move_state"]["wall_contact"])
            self.assertIsNone(x["extra"]["move_state"]["on_ladder"])
            self.assertNotIn("mode", x["extra"]["move_state"])
            self.assertNotIn("objective", x["extra"])

    def test_physstate_missing_or_not_an_int_gives_null(self):
        from ufa.adapters.cube_2_sauerbraten import c14
        for bad in (None, True, 3.0, "4"):
            raw = c2_raw(0, physstate=bad)
            obs = {"extra": {}, "episode": {"done": False, "reason": None}}
            c14.post_obs(raw, obs, {})
            self.assertIsNone(obs["extra"]["move_state"]["on_ground"], bad)

    def test_plain_slug_has_no_contract_1_4(self):
        """The trap the freeze note names: the unchanged adapter.py with the group on is plain 1.3."""
        _o, _s, c = run_c2(_load_new(GAME), frozenset({"contract_1_4"}), "cap")
        self.assertNotIn("contract", c)

    # ---------------------------------------------------------------- the static items declaration
    def test_items_not_declared_claim_removed_and_capabilities_difference(self):
        new = _new()
        r2 = frozenset({"items", "scale", "events"})
        _o, _s, c_off = run_c2(new, r2, "cap")
        _o, _s, c_on = run_c2(new, r2 | {"contract_1_4"}, "cap")
        self.assertIn("extra.items", c_off["obs"])          # the frozen 1.3 level declaration, not changed here
        self.assertNotIn("extra.items", c_on["obs"])
        self.assertEqual(set(c_off["obs"]) - set(c_on["obs"]), {"extra.items"})
        self.assertEqual(set(c_on["obs"]) - set(c_off["obs"]), {"extra.move_state"})
        d = c_on["contract_1_4"]["items_declaration"]
        self.assertEqual((d["declared"], d["claim_removed"]), (False, True))
        for k in set(c_off) | set(c_on):
            if k not in ("obs", "contract", "actions_1_4", "contract_1_4", "adapter_fixes"):
                self.assertEqual(j(c_off.get(k)), j(c_on.get(k)), k)
        # with the items group off there is no claim to remove
        _o, _s, c_on0 = run_c2(new, frozenset({"contract_1_4"}), "cap")
        d0 = c_on0["contract_1_4"]["items_declaration"]
        self.assertEqual((d0["declared"], d0["claim_removed"]), (False, False))
        self.assertNotIn("extra.items", c_on0["obs"])

    def test_items_not_declared_and_sent_is_refused(self):
        from ufa.adapters.cube_2_sauerbraten.c14 import C14ItemsRefused
        new = _new()
        for g in (frozenset({"contract_1_4"}), frozenset({"items", "scale", "events", "contract_1_4"})):
            with self.subTest(groups=sorted(g)):
                with self.assertRaises(C14ItemsRefused):          # at reset
                    run_c2(new, g, "cap", items=True)
                a = make(new, g, [c2_raw(0), c2_raw(1, items=True)])     # at a later step
                a.reset(8803105)
                with self.assertRaises(C14ItemsRefused):
                    a.step(Action(move=1))

    def test_items_declared_and_sent_passes_and_keeps_the_claim(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _new()
        for g in (frozenset(), frozenset({"items", "scale", "events"})):
            with self.subTest(groups=sorted(g)):
                o_old, s_old, _c = run_c2(old, g, "cap", items=True, claim_items=True)
                o_on, s_on, c_on = run_c2(new, g | {"contract_1_4"}, "cap", items=True, claim_items=True)
                self.assertEqual(s_old, s_on)
                self.assertIn("extra.items", c_on["obs"])
                d = c_on["contract_1_4"]["items_declaration"]
                self.assertEqual((d["declared"], d["claim_removed"]), (True, False))
                self.assertEqual(validate_capabilities_1_4(c_on), [])
                self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                v = EpisodeValidator14(c_on)
                for o in o_on:
                    self.assertEqual(v(o), [])
                    self.assertEqual(len(o["extra"]["items"]), 2)

    def test_items_declared_and_not_sent_is_refused(self):
        from ufa.adapters.cube_2_sauerbraten.c14 import C14ItemsRefused
        new = _new()
        with self.assertRaises(C14ItemsRefused):
            run_c2(new, frozenset({"contract_1_4"}), "cap", items=False, claim_items=True)
        a = make(new, frozenset({"contract_1_4"}), [c2_raw(0, items=True), c2_raw(1)], claim_items=True)
        a.reset(8803105)
        with self.assertRaises(C14ItemsRefused):
            a.step(Action(move=1))

    def test_the_shipped_hook_sends_no_items(self):
        """The constant of c14.py is a fact of the shipped hook file, and the default launch declares none."""
        from ufa.adapters.cube_2_sauerbraten import c14
        src = (REPO / "ufa" / "adapters" / GAME / "hook" / "ufa_hook.cpp").read_text(encoding="utf-8")
        self.assertNotIn("items", src)
        self.assertIs(c14.SHIPPED_HOOK_SENDS_ITEMS, False)
        self.assertIs(c14.items_declared({}), c14.SHIPPED_HOOK_SENDS_ITEMS)
        self.assertIs(c14.items_declared(None), False)
        self.assertIs(c14.items_declared({"claim_items": False}), False)
        self.assertIs(c14.items_declared({"claim_items": True}), True)

    def test_the_claim_never_follows_a_reply(self):
        """The capabilities are the same before any reply and after replies with or without items."""
        from ufa.adapters.cube_2_sauerbraten.c14 import C14ItemsRefused
        new = _new()
        g = frozenset({"items", "scale", "events", "contract_1_4"})
        for claim in (False, True):
            a = make(new, g, [c2_raw(0, items=claim), c2_raw(1, items=claim)], claim_items=claim)
            before = j(a.capabilities())
            a.reset(8803105)
            self.assertEqual(before, j(a.capabilities()))
            a.step(Action(move=1))
            self.assertEqual(before, j(a.capabilities()))
            b = make(new, g, [c2_raw(0, items=not claim)], claim_items=claim)
            before = j(b.capabilities())
            with self.assertRaises(C14ItemsRefused):
                b.reset(8803105)
            self.assertEqual(before, j(b.capabilities()))

    def test_the_1_3_path_is_not_changed(self):
        """With contract_1_4 off nothing is refused and nothing differs from the base commit, items or not."""
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        new = _new()
        for g in GROUP_SETS:
            for items in (False, True):
                for claim in (False, True):
                    with self.subTest(groups=sorted(g), items=items, claim=claim):
                        a = run_c2(old, g, "cap", items=items, claim_items=claim)
                        b = run_c2(new, g, "cap", items=items, claim_items=claim)
                        self.assertEqual(j(a[0]), j(b[0]))
                        self.assertEqual(a[1], b[1])
                        self.assertEqual(j(a[2]), j(b[2]))


if __name__ == "__main__":
    unittest.main()
