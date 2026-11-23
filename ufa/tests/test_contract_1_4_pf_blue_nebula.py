"""Contract 1.4, Blue Nebula (rebuild game): canned telemetry diff test (no game, no build run).

The adapter.py of the base commit 38218335 and of this branch are driven through a whole episode,
``launch`` included (its two discarded resets), and a reset after play (the reconnect lines), with
every side effect stubbed: ``subprocess`` (the memory guard), ``time``, ``find_free_port``,
``ProcessGroup``, ``Xvfb``, ``run_wsl`` and ``JsonLineChannel`` are replaced in the module under test,
and the fake game answers the hook's text commands with canned replies (field names from
``state_json`` in hook/ufa_hook.cpp). The fake game adds the c14 hook's ``"c14"`` marker to state
replies only when the launch env carries ``UFA_C14=1``, as the c14 hook does.

* group ``contract_1_4`` off, under every GROUP_SETS entry: observations, events, capabilities, every
  line sent to the game, and the argv, cwd and env of the launch are byte equal (old against new);
* group on: ``validate_capabilities_1_4`` is clean, ``strip_1_4`` gives the old observation,
  ``EpisodeValidator14`` is clean, the lines sent are those of the group off run, the launch differs
  only by ``UFA_C14=1`` (no ``UFA_BUGS`` key at all); ``episode.outcome`` is claimed only without a
  step cap, then won, lost or unknown from the game's announcement at intermission only;
* fail closed: no c14 binary configured, a binary or home inside a shared tree, no scratch home, a non
  empty bug guard list (condition C2) each refuse BEFORE anything starts (no memory guard call
  either); a reply without the marker raises;
* static: hook/c14/ufa_hook.cpp equals hook/ufa_hook.cpp plus insertions only, each a block opened by
  the switch check ``if(ufa_c14())`` or one of the two listed declaration chunks; the c14 source patch
  applied after the original patch only inserts three marked lines into game.cpp (v1.6.1 copy).
"""
from __future__ import annotations

import copy
import difflib
import importlib.util
import types
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from ufa.contract import Action, declared_extra_keys, validate_obs
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, REPO, _load_new, _load_old, j

GAME = "blue_nebula"
HOOK = REPO / "ufa" / "adapters" / GAME / "hook"
C14_BIN = "/root/ufa-c14/blue_nebula/c14/bin/blue-nebula_ufa"
C14_HOME = "/root/ufa-c14/blue_nebula/home/t1"
C14_CFG = {"binary": C14_BIN, "home_dir": C14_HOME}
SHARED_BIN = "/root/ufa/R46012/bin/blue-nebula_ufa"
SHARED_HOME = "/root/ufa/R46012/home"
GAME_DIR = "/root/ufa/R46012/game"
#: a copy of the pristine v1.6.1 game.cpp (git show of tag v1.6.1, commit 9ea8b126), kept on D:
PRISTINE_GAME_CPP = Path(r"D:\wt\c14-scratch\blue_nebula\v1.6.1\src\game\game.cpp")
CS_ALIVE, CS_DEAD = 0, 1


def bn_raw(t: int, *, gamestate: int = 5, state: int = CS_ALIVE, events: list | None = None,
           c14: dict | None = None, timeremaining: int = 600) -> dict[str, Any]:
    interm = gamestate == 7
    p = {"cn": 0, "o": [512.0 + t, 640.0, 64.0 + 14.0], "height": 14.0, "vel": [1.0, 0.5, 0.0],
         "falling": [0.0, 0.0, 0.0], "yaw": 30.0 + t, "pitch": -2.0, "health": 100 if state == CS_ALIVE else 0,
         "maxhealth": 100, "weap": 3, "weapname": "shotgun", "ammo": 8 - t % 8, "ammomax": 8,
         "state": state, "team": 1, "frags": t // 2, "deaths": 0, "points": t, "crouch": t % 2, "zoom": 0,
         "actortype": 0}
    return {"tick": 8 * t, "step": t, "millis": 133 * t, "map": "abuse", "gamemode": 2, "mutators": 0,
            "gamestate": gamestate, "playing": 0 if interm else 1, "intermission": 1 if interm else 0,
            "timeremaining_s": timeremaining, "team_mode": 1, "p": p,
            "fovy": 83.58, "curfov": 100.0, "aspect": 1.33333,
            "actors": [{"cn": 1, "name": "bot1", "actortype": 1, "team": 2, "o": [700.0, 650.0, 78.0],
                        "height": 14.0, "yaw": 90.0, "health": 100, "state": 0, "los": 1, "frags": 0, "weap": 4},
                       {"cn": 2, "name": "bot2", "actortype": 1, "team": 1, "o": [300.0, 650.0, 78.0],
                        "height": 14.0, "yaw": 10.0, "health": 100, "state": 0, "los": 0, "frags": 1, "weap": 3}],
            "events": events or [], "_c14": c14 or {}}


