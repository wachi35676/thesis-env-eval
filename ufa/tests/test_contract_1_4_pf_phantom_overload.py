"""Contract 1.4, Phantom Overload (Godot 4.7): canned telemetry diff test and launch test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook states
(field names from hook/ufa_hook.gd ``_state``, plus ``player.on_wall`` from hook/ufa_hook_c14.gd when
the group is on) through a fake ``_call``. Group ``contract_1_4`` off, under every GROUP_SETS entry:
observations, events and capabilities byte equal. Group on: capabilities valid, equal to the old
observations after ``strip_1_4``, every observation clean under ``EpisodeValidator14``, and the
outcome per end kind ("lost" only at the game's own death, "unknown" at every adapter end).

The launch test runs ``launch()`` of both adapters against a temporary shared work folder with fake
process, channel, port and display helpers (nothing is started, no WSL): group off, the argv, cwd, env
and the files the launch writes are equal; group on, headless Godot runs the private copy with
``-s res://ufa_hook_c14.gd`` and the shared folder gains nothing, and the render path keeps the base
hook. The .gd files themselves cannot be parsed or run here (no Godot): that is a game batch item.
"""
from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, _load_new, _load_old, j

GAME = "phantom_overload"
ENDS = ("death", "fell_out_of_world", "max_steps")
WANT = {"death": "lost", "fell_out_of_world": "unknown", "max_steps": "unknown"}


def po_raw(t: int, end: str, wall: bool) -> dict[str, Any]:
    """A fresh hook reply (hook/ufa_hook.gd ``_state``); never shared between runs."""
    last = t == 5
    dead = last and end == "death"
    fell = last and end == "fell_out_of_world"
    p: dict[str, Any] = {
        "pos": [float(t), -70.0 if fell else 0.2, -float(t)], "eye": [float(t), 1.86, -float(t)],
        "fwd": [0.0, 0.0, -1.0], "pitch": 0.0, "vel": [0.0, 0.0, -5.0], "dead": dead,
        "on_floor": t % 3 == 0, "fov": 75.0, "ammo": 8 - min(t, 2) + (4 if t >= 4 else 0),
        "shots": min(t, 2), "kills": 1 if t >= 2 else 0, "pickups": 1 if t >= 4 else 0,
        "time": 10.0 + t * 8 / 60.0, "gun_ready": True,
    }
    if wall:
        p["on_wall"] = t % 2 == 1
    log = []
    if t == 1:
        log.append({"tick": 7, "fired": True, "kill": False, "target": ""})
    if t == 2:
        log.append({"tick": 15, "fired": True, "kill": True, "target": "3"})
    phantoms = [{"id": "4", "pos": [3.0, 0.0, -3.0], "los": t % 2 == 0, "dist": 4.0}]
    if t < 2:
        phantoms.append({"id": "3", "pos": [5.0, 0.0, -5.0], "los": True, "dist": 7.0})
    pickups = [] if t >= 4 else [{"id": "9", "pos": [2.0, 0.0, 2.0], "ammo": 4}]
    return {"tick": 8 * t, "frames": 8 * t, "physics_frames": 100 + 8 * t, "player": p,
            "phantoms": phantoms, "nearest": "4", "nearest_dist": 4.0, "pickups_world": pickups,
            "shot_log": log, "world": "res://Worlds/Forest/Forest.tscn", "world_seed": 77}


class FakeChannel:
    """Records every message to the game and answers with the next canned hook state."""

    def __init__(self, replies) -> None:
        self.sent: list[dict[str, Any]] = []
        self._replies = iter(replies)

    def request(self, msg: dict[str, Any], timeout: float = 0) -> dict[str, Any]:
        self.sent.append(copy.deepcopy(msg))
        return next(self._replies)


def run_po(mod, groups, end: str, wall: bool):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"max_steps": 5 if end == "max_steps" else 0}
    a._ch = FakeChannel([po_raw(t, end, wall) for t in range(6)])
    obs = [a.reset(8801761)]
    for i in range(5):
        o, _ = a.step(Action(move=1, fire=i % 2, turn=i % 3, pitch=(i + 1) % 3))
        obs.append(o)
    return obs, a._ch.sent, a.capabilities()


# ------------------------------------------------------------------ launch fakes
class _Proc:
    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


class _PG:
    started: list = []

    def __init__(self, label: str = "") -> None:
        pass

    def start(self, argv, *, cwd=None, env=None, wsl=False, log_path=None, pid_timeout=15.0):
        _PG.started.append({"argv": [str(x) for x in argv], "cwd": str(cwd), "env": dict(env or {}),
                            "wsl": wsl})
        return _Proc()

    def close(self):
        pass


