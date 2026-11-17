"""Contract 1.4, Battle of Bottles (battle_of_bottles, Godot 3.4.4): canned telemetry diff test and
launch test (no game, no WSL, no process).

The adapter.py of the base commit 38218335 and of this branch go through their REAL ``launch`` (the
group filter sits there) with every side effect stubbed to raise (the memory probe is reached first),
then are fed the same canned hook replies (field names from hook/ufa_hook.gd ``_obs``, plus ``on_wall``
and ``wave_timer_s`` from hook/ufa_hook_c14.gd when the group is on) through a fake channel. Group
``contract_1_4`` off, under every GROUP_SETS entry: observations, events, capabilities and every
message byte equal. Group on: capabilities valid, observations equal to the old ones after
``strip_1_4``, every observation clean under ``EpisodeValidator14``, no outcome claimed or present
(the game respawns the player and its waves never end), move_state and the wave row exactly the hook's
values. The canned episode includes a death and the game's respawn.

The launch test runs ``launch()`` of both adapters to the end against a temporary shared work folder
with fake memory probe, WSL call, display, process, channel, port and mirror sync (nothing is started):
group off, argv, env, every WSL script, every mirror sync call and the files the launch writes are
equal; group on, the game runs from the private copy's own mirror with the c14 hook as the autoload and
the shared folder gains nothing. The .gd file itself cannot be parsed or run here (no Godot): that is a
game batch item.

Temporary folders are made under D:\\wt\\c14-scratch\\battle_of_bottles when it exists.
"""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j
from ufa.tests.test_fix_switch_wiring_c14_bob import FakeChannel, _launch, bob_raw, run_bob

GAME = "battle_of_bottles"
ENDS = ("cap", "open")
SCRATCH = Path(r"D:\wt\c14-scratch\battle_of_bottles")


def _tmp() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(dir=str(SCRATCH) if SCRATCH.is_dir() else None)


def _cfg(groups) -> dict[str, Any]:
    return {"adapter_fixes": sorted(groups)}


# ------------------------------------------------------------------ full launch fakes
class _Proc:
    def poll(self):
        return None


class _PG:
    started: list = []

    def __init__(self, label: str = "", **kw) -> None:
        self.distro = "Ubuntu"

    def start(self, argv, *, cwd=None, env=None, wsl=False, log_path=None, **kw):
        _PG.started.append({"argv": [str(x) for x in argv], "cwd": None if cwd is None else str(cwd),
                            "env": dict(env or {}), "wsl": wsl, "log_path": str(log_path)})
        return _Proc()

    def close(self):
        pass


class _Xvfb:
    def __init__(self, display, group, *, width=1280, height=720, depth=24) -> None:
        self.number, self.size = int(display), (width, height)

    def start(self):
        _PG.started.append({"xvfb": self.number, "size": list(self.size)})

    def env(self):
        return {"DISPLAY": f":{self.number}"}


class _Ch:
    @classmethod
    def connect(cls, host, port, **kw):
        _PG.started.append({"connect": [host, port, kw.get("timeout"), kw.get("io_timeout")]})
        return cls()

    def send(self, msg):
        pass

    def close(self):
        pass


class _R:
    def __init__(self, out: str) -> None:
        self.stdout, self.stderr, self.returncode = out, "", 0


def _listing(root: Path) -> dict[str, str]:
    return {f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(root.rglob("*")) if f.is_file()}


PROJECT = (b'[application]\r\nconfig/name="Battle of Bottles"\r\n\r\n[autoload]\r\n\r\n'
           b'Global="*res://scripts/global.gd"\r\nUfaHook="*res://ufa_hook.gd"\r\n\r\n[rendering]\r\n')


def _make_game(game: Path) -> None:
    (game / "scenes" / "maps").mkdir(parents=True)
    (game / "project.godot").write_bytes(PROJECT)
    (game / "scenes" / "Player.gd").write_text("extends KinematicBody\n")
    (game / "scenes" / "maps" / "Map3.gd").write_text("extends Spatial\n")
    (game / "ufa_hook.gd").write_text("extends Node\n")