def _c(floor=1, ladder=0, liquid=0, spree=0, announced=(), outcome=None):
    return {"v": 1, "floor": floor, "ladder": ladder, "liquid": liquid, "spree": spree,
            "announced": list(announced), "outcome": outcome}


KILL = {"type": "kill", "tick": 16, "source": "player", "target": "c1", "amount": None,
        "detail": {"weapon": "shotgun", "flags": 1, "self": False, "friendly": False, "lost": False,
                   "spawn": False, "material": False}}


def _seq(end: str, after_resets: int = 0) -> list[dict[str, Any]]:
    """The two launch reset replies, then 5 step replies ending as ``end``, then ``after_resets`` more
    reset replies (a reset after play sends three map loads)."""
    raws = [bn_raw(0, c14=_c(), timeremaining=-1), bn_raw(0, c14=_c()),
            bn_raw(1, c14=_c(floor=0, ladder=1), timeremaining=599),
            bn_raw(2, events=[KILL], c14=_c(spree=2, announced=["double-killing"])),
            bn_raw(3, state=CS_DEAD, c14=_c(spree=2, liquid=1)),
            # a mid play YOUWIN would never be latched by the hook; even if a reply carried one while
            # the episode runs, the outcome stays null
            bn_raw(4, c14=_c(spree=0, outcome="youwin"), timeremaining=598)]
    if end == "won":
        last = bn_raw(5, gamestate=7, c14=_c(outcome="youwin"), timeremaining=10)
    elif end == "lost":
        last = bn_raw(5, gamestate=7, c14=_c(outcome="youlose"), timeremaining=10)
    elif end == "draw":
        last = bn_raw(5, gamestate=7, c14=_c(outcome="draw"), timeremaining=10)
    elif end == "nolatch":
        last = bn_raw(5, gamestate=7, c14=_c(outcome=None), timeremaining=10)
    elif end == "running":
        last = bn_raw(5, c14=_c(), timeremaining=597)
    else:
        raise ValueError(end)
    return raws + [last] + [bn_raw(0, c14=_c(), timeremaining=600) for _ in range(after_resets)]


ENDS = ("won", "lost", "draw", "nolatch", "running")
CAP = {"max_steps": 5}


class FakeProc:
    def poll(self):
        return None


class World:
    """Records every side effect of a launch and plays the canned game."""

    def __init__(self, raws: list[dict[str, Any]], marker: str = "env") -> None:
        self.raws = list(raws)
        self.marker = marker            # "env": as the c14 hook; "never"; "first_only"
        self.calls: list[Any] = []      # every stubbed side effect, in order
        self.sent: list[str] = []       # every line to the game
        self.c14_env = False
        self.n_state = 0
        self.pending: list[Any] = []
        world = self

        class PG:
            def __init__(self, label="ufa", **kw):
                world.calls.append(("ProcessGroup", label, sorted(kw.items())))

            def start(self, argv, *, cwd=None, env=None, wsl=False, log_path=None, **kw):
                world.calls.append(("start", list(argv), cwd, list((env or {}).items()), wsl, log_path))
                world.c14_env = (env or {}).get("UFA_C14") == "1"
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
            def __init__(self, out, rc=0):
                self.stdout = out
                self.returncode = rc

        def run_wsl(cmd, timeout=30.0, **kw):
            world.calls.append(("run_wsl", cmd, timeout))
            return R("free")

        def find_free_port(lo, hi, **kw):
            world.calls.append(("find_free_port", lo, hi))
            return lo

        def sp_run(argv, **kw):
            world.calls.append(("subprocess.run", list(argv), sorted(k for k in kw)))
            return R("ok", 0)

        class Sock:
            def settimeout(self, t):
                pass

            def sendall(self, data):
                line = data.decode("utf-8")
                assert line.endswith("\n")
                line = line[:-1]
                world.sent.append(line)
                cmd = line.split(" ", 1)[0]
                if cmd in ("reset", "step"):
                    r = copy.deepcopy(world.raws.pop(0))
                    c = r.pop("_c14")
                    world.n_state += 1
                    if world.c14_env and (world.marker == "env" or (world.marker == "first_only"
                                                                    and world.n_state == 1)):
                        r["c14"] = c
                    world.pending.append(r)
                else:
                    world.pending.append({"ok": 1})

        class Ch:
            io_timeout = 60.0

            def __init__(self):
                self.sock = Sock()

            def recv(self, timeout=0):
                return world.pending.pop(0)

            def close(self):
                world.calls.append(("channel.close",))

        class JLC:
            @staticmethod
            def connect(host, port, timeout=30.0, io_timeout=None, alive=None):
                world.calls.append(("connect", host, port, timeout, io_timeout))
                return Ch()

        clock = iter(range(10 ** 6))
        self.stubs = {"ProcessGroup": PG, "Xvfb": XV, "run_wsl": run_wsl, "find_free_port": find_free_port,
                      "JsonLineChannel": JLC,
                      "subprocess": types.SimpleNamespace(run=sp_run),
                      "time": types.SimpleNamespace(sleep=lambda s: None,
                                                    monotonic=lambda: float(next(clock)))}


