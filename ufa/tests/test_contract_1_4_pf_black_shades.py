"""Contract 1.4, Black Shades (rebuild pilot): canned telemetry diff test (no game, no build run).

The adapter.py of the base commit 38218335 and of this branch are driven through a whole episode,
``launch`` included, with every side effect stubbed: ``find_free_port``, ``ProcessGroup``, ``Xvfb``,
``run_wsl`` and ``JsonLineChannel`` are replaced in the module under test, and the fake game answers
with canned hook replies (field names from ``state_json`` in hook/ufa_hook.cpp). The fake game adds the
c14 hook's ``"c14"`` marker only when the launch env carries ``UFA_BS_C14=1``, as the c14 hook does.

* group ``contract_1_4`` off, under every GROUP_SETS entry: observations, events, capabilities, every
  message to the game, and the argv, cwd and env of the launch are byte equal (old against new);
* group on: ``validate_capabilities_1_4`` is clean, ``strip_1_4`` gives the old observation,
  ``EpisodeValidator14`` is clean, the messages are those of the group off run, the launch differs only
  by ``UFA_BS_C14=1``, and ``episode.outcome`` is never present (not claimed) at any end kind;
* fail closed: no c14 runtime configured, the shared install named as the c14 runtime, a non empty bug
  guard list (condition C2) each refuse BEFORE anything starts; a reply without the marker raises;
* static: hook/c14/ufa_hook.cpp equals hook/ufa_hook.cpp plus insertions only, each inside a block
  opened by the switch check ``if (c14()) {`` or one of the listed new declarations.
"""
from __future__ import annotations

import copy
import difflib
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, REPO, _load_new, _load_old, j

GAME = "black_shades"
HOOK = REPO / "ufa" / "adapters" / GAME / "hook"
C14_INST = "/mnt/d/wt/c14-build/black_shades/c14/work/inst"
SHARED_INST = "/mnt/d/fps-slr/adapters/work/R64227/inst"


def bs_raw(t: int, *, done: bool = False, reason: str = "", onground: Any = 1, hp: float = 100.0,
           vip_hp: float = 100.0, gun: int = 2, zoom: int = 0) -> dict[str, Any]:
    me = {"pos": [10.0 + t, 1.0, -20.0], "eye": [10.0 + t, 7.5, -20.0], "facing": [0.0, 0.0, -1.0],
          "rot": 30.0 + t, "rot2": -5.0, "vel": [0.1, 0.0, 0.2], "health": hp, "maxhealth": 100.0,
          "gun": gun, "ammo": 7, "reloads": 4, "free": 0, "anim": 0, "aiming": t % 2, "aimamount": 0.5,
          "zoom": zoom, "reloading": 0.0, "firing": t % 2}
    if t == 0:
        ev = [{"type": "round_start", "tick": 0, "source": -1, "target": -1, "amount": 0.0,
               "detail": "mission start"}]
    else:
        ev = [{"type": "weapon_fired", "tick": 8 * t, "source": 0, "target": -1, "amount": 1.0,
               "detail": "player shot (game fire routine)"}]
    if done:
        ev.append({"type": "round_end", "tick": 8 * t, "source": -1, "target": -1, "amount": 0.0,
                   "detail": reason})
    return {"tick": 8 * t, "menu": 0, "mission": 0, "score": 10 * t, "timeremaining": 50.0 - 0.1333 * t,
            "numpeople": 3, "thirdperson": 0, "self": me,
            "actors": [{"id": 1, "type": "vip", "pos": [12.0, 1.0, -25.0], "health": vip_hp, "free": 0,
                        "existing": 1, "gun": 0, "killtarget": 0, "aiming": 0, "los": 1, "torso": 4.75},
                       {"id": 2, "type": "assassin", "pos": [40.0, 1.0, -60.0], "health": 100.0, "free": 0,
                        "existing": 1, "gun": 3, "killtarget": 1, "aiming": 1, "los": 0, "torso": 4.8}],
            "events": ev, "done": done, "reason": reason, "viewdistance": 2000.0, "_onground": onground}


