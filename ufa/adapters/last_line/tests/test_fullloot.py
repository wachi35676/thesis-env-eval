"""Offline tests of the Last Line full loot prelude (config key ``prelude_full_loot``), 2026-11-15.

No game is started. Three layers.

1. Pure Python: the census harness is the frozen file, the generated harness equals its render,
   the adapter keeps the census behaviour with the key absent or false, the key is validated,
   and the build helper refuses every frozen tree.
2. Pure TypeScript (``test_prelude_loot.ts``): the decision rules, bundled with the pristine
   tree's own esbuild binary (read only) into a temporary directory and run by Node.
3. Harness over a FAKE game (``fake_game/src``, never the game): the census harness and the
   generated harness are each bundled against scripted fake game modules and run in Node,
   spoken to over TCP exactly as the adapter does. The census harness and the generated harness
   with the key off must give identical replies; with the key on the prelude must loot, mask
   the trigger, stop by the stated rule and never start an episode outside the combat phase.

Run:  bridges/piqueserver/.venv/Scripts/python.exe -m unittest ufa.adapters.last_line.tests.test_fullloot -v
Layers 2 and 3 are skipped, with a reason, when node or the esbuild binary is missing.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from ufa.adapters.last_line import adapter as ll
from ufa.adapters.last_line.hook import apply_hook, apply_hook_fullloot, fullloot_patch

HERE = Path(__file__).resolve().parent
FAKE = HERE / "fake_game" / "src"
NODE = shutil.which("node") or (r"C:\Program Files\nodejs\node.exe"
                                if Path(r"C:\Program Files\nodejs\node.exe").exists() else None)
ESBUILD = apply_hook.ESBUILD
HAVE_JS = bool(NODE) and ESBUILD.exists()
JS_SKIP = "node or the pristine tree's esbuild binary is not available"
TICK_CAP = 30 * 60
TEST_PORTS = (47740, 47799)   # outside every adapter block in LAUNCH-SETTINGS

# The fix is not used, by student decision of 2026-11-15, and launch refuses it
# (FULL_LOOT_NOT_USED). These tests are the evidence of what was built, so they lower the flag
# for this module only. The refusal itself is tested in ufa/tests/test_not_used_guards.py.
_guard = mock.patch.object(ll, "FULL_LOOT_NOT_USED", False)


def setUpModule() -> None:
    _guard.start()


def tearDownModule() -> None:
    _guard.stop()


# ---------------------------------------------------------------- layer 1, pure Python
class FrozenFiles(unittest.TestCase):
    def test_census_harness_is_the_frozen_file(self):
        import hashlib
        got = hashlib.sha256(fullloot_patch.CENSUS.read_bytes()).hexdigest()
        self.assertEqual(got, fullloot_patch.CENSUS_SHA256)
        m = Path(r"D:\fps-slr\adapters\work\R49685\hook_manifest.json")
        if m.exists():   # the frozen build's own record of the harness it was built from
            self.assertEqual(json.loads(m.read_text())["harness_sha256"], fullloot_patch.CENSUS_SHA256)

    def test_stored_equals_render(self):
        want = fullloot_patch.render(fullloot_patch.census_text())
        self.assertEqual(fullloot_patch.STORED.read_bytes().decode("utf-8"), want)

    def test_render_is_deterministic_and_anchors_unique(self):
        c = fullloot_patch.census_text()
        self.assertEqual(fullloot_patch.render(c), fullloot_patch.render(c))
        for name, old, _new in fullloot_patch.REPLACEMENTS:
            self.assertEqual(c.count(old), 1, name)

    def test_render_refuses_a_moved_anchor(self):
        c = fullloot_patch.census_text().replace("e.prelude.pilot_index = pilotIndex;", "e.prelude.pilotIndex = 1;")
        with self.assertRaises(RuntimeError):
            fullloot_patch.render(c)

    def test_census_lines_survive_except_the_replaced_ones(self):
        import difflib
        census = fullloot_patch.census_text().splitlines()
        gen = fullloot_patch.STORED.read_text(encoding="utf-8").splitlines()
        removed = []
        for op, i1, i2, _j1, _j2 in difflib.SequenceMatcher(None, census, gen, autojunk=False).get_opcodes():
            if op in ("delete", "replace"):
                removed += census[i1:i2]
        # exactly six census lines change: the header, the episode type, the grounded idle line,
        # the retry line, the loot loop and the loot command. Every other line is kept in order.
        starts = ["/* UFA in-engine hook for Last Line",
                  "  prelude: { ticks: number;",
                  '        if (player.deployment === "grounded") commands.set(PLAYER, createIdleCommand());',
                  '      if (player.deployment === "grounded" && tries > 1 && !state_alive(cfg)) break;',
                  '      while (state.phase !== "finished" && pl.alive && !getActiveWeapon(pl) && n++ <',
                  "        commands.set(PLAYER, pilot.update(pl, state, world, SIMULATION_STEP_SECONDS, PLAYER, living));"]
        self.assertEqual(len(removed), len(starts), removed)
        for ln, st in zip(removed, starts):
            self.assertTrue(ln.startswith(st), (ln, st))

    def test_key_is_read_only_as_strict_true(self):
        code = [ln for ln in fullloot_patch.STORED.read_text(encoding="utf-8").splitlines()
                if "prelude_full_loot" in ln and not ln.strip().startswith(("//", "/*", "*")) and "Opt in" not in ln
                and "With prelude_full_loot" not in ln]
        self.assertEqual(code, ["    const fullLoot = cfg.prelude_full_loot === true;"])

    def test_every_new_behaviour_is_behind_fullLoot(self):
        gen = fullloot_patch.STORED.read_text(encoding="utf-8")
        for token in ("maskPilotCommand(", "noteFullLoot(fl,", "fullLootGo()", "fl.flight_ground_ticks++"):
            for m in re.finditer(re.escape(token), gen):
                window = gen[max(0, m.start() - 700):m.start()]
                self.assertIn("fullLoot", window, token)

    def test_census_harness_does_not_import_the_rules(self):
        self.assertNotIn("prelude_loot", fullloot_patch.CENSUS.read_text(encoding="utf-8"))

    def test_versions_agree(self):
        ts = fullloot_patch.RULES.read_text(encoding="utf-8")
        self.assertIn(f'FULL_LOOT_VERSION = "{ll.FULL_LOOT_VERSION}"', ts)


class BuildTarget(unittest.TestCase):
    def test_default_target_is_a_new_sibling(self):
        apply_hook_fullloot.check_target(apply_hook_fullloot.WORK)
        self.assertNotEqual(str(apply_hook_fullloot.WORK).lower(), str(apply_hook.WORK).lower())
        self.assertIn("2026-11-15", str(apply_hook_fullloot.WORK))

    def test_refuses_the_census_tree_inside_and_parent(self):
        for p in (apply_hook.WORK, apply_hook.WORK / "src", apply_hook.WORK.parent,
                  Path(str(apply_hook.WORK).lower()), Path(str(apply_hook.WORK) + "\\")):
            with self.assertRaises(RuntimeError, msg=str(p)):
                apply_hook_fullloot.check_target(p)

    def test_refuses_every_launch_settings_root(self):
        roots = apply_hook_fullloot.frozen_roots()
        self.assertGreater(len(roots), 1)
        self.assertIn("d:/fps-slr/adapters/work/r49685/harness.mjs", roots)
        for r in roots:
            with self.assertRaises(RuntimeError, msg=r):
                apply_hook_fullloot.check_target(Path(r))

    def test_refuses_a_stale_stored_harness(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "x.ts"
            bad.write_text("// stale\n", encoding="utf-8")
            with mock.patch.object(fullloot_patch, "STORED", bad):
                with self.assertRaises(RuntimeError):
                    apply_hook_fullloot.harness_text()

    def test_apply_refuses_before_writing(self):
        with mock.patch.object(apply_hook_fullloot.shutil, "copytree") as cp:
            with self.assertRaises(RuntimeError):
                apply_hook_fullloot.apply(work=apply_hook.WORK)
            cp.assert_not_called()


def _raw(prelude_extra=None):
    """A minimal raw harness observation, shaped as ufa_harness.ts observe() writes it."""
    pre = {"ticks": 100, "landed_at_s": 3.0, "pilot_index": 5, "loot_ticks": 0, "retries": 0,
           "seed_requested": 1, "seed_used": 1}
    if prelude_extra:
        pre = {**pre, **prelude_extra}
    return {"tick": 0, "t": 0.0, "sim_t": 3.0, "phase": "combat", "ufa_seed_used": 1,
            "me": {"p": [1.0, 2.76, 3.0], "v": [0, 0, 0], "yaw": 0.5, "pitch": 0.0, "hp": 100, "hpmax": 100,
                   "armor": 0, "weapon": "rifle", "mag": 30, "reserve": 60, "alive": True, "dep": "grounded",
                   "fov": 1.18, "ar": 0, "reloading": False, "kills": 0, "slot": 0},
            "actors": [], "events": [{"type": "round_start", "tick": 0, "source": None, "target": None,
                                      "amount": None, "detail": {"reset": True}}],
            "done": False, "reason": None,
            "extra": {"map_id": "island", "map_seed": 7, "alive_count": 50, "stats": {}, "ufa_render": True,
                      "safe_zone": {"cx": 0, "cz": 0, "r": 900, "status": "waiting", "dps": 0, "stage": 0},
                      "prelude": pre, "loot": []}}


class _FakeChan:
    def __init__(self):
        self.sent = []

    def request(self, msg, timeout=None):
        self.sent.append(json.loads(json.dumps(msg)))
        return {"ok": True, "obs": _raw()}

    def send(self, msg):
        self.sent.append(msg)

    def close(self):
        pass


class _FakeProcs:
    starts = []

    def __init__(self, label=""):
        pass

    def start(self, argv, **kw):
        _FakeProcs.starts.append((list(argv), kw))
        p = mock.Mock()
        p.poll.return_value = None
        return p

    def close(self):
        pass


@contextlib.contextmanager
def _patched():
    """Adapter with no process and no build: records which build helper and bundle it used."""
    chan = _FakeChan()
    calls = {"census": 0, "full": 0}

    def census_apply():
        calls["census"] += 1
        return {"bundle": str(apply_hook.BUNDLE)}

    def full_apply():
        calls["full"] += 1
        return {"bundle": str(apply_hook_fullloot.bundle_path())}
    _FakeProcs.starts = []
    with mock.patch.object(ll.apply_hook, "apply", census_apply), \
         mock.patch.object(apply_hook_fullloot, "apply", full_apply), \
         mock.patch.object(ll, "ProcessGroup", _FakeProcs), \
         mock.patch.object(ll, "find_free_port", lambda lo, hi: lo), \
         mock.patch.object(ll.JsonLineChannel, "connect", classmethod(lambda cls, *a, **k: chan)):
        yield chan, calls


class AdapterPython(unittest.TestCase):
    def _run(self, config):
        with _patched() as (chan, calls):
            a = ll.LastLineAdapter()
            a.launch(1, config)
            obs = a.reset(1)
            caps = a.capabilities()
            return a, chan, calls, _FakeProcs.starts[-1], obs, caps

    def test_off_is_the_census_path(self):
        for config in ({}, {"port_block": [40960, 40979]}):
            a, chan, calls, (argv, kw), obs, caps = self._run(config)
            self.assertEqual(calls, {"census": 1, "full": 0})
            self.assertEqual(argv[1], str(apply_hook.BUNDLE))
            self.assertEqual(kw["cwd"], str(apply_hook.WORK))
            self.assertEqual(chan.sent[0]["config"], {"map_id": "island", "skip_deployment": True,
                                                      "disable_ai_snipers": True, "max_steps": 0})
            self.assertNotIn("handicap_fixes", caps)
            self.assertNotIn(ll.FULL_LOOT_KEY, a.config)

    def test_explicit_false_equals_absent(self):
        a0, c0, _, s0, o0, k0 = self._run({})
        a1, c1, _, s1, o1, k1 = self._run({ll.FULL_LOOT_KEY: False})
        self.assertEqual(c0.sent, c1.sent)
        self.assertEqual(s0, s1)
        self.assertEqual(o0, o1)
        self.assertEqual(k0, k1)

    def test_on_uses_its_own_tree(self):
        a, chan, calls, (argv, kw), obs, caps = self._run({ll.FULL_LOOT_KEY: True})
        self.assertEqual(calls, {"census": 0, "full": 1})
        self.assertEqual(argv[1], str(apply_hook_fullloot.bundle_path()))
        self.assertEqual(kw["cwd"], str(apply_hook_fullloot.WORK))
        self.assertEqual(chan.sent[0]["config"][ll.FULL_LOOT_KEY], True)
        self.assertEqual(set(chan.sent[0]["config"]), {"map_id", "skip_deployment", "disable_ai_snipers",
                                                      "max_steps", ll.FULL_LOOT_KEY})
        self.assertEqual(caps["handicap_fixes"], {ll.FULL_LOOT_KEY: ll.FULL_LOOT_VERSION})

    def test_on_changes_no_other_capability(self):
        *_, caps_off = self._run({})
        *_, caps_on = self._run({ll.FULL_LOOT_KEY: True})
        caps_on = dict(caps_on)
        caps_on.pop("handicap_fixes")
        self.assertEqual(caps_on, caps_off)

    def test_key_validation(self):
        for bad in ("true", 1, 0, None, "yes"):
            with _patched():
                with self.assertRaises(ValueError, msg=repr(bad)):
                    ll.LastLineAdapter().launch(1, {ll.FULL_LOOT_KEY: bad})

    def test_refuses_bundle_and_guards(self):
        for extra in ({"bundle": r"D:\x\harness.mjs"}, {"ufa_bugs": ["B1"]}):
            with _patched() as (_c, calls):
                with self.assertRaises(ValueError):
                    ll.LastLineAdapter().launch(1, {ll.FULL_LOOT_KEY: True, **extra})
                self.assertEqual(calls, {"census": 0, "full": 0})

    def test_canonical_obs_is_unchanged_by_default(self):
        rec = {"version": "2026-11-15.1", "stop": "armed_with_reserve"}
        a = ll.LastLineAdapter()
        a.config = {"bug_obs": False}
        off = a._to_canonical(_raw())
        self.assertIsNone(a.last_full_loot)
        a.config = {"bug_obs": False, ll.FULL_LOOT_KEY: True}
        raw = _raw({"full_loot": rec})
        on = a._to_canonical(raw)
        self.assertEqual(on, off, "the record is not published without the second key")
        self.assertEqual(a.last_full_loot, rec)
        self.assertIn("full_loot", raw["extra"]["prelude"], "the raw reply is not mutated")

    def test_second_key_publishes_the_record(self):
        rec = {"version": "2026-11-15.1", "stop": "time_cap"}
        a = ll.LastLineAdapter()
        a.config = {"bug_obs": False, ll.FULL_LOOT_KEY: True, ll.FULL_LOOT_OBS_KEY: True}
        on = a._to_canonical(_raw({"full_loot": rec}))
        self.assertEqual(on["extra"]["prelude"]["full_loot"], rec)

    def test_second_key_needs_the_first(self):
        with _patched():
            with self.assertRaises(ValueError):
                ll.LastLineAdapter().launch(1, {ll.FULL_LOOT_OBS_KEY: True})
            with self.assertRaises(ValueError):
                ll.LastLineAdapter().launch(1, {ll.FULL_LOOT_KEY: True, ll.FULL_LOOT_OBS_KEY: "yes"})


# ---------------------------------------------------------------- layer 2, pure TypeScript
@unittest.skipUnless(HAVE_JS, JS_SKIP)
class RulesTypeScript(unittest.TestCase):
    def test_prelude_loot_rules(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "t.mjs"
            r = subprocess.run([str(ESBUILD), str(HERE / "test_prelude_loot.ts"), "--bundle", "--platform=node",
                                "--format=esm", f"--outfile={out}", "--log-level=warning"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([NODE, str(out)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertRegex(r.stdout, r"PRELUDE_LOOT_OK \d+")


# ---------------------------------------------------------------- layer 3, harness over a fake game
def _bundle(harness: Path, d: Path) -> Path:
    src = d / "src"
    shutil.copytree(FAKE, src, ignore=shutil.ignore_patterns("README.md"))
    (src / "ufa").mkdir()
    shutil.copy2(harness, src / "ufa" / "harness.ts")
    shutil.copy2(fullloot_patch.RULES, src / "ufa" / "prelude_loot.ts")
    out = d / "harness.mjs"
    r = subprocess.run([str(ESBUILD), str(src / "ufa" / "harness.ts"), "--bundle", "--platform=node",
                        "--format=esm", "--target=node22", f"--outfile={out}", "--log-level=warning"],
                       capture_output=True, text=True, cwd=str(d))
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    return out


def _free_port() -> int:
    for p in range(*TEST_PORTS):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free test port")


class _Session:
    """One fake harness process, spoken to as the adapter does."""

    def __init__(self, bundle: Path, scenario: dict, trace: Path):
        self.port = _free_port()
        env = {**os.environ, "UFA_FAKE": json.dumps(scenario), "UFA_FAKE_TRACE": str(trace)}
        self.proc = subprocess.Popen([NODE, str(bundle), str(self.port)], env=env, cwd=str(bundle.parent),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.monotonic() + 20
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                self.sock.settimeout(300)
                break
            except OSError:
                if time.monotonic() > deadline or self.proc.poll() is not None:
                    raise RuntimeError("fake harness did not listen: " + self.proc.stderr.read().decode()[-2000:])
                time.sleep(0.05)
        self.f = self.sock.makefile("rwb")

    def call(self, msg):
        self.f.write((json.dumps(msg) + "\n").encode())
        self.f.flush()
        r = json.loads(self.f.readline())
        if not r.get("ok"):
            raise RuntimeError(r.get("error"))
        return r["obs"]

    def close(self):
        with contextlib.suppress(Exception):
            self.f.write(b'{"cmd":"quit"}\n')
            self.f.flush()
        with contextlib.suppress(Exception):
            self.sock.close()
        with contextlib.suppress(Exception):
            self.proc.wait(timeout=5)
        if self.proc.poll() is None:
            self.proc.kill()
        with contextlib.suppress(Exception):
            self.f.close()
        with contextlib.suppress(Exception):
            self.proc.stderr.close()


BASE_CFG = {"map_id": "island", "skip_deployment": True, "disable_ai_snipers": True, "max_steps": 0}
STEP_FIRE = {"move": 1, "dyaw_deg": 0, "dpitch_deg": 0, "look": None, "fire": 1, "jump": 0, "reload": 0,
             "use": 0, "next_weapon": 0}
SCENARIOS = {
    # player lands at 10, the bot at 100, so the grounded flight window is 90 ticks
    "standard": {"player_land": 10, "bot_land": 100, "weapon_after": 20, "ammo_after": 30},
    # combat starts 5 ticks after the player lands, so most looting is after combat begins
    "late": {"player_land": 10, "bot_land": 15, "weapon_after": 20, "ammo_after": 30},
    "no_ammo": {"player_land": 10, "bot_land": 15, "weapon_after": 20},
    "attacked": {"player_land": 10, "bot_land": 15, "weapon_after": 20, "ammo_after": 30, "attack_at": 30},
    "attacked_unarmed": {"player_land": 10, "bot_land": 15, "weapon_after": 20, "ammo_after": 30, "attack_at": 10},
    "dies_once": {"player_land": 10, "bot_land": 100, "weapon_after": 20, "ammo_after": 30, "die_resets": 1},
    "wander": {"player_land": 10, "bot_land": 2200, "weapon_after": 5, "wander_peak": 1000},
    "never_armed": {"player_land": 10, "bot_land": 15},
}


@unittest.skipUnless(HAVE_JS, JS_SKIP)
class HarnessOverFakeGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        (d / "census").mkdir()
        (d / "full").mkdir()
        cls.census = _bundle(fullloot_patch.CENSUS, d / "census")
        cls.full = _bundle(fullloot_patch.STORED, d / "full")
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_one(self, bundle, scenario, cfg, steps=5):
        type(self).n += 1
        trace = Path(self.tmp.name) / f"trace{self.n}.jsonl"
        s = _Session(bundle, SCENARIOS[scenario], trace)
        try:
            obs = [s.call({"cmd": "reset", "seed": 4242, "config": cfg})]
            for _ in range(steps):
                obs.append(s.call({"cmd": "step", "action": STEP_FIRE}))
        finally:
            s.close()
        lines = [json.loads(x) for x in trace.read_text().splitlines()] if trace.exists() else []
        return obs, lines

    # ---- the key off reproduces the census harness exactly
    def test_off_is_identical_to_census(self):
        for sc in SCENARIOS:
            for cfg in (BASE_CFG, {**BASE_CFG, "prelude_full_loot": False}, {**BASE_CFG, "prelude_full_loot": "true"},
                        {**BASE_CFG, "prelude_full_loot": 1}):
                with self.subTest(scenario=sc, cfg=cfg.get("prelude_full_loot", "absent")):
                    a, ta = self.run_one(self.census, sc, BASE_CFG)
                    b, tb = self.run_one(self.full, sc, cfg)
                    self.assertEqual(a, b)
                    self.assertEqual(ta, tb)

    def test_census_behaviour_as_recorded(self):
        obs, tr = self.run_one(self.census, "standard", BASE_CFG)
        flight = [x for x in tr if x["phase"] == "flight" and x["reset"] == tr[-1]["reset"]]
        self.assertTrue(flight and not any(x["moving"] for x in flight), "census idles on the ground in flight")
        me = obs[0]["me"]
        self.assertEqual((me["weapon"], me["reserve"]), ("rifle", 0))
        self.assertNotIn("full_loot", obs[0]["extra"]["prelude"])

    # ---- the key on
    def on(self, sc, steps=5):
        obs, tr = self.run_one(self.full, sc, {**BASE_CFG, "prelude_full_loot": True}, steps)
        last = tr[-1]["reset"] if tr else None
        pre_ticks = [x for x in tr if x["reset"] == last][: obs[0]["extra"]["prelude"]["ticks"]]
        return obs, [x for x in tr if x["reset"] == last], pre_ticks

    def assert_common(self, obs, tr):
        o = obs[0]
        self.assertEqual(o["phase"], "combat", "no episode may start outside the combat phase")
        self.assertEqual([e["type"] for e in o["events"]], ["round_start"], "no prelude event leaks into the episode")
        self.assertEqual(o["me"]["kills"], 0, "nothing is dealt before episode tick 0")
        self.assertEqual(o["tick"], 0)
        prelude_n = o["extra"]["prelude"]["ticks"]
        # every traced prelude tick of the final reset carries a masked trigger and grenade
        n_flight = sum(1 for x in tr if x["phase"] == "flight")
        pre = tr[: n_flight + o["extra"]["prelude"]["full_loot"]["combat_ticks"]]
        self.assertTrue(all(not x["fire"] and not x["grenade"] for x in pre), "prelude trigger masked")
        self.assertLessEqual(len(pre), prelude_n)
        # after tick 0 the agent's own trigger works
        self.assertGreater(obs[-1]["me"]["kills"], 0, "the agent's fire is not masked in the episode")
        fl = o["extra"]["prelude"]["full_loot"]
        self.assertEqual(fl["version"], ll.FULL_LOOT_VERSION)
        return fl

    def test_on_standard_loots_before_combat(self):
        obs, tr, _ = self.on("standard")
        fl = self.assert_common(obs, tr)
        flight = [x for x in tr if x["phase"] == "flight"]
        self.assertTrue(all(x["moving"] for x in flight), "the pilot walks during the grounded flight window")
        self.assertEqual(fl["flight_ground_ticks"], len(flight))
        self.assertEqual(fl["picked"], ["weapon.rifle", "ammo.rifle"])
        self.assertEqual(fl["stop"], "armed_with_reserve")
        self.assertEqual(fl["combat_ticks"], 0)
        self.assertEqual(obs[0]["extra"]["prelude"]["loot_ticks"], 0)
        self.assertGreater(fl["fire_masked_ticks"], 0)
        self.assertEqual((obs[0]["me"]["weapon"], obs[0]["me"]["reserve"], fl["reserve_at_start"]), ("rifle", 60, 60))
        self.assertEqual(fl["weapons"], ["rifle", None])

    def test_on_late_continues_after_combat_until_reserve(self):
        obs, tr, _ = self.on("late")
        fl = self.assert_common(obs, tr)
        self.assertEqual(fl["stop"], "armed_with_reserve")
        self.assertGreater(fl["combat_ticks"], 0)
        self.assertEqual(fl["combat_ticks"], obs[0]["extra"]["prelude"]["loot_ticks"])
        self.assertEqual(obs[0]["me"]["reserve"], 60)
        self.assertEqual(fl["flight_ground_ticks"] + fl["combat_ticks"], 50, "weapon at 20 moves plus ammo at 30 more")

    def test_on_no_ammo_stops_at_the_census_cap(self):
        obs, tr, _ = self.on("no_ammo")
        fl = self.assert_common(obs, tr)
        self.assertEqual(fl["stop"], "time_cap")
        self.assertEqual(fl["combat_ticks"], TICK_CAP)
        self.assertEqual(obs[0]["me"]["weapon"], "rifle")
        self.assertEqual(obs[0]["me"]["reserve"], 0)
        self.assertEqual(obs[0]["extra"]["prelude"]["retries"], 0)

    def test_on_attacked_while_armed_hands_over(self):
        obs, tr, _ = self.on("attacked")
        fl = self.assert_common(obs, tr)
        self.assertEqual(fl["stop"], "attacked")
        self.assertTrue(fl["attacked"])
        self.assertEqual(fl["flight_ground_ticks"] + fl["combat_ticks"], 30, "hand over on the tick after the hit")
        self.assertEqual(obs[0]["me"]["reserve"], 0)
        self.assertEqual(obs[0]["me"]["hp"], 90)

    def test_on_attack_before_armed_is_ignored(self):
        obs, tr, _ = self.on("attacked_unarmed")
        fl = self.assert_common(obs, tr)
        self.assertFalse(fl["attacked"])
        self.assertEqual(fl["stop"], "armed_with_reserve")

    def test_on_retry_starts_a_fresh_record(self):
        obs, tr, _ = self.on("dies_once")
        fl = self.assert_common(obs, tr)
        self.assertEqual(obs[0]["extra"]["prelude"]["retries"], 1)
        self.assertEqual(fl["picked"], ["weapon.rifle", "ammo.rifle"])
        self.assertEqual(fl["flight_ground_ticks"], sum(1 for x in tr if x["phase"] == "flight"))
        a, _ = self.run_one(self.census, "dies_once", BASE_CFG, 0)
        self.assertEqual(a[0]["extra"]["prelude"]["seed_used"], obs[0]["extra"]["prelude"]["seed_used"],
                         "the same derived seed as the census retry")

    def test_on_walking_out_and_back_in_flight_is_not_a_retry(self):
        obs, tr, _ = self.on("wander")
        fl = self.assert_common(obs, tr)
        self.assertTrue(any(x["x"] >= 940 for x in tr if x["phase"] == "flight"), "the scenario left the zone margin")
        self.assertEqual(obs[0]["extra"]["prelude"]["retries"], 0)
        self.assertEqual(fl["stop"], "time_cap")

    def test_on_never_armed_retries_like_the_census(self):
        obs, tr, _ = self.on("never_armed", steps=0)
        a, _ = self.run_one(self.census, "never_armed", BASE_CFG, 0)
        self.assertEqual(obs[0]["extra"]["prelude"]["retries"], a[0]["extra"]["prelude"]["retries"])
        self.assertEqual(obs[0]["extra"]["prelude"]["retries"], 24)
        self.assertEqual(obs[0]["extra"]["prelude"]["full_loot"]["stop"], "unarmed_time_cap")
        self.assertEqual(obs[0]["extra"]["prelude"]["loot_ticks"], a[0]["extra"]["prelude"]["loot_ticks"])

    def test_on_episode_steps_match_census_shape(self):
        on, _ = self.run_one(self.full, "standard", {**BASE_CFG, "prelude_full_loot": True})
        off, _ = self.run_one(self.census, "standard", BASE_CFG)
        for a, b in zip(on, off):
            self.assertEqual(set(a), set(b))
            self.assertEqual(set(a["me"]), set(b["me"]))
            self.assertEqual(set(a["extra"]), set(b["extra"]))
            self.assertEqual(set(a["extra"]["prelude"]) - set(b["extra"]["prelude"]), {"full_loot"})

    def test_adapter_end_to_end_over_the_fake(self):
        """The real adapter class, process group and channel, with only the build helper redirected."""
        env = {"UFA_FAKE": json.dumps(SCENARIOS["late"]), "UFA_FAKE_TRACE": ""}
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(apply_hook_fullloot, "apply", lambda: {"bundle": str(self.full)}), \
             mock.patch.object(apply_hook_fullloot, "bundle_path", lambda work=None: self.full), \
             mock.patch.object(apply_hook_fullloot, "WORK", self.full.parent):
            a = ll.LastLineAdapter()
            try:
                a.launch(1, {ll.FULL_LOOT_KEY: True, "port_block": list(TEST_PORTS), "boot_timeout": 20.0})
                obs = a.reset(4242)
                self.assertEqual(obs["self"]["ammo_reserve"], 60)
                self.assertNotIn("full_loot", obs["extra"]["prelude"])
                self.assertEqual(a.last_full_loot["stop"], "armed_with_reserve")
                self.assertEqual(a.capabilities()["handicap_fixes"], {ll.FULL_LOOT_KEY: ll.FULL_LOOT_VERSION})
                from ufa.contract import Action
                o2, ev = a.step(Action(move=1, fire=1))
                self.assertIn("weapon_fired", [e["type"] for e in ev])
            finally:
                a.close()


if __name__ == "__main__":
    unittest.main()