def run_bn_full(mod, groups, end: str = "running", *, extra_cfg: dict | None = None, marker: str = "env",
                reset_after: bool = False):
    """The reset observation (from launch) followed by the five step observations, and with
    ``reset_after`` the observation of a reset after play."""
    w = World(_seq(end, 3 if reset_after else 0), marker)
    cfg = {"adapter_fixes": sorted(groups), **(extra_cfg or {})}
    with mock.patch.multiple(mod, **w.stubs):
        a = mod.ADAPTER_CLASS()
        obs = []
        try:
            a.launch(8802301, cfg)          # resets twice
            obs.append(copy.deepcopy(a._last))
            for i in range(5):
                o, _ = a.step(Action(move=1 + i % 4, turn=0 if i == 2 else i % 3, fire=i % 2, crouch=int(i == 3),
                                     reload=int(i == 4), look=(1.5, -0.5) if i == 2 else None))
                obs.append(o)
            if reset_after:
                obs.append(a.reset(8802301))
        finally:
            a.close()
        caps = a.capabilities()
    return obs, caps, w


def _starts(w: World) -> list[Any]:
    return [c for c in w.calls if c[0] == "start"]


class BlueNebulaDiff(unittest.TestCase):
    def _mods(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(GAME)

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old, new = self._mods()
        for g in GROUP_SETS:
            for end in ENDS:
                for extra in ({}, dict(C14_CFG), {**C14_CFG, **CAP}):
                    for ra in (False, True):
                        with self.subTest(groups=sorted(g), end=end, cfg=extra, reset_after=ra):
                            o_old, c_old, w_old = run_bn_full(old, g, end, extra_cfg=extra, reset_after=ra)
                            o_new, c_new, w_new = run_bn_full(new, g, end, extra_cfg=extra, reset_after=ra)
                            self.assertEqual(j(o_old), j(o_new))                 # observations and events
                            self.assertEqual(j(c_old), j(c_new))                 # capabilities
                            self.assertEqual(j(w_old.sent), j(w_new.sent))       # every line to the game
                            self.assertEqual(j(w_old.calls), j(w_new.calls))     # argv, cwd, env, every call
                            self.assertNotIn("contract", c_new)
                            self.assertFalse(w_new.c14_env)
                            self.assertTrue(all("c14" not in j(o) for o in o_new))
            for end in ENDS:
                for extra in (dict(C14_CFG), {**C14_CFG, **CAP}):
                    for ra in (False, True):
                        with self.subTest(groups=sorted(g), end=end, cfg=extra, reset_after=ra, group="on"):
                            capped = "max_steps" in extra
                            o_old, c_old, w_old = run_bn_full(old, g, end, extra_cfg=extra, reset_after=ra)
                            o_on, c_on, w_on = run_bn_full(new, g | {"contract_1_4"}, end, extra_cfg=extra,
                                                           reset_after=ra)
                            self.assertEqual(c_on.get("contract"), "1.4")
                            self.assertEqual(c_on["actions_1_4"], {"zoom": False, "drop": False})
                            self.assertEqual(validate_capabilities_1_4(c_on), [])
                            claims = {k for k in c_on["obs"] if k in ("extra.move_state", "extra.streak",
                                                                      "extra.objective", "episode.outcome",
                                                                      "extra.zone", "extra.items.dropped_by",
                                                                      "events.pickup.via_buy")}
                            want = {"extra.move_state", "extra.streak", "extra.objective"}
                            self.assertEqual(claims, want if capped else want | {"episode.outcome"})
                            self.assertEqual(j(o_old), j([strip_1_4(o, c_on) for o in o_on]))
                            # the 1.4 validator finds exactly the 1.3 problems of the old observation under the
                            # old capabilities and nothing more. Under the items group that is one problem per
                            # observation in BOTH: the shipped hook sends no item list (only the private rollout
                            # build did, adapter.py), so a claimed extra.items is missing before and after 1.4
                            pre = [validate_obs(x, declared_extra_keys(c_old)) for x in o_old]
                            self.assertEqual(bool(pre[0]), "items" in g)
                            # 2026-11-24 (H398, RERUN-DEFECTS-DIAGNOSIS-2026-11-24.md B): the live 1.4 runtime is
                            # strict and refused that 1.3 problem at reset. Under contract_1_4 c14.py now keeps the
                            # extra.items claim only if the reset reply carried items. So the 1.3 problem is exactly
                            # the missing items, the 1.4 capabilities drop that one claim, and the 1.4 validator
                            # finds no problem. Was: self.assertEqual(v(o), pre[k]) for every observation.
                            self.assertTrue(all(set(x) <= {"extra.items declared but missing"} for x in pre))
                            self.assertEqual("extra.items" in c_old["obs"], "items" in g)
                            self.assertNotIn("extra.items", c_on["obs"])
                            if "items" in g:
                                self.assertIn("items_claim_dropped", c_on["contract_1_4"])
                            pre = [[] for _ in pre]
                            v = EpisodeValidator14(c_on)
                            for k, o in enumerate(o_on[:6]):
                                self.assertEqual(v(o), pre[k])
                                self.assertNotIn("c14", o["extra"])
                                if capped:
                                    self.assertNotIn("outcome", o["episode"])
                            for k, o in enumerate(o_on[6:], start=6):   # the next episode's first observation
                                self.assertEqual(EpisodeValidator14(c_on)(o), pre[k])
                            self.assertEqual(j(w_old.sent), j(w_on.sent))      # no added field is sent
                            (s_old,), (s_on,) = _starts(w_old), _starts(w_on)
                            self.assertEqual(s_old[1][3], C14_BIN)
                            self.assertIn(f"-h{C14_HOME}", s_old[1])
                            self.assertEqual(s_old[1], s_on[1])
                            self.assertEqual(s_old[2], s_on[2])
                            self.assertEqual(s_on[2], GAME_DIR)
                            env_on = dict(s_on[3])
                            self.assertEqual(env_on.pop("UFA_C14"), "1")
                            self.assertEqual(dict(s_old[3]), env_on)
                            self.assertNotIn("UFA_BUGS", env_on)
                            self.assertEqual([c for c in w_old.calls if c[0] != "start"],
                                             [c for c in w_on.calls if c[0] != "start"])

    def test_fields_come_from_the_hook(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        o, _c, _w = run_bn_full(new, on, "won", extra_cfg=dict(C14_CFG))
        ms = [x["extra"]["move_state"] for x in o]
        self.assertEqual([m["on_ground"] for m in ms], [True, False, True, True, True, True])
        self.assertEqual([m["on_ladder"] for m in ms], [False, True, False, False, False, False])
        self.assertEqual([m["mode"] for m in ms], ["dry", "dry", "dry", "liquid", "dry", "dry"])   # H262
        self.assertTrue(all(m["wall_contact"] is None for m in ms))
        st = [x["extra"]["streak"] for x in o]
        # spree 2 while dead (the client's stale copy) is null; 0 again after the respawn
        self.assertEqual([s["life_kills"] for s in st], [0, 0, 2, None, 0, 0])
        self.assertEqual([s["announced"] for s in st], [[], [], ["double-killing"], [], [], []])
        self.assertTrue(all(s["death_streak"] is None for s in st))
        raws = _seq("won")[1:]
        names = ["waiting", "getmap", "sendmap", "readying", "gameinfo", "playing", "overtime", "intermission",
                 "voting"]
        self.assertEqual([x["extra"]["objective"] for x in o],
                         [[{"id": "match_clock", "kind": "match_clock", "progress": None,
                            "timer_s": r["timeremaining_s"], "owner": None,
                            "state": names[r["gamestate"]]}] for r in raws])

    def test_no_time_limit_gives_null_timer(self):
        _old, new = self._mods()
        from ufa.adapters.blue_nebula import c14
        obs = {"extra": {}, "episode": {"done": False, "reason": None}}
        c14.post_obs({"c14": _c(), "p": {"state": 0}, "gamestate": 5, "timeremaining_s": -1}, obs, CAP)
        self.assertEqual(obs["extra"]["objective"][0]["timer_s"], None)
        self.assertEqual(obs["extra"]["objective"][0]["state"], "playing")
        obs = {"extra": {}, "episode": {"done": False, "reason": None}}
        c14.post_obs({"c14": _c(), "p": {"state": 0}, "gamestate": 99, "timeremaining_s": 0}, obs, CAP)
        self.assertEqual(obs["extra"]["objective"][0]["timer_s"], 0)
        self.assertIsNone(obs["extra"]["objective"][0]["state"])

    def test_outcome_only_from_the_game_at_intermission(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        want = {"won": "won", "lost": "lost", "draw": "unknown", "nolatch": "unknown", "running": None}
        for end, out in want.items():
            with self.subTest(end=end):
                o, c, _w = run_bn_full(new, on, end, extra_cfg=dict(C14_CFG))
                self.assertIn("episode.outcome", c["obs"])
                self.assertEqual([x["episode"]["outcome"] for x in o[:-1]], [None] * 5)   # incl. mid play youwin
                self.assertEqual(o[-1]["episode"]["outcome"], out)
                self.assertEqual(o[-1]["episode"]["done"], end != "running")
        # with a step cap the episode ends at the cap and the outcome is not claimed at all
        for end in ENDS:
            with self.subTest(end=end, capped=True):
                o, c, _w = run_bn_full(new, on, end, extra_cfg={**C14_CFG, **CAP})
                self.assertNotIn("episode.outcome", c["obs"])
                self.assertTrue(o[-1]["episode"]["done"])
                self.assertTrue(all("outcome" not in x["episode"] for x in o))

    def test_refusals_before_any_start(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        bad = ({}, {"home_dir": C14_HOME}, {"binary": None, "home_dir": C14_HOME},
               {"binary": "", "home_dir": C14_HOME},
               {"binary": SHARED_BIN, "home_dir": C14_HOME}, {"binary": "/root/ufa/R46012/bin/", "home_dir": C14_HOME},
               {"binary": "/root/ufa/other/bin/x", "home_dir": C14_HOME},
               {"binary": "/root/ufa-R46012/bin/blue-nebula_ufa", "home_dir": C14_HOME},
               {"binary": "/mnt/d/fps-slr/adapters/work/R46012/bin/blue-nebula_ufa", "home_dir": C14_HOME},
               {"binary": "\\root\\ufa\\R46012\\bin\\blue-nebula_ufa", "home_dir": C14_HOME},
               {"binary": C14_BIN}, {"binary": C14_BIN, "home_dir": ""},
               {"binary": C14_BIN, "home_dir": SHARED_HOME}, {"binary": C14_BIN, "home_dir": "/root/ufa"},
               # relative paths resolve against the shared data folder; dot segments and doubled slashes
               {"binary": "../bin/blue-nebula_ufa", "home_dir": C14_HOME}, {"binary": C14_BIN, "home_dir": "../home"},
               {"binary": "bin/x", "home_dir": C14_HOME},
               {"binary": "/root/ufa-c14/../ufa/R46012/bin/blue-nebula_ufa", "home_dir": C14_HOME},
               {"binary": "/root/./ufa/R46012/bin/blue-nebula_ufa", "home_dir": C14_HOME},
               {"binary": "//root/ufa/R46012/bin/blue-nebula_ufa", "home_dir": C14_HOME},
               {"binary": C14_BIN, "home_dir": "/root/ufa-c14/../ufa/R46012/home"},
               {"binary": C14_BIN, "home_dir": "///root//ufa/R46012/home/"},
               {**C14_CFG, "ufa_bugs": ["x"]}, {**C14_CFG, "ufa_bugs": "x"})
        for extra in bad:
            with self.subTest(cfg=extra):
                w = World(_seq("running"))
                with mock.patch.multiple(new, **w.stubs):
                    a = new.ADAPTER_CLASS()
                    with self.assertRaises(RuntimeError):
                        a.launch(8802301, {"adapter_fixes": sorted(on), **extra})
                self.assertEqual(w.calls, [])
                self.assertEqual(w.sent, [])
        # a scratch tree that merely starts with the same letters is not a shared tree
        w = World(_seq("running"))
        with mock.patch.multiple(new, **w.stubs):
            new.ADAPTER_CLASS().launch(8802301, {"adapter_fixes": sorted(on), "binary": "/root/ufa-c14/x/bin/b",
                                                 "home_dir": "/root/ufa-c14/x/home"})
        self.assertTrue(_starts(w))
        # the same configs with the group off launch as before (no refusal)
        for extra in ({}, {"binary": SHARED_BIN}):
            w = World(_seq("running"))
            with mock.patch.multiple(new, **w.stubs):
                new.ADAPTER_CLASS().launch(8802301, {"adapter_fixes": [], **extra})
            self.assertTrue(_starts(w))

    def test_missing_marker_raises(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        with self.assertRaisesRegex(RuntimeError, "c14 marker"):
            run_bn_full(new, on, extra_cfg=dict(C14_CFG), marker="never")
        with self.assertRaisesRegex(RuntimeError, "c14 marker"):
            run_bn_full(new, on, extra_cfg=dict(C14_CFG), marker="first_only")


#: new declarations of hook/c14/ufa_hook.cpp outside the switch blocks (listed, checked exactly)
DECL = r'''// contract 1.4: the switch UFA_C14, read once; every addition below runs only when it is set
static int ufa_c14_state = -1;          // -1 unknown, 0 off, 1 on
static int ufa_c14_style = 0;           // spree and multi-kill style bits of the agent's kills this step (switch only)
static int ufa_c14_outcome = -1;        // the game's own end of match announcement at intermission (switch only)
static bool ufa_c14()
{
    if(ufa_c14_state < 0)
    {
        const char *v = getenv("UFA_C14");
        ufa_c14_state = (v && !strcmp(v, "1")) ? 1 : 0;
    }
    return ufa_c14_state == 1;
}
// the game's own obituary words for the spree and multi-kill style bits (game.cpp killed)
static const struct { int bit; const char *name; } ufa_c14_styles[] = {
    { FRAG_SPREE1, "carnage" }, { FRAG_SPREE2, "slaughter" }, { FRAG_SPREE3, "massacre" }, { FRAG_SPREE4, "bloodbath" },
    { FRAG_MKILL1, "double-killing" }, { FRAG_MKILL2, "triple-killing" }, { FRAG_MKILL3, "multi-killing" }
};'''

#: the two new callbacks, each a body made of one block opened by ``if(ufa_on && ufa_c14())``
FUNCS = r'''// contract 1.4 callbacks, called from game.cpp only in the c14 build (c14/patch_source_c14.py)
void ufa_hook_c14_style(gameent *d, gameent *v, int style)
{
    if(ufa_on && ufa_c14())
    {
        // the server's style bits of a kill BY the agent of another body (sprees and multi-kills)
        if(d && v == &game::player1 && d != &game::player1) ufa_c14_style |= style&(FRAG_CHECK|FRAG_MULTI);
    }
}

void ufa_hook_c14_announce(int idx)
{
    if(ufa_on && ufa_c14())
    {
        // the first end of match announcement the game makes after it entered intermission
        // (scoreboard.cpp showscores); a round end announcement during play is not latched
        if(ufa_c14_outcome < 0 && gs_intermission(game::gamestate) && (idx == S_V_YOUWIN || idx == S_V_YOULOSE || idx == S_V_DRAW)) ufa_c14_outcome = idx;
    }
}
'''

ALLOWED_DECLS = [DECL.split("\n"), FUNCS.split("\n")]


def _lines(p: Path) -> list[str]:
    return p.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")


def _code(ln: str) -> str:
    code = ln.split("//")[0]
    return "".join(code.replace('\\"', "").split('"')[0::2])    # braces inside string literals do not count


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
            opened = [c for c in cands if len(c) > 1 and c[0].strip() == "if(ufa_c14())" and c[1].strip() == "{"]
            chunk = opened[0] if opened else new[j1:j2]
            # a switch block (Allman style): the check, an opening brace on its own line at the same
            # indent, brace balanced, closed on its last line at the same indent
            self.assertEqual(chunk[0].strip(), "if(ufa_c14())", chunk)
            ind = chunk[0][:len(chunk[0]) - len(chunk[0].lstrip())]
            self.assertEqual(chunk[1], ind + "{", chunk)
            self.assertEqual(chunk[-1], ind + "}", chunk)
            depth = 0
            for k, ln in enumerate(chunk[1:], start=1):
                c = _code(ln)
                depth += c.count("{") - c.count("}")
                if k < len(chunk) - 1:
                    self.assertGreater(depth, 0, chunk)
            self.assertEqual(depth, 0, chunk)
            blocks += 1
        self.assertEqual(sorted(map(tuple, decls)), sorted(map(tuple, ALLOWED_DECLS)))
        self.assertEqual(blocks, 4)
        old_text, new_text = "\n".join(old), "\n".join(new)
        self.assertEqual(new_text.count('"UFA_C14"'), 1)
        for name in ("ufa_c14", "UFA_C14", "ufa_hook_c14_"):
            self.assertNotIn(name, old_text)
        # the two new callbacks start with the armed and switch check, so a disarmed or group off
        # game runs nothing of them
        for fn in ("void ufa_hook_c14_style(", "void ufa_hook_c14_announce("):
            i = new_text.index(fn)
            body = new_text[i:].split("\n")
            self.assertEqual(body[1], "{")
            self.assertEqual(body[2].strip(), "if(ufa_on && ufa_c14())")
        # the c14 hook takes no new input: no added sscanf, doaction or execute
        added = [ln for _t, _a, _b, j1, j2 in ops for ln in new[j1:j2]]
        for word in ("sscanf", "doaction", "execute(", "srand", "rnd(", "ufa_send"):
            self.assertFalse(any(word in _code(ln) for ln in added), word)

    def test_marker_text_and_latch(self):
        new = (HOOK / "c14" / "ufa_hook.cpp").read_text(encoding="utf-8")
        self.assertIn(r'"\"c14\":{\"v\":1,\"floor\":%d,', new)
        self.assertIn("p.physstate >= PHYS_SLOPE ? 1 : 0", new)
        self.assertIn("gs_intermission(game::gamestate)", new)

    def test_c14_source_patch_only_inserts_three_marked_lines(self):
        """The original patch_source.py and then c14/patch_source_c14.py, applied in memory to the
        pristine v1.6.1 game.cpp: the c14 patch inserts exactly three lines, each marked, each calling
        or declaring only the c14 callbacks. Skipped when the kept v1.6.1 copy is not on this machine."""
        gp = PRISTINE_GAME_CPP
        if not gp.exists():
            self.skipTest("v1.6.1 game.cpp copy not on this machine")

        def load(p: Path):
            spec = importlib.util.spec_from_file_location(f"_bn_{p.stem}", p)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            return m

        def edits_of(m) -> dict[str, list]:
            rec: dict[str, list] = {}
            m.patch = lambda path, edits: rec.setdefault(Path(path).as_posix().split("/src/")[-1], edits)
            m.main("ROOT")
            return rec

        base = edits_of(load(HOOK / "patch_source.py"))
        c14 = edits_of(load(HOOK / "c14" / "patch_source_c14.py"))
        self.assertEqual(sorted(c14), ["game/game.cpp"])
        text = gp.read_bytes().decode("latin-1").replace("\r\n", "\n")
        for a, n in base["game/game.cpp"]:
            self.assertEqual(text.count(a), 1)
            text = text.replace(a, n)
        before = text.split("\n")
        for a, n in c14["game/game.cpp"]:
            self.assertEqual(text.count(a), 1, a)
            self.assertTrue(n.startswith(a))
            text = text.replace(a, n)
        after = text.split("\n")
        ops = [op for op in difflib.SequenceMatcher(a=before, b=after, autojunk=False).get_opcodes()
               if op[0] != "equal"]
        added = [ln for _t, _a, _b, j1, j2 in ops for ln in after[j1:j2]]
        self.assertTrue(all(op[0] == "insert" for op in ops), ops)
        self.assertEqual(len(added), 3)
        for ln in added:
            self.assertTrue(ln.rstrip().endswith("// UFA c14 hook"), ln)
            self.assertIn("ufa_hook_c14_", ln)
        self.assertIn("        ufa_hook_c14_style(d, v, style);   // UFA c14 hook", added)
        self.assertIn("        ufa_hook_c14_announce(idx);   // UFA c14 hook", added)


if __name__ == "__main__":
    unittest.main()