def _seq(end: str) -> list[dict[str, Any]]:
    """The reset reply, then 5 step replies ending as ``end``."""
    raws = [bs_raw(0), bs_raw(1, onground=0), bs_raw(2, gun=1, zoom=1), bs_raw(3), bs_raw(4, onground=None)]
    if end == "vip_killed":
        last = bs_raw(5, done=True, reason="vip_killed", vip_hp=0.0)
    elif end == "death":
        last = bs_raw(5, done=True, reason="death", hp=0.0)
    elif end == "level_complete":
        last = bs_raw(5, done=True, reason="level_complete")
    elif end == "cap":
        last = bs_raw(5)
    else:
        raise ValueError(end)
    return raws + [last]


ENDS = ("vip_killed", "death", "level_complete", "cap")


class FakeProc:
    def poll(self):
        return None


class World:
    """Records every side effect of a launch and plays the canned game."""

    def __init__(self, raws: list[dict[str, Any]], marker: str = "env") -> None:
        self.raws = list(raws)
        self.marker = marker            # "env": as the c14 hook; "never"; "reset_only"
        self.calls: list[Any] = []      # every stubbed side effect, in order
        self.sent: list[Any] = []       # every message to the game
        self.c14_env = False
        world = self

        class PG:
            def __init__(self, label="ufa", **kw):
                world.calls.append(("ProcessGroup", label, sorted(kw.items())))

            def start(self, argv, *, cwd=None, env=None, wsl=False, log_path=None, **kw):
                world.calls.append(("start", list(argv), cwd, list((env or {}).items()), wsl, log_path))
                world.c14_env = (env or {}).get("UFA_BS_C14") == "1"
                return FakeProc()

            def close(self):
                world.calls.append(("procs.close",))

        class XV:
            def __init__(self, n, procs, width=None, height=None):
                world.calls.append(("Xvfb", n, width, height))
                self.n = n

            def start(self):
                world.calls.append(("Xvfb.start",))

            def env(self):
                return {"DISPLAY": f":{self.n}"}

        class R:
            def __init__(self, out):
                self.stdout = out

        def run_wsl(cmd, timeout=30.0, **kw):
            world.calls.append(("run_wsl", cmd, timeout))
            if "-lock" in cmd:
                return R("free\n")
            if cmd.startswith("ss "):
                return R("up\n")
            return R("")

        def find_free_port(lo, hi, **kw):
            world.calls.append(("find_free_port", lo, hi))
            return lo

        class Ch:
            def request(self, msg, timeout=0):
                world.sent.append(copy.deepcopy(msg))
                r = copy.deepcopy(world.raws.pop(0))
                g = r.pop("_onground")
                n = len(world.sent)
                if world.c14_env and (world.marker == "env" or (world.marker == "reset_only" and n == 1)):
                    r["c14"] = {"v": 1} if g is None else {"v": 1, "onground": g}
                return r

            def send(self, msg):
                world.sent.append(copy.deepcopy(msg))

            def close(self):
                world.calls.append(("channel.close",))

        class JLC:
            @staticmethod
            def connect(host, port, timeout=30.0, io_timeout=None, alive=None):
                world.calls.append(("connect", host, port, timeout, io_timeout))
                return Ch()

        self.stubs = {"ProcessGroup": PG, "Xvfb": XV, "run_wsl": run_wsl, "find_free_port": find_free_port,
                      "JsonLineChannel": JLC}


def run_bs(mod, groups, end: str = "cap", *, extra_cfg: dict | None = None, marker: str = "env"):
    w = World(_seq(end), marker)
    cfg = {"adapter_fixes": sorted(groups), **(extra_cfg or {})}
    with mock.patch.multiple(mod, **w.stubs):
        a = mod.ADAPTER_CLASS()
        obs = []
        try:
            a.launch(8801999, cfg)
            obs.append(a.reset(8801999))
            for i in range(5):
                o, _ = a.step(Action(move=1 + i % 4, turn=0 if i == 2 else i % 3, fire=i % 2, crouch=int(i == 3),
                                     reload=int(i == 4), look=(1.5, -0.5) if i == 2 else None))
                obs.append(o)
        finally:
            a.close()
        caps = a.capabilities()
    return obs, caps, w


