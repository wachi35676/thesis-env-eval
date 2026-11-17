"""Contract 1.4, unfa FPS (fps2_unfa, Godot 3.0.6): canned telemetry diff test and launch test (no game).

The adapter.py of the base commit 38218335 and of this branch are fed the same canned hook states
(field names from hook/ufa_hook.gd ``_state``, plus ``player.on_wall`` from hook/ufa_hook_c14.gd when
the group is on) through a fake ``_call``. Group ``contract_1_4`` off, under every GROUP_SETS entry:
observations, events and capabilities byte equal. Group on: capabilities valid, equal to the old
observations after ``strip_1_4``, every observation clean under ``EpisodeValidator14``, and the
outcome per end kind ("lost" only at the game's own death, "unknown" at every adapter end).

The launch test runs ``launch()`` of both adapters against a temporary shared work folder with fake
process, channel and port helpers (nothing is started): group off, the argv, cwd, env and the files the
launch writes are equal; group on, Godot runs the private copy with the c14 hook and the shared folder
gains nothing. The .gd files themselves cannot be parsed or run here (no Godot): that is a game batch
item.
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

GAME = "fps2_unfa"
ENDS = ("death", "all_enemies_dead", "death_and_clear", "fell_out_of_world", "max_steps")
WANT = {"death": "lost", "all_enemies_dead": "unknown", "death_and_clear": "lost",
        "fell_out_of_world": "unknown", "max_steps": "unknown"}


def f2_raw(t: int, end: str, wall: bool) -> dict[str, Any]:
    """A fresh hook reply (hook/ufa_hook.gd ``_state``); never shared between runs."""
    last = t == 5
    dead = last and end in ("death", "death_and_clear")
    cleared = last and end in ("all_enemies_dead", "death_and_clear")
    fell = last and end == "fell_out_of_world"
    p: dict[str, Any] = {
        "pos": [float(t), -60.0 if fell else 0.5, -float(t)], "eye": [float(t), 2.1, -float(t)],
        "fwd": [0.0, 0.0, -1.0], "cam_angle": 0.0, "vel": [0.0, 0.0, -1.0],
        "health": 0 if dead else (100 if t < 3 else 80), "health_max": 100, "alive": not dead,
        "ammo": 20 - min(t, 2), "fov": 90.0, "on_floor": t % 3 == 0, "blaster_ready": True,
    }
    if wall:
        p["on_wall"] = t % 2 == 1
    hits = []
    if t == 1:
        hits.append({"user": "Player", "victim": "Enemy1", "hurtable": True, "tick": 7, "point": [1.0, 1.0, -3.0]})
    if t == 3:
        hits.append({"user": "Enemy1", "victim": "Player", "hurtable": True, "tick": 23, "point": [0.0, 1.0, 0.0]})
    if last and cleared:
        hits.append({"user": "Player", "victim": "Enemy1", "hurtable": True, "tick": 39, "point": [1.0, 1.0, -3.0]})
    e_hp = 100 if t < 2 else 60
    if cleared:
        e_hp = 0
    enemies = [{"name": "Enemy1", "pos": [1.0, 0.0, -3.0], "head": [1.0, 1.6, -3.0], "health": e_hp,
                "alive": not cleared, "los": t % 2 == 0, "fwd": [0.0, 0.0, 1.0]}]
    pickups = [{"name": "HealthPickup", "active": t < 4, "pos": [2.0, 0.0, 2.0]},
               {"name": "Pickup2", "active": True, "pos": [4.0, 0.0, 2.0]}]
    return {"tick": 8 * t, "game_t": 8 * t / 60.0, "frames": 8 * t, "root_children": 2, "culled": 0,
            "player": p, "enemies": enemies, "pickups": pickups, "hits": hits}


class FakeChannel:
    """Records every message to the game and answers with the next canned hook state."""

    def __init__(self, replies) -> None:
        self.sent: list[dict[str, Any]] = []
        self._replies = iter(replies)

    def request(self, msg: dict[str, Any], timeout: float = 0) -> dict[str, Any]:
        self.sent.append(copy.deepcopy(msg))
        return next(self._replies)


def run_f2(mod, groups, end: str, wall: bool):
    a = mod.ADAPTER_CLASS()
    a._fix = groups
    a.config = {"max_steps": 5 if end == "max_steps" else 0}
    a._ch = FakeChannel([f2_raw(t, end, wall) for t in range(6)])
    obs = [a.reset(8801760)]
    for i in range(5):
        o, _ = a.step(Action(move=1, fire=i % 2, jump=int(i == 2), turn=i % 3, pitch=(i + 1) % 3))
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


class Fps2UnfaDiff(unittest.TestCase):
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
                    o_old, s_old, c_old = run_f2(old, g, end, wall=False)
                    o_new, s_new, c_new = run_f2(new, g, end, wall=False)
                    self.assertEqual(j(o_old), j(o_new))                  # observations and events
                    self.assertEqual(j(s_old), j(s_new))                  # every message to the game
                    self.assertEqual(j(c_old), j(c_new))                  # capabilities
                    self.assertNotIn("contract", c_new)
                    o_on, s_on, c_on = run_f2(new, g | {"contract_1_4"}, end, wall=True)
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
                    self.assertEqual(o_on[-1]["episode"]["reason"], end if end != "death_and_clear" else "death")
                    self.assertEqual(o_on[-1]["episode"]["outcome"], WANT[end])
                    self.assertTrue(all(o["episode"]["outcome"] is None for o in o_on[:-1]))
                    # move_state is the hook's own engine flags, as sent
                    self.assertEqual([o["extra"]["move_state"]["on_ground"] for o in o_on],
                                     [o["extra"]["on_floor"] for o in o_on])
                    self.assertEqual([o["extra"]["move_state"]["wall_contact"] for o in o_on],
                                     [t % 2 == 1 for t in range(6)])
                    self.assertTrue(all(o["extra"]["move_state"]["on_ladder"] is None for o in o_on))
                    for k in ("zone", "objective", "streak"):
                        self.assertNotIn(k, o_on[-1]["extra"])

    def test_wall_contact_null_without_the_c14_field(self):
        _old, new = self._mods()
        o_on, _s, c_on = run_f2(new, frozenset({"contract_1_4"}), "death", wall=False)
        self.assertTrue(all(o["extra"]["move_state"]["wall_contact"] is None for o in o_on))
        v = EpisodeValidator14(c_on)
        self.assertTrue(all(v(o) == [] for o in o_on))

    def test_launch_off_identical_on_private_copy(self):
        old, new = self._mods()
        from ufa.adapters.fps2_unfa import c14
        from ufa.adapters.fps2_unfa.hook import apply as ha
        saved_ha = {k: getattr(ha, k) for k in ("WORK", "GAME", "HOOK_DST", "PRISTINE")}
        saved_root = c14.C14_ROOT
        saved_mod = {m: {k: getattr(m, k) for k in ("LOG_DIR", "ProcessGroup", "JsonLineChannel",
                                                      "find_free_port")} for m in (old, new)}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            work = td / "work" / "R16276"
            game = work / "game"
            (game / "characters").mkdir(parents=True)
            (game / "project.godot").write_text("p")
            (game / "characters" / "Player.gd").write_text("pl")
            ha.WORK, ha.GAME, ha.HOOK_DST, ha.PRISTINE = work, game, work / "ufa_hook.gd", td / "no-pristine"
            c14.C14_ROOT = td / "work-c14" / "R16276"
            for m in (old, new):
                m.LOG_DIR = td / "logs"
                m.ProcessGroup = _PG
                m.JsonLineChannel = _Ch
                m.find_free_port = lambda lo, hi, **kw: 40521
            try:
                runs = {}
                for label, mod, groups in (("old", old, frozenset()), ("new", new, frozenset()),
                                           ("on", new, frozenset({"contract_1_4"}))):
                    _PG.started = []
                    a = mod.ADAPTER_CLASS()
                    a.launch(1, {"log_path": str(td / "x.log"), "adapter_fixes": sorted(groups)})
                    self.assertEqual(sorted(a._fix), sorted(groups))
                    runs[label] = (_PG.started[0], _listing(work), a.capabilities())
                    a.close()
                s_old, f_old, _ = runs["old"]
                s_new, f_new, _ = runs["new"]
                s_on, f_on, c_on = runs["on"]
                self.assertEqual(j(s_old), j(s_new))            # argv, -s script, cwd, env
                self.assertEqual(f_old, f_new)                  # files the launch writes
                self.assertEqual(f_old, f_on)                   # the shared folder gains nothing
                self.assertEqual(sorted(f_old), ["game/characters/Player.gd", "game/project.godot",
                                                 "ufa_hook.gd"])
                private = c14.C14_ROOT / "game"
                argv = s_on["argv"]
                self.assertEqual(argv[argv.index("--path") + 1], str(private))
                self.assertEqual(argv[argv.index("-s") + 1], str(private / "ufa_hook_c14.gd"))
                self.assertEqual(s_on["cwd"], s_old["cwd"])
                self.assertEqual(s_on["env"], s_old["env"])
                rest_on = [x for i, x in enumerate(argv) if i - 1 not in (argv.index("--path"), argv.index("-s"))]
                rest_off = [x for i, x in enumerate(s_old["argv"])
                            if i - 1 not in (s_old["argv"].index("--path"), s_old["argv"].index("-s"))]
                self.assertEqual(rest_on, rest_off)
                self.assertEqual((private / "ufa_hook.gd").read_bytes(), ha.HOOK_SRC.read_bytes())
                self.assertEqual((private / "ufa_hook_c14.gd").read_bytes(), c14.C14_HOOK.read_bytes())
                pc = c_on["contract_1_4"]["private_copy"]
                self.assertEqual(pc["shared_digest"], pc["private_digest"])
                self.assertTrue(pc["recopied"])
                self.assertEqual(validate_capabilities_1_4(c_on), [])
            finally:
                for k, v in saved_ha.items():
                    setattr(ha, k, v)
                c14.C14_ROOT = saved_root
                for m, d in saved_mod.items():
                    for k, v in d.items():
                        setattr(m, k, v)

    def test_private_copy_hashed_recopied_and_game_root_refused(self):
        from ufa.adapters.fps2_unfa import c14

        class A:
            config: dict = {}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            work = td / "work"
            shared = work / "game"
            (shared / "characters").mkdir(parents=True)
            (shared / "project.godot").write_text("p")
            (shared / "characters" / "Enemy.gd").write_text("e1")
            base_hook = work / "ufa_hook.gd"
            base_hook.write_text("extends SceneTree\n")
            old_root = c14.C14_ROOT
            c14.C14_ROOT = td / "work-c14"
            try:
                a = A()
                gd, script = c14.prepare(a, shared, base_hook, shared)
                self.assertEqual(script, str(gd / "ufa_hook_c14.gd"))
                self.assertEqual(gd, c14.C14_ROOT / "game")
                r = a._c14_copy
                self.assertTrue(r["recopied"])
                self.assertEqual(r["shared_digest"], r["private_digest"])
                self.assertEqual((gd / "ufa_hook.gd").read_bytes(), base_hook.read_bytes())
                self.assertTrue((gd / "ufa_hook_c14.gd").exists())
                self.assertFalse((shared / "ufa_hook_c14.gd").exists())       # the shared copy gains nothing
                self.assertFalse((shared / "ufa_hook.gd").exists())
                c14.prepare(a, shared, base_hook, shared)
                self.assertFalse(a._c14_copy["recopied"])                    # equal: no recopy
                (shared / "characters" / "Enemy.gd").write_text("e2")          # the shared copy moved on
                (gd / "stray.txt").write_text("x")                              # and the private one drifted
                c14.prepare(a, shared, base_hook, shared)
                r = a._c14_copy
                self.assertTrue(r["recopied"])
                self.assertNotEqual(r["private_digest_before"], r["shared_digest"])
                self.assertEqual(r["private_digest"], r["shared_digest"])
                self.assertFalse((gd / "stray.txt").exists())
                base_hook.write_text("extends SceneTree\n# v2\n")             # the shared hook moved on
                c14.prepare(a, shared, base_hook, shared)
                self.assertEqual((gd / "ufa_hook.gd").read_bytes(), base_hook.read_bytes())
                inside = work / "other_job" / "copy1"
                inside.mkdir(parents=True)
                with self.assertRaises(ValueError):
                    c14.prepare(a, inside, base_hook, shared)
                self.assertFalse((inside / "ufa_hook_c14.gd").exists())
                outside = td / "elsewhere"
                outside.mkdir()
                gd2, s2 = c14.prepare(a, outside, base_hook, shared)
                self.assertEqual(gd2, outside)
                self.assertEqual(s2, str(outside / "ufa_hook_c14.gd"))
                self.assertTrue((outside / "ufa_hook_c14.gd").exists())
                self.assertTrue(a._c14_copy["in_place"])
            finally:
                c14.C14_ROOT = old_root

    def test_c14_hook_reads_only(self):
        from ufa.adapters.fps2_unfa import c14
        src = c14.C14_HOOK.read_text()
        self.assertTrue(src.startswith('extends "res://ufa_hook.gd"'))
        code = [ln for ln in src.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertIn("\tvar st = ._state()", code)                      # Godot 3 parent call
        self.assertNotIn("super", "\n".join(code))
        for bad in ("randi", "randf", "OS.get_ticks", "OS.get_unix_time", "add_child", "new()"):
            self.assertNotIn(bad, "\n".join(code))


if __name__ == "__main__":
    unittest.main()