class BattleOfBottlesDiff(unittest.TestCase):
    def _mods(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(GAME)

    # -------------------------------------------------------------- canned telemetry, real launch
    def test_off_equal_on_equal_after_strip_and_valid(self):
        old, new = self._mods()
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, e_old, s_old, c_old, _a = run_bob(old, _cfg(g), {}, end)
                    o_new, e_new, s_new, c_new, a_new = run_bob(new, _cfg(g), {}, end)
                    self.assertEqual(a_new._fix, frozenset())
                    self.assertEqual(j(o_old), j(o_new))                  # observations and events
                    self.assertEqual(j(e_old), j(e_new))
                    self.assertEqual(j(s_old), j(s_new))                  # every message to the game
                    self.assertEqual(j(c_old), j(c_new))                  # capabilities
                    self.assertNotIn("contract", c_new)
                    o_on, e_on, s_on, c_on, a_on = run_bob(new, _cfg(g | {"contract_1_4"}), {}, end, wall=True)
                    self.assertEqual(a_on._fix, frozenset({"contract_1_4"}))
                    self.assertEqual(j(s_old), j(s_on))                   # the group sends nothing new
                    self.assertEqual(j(e_old), j(e_on))                   # and adds no event
                    self.assertEqual(c_on["contract"], "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(sorted(c_on["contract_1_4"]["sources"]),
                                     ["extra.move_state", "extra.objective"])
                    self.assertNotIn("episode.outcome", c_on["obs"])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    c_rest = {k: v for k, v in c_on.items()
                              if k not in ("adapter_fixes", "contract", "actions_1_4", "contract_1_4")}
                    c_rest["obs"] = {k: v for k, v in c_rest["obs"].items()
                                     if k not in ("extra.move_state", "extra.objective")}
                    self.assertEqual(j(c_old), j(c_rest))                 # nothing else in caps moves
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                        self.assertNotIn("outcome", o["episode"])         # not claimed
                        for k in ("zone", "streak"):
                            self.assertNotIn(k, o["extra"])
                    self.assertEqual(o_on[-1]["episode"]["done"], end == "cap")
                    # move_state is the hook's own engine flags, as sent
                    self.assertEqual([o["extra"]["move_state"]["on_ground"] for o in o_on],
                                     [o["extra"]["on_floor"] for o in o_on])
                    self.assertEqual([o["extra"]["move_state"]["wall_contact"] for o in o_on],
                                     [t == 3 for t in range(7)])
                    self.assertTrue(all(o["extra"]["move_state"]["on_ladder"] is None for o in o_on))
                    # the wave row: the game's current_wave as held, its WaveCooldown time_left
                    rows = [o["extra"]["objective"] for o in o_on]
                    self.assertEqual([r[0]["count"] for r in rows], [bob_raw(t)["wave"] for t in range(7)])
                    self.assertEqual([r[0]["timer_s"] for r in rows], [0.75] + [None] * 6)
                    self.assertTrue(all(len(r) == 1 and r[0]["id"] == "wave" and r[0]["kind"] == "wave"
                                        and r[0]["goal"] is None and r[0]["progress"] is None
                                        and r[0]["state"] is None and r[0]["owner"] is None for r in rows))
                    # death and respawn pass through untouched
                    self.assertEqual([o["self"]["alive"] for o in o_on], [True, True, False, False, True, True, True])

    def test_fields_null_without_the_c14_hook_fields(self):
        _old, new = self._mods()
        o_on, _e, _s, c_on, _a = run_bob(new, _cfg({"contract_1_4"}), {}, "cap", wall=False)
        self.assertTrue(all(o["extra"]["move_state"]["wall_contact"] is None for o in o_on))
        self.assertTrue(all(o["extra"]["objective"][0]["timer_s"] is None for o in o_on))
        v = EpisodeValidator14(c_on)
        self.assertTrue(all(v(o) == [] for o in o_on))

    def test_wave_null_when_the_hook_sends_none(self):
        _old, new = self._mods()
        a = new.ADAPTER_CLASS()
        _launch(new, a, _cfg({"contract_1_4"}), {})
        raw = bob_raw(0, wall=True)
        raw["wave"] = None
        raw["on_floor"] = None
        a._ch = FakeChannel()
        a._ch.request = lambda msg, timeout=None: raw
        o = a.reset(1)
        self.assertIsNone(o["extra"]["objective"][0]["count"])
        self.assertIsNone(o["extra"]["move_state"]["on_ground"])
        self.assertEqual(EpisodeValidator14(a.capabilities())(o), [])

    # -------------------------------------------------------------- launch to the end, all fakes
    def _full_launch(self, mods, td: Path, cases):
        """Run each (label, module, config) launch to its end; return {label: record}."""
        from ufa.adapters.battle_of_bottles import c14
        work = td / "work" / "R63380"
        saved_root = c14.C14_ROOT
        names = ("WORK", "_free_gb", "run_wsl", "Xvfb", "ProcessGroup", "JsonLineChannel",
                 "find_free_port", "sync_build")
        saved = {m: {k: getattr(m, k) for k in names} for m in mods}
        c14.C14_ROOT = td / "work-c14" / "R63380"
        runs: dict[str, Any] = {}
        try:
            for label, mod, config in cases:
                wsl: list[str] = []
                syncs: list[list[str]] = []
                mod.WORK = work
                mod._free_gb = lambda: 16.0
                mod.run_wsl = lambda script, **kw: (wsl.append(script), _R("ok\n"))[1]
                mod.Xvfb = _Xvfb
                mod.ProcessGroup = _PG
                mod.JsonLineChannel = _Ch
                mod.find_free_port = lambda lo, hi, **kw: lo
                mod.sync_build = lambda tree, mirror: (syncs.append([str(tree), mirror]),
                                                       {"tree": str(tree), "mirror": mirror})[1]
                _PG.started = []
                a = mod.ADAPTER_CLASS()
                a.launch(1, {"log_path": str(td / "logs" / "game.log"), **config})
                runs[label] = {"started": _PG.started, "wsl": wsl, "syncs": syncs,
                               "files": _listing(work), "caps": a.capabilities(), "config": dict(a.config),
                               "build_info": a.build_info}
        finally:
            c14.C14_ROOT = saved_root
            for m, d in saved.items():
                for k, v in d.items():
                    setattr(m, k, v)
        return runs

    def test_launch_off_identical_on_private_copy(self):
        old, new = self._mods()
        from ufa.adapters.battle_of_bottles import c14
        with _tmp() as td:
            td = Path(td)
            (td / "logs").mkdir()
            game = td / "work" / "R63380" / "game"
            _make_game(game)
            before = _listing(td / "work" / "R63380")
            runs = self._full_launch((old, new), td, [
                ("old", old, {}), ("new", new, {}),
                ("old_defaults", old, _cfg(GROUP_SETS[2])), ("new_defaults", new, _cfg(GROUP_SETS[2])),
                ("on", new, _cfg({"contract_1_4"})),
            ])
            r_old, r_on = runs["old"], runs["on"]
            for lo, ln in (("old", "new"), ("old_defaults", "new_defaults")):
                for k in ("started", "wsl", "syncs", "files", "caps", "config", "build_info"):
                    self.assertEqual(j(runs[lo][k]), j(runs[ln][k]), (ln, k))   # argv, env, WSL, sync, files
            self.assertEqual(j(r_old["started"]), j(runs["new_defaults"]["started"]))
            self.assertEqual(r_old["syncs"], [])                                # default build: no sync
            self.assertEqual(before, r_on["files"])                             # the shared folder gains nothing
            private = td / "work-c14" / "R63380" / "game"          # the C14_ROOT used inside _full_launch
            mirror = f"{c14.C14_MIRROR_ROOT}/game"
            self.assertEqual(r_on["syncs"], [[str(private), mirror]])
            p_old = next(x for x in r_old["started"] if "argv" in x)
            p_on = next(x for x in r_on["started"] if "argv" in x)
            self.assertEqual(p_on["argv"][0], f"{mirror}/Godot_v3.4.4-stable_x11.64")
            self.assertEqual(p_on["argv"][p_on["argv"].index("--path") + 1], f"{mirror}/game")
            rest = lambda a: [x for i, x in enumerate(a) if i != 0 and i - 1 != a.index("--path")]
            self.assertEqual(rest(p_on["argv"]), rest(p_old["argv"]))
            env_on, env_old = dict(p_on["env"]), dict(p_old["env"])
            self.assertEqual(env_on.pop("XDG_DATA_HOME"), f"{mirror}/xdg")
            env_old.pop("XDG_DATA_HOME")
            self.assertEqual(env_on, env_old)                                   # every other variable equal
            self.assertEqual(len(r_on["wsl"]), 1)
            self.assertIn(f"cmp -s {new.win_to_wsl_path(new.HOOK_SRC)} {mirror}/game/ufa_hook.gd", r_on["wsl"][0])
            # the private copy: the shared copy, with the autoload line moved to the c14 hook
            self.assertEqual((private / "project.godot").read_bytes(),
                             PROJECT.replace(b'"*res://ufa_hook.gd"', b'"*res://ufa_hook_c14.gd"'))
            self.assertEqual((private / "ufa_hook.gd").read_bytes(), (game / "ufa_hook.gd").read_bytes())
            self.assertEqual((private / "ufa_hook_c14.gd").read_bytes(), c14.C14_HOOK.read_bytes())
            pc = r_on["caps"]["contract_1_4"]["private_copy"]
            self.assertEqual(pc["source_digest"], pc["private_digest"])
            self.assertTrue(pc["recopied"])
            self.assertEqual(validate_capabilities_1_4(r_on["caps"]), [])
            self.assertEqual(r_on["caps"]["adapter_fixes"]["groups"], ["contract_1_4"])

    def test_launch_with_caller_tree(self):
        old, new = self._mods()
        from ufa.adapters.battle_of_bottles import c14
        with _tmp() as td:
            td = Path(td)
            (td / "logs").mkdir()
            _make_game(td / "work" / "R63380" / "game")
            tree = td / "elsewhere" / "tree1"
            _make_game(tree)
            (tree / "scenes" / "Player.gd").write_text("extends KinematicBody\n# patched\n")
            tree_before = _listing(tree)
            cfg = {"tree": str(tree), "mirror": "/root/ufa-work/R63380-t1"}
            runs = self._full_launch((old, new), td, [("old", old, cfg), ("new", new, cfg),
                                                      ("on", new, {**cfg, **_cfg({"contract_1_4"})})])
            for k in ("started", "wsl", "syncs", "files", "build_info"):
                self.assertEqual(j(runs["old"][k]), j(runs["new"][k]), k)
            self.assertEqual(runs["old"]["syncs"], [[str(tree), "/root/ufa-work/R63380-t1"]])
            self.assertEqual(_listing(tree), tree_before)                       # the caller's tree is only read
            pc = runs["on"]["caps"]["contract_1_4"]["private_copy"]
            self.assertEqual(pc["tree"], str(tree))
            self.assertEqual(pc["caller_mirror"], "/root/ufa-work/R63380-t1")
            private = Path(pc["private"])
            self.assertTrue(private.name.startswith("tree-"))
            root = td / "work-c14" / "R63380"
            self.assertEqual(private.parent, root)
            self.assertEqual(runs["on"]["syncs"], [[str(private), pc["mirror"]]])
            self.assertTrue(pc["mirror"].startswith(c14.C14_MIRROR_ROOT + "/tree-"))
            self.assertEqual((private / "scenes" / "Player.gd").read_text(), "extends KinematicBody\n# patched\n")
            # a tree inside the shared work folder is refused before anything is copied or started
            inside = td / "work" / "R63380" / "copy1"
            _make_game(inside)
            copies = sorted(x.name for x in root.iterdir())
            with self.assertRaises(ValueError):
                self._full_launch((new,), td, [("in", new, {"tree": str(inside), "mirror": "/root/x",
                                                           **_cfg({"contract_1_4"})})])
            self.assertFalse((inside / "ufa_hook_c14.gd").exists())
            self.assertEqual(sorted(x.name for x in root.iterdir()), copies)    # no new private copy

    def test_private_copy_hashed_recopied_and_refused(self):
        from ufa.adapters.battle_of_bottles import c14

        class A:
            def __init__(self):
                self.config: dict = {}
        with _tmp() as td:
            td = Path(td)
            shared = td / "work" / "game"
            _make_game(shared)
            old_root = c14.C14_ROOT
            c14.C14_ROOT = td / "work-c14"
            try:
                a = A()
                r = c14.prepare(a, shared)
                private = c14.C14_ROOT / "game"
                self.assertEqual(a.config["tree"], str(private))
                self.assertEqual(a.config["mirror"], f"{c14.C14_MIRROR_ROOT}/game")
                self.assertTrue(r["recopied"])
                self.assertEqual(r["source_digest"], r["private_digest"])
                self.assertFalse((shared / "ufa_hook_c14.gd").exists())         # the shared copy gains nothing
                a = A()
                self.assertFalse(c14.prepare(a, shared)["recopied"])            # equal: no recopy
                (shared / "scenes" / "Player.gd").write_text("v2")              # the shared copy moved on
                (private / "stray.txt").write_text("x")                         # and the private one drifted
                r = c14.prepare(A(), shared)
                self.assertTrue(r["recopied"])
                self.assertNotEqual(r["private_digest_before"], r["source_digest"])
                self.assertEqual(r["private_digest"], r["source_digest"])
                self.assertFalse((private / "stray.txt").exists())
                (private / "project.godot").write_bytes(PROJECT)                # autoload line reverted
                self.assertTrue(c14.prepare(A(), shared)["recopied"])
                (shared / "project.godot").write_bytes(PROJECT.replace(b"UfaHook=", b"Other="))
                with self.assertRaises(RuntimeError):                           # no autoload line: refused
                    c14.prepare(A(), shared)
            finally:
                c14.C14_ROOT = old_root

    def test_c14_hook_reads_only(self):
        from ufa.adapters.battle_of_bottles import c14
        src = c14.C14_HOOK.read_text()
        self.assertTrue(src.startswith('extends "res://ufa_hook.gd"'))
        code = [ln for ln in src.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertIn("\tvar o = ._obs()", code)                          # Godot 3 parent call
        body = "\n".join(code)
        self.assertNotIn("super", body)
        for bad in ("randi", "randf", "OS.get_ticks", "OS.get_unix_time", "add_child", "new()",
                    "Input.", "set_", "start(", "stop(", "queue_free", "emit_signal"):
            self.assertNotIn(bad, body)
        self.assertEqual(c14.C14_FILES, ("project.godot", "ufa_hook_c14.gd"))


if __name__ == "__main__":
    unittest.main()