def _starts(w: World) -> list[Any]:
    return [c for c in w.calls if c[0] == "start"]


class BlackShadesDiff(unittest.TestCase):
    def _mods(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(GAME)

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old, new = self._mods()
        for g in GROUP_SETS:
            for end in ENDS:
                for extra in ({}, {"work_inst": C14_INST}):
                    with self.subTest(groups=sorted(g), end=end, cfg=extra):
                        o_old, c_old, w_old = run_bs(old, g, end, extra_cfg=extra)
                        o_new, c_new, w_new = run_bs(new, g, end, extra_cfg=extra)
                        self.assertEqual(j(o_old), j(o_new))                 # observations and events
                        self.assertEqual(j(c_old), j(c_new))                 # capabilities
                        self.assertEqual(j(w_old.sent), j(w_new.sent))       # every message to the game
                        self.assertEqual(j(w_old.calls), j(w_new.calls))     # argv, cwd, env, every wsl call
                        self.assertNotIn("contract", c_new)
                        self.assertFalse(w_new.c14_env)
                        self.assertTrue(all("c14" not in j(o) for o in o_new))
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end, group="on"):
                    o_old, c_old, w_old = run_bs(old, g, end, extra_cfg={"work_inst": C14_INST})
                    o_on, c_on, w_on = run_bs(new, g | {"contract_1_4"}, end, extra_cfg={"work_inst": C14_INST})
                    self.assertEqual(c_on.get("contract"), "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertNotIn("episode.outcome", c_on["obs"])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [])
                        self.assertNotIn("outcome", o["episode"])
                        self.assertNotIn("c14", o["extra"])
                    self.assertEqual(o_on[-1]["episode"]["done"], end != "cap")
                    self.assertEqual(j(w_old.sent), j(w_on.sent))          # no zoom field is ever sent
                    # the launch: same calls, the env differs only by the switch
                    (s_old,), (s_on,) = _starts(w_old), _starts(w_on)
                    self.assertEqual(s_old[1], [f"{C14_INST}/bin/blackshades"])
                    self.assertEqual(s_old[1], s_on[1])
                    self.assertEqual(s_old[2], s_on[2])
                    env_on = dict(s_on[3])
                    self.assertEqual(env_on.pop("UFA_BS_C14"), "1")
                    self.assertEqual(dict(s_old[3]), env_on)
                    self.assertNotIn("UFA_BUGS", env_on)
                    self.assertEqual([c for c in w_old.calls if c[0] != "start"],
                                     [c for c in w_on.calls if c[0] != "start"])

    def test_fields_come_from_the_hook(self):
        _old, new = self._mods()
        o, _c, _w = run_bs(new, frozenset({"contract_1_4"}), "vip_killed", extra_cfg={"work_inst": C14_INST})
        self.assertEqual([x["extra"]["move_state"]["on_ground"] for x in o], [True, False, True, True, None, True])
        self.assertTrue(all(x["extra"]["move_state"]["wall_contact"] is None
                            and x["extra"]["move_state"]["on_ladder"] is None for x in o))
        raws = _seq("vip_killed")
        self.assertEqual([x["extra"]["objective"] for x in o],
                         [[{"id": "protect_vip", "kind": "other", "progress": None, "timer_s": r["timeremaining"],
                            "owner": None, "state": None}] for r in raws])

    def test_refusals_before_any_start(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        for extra in ({}, {"work_inst": None}, {"work_inst": ""}, {"work_inst": SHARED_INST},
                      {"work_inst": SHARED_INST + "/"}, {"work_inst": C14_INST, "ufa_bugs": ["x"]}):
            with self.subTest(cfg=extra):
                w = World(_seq("cap"))
                with mock.patch.multiple(new, **w.stubs):
                    a = new.ADAPTER_CLASS()
                    with self.assertRaises(RuntimeError):
                        a.launch(8801999, {"adapter_fixes": sorted(on), **extra})
                self.assertEqual(w.calls, [])
                self.assertEqual(w.sent, [])
        # the same config with the group off launches as before (no refusal)
        w = World(_seq("cap"))
        with mock.patch.multiple(new, **w.stubs):
            new.ADAPTER_CLASS().launch(8801999, {"adapter_fixes": []})
        self.assertTrue(_starts(w))

    def test_missing_marker_raises(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        with self.assertRaisesRegex(RuntimeError, "c14 marker"):
            run_bs(new, on, extra_cfg={"work_inst": C14_INST}, marker="never")
        with self.assertRaisesRegex(RuntimeError, "c14 marker"):
            run_bs(new, on, extra_cfg={"work_inst": C14_INST}, marker="reset_only")


#: new declarations of hook/c14/ufa_hook.cpp outside the switch blocks (listed, checked exactly)
ALLOWED_DECLS = [
    ["// contract 1.4: the switch UFA_BS_C14, read once; every addition below runs only when it is set",
     "int g_c14 = -1;              // -1 unknown, 0 off, 1 on",
     "int g_prev_zoom;             // zoom action of the previous step (switch only)",
     "bool g_zoom_down;            // a right press was delivered and not yet released (switch only)"],
    ["",
     "bool c14()",
     "{",
     "\tif (g_c14 < 0) {",
     "\t\tconst char* v = std::getenv(\"UFA_BS_C14\");",
     "\t\tg_c14 = (v && std::strcmp(v, \"1\") == 0) ? 1 : 0;",
     "\t}",
     "\treturn g_c14 == 1;",
     "}"],
]


def _lines(p: Path) -> list[str]:
    return p.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")


class HookStatic(unittest.TestCase):
    def test_c14_hook_is_the_old_hook_plus_switch_guarded_insertions(self):
        old = _lines(HOOK / "ufa_hook.cpp")
        new = _lines(HOOK / "c14" / "ufa_hook.cpp")
        sm = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
        ops = [op for op in sm.get_opcodes() if op[0] != "equal"]
        self.assertTrue(ops)
        self.assertTrue(all(op[0] == "insert" for op in ops), ops)   # no existing line changed or removed
        self.assertEqual(sum(j2 - j1 for _t, _a, _b, j1, j2 in ops), len(new) - len(old))
        decls, blocks = [], 0
        for _tag, _i1, _i2, j1, j2 in ops:
            # an insertion between equal lines can be reported shifted; take the shift (same file
            # once removed) whose chunk is a listed declaration or a switch block
            base = new[:j1] + new[j2:]
            cands = [new[j1 + d:j2 + d] for d in range(-3, 4)
                     if 0 <= j1 + d and j2 + d <= len(new) and new[:j1 + d] + new[j2 + d:] == base]
            listed = [c for c in cands if c in ALLOWED_DECLS]
            if listed:
                decls.append(listed[0])
                continue
            opened = [c for c in cands if c and c[0].strip() == "if (c14()) {"]
            chunk = opened[0] if opened else new[j1:j2]
            # a switch block: opened by the check, brace balanced, closed on its last line
            self.assertEqual(chunk[0].strip(), "if (c14()) {", chunk)
            ind = chunk[0][:len(chunk[0]) - len(chunk[0].lstrip())]
            self.assertEqual(chunk[-1], ind + "}", chunk)
            depth = 0
            for k, ln in enumerate(chunk):
                code = ln.split("//")[0]
                code = code.replace('\\"', "").split('"')[0::2]    # braces inside string literals do not count
                code = "".join(code)
                depth += code.count("{") - code.count("}")
                if k < len(chunk) - 1:
                    self.assertGreater(depth, 0, chunk)
            self.assertEqual(depth, 0, chunk)
            blocks += 1
        self.assertEqual(decls, ALLOWED_DECLS)
        self.assertEqual(blocks, 3)
        old_text, new_text = "\n".join(old), "\n".join(new)
        self.assertEqual(new_text.count('"UFA_BS_C14"'), 1)
        for name in ("g_prev_zoom", "g_zoom_down", "g_c14", "c14()"):
            self.assertNotIn(name, old_text)

    def test_marker_text(self):
        new = (HOOK / "c14" / "ufa_hook.cpp").read_text(encoding="utf-8")
        self.assertIn('"\\"c14\\":{\\"v\\":1,\\"onground\\":%d},"', new)
        self.assertIn("(int) p.onground", new)


if __name__ == "__main__":
    unittest.main()
