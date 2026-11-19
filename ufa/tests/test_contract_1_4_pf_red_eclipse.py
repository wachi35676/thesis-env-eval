"""Contract 1.4, Red Eclipse (rebuild game): canned telemetry diff test (no game, no build run).

The adapter.py of the base commit 38218335 and of this branch are driven through a whole episode,
``launch`` included, with every side effect stubbed: ``subprocess`` (the memory guard), ``time`` (the
close pause), ``find_free_port``, ``ProcessGroup``, ``Xvfb``, ``run_wsl`` and ``JsonLineChannel`` are
replaced in the module under test, and the fake game answers the hook's text commands with canned
replies (field names from ``state_json`` in hook/ufa_hook.cpp). The fake game adds the c14 hook's
``"c14"`` marker only when the launch env carries ``UFA_C14=1``, as the c14 hook does.

* group ``contract_1_4`` off, under every GROUP_SETS entry: observations, events, capabilities, every
  line sent to the game, and the argv, cwd and env of the launch are byte equal (old against new);
* group on: ``validate_capabilities_1_4`` is clean, ``strip_1_4`` gives the old observation,
  ``EpisodeValidator14`` is clean, the lines sent are those of the group off run, the launch differs
  only by ``UFA_C14=1`` (``UFA_BUGS`` stays empty); ``episode.outcome`` is claimed only without a step
  cap, then won, lost or unknown from the game's announcement at intermission only;
* fail closed: no c14 runtime configured, a runtime inside the shared work tree, a non empty bug guard
  list (condition C2) each refuse BEFORE anything starts (no memory guard call either); a reply
  without the marker raises;
* static: hook/c14/ufa_hook.cpp equals hook/ufa_hook.cpp plus insertions only, each a block opened by
  the switch check ``if(ufa_c14())`` or one of the two listed declaration chunks; the c14 source patch
  applied after the original patch only inserts three marked lines into game.cpp.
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

from ufa.contract import Action
from ufa.contract_1_4 import EpisodeValidator14, strip_1_4, validate_capabilities_1_4
from ufa.tests.test_contract_1_4_adapters_diff import GROUP_SETS, REPO, _load_new, _load_old, j

GAME = "red_eclipse"
HOOK = REPO / "ufa" / "adapters" / GAME / "hook"
C14_DIR = "/mnt/d/wt/c14-build/red_eclipse/c14/game"
SHARED_DIR = "/mnt/d/fps-slr/adapters/work/N0306/game"
PRISTINE_SRC = Path(r"D:\fps-slr\games\N0306-red-eclipse\game\redeclipse-2.0.0-win\src")
CS_ALIVE, CS_DEAD = 0, 1


def re_raw(t: int, *, gamestate: int = 5, state: int = CS_ALIVE, events: list | None = None,
           c14: dict | None = None, timeremaining: int = 600) -> dict[str, Any]:
    interm = gamestate == 7
    p = {"cn": 0, "o": [512.0 + t, 640.0, 64.0 + 27.0], "height": 27.0, "vel": [1.0, 0.5, 0.0],
         "falling": [0.0, 0.0, 0.0], "yaw": 30.0 + t, "pitch": -2.0, "health": 1000 if state == CS_ALIVE else 0,
         "maxhealth": 1000, "weap": 4, "weapname": "smg", "ammo": 40 - t, "ammomax": 40, "store": 120,
         "state": state, "team": 0, "frags": t // 2, "deaths": 0, "points": t, "crouch": t % 2, "zoom": 0,
         "actortype": 0}
    return {"tick": 8 * t, "step": t, "millis": 133 * t, "map": "auster", "gamemode": 2, "mutators": 1,
            "gamestate": gamestate, "playing": 0 if interm else 1, "intermission": 1 if interm else 0,
            "timeremaining_s": timeremaining, "team_mode": 0, "p": p,
            "fovy": 83.58, "curfov": 100.0, "aspect": 1.33333, "reload": 0, "pheld": t % 2, "wready": 1,
            "protect": 0, "items": [{"i": 7, "w": "rifle", "o": [100.0, 200.0, 64.0], "s": 1}],
            "actors": [{"cn": 1, "name": "bot1", "actortype": 1, "team": 0, "o": [700.0, 650.0, 91.0],
                        "height": 27.0, "yaw": 90.0, "health": 1000, "state": 0, "los": 1, "frags": 0, "weap": 2}],
            "events": events or [], "_c14": c14 or {}}


def _c(floor=1, ladder=0, liquid=0, spree=0, announced=(), outcome=None):
    return {"v": 1, "floor": floor, "ladder": ladder, "liquid": liquid, "spree": spree,
            "announced": list(announced), "outcome": outcome}


KILL = {"type": "kill", "tick": 16, "source": "player", "target": "c1", "amount": None,
        "detail": {"weapon": "smg", "flags": 1, "self": False, "friendly": False, "lost": False,
                   "spawn": False, "material": False}}


def _seq(end: str) -> list[dict[str, Any]]:
    """The reset reply, then 5 step replies ending as ``end``."""
    raws = [re_raw(0, c14=_c()),
            re_raw(1, c14=_c(floor=0, ladder=1), timeremaining=599),
            re_raw(2, events=[KILL], c14=_c(spree=2, announced=["double-killing"])),
            re_raw(3, state=CS_DEAD, c14=_c(spree=2, liquid=1)),
            # a mid play YOUWIN would never be latched by the hook; even if a reply carried one while
            # the episode runs, the outcome stays null
            re_raw(4, c14=_c(spree=0, outcome="youwin"), timeremaining=598)]
    if end == "won":
        last = re_raw(5, gamestate=7, c14=_c(outcome="youwin"), timeremaining=0)
    elif end == "lost":
        last = re_raw(5, gamestate=7, c14=_c(outcome="youlose"), timeremaining=0)
    elif end == "draw":
        last = re_raw(5, gamestate=7, c14=_c(outcome="draw"), timeremaining=0)
    elif end == "nolatch":
        last = re_raw(5, gamestate=7, c14=_c(outcome=None), timeremaining=0)
    elif end == "running":
        last = re_raw(5, c14=_c(), timeremaining=597)
    else:
        raise ValueError(end)
    return raws + [last]


ENDS = ("won", "lost", "draw", "nolatch", "running")
CAP = {"max_steps": 5}


class FakeProc:
    def poll(self):
        return None


class World:
    """Records every side effect of a launch and plays the canned game."""

    def __init__(self, raws: list[dict[str, Any]], marker: str = "env") -> None:
        self.raws = list(raws)
        self.marker = marker            # "env": as the c14 hook; "never"; "reset_only"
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
            return R("")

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
                    if world.c14_env and (world.marker == "env" or (world.marker == "reset_only"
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

        self.stubs = {"ProcessGroup": PG, "Xvfb": XV, "run_wsl": run_wsl, "find_free_port": find_free_port,
                      "JsonLineChannel": JLC,
                      "subprocess": types.SimpleNamespace(run=sp_run),
                      "time": types.SimpleNamespace(sleep=lambda s: None)}


def run_re_full(mod, groups, end: str = "running", *, extra_cfg: dict | None = None, marker: str = "env"):
    """The reset observation (from launch) followed by the five step observations."""
    w = World(_seq(end), marker)
    cfg = {"adapter_fixes": sorted(groups), **(extra_cfg or {})}
    with mock.patch.multiple(mod, **w.stubs):
        a = mod.ADAPTER_CLASS()
        obs = []
        try:
            a.launch(8802101, cfg)          # resets once (config "resets" 1)
            obs.append(copy.deepcopy(a._last))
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


class RedEclipseDiff(unittest.TestCase):
    def _mods(self):
        old = _load_old(GAME)
        if old is None:
            self.skipTest("base commit not available")
        return old, _load_new(GAME)

    def test_off_equal_on_equal_after_strip_and_valid(self):
        old, new = self._mods()
        for g in GROUP_SETS:
            for end in ENDS:
                for extra in ({}, {"game_dir": C14_DIR}, {"game_dir": C14_DIR, **CAP}):
                    with self.subTest(groups=sorted(g), end=end, cfg=extra):
                        o_old, c_old, w_old = run_re_full(old, g, end, extra_cfg=extra)
                        o_new, c_new, w_new = run_re_full(new, g, end, extra_cfg=extra)
                        self.assertEqual(j(o_old), j(o_new))                 # observations and events
                        self.assertEqual(j(c_old), j(c_new))                 # capabilities
                        self.assertEqual(j(w_old.sent), j(w_new.sent))       # every line to the game
                        self.assertEqual(j(w_old.calls), j(w_new.calls))     # argv, cwd, env, every call
                        self.assertNotIn("contract", c_new)
                        self.assertFalse(w_new.c14_env)
                        self.assertTrue(all("c14" not in j(o) for o in o_new))
            for end in ENDS:
                for extra in ({"game_dir": C14_DIR}, {"game_dir": C14_DIR, **CAP}):
                    with self.subTest(groups=sorted(g), end=end, cfg=extra, group="on"):
                        capped = "max_steps" in extra
                        o_old, c_old, w_old = run_re_full(old, g, end, extra_cfg=extra)
                        o_on, c_on, w_on = run_re_full(new, g | {"contract_1_4"}, end, extra_cfg=extra)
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
                        v = EpisodeValidator14(c_on)
                        for o in o_on:
                            self.assertEqual(v(o), [])
                            self.assertNotIn("c14", o["extra"])
                            if capped:
                                self.assertNotIn("outcome", o["episode"])
                        self.assertEqual(j(w_old.sent), j(w_on.sent))      # no zoom or drop field is sent
                        (s_old,), (s_on,) = _starts(w_old), _starts(w_on)
                        self.assertEqual(s_old[1][3], f"{C14_DIR}/bin/redeclipse_ufa")
                        self.assertEqual(s_old[1], s_on[1])
                        self.assertEqual(s_old[2], s_on[2])
                        env_on = dict(s_on[3])
                        self.assertEqual(env_on.pop("UFA_C14"), "1")
                        self.assertEqual(dict(s_old[3]), env_on)
                        self.assertEqual(env_on["UFA_BUGS"], "")
                        self.assertEqual([c for c in w_old.calls if c[0] != "start"],
                                         [c for c in w_on.calls if c[0] != "start"])

    def test_fields_come_from_the_hook(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        o, _c, _w = run_re_full(new, on, "won", extra_cfg={"game_dir": C14_DIR})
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
        raws = _seq("won")
        self.assertEqual([x["extra"]["objective"] for x in o],
                         [[{"id": "match_clock", "kind": "match_clock", "progress": None,
                            "timer_s": r["timeremaining_s"], "owner": None,
                            "state": ["waiting", "getmap", "sendmap", "readying", "syncing", "playing", "overtime",
                                      "intermission", "voting"][r["gamestate"]]}] for r in raws])

    def test_outcome_only_from_the_game_at_intermission(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        want = {"won": "won", "lost": "lost", "draw": "unknown", "nolatch": "unknown", "running": None}
        for end, out in want.items():
            with self.subTest(end=end):
                o, c, _w = run_re_full(new, on, end, extra_cfg={"game_dir": C14_DIR})
                self.assertIn("episode.outcome", c["obs"])
                self.assertEqual([x["episode"]["outcome"] for x in o[:-1]], [None] * 5)   # incl. mid play youwin
                self.assertEqual(o[-1]["episode"]["outcome"], out)
                self.assertEqual(o[-1]["episode"]["done"], end != "running")
        # with a step cap the episode ends at the cap and the outcome is not claimed at all
        for end in ENDS:
            with self.subTest(end=end, capped=True):
                o, c, _w = run_re_full(new, on, end, extra_cfg={"game_dir": C14_DIR, **CAP})
                self.assertNotIn("episode.outcome", c["obs"])
                self.assertTrue(o[-1]["episode"]["done"])
                self.assertTrue(all("outcome" not in x["episode"] for x in o))

    def test_refusals_before_any_start(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        for extra in ({}, {"game_dir": None}, {"game_dir": ""}, {"game_dir": SHARED_DIR},
                      {"game_dir": SHARED_DIR + "/"}, {"game_dir": "/mnt/d/fps-slr/adapters/work/N0306/a2hook/game"},
                      {"game_dir": "/mnt/d/fps-slr/adapters/work"}, {"game_dir": "\\mnt\\d\\fps-slr\\adapters\\work\\N0306\\game"},
                      {"game_dir": C14_DIR, "ufa_bugs": ["x"]}, {"game_dir": C14_DIR, "ufa_bugs": "x"}):
            with self.subTest(cfg=extra):
                w = World(_seq("running"))
                with mock.patch.multiple(new, **w.stubs):
                    a = new.ADAPTER_CLASS()
                    with self.assertRaises(RuntimeError):
                        a.launch(8802101, {"adapter_fixes": sorted(on), **extra})
                self.assertEqual(w.calls, [])
                self.assertEqual(w.sent, [])
        # the same config with the group off launches as before (no refusal)
        w = World(_seq("running"))
        with mock.patch.multiple(new, **w.stubs):
            new.ADAPTER_CLASS().launch(8802101, {"adapter_fixes": []})
        self.assertTrue(_starts(w))

    def test_missing_marker_raises(self):
        _old, new = self._mods()
        on = frozenset({"contract_1_4"})
        with self.assertRaisesRegex(RuntimeError, "c14 marker"):
            run_re_full(new, on, extra_cfg={"game_dir": C14_DIR}, marker="never")
        with self.assertRaisesRegex(RuntimeError, "c14 marker"):
            run_re_full(new, on, extra_cfg={"game_dir": C14_DIR}, marker="reset_only")


#: new declarations of hook/c14/ufa_hook.cpp outside the switch blocks (listed, checked exactly)
DECL = r'''// contract 1.4: the switch UFA_C14, read once; every addition below runs only when it is set
static int ufa_c14_state = -1;          // -1 unknown, 0 off, 1 on
static int ufa_c14_style = 0;           // spree and multi-kill style bits of the agent's kills this step (switch only)
static int ufa_c14_outcome = -1;        // the game's own end of match announcement at intermission (switch only)
static bool ufa_c14_prev_zoom = false;  // zoom input of the previous step (switch only)
static bool ufa_c14_zoom_down = false;  // a secondary press for zoom was delivered and not yet released (switch only)
static bool ufa_c14_drop = false;       // a drop press was delivered this step (switch only)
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
        if(d && v == game::player1 && d != game::player1) ufa_c14_style |= style&(FRAG_CHECK|FRAG_MULTI);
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
        self.assertEqual(blocks, 6)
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

    def test_marker_text_and_latch(self):
        new = (HOOK / "c14" / "ufa_hook.cpp").read_text(encoding="utf-8")
        self.assertIn(r'"\"c14\":{\"v\":1,\"floor\":%d,', new)
        self.assertIn("p.physstate >= PHYS_SLOPE ? 1 : 0", new)
        self.assertIn("gs_intermission(game::gamestate)", new)

    def test_c14_source_patch_only_inserts_three_marked_lines(self):
        """The original patch_source.py and then c14/patch_source_c14.py, applied in memory to the
        pristine game.cpp: the c14 patch inserts exactly three lines, each marked, each calling or
        declaring only the c14 callbacks. Skipped when the pristine source is not on this machine."""
        gp = PRISTINE_SRC / "game" / "game.cpp"
        if not gp.exists():
            self.skipTest("pristine source not on this machine")

        def load(p: Path):
            spec = importlib.util.spec_from_file_location(f"_re_{p.stem}", p)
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