class _Ch:
    @classmethod
    def connect(cls, host, port, **kw):
        return cls()

    def recv(self, timeout=None):
        return {"hello": "ufa"}

    def send(self, msg):
        pass

    def close(self):
        pass


def _listing(root: Path) -> dict[str, str]:
    return {f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(root.rglob("*")) if f.is_file()}


class _Xvfb:
    def __init__(self, n, procs):
        pass

    def start(self):
        pass

    def env(self):
        return {"DISPLAY": ":346"}


class PhantomOverloadDiff(unittest.TestCase):
    def _mods(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(GAME)

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old, new = self._mods()
        for g in GROUP_SETS:
            for end in ENDS:
                with self.subTest(groups=sorted(g), end=end):
                    o_old, s_old, c_old = run_po(old, g, end, wall=False)
                    o_new, s_new, c_new = run_po(new, g, end, wall=False)
                    self.assertEqual(j(o_old), j(o_new))                  # observations and events
                    self.assertEqual(j(s_old), j(s_new))                  # every message to the game
                    self.assertEqual(j(c_old), j(c_new))                  # capabilities
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_po(new, g | {"contract_1_4"}, end, wall=True)
                    self.assertEqual(j(s_old), j(s_on))                   # the group sends nothing new
                    self.assertEqual(c_on["contract"], "1.4")
                    self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                    self.assertEqual(validate_capabilities_1_4(c_on), [])
                    self.assertEqual(sorted(c_on["contract_1_4"]["sources"]),
                                     ["episode.outcome", "extra.move_state"])
                    self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                    v = EpisodeValidator14(c_on)
                    for o in o_on:
                        self.assertEqual(v(o), [], end)
                    self.assertTrue(o_on[-1]["episode"]["done"])
                    self.assertEqual(o_on[-1]["episode"]["reason"], end)
                    self.assertEqual(o_on[-1]["episode"]["outcome"], WANT[end])
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    self.assertEqual([o["extra"]["move_state"]["on_ground"] for o in o_on],
                                     [o["extra"]["on_floor"] for o in o_on])
                    self.assertEqual([o["extra"]["move_state"]["wall_contact"] for o in o_on],
                                     [t % 2 == 1 for t in range(6)])
                    self.assertTrue(all(o["extra"]["move_state"]["on_ladder"] is None for o in o_on))
                    for k in ("zone", "objective", "streak"):
                        self.assertNotIn(k, o_on[-1]["extra"])

    def test_wall_contact_null_without_the_c14_field(self):
        # the render path runs the base hook only, so player.on_wall is absent there
        _old, new = self._mods()
        o_on, _s, c_on = run_po(new, frozenset({"contract_1_4"}), "death", wall=False)
        self.assertTrue(all(o["extra"]["move_state"]["wall_contact"] is None for o in o_on))
        v = EpisodeValidator14(c_on)
        self.assertTrue(all(v(o) == [] for o in o_on))
        self.assertEqual(o_on[-1]["episode"]["outcome"], "lost")

    def test_launch_off_identical_on_private_copy_render_base_hook(self):
        old, new = self._mods()
        from ufa.adapters.phantom_overload import c14
        from ufa.adapters.phantom_overload.hook import apply as ha
        saved_ha = {k: getattr(ha, k) for k in ("WORK", "GAME", "HOOK_DST", "PRISTINE", "mirror")}
        saved_root = c14.C14_ROOT
        names = ("LOG_DIR", "ProcessGroup", "JsonLineChannel", "find_free_port", "Xvfb")
        saved_mod = {m: {k: getattr(m, k) for k in names} for m in (old, new)}
        mirrored: list[int] = []
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            work = td / "work" / "R55855"
            game = work / "game"
            (game / "Player").mkdir(parents=True)
            (game / "project.godot").write_text("p")
            (game / "Player" / "Player.gd").write_text("pl")
            ha.WORK, ha.GAME, ha.HOOK_DST, ha.PRISTINE = work, game, game / "ufa_hook.gd", td / "no-pristine"
            ha.mirror = lambda: mirrored.append(1)
            c14.C14_ROOT = td / "work-c14" / "R55855"
            for m in (old, new):
                m.LOG_DIR = td / "logs"
                m.ProcessGroup = _PG
                m.JsonLineChannel = _Ch
                m.find_free_port = lambda lo, hi, **kw: 40921
                m.Xvfb = _Xvfb
            try:
                runs = {}
                for label, mod, groups, render in (
                        ("old", old, [], False), ("new", new, [], False),
                        ("on", new, ["contract_1_4"], False),
                        ("old_r", old, [], True), ("new_r", new, [], True),
                        ("on_r", new, ["contract_1_4"], True)):
                    _PG.started = []
                    a = mod.ADAPTER_CLASS()
                    a.launch(1, {"log_path": str(td / "x.log"), "adapter_fixes": groups, "render": render})
                    self.assertEqual(sorted(a._fix), groups)
                    runs[label] = (_PG.started[-1], _listing(work), a.capabilities(), a.game_dir)
                    a.close()
                self.assertEqual(len(mirrored), 3)
                s_old, f_old, _, _ = runs["old"]
                s_new, f_new, _, _ = runs["new"]
                s_on, f_on, c_on, gd_on = runs["on"]
                self.assertEqual(j(s_old), j(s_new))            # argv, -s script, cwd, env
                self.assertEqual(f_old, f_new)                  # files the launch writes
                self.assertEqual(f_old, f_on)                   # the shared folder gains nothing
                self.assertEqual(sorted(f_old), ["game/Player/Player.gd", "game/project.godot",
                                                 "game/ufa_hook.gd"])
                private = c14.C14_ROOT / "game"
                self.assertEqual(gd_on, private)
                argv = s_on["argv"]
                self.assertEqual(argv[argv.index("--path") + 1], str(private))
                self.assertEqual(argv[argv.index("-s") + 1], "res://ufa_hook_c14.gd")
                self.assertEqual([x for x in argv if x != str(private) and x != "res://ufa_hook_c14.gd"],
                                 [x for x in s_old["argv"] if x != str(game) and x != "res://ufa_hook.gd"])
                self.assertEqual((s_on["cwd"], s_on["env"]), (s_old["cwd"], s_old["env"]))
                self.assertEqual((private / "ufa_hook.gd").read_bytes(), ha.HOOK_SRC.read_bytes())
                self.assertEqual((private / "ufa_hook_c14.gd").read_bytes(), c14.C14_HOOK.read_bytes())
                pc = c_on["contract_1_4"]["private_copy"]
                self.assertEqual(pc["shared_digest"], pc["private_digest"])
                self.assertTrue(pc["recopied"])
                self.assertEqual(validate_capabilities_1_4(c_on), [])
                # render: off identical, on keeps the base hook on the shared copy's mirror
                self.assertEqual(j(runs["old_r"][0]), j(runs["new_r"][0]))
                self.assertEqual(j(runs["old_r"][0]), j(runs["on_r"][0]))
                self.assertEqual(runs["old_r"][1], runs["on_r"][1])
                self.assertTrue(runs["on_r"][2]["contract_1_4"]["private_copy"]["render"])
                self.assertEqual(validate_capabilities_1_4(runs["on_r"][2]), [])
            finally:
                for k, v in saved_ha.items():
                    setattr(ha, k, v)
                c14.C14_ROOT = saved_root
                for m, d in saved_mod.items():
                    for k, v in d.items():
                        setattr(m, k, v)

    def test_private_copy_hashed_recopied_and_tree_refused(self):
        from ufa.adapters.phantom_overload import c14

        class A:
            config: dict = {}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            shared = td / "work" / "game"
            (shared / "Phantom").mkdir(parents=True)
            (shared / "project.godot").write_text("p")
            (shared / "ufa_hook.gd").write_text("extends SceneTree\n")
            (shared / "Phantom" / "Phantom.gd").write_text("ph1")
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
                (shared / "Phantom" / "Phantom.gd").write_text("ph2")          # the shared copy moved on
                (gd / "stray.txt").write_text("x")                              # and the private one drifted
                c14.prepare(a, shared, "res://ufa_hook.gd", shared)
                r = a._c14_copy
                self.assertTrue(r["recopied"])
                self.assertNotEqual(r["private_digest_before"], r["shared_digest"])
                self.assertEqual(r["private_digest"], r["shared_digest"])
                self.assertFalse((gd / "stray.txt").exists())
                inside = td / "work" / "other_job" / "copy1"
                inside.mkdir(parents=True)
                with self.assertRaises(ValueError):
                    c14.prepare(a, inside, "res://ufa_hook.gd", shared)
                self.assertFalse((inside / "ufa_hook_c14.gd").exists())
                outside = td / "elsewhere"
                outside.mkdir()
                gd2, _ = c14.prepare(a, outside, "res://ufa_hook.gd", shared)
                self.assertEqual(gd2, outside)
                self.assertTrue((outside / "ufa_hook_c14.gd").exists())
            finally:
                c14.C14_ROOT = old_root

    def test_c14_hook_reads_only(self):
        from ufa.adapters.phantom_overload import c14
        src = c14.C14_HOOK.read_text()
        self.assertTrue(src.startswith('extends "res://ufa_hook.gd"'))
        code = "\n".join(ln for ln in src.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
        self.assertIn("\tvar st = super._state()", code)                 # Godot 4 parent call
        for bad in ("randi", "randf", "Time.", "OS.get_ticks", "add_child", "new()"):
            self.assertNotIn(bad, code)


if __name__ == "__main__":
    unittest.main()
