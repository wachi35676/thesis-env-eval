"""Offline tests for the OpenFire smooth look handicap fix (2026-11-15). No game is started.

OpenFire is a held out game, so no development run is allowed and this change first meets the
real game in the graded test. These tests therefore cover four layers separately:

  A. the derived bridge text (``look_hook``): additive, exactly anchored, frozen path intact,
     no new observation key, tabs only, the cap literal right;
  B. a Python reference model of the derived bridge plus the body's per tick integration,
     whose constants are READ FROM THE GDScript TEXT so that the model cannot drift from it;
  C. the adapter: off is the census adapter (checked against the blob at commit 41f20cc3),
     the launch guard, the wire message, the verb policy, the clamp, NaN handling, the audit;
  D. the effect: the aim dead band of the coach review (cause A) is reproduced with the opt
     in off and is gone with it on, through ``ActionResolver`` and through ``HumanLikeLayer``.

Run:  bridges/piqueserver/.venv/Scripts/python.exe -m unittest ufa.adapters.openfire.tests.test_smooth_look -v
"""
from __future__ import annotations

import copy
import difflib
import importlib.util
import json
import math
import random
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from ufa.adapters.openfire import adapter as M
from ufa.adapters.openfire import look_hook as LH
from ufa.aim import ActionResolver, AimMacro
from ufa.contract import Action, wrap_deg

REPO = Path(__file__).resolve().parents[4]
HOOK_ONLY = Path("D:/fps-slr/adapters/work/R12912/bugs/rollout-2026-11-08/trees/hook_only-2026-11-14")
LOOK_TREE = Path("D:/fps-slr/adapters/work/R12912/bugs/rollout-2026-11-08/trees/hook_look-2026-11-15")
BASE_COMMIT = "41f20cc3"           # the adapter before this change (census behaviour)
FROZEN = LH.frozen_bridge_text()
PATCHED = LH.LOOK_BRIDGE.read_bytes().decode("utf-8")


# =========================================================================== A. hook text
def _func(text: str, name: str) -> str:
    """The text of a top level GDScript func, up to the next top level line."""
    lines = text.split("\n")
    i = next(k for k, ln in enumerate(lines) if ln.startswith(f"func {name}("))
    j = i + 1
    while j < len(lines) and (lines[j] == "" or lines[j][0] in "\t#"):
        j += 1
    return "\n".join(lines[i:j])


class HookText(unittest.TestCase):
    def test_frozen_input_is_the_pass2_bridge(self):
        self.assertEqual(LH.sha256_text(FROZEN), LH.FROZEN_BRIDGE_SHA256)

    @unittest.skipUnless(HOOK_ONLY.exists(), "Round 0 hook only tree not on this machine")
    def test_round0_tree_carries_the_same_frozen_bridge(self):
        self.assertEqual(LH.sha256_bytes((HOOK_ONLY / "bridge" / "of_bridge.gd").read_bytes()),
                         LH.FROZEN_BRIDGE_SHA256)

    def test_derivation_reproduces_the_kept_file(self):
        out = LH.patched_bridge_text(FROZEN)
        self.assertEqual(out, PATCHED)
        self.assertEqual(LH.sha256_text(out), LH.LOOK_BRIDGE_SHA256)
        self.assertEqual(M.LH.LOOK_BRIDGE_SHA256, LH.LOOK_BRIDGE_SHA256)

    def test_every_anchor_occurs_once_in_the_frozen_text(self):
        for name, find, _ in LH.EDITS:
            with self.subTest(edit=name):
                self.assertEqual(FROZEN.count(find), 1)

    def test_purely_additive(self):
        a, b = FROZEN.split("\n"), PATCHED.split("\n")
        ops = [op for op in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes() if op[0] != "equal"]
        self.assertTrue(ops)
        self.assertEqual({op[0] for op in ops}, {"insert"})
        inserted = sum(op[4] - op[3] for op in ops)
        self.assertEqual(len(b) - len(a), inserted)
        self.assertEqual(inserted, 27)
        # removing the inserted lines gives the frozen text back byte for byte
        keep, k = [], 0
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
            if tag == "equal":
                keep.extend(b[j1:j2])
        self.assertEqual("\n".join(keep), FROZEN)

    def test_rejects_other_inputs(self):
        with self.assertRaises(ValueError):
            LH.patched_bridge_text(FROZEN + "\n")
        with self.assertRaises(ValueError):
            LH.patched_bridge_text(PATCHED)       # never applied twice

    def test_state_and_protocol_untouched(self):
        for fn in ("_state", "_send_state", "_recv_blocking", "_macro_target", "_aim_macro",
                   "_track_coverage", "_los_clear", "_nav_next", "_boot_match", "_spawn_world"):
            with self.subTest(func=fn):
                self.assertEqual(_func(PATCHED, fn), _func(FROZEN, fn))
        self.assertIn("const PROTO_VERSION := 4\n", PATCHED)
        self.assertIn("const N_ACTIONS := 58\n", PATCHED)
        self.assertNotIn("look", _func(PATCHED, "_state"))

    def test_look_is_only_ever_switched_on_by_a_look_field(self):
        sets_true = [ln.strip() for ln in PATCHED.split("\n") if re.match(r"\s*_look_on\s*=", ln)]
        self.assertEqual(sets_true, ["_look_on = false",
                                     "_look_on = is_finite(_look_yaw) and is_finite(_look_pitch)",
                                     "_look_on = false"])
        par = _func(PATCHED, "_physics_process")
        i_clear, i_has = par.index("_look_on = false"), par.index('if msg.has("look"):')
        i_call = par.index('_apply_action(int(msg.get("a", 0)), bool(msg.get("ads", false)))')
        self.assertLess(i_clear, i_has)            # cleared every step: no stale look
        self.assertLess(i_has, i_call)
        self.assertIn("_look_on = false", _func(PATCHED, "_do_reset"))

    def test_override_only_on_core_ids_and_after_the_frozen_turn_table(self):
        ap = _func(PATCHED, "_apply_action")
        i_tab = ap.index("4: yaw_delta = -0.06")
        i_ovr = ap.index("if _look_on and a < 50:")
        i_set = ap.index('_me.set("a_turn", yaw_delta)')
        self.assertLess(i_tab, i_ovr)
        self.assertLess(i_ovr, i_set)
        self.assertLess(ap.index("a = clampi(a, 0, N_ACTIONS - 1)"), i_ovr)
        # the frozen part of the function is a prefix and suffix of the new one
        fz = _func(FROZEN, "_apply_action")
        cut = fz.index('\t_me.set("a_move", mv)')
        self.assertTrue(ap.startswith(fz[:cut]))
        self.assertTrue(ap.endswith(fz[cut:]))

    def test_cap_literal(self):
        m = re.search(r"const LOOK_CAP_TICK := ([0-9.]+)", PATCHED)
        self.assertEqual(float(m.group(1)), math.radians(400.0) / 60.0)
        self.assertEqual(float(m.group(1)), LH.LOOK_CAP_TICK)
        self.assertAlmostEqual(math.degrees(LH.LOOK_CAP_TICK) * 8, 400.0 / 7.5, places=9)

    def test_inserted_lines_use_tabs_and_consistent_blocks(self):
        a, b = FROZEN.split("\n"), PATCHED.split("\n")
        prev_ind = None
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
            if tag != "insert":
                continue
            block = b[j1 - 1:j2 + 1]
            for k, ln in enumerate(block):
                lead = ln[:len(ln) - len(ln.lstrip())]
                self.assertNotIn(" ", lead, ln)
                if k and block[k - 1].strip() and ln.strip():
                    d = len(lead) - prev_ind
                    if block[k - 1].rstrip().endswith(":"):
                        self.assertEqual(d, 1, ln)      # a block opens one tab deeper
                    else:
                        self.assertLessEqual(d, 0, ln)  # never deeper without a colon
                if ln.strip():
                    prev_ind = len(lead)

    def test_builtins_used_are_engine_builtins(self):
        # Godot 4 @GlobalScope / GDScript builtins. typeof and TYPE_* already appear in the
        # shipped game (scripts/autoload/comfyui.gd); is_finite is documented in Godot 4.0+.
        added = "\n".join(ln for ln in PATCHED.split("\n") if ln not in set(FROZEN.split("\n")))
        names = set(re.findall(r"\b([a-z_]+)\(", added))
        self.assertEqual(names - {"float", "typeof", "is_finite", "sqrt", "has", "size"}, set())


# =========================================================================== B. reference model
def _gd_const(name: str) -> float:
    return float(re.search(rf"const {name} := ([0-9.]+)", PATCHED).group(1))


TURN_TABLE = {int(k): float(v) for k, v in re.findall(r"\t\t(\d): yaw_delta = (-?[0-9.]+)", PATCHED)}
PITCH_STEP = _gd_const("PITCH_STEP")
CAP_TICK = _gd_const("LOOK_CAP_TICK")
BODY_CLAMP = float(re.search(r"var pitch := clampf\(atan2\(d.y, flat\), -([0-9.]+),", PATCHED).group(1))


#: A JSON number in the plain fixed form (RFC 8259 ``-? int frac``, or an integer): no exponent.
FIXED_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
NUMBER_TOKEN = re.compile(r"(?<![A-Za-z\"])-?[0-9][0-9.eE+-]*")


class _WireFile:
    """The ``makefile("rwb")`` socket file of OpenFireEnv: the adapter writes the look step line
    here. Every flushed line is recorded verbatim, checked for exponent free numbers and parsed by
    a strict JSON reader, as the bridge's ``JSON.parse_string`` would get it."""

    def __init__(self, model):
        self.model, self.buf = model, b""

    def write(self, b):
        assert isinstance(b, bytes)
        self.buf += b

    def flush(self):
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            text = line.decode("ascii")
            self.model.raw_lines.append(text)
            msg = json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
            self.model.sent.append(msg)
            self.model._apply(msg)


class BridgeModel:
    """OpenFireEnv stand in: the derived bridge (``look_aware``) or the frozen one, plus the body.

    Mirrors of_bridge.gd ``_physics_process`` step branch and ``_apply_action``, and the hook
    only tree's player.gd agent path: every one of the step's 8 ticks does ``_yaw += a_turn``
    and ``_pitch = clampf(_pitch + a_pitch, -0.80, 0.80)``. Reports ``yaw`` the way Godot may
    hand back ``rotation.y`` (wrapped to (-pi, pi]). Every message goes through a strict JSON
    round trip, as the TCP line does."""

    def __init__(self, look_aware=True, *, enemies=None, yaw=0.0, pitch=0.0, repeat=8, **launch_kw):
        if launch_kw:            # the adapter's second construction step: OpenFireEnv(port=..., ...)
            self.launch_kw = launch_kw
            return
        self.launch_kw = None
        self.look_aware, self.repeat = look_aware, repeat
        self.yaw, self.pitch = yaw, pitch
        self.enemies = list(enemies or [])
        self.alive = True
        self.sent: list[dict] = []
        self.tick, self.stepn = 100, 0
        self.ticks_seen: list[tuple[float, float]] = []     # (yaw, pitch) after each physics tick
        self.last = None
        self._pending = None
        self._proc = None
        self.shots = 0
        self.raw_lines: list[str] = []                     # every hand written line, as sent
        self._f = _WireFile(self)

    # OpenFireEnv API ---------------------------------------------------------------
    def reset(self, seed=None):
        self.last = self._state()
        return self.last

    def step(self, a, ads=False):
        self._send({"cmd": "step", "a": int(a), "ads": bool(ads)})
        self.last = self._recv()
        return self.last

    def close(self):
        pass

    def _send(self, obj):
        line = json.dumps(obj, allow_nan=False)      # the wire cannot carry NaN
        msg = json.loads(line)
        self.sent.append(msg)
        self._apply(msg)

    def _recv(self):
        return self._state()

    # bridge + body ------------------------------------------------------------------
    def _apply(self, msg):
        look_on, ly, lp = False, 0.0, 0.0
        if self.look_aware and "look" in msg:
            lk = msg["look"]
            if isinstance(lk, list) and len(lk) >= 2 and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool) for v in lk[:2]):
                ly, lp = float(lk[0]), float(lk[1])
                look_on = math.isfinite(ly) and math.isfinite(lp)
        a = max(0, min(57, int(msg.get("a", 0))))
        turn, shoot, pd = 0, 0, 0.0
        if a < 50:
            turn, shoot = (a % 10) // 2, a % 2
        elif a == 50:
            pd = PITCH_STEP
        elif a == 51:
            pd = -PITCH_STEP
        yd = TURN_TABLE.get(turn, 0.0)
        if look_on and a < 50:
            mag = math.hypot(ly, lp)
            k = CAP_TICK / mag if mag > CAP_TICK else 1.0
            yd, pd = ly * k, lp * k
        self.shot_view = None
        for t in range(self.repeat):
            if self.alive:
                self.yaw += yd
                self.pitch = max(-BODY_CLAMP, min(BODY_CLAMP, self.pitch + pd))
            if t == 0 and shoot:
                self.shot_view = (self.yaw, self.pitch)      # the shot leaves on tick 0
                self.shots += 1
            self.ticks_seen.append((self.yaw, self.pitch))
        self.tick += self.repeat
        self.stepn += 1

    def _state(self):
        return {"tick": self.tick, "step": self.stepn, "episode": 1, "mode": "tdm", "done": False,
                "match_active": True, "events": [], "pickups": [],
                "enemies": copy.deepcopy(self.enemies),
                "self": {"pos": [0.0, 0.0, 0.0], "yaw": math.remainder(self.yaw, math.tau),
                         "pitch": self.pitch, "vel": [0, 0, 0], "hp": 100.0, "weapon": "rifle",
                         "mag": 30, "reserve": 90, "alive": self.alive, "crouch": 0.0,
                         "shots_fired": self.shots, "shots_hit": 0, "ads": False}}


def enemy_at(bearing_deg, elev_deg, dist, eid=7):
    """A bot whose torso centre is at canonical bearing / elevation / distance from the eye."""
    eye = (0.0, 0.0, 1.6)
    b, e = math.radians(bearing_deg), math.radians(elev_deg)
    c = (eye[0] + dist * math.cos(e) * math.cos(b), eye[1] + dist * math.cos(e) * math.sin(b),
         eye[2] + dist * math.sin(e) - 1.15)
    return {"id": eid, "team": 1, "hp": 100.0, "pos": [c[0], c[2], -c[1]]}   # canonical -> Godot


class _FakeMod(types.SimpleNamespace):
    pass


def launched(config=None, bridge=None):
    """A launched OpenFireAdapter on a model bridge. Nothing is spawned."""
    bridge = bridge if bridge is not None else BridgeModel()

    class Env:
        def __new__(cls, *a, **k):
            return bridge
    tmp = tempfile.mkdtemp(prefix="of_look_test_")
    (Path(tmp) / "bridge").mkdir()
    cfg = dict(config or {})
    if cfg.get(M.SMOOTH_LOOK_KEY) and "runtime" not in cfg:
        (Path(tmp) / "bridge" / "of_bridge.gd").write_bytes(LH.LOOK_BRIDGE.read_bytes())
        cfg["runtime"] = tmp
    elif "runtime" not in cfg:
        (Path(tmp) / "bridge" / "of_bridge.gd").write_bytes(FROZEN.encode())
        cfg["runtime"] = tmp
    fake = _FakeMod(GODOT=sys.executable, RUNTIME=Path(tmp), OpenFireEnv=Env)
    ad = M.OpenFireAdapter()
    with mock.patch.object(M, "_load_bridge_env", return_value=fake), \
            mock.patch.object(M, "_port_pair_free", return_value=True):
        ad.launch(1, cfg)
    assert bridge.launch_kw is None or "port" in bridge.launch_kw
    shutil.rmtree(tmp, ignore_errors=True)
    return ad, bridge


class ModelTiesToText(unittest.TestCase):
    def test_constants_read_from_gdscript(self):
        self.assertEqual(TURN_TABLE, {1: 0.02, 2: -0.02, 3: 0.06, 4: -0.06})
        self.assertEqual(PITCH_STEP, 0.02)
        self.assertEqual(BODY_CLAMP, 0.80)
        self.assertEqual(M.BODY_PITCH_CLAMP, BODY_CLAMP)
        self.assertEqual(CAP_TICK, LH.LOOK_CAP_TICK)

    @unittest.skipUnless(HOOK_ONLY.exists(), "Round 0 hook only tree not on this machine")
    def test_body_integration_lines_in_the_hook_only_tree(self):
        # read only: the agent path of player.gd adds both rates on every physics tick
        src = (HOOK_ONLY / "scripts" / "player" / "player.gd").read_text(encoding="utf-8")
        self.assertIn("\t\t_yaw += a_turn", src)
        self.assertIn("\t\t_pitch = clampf(_pitch + a_pitch, -0.80, 0.80)", src)
        self.assertIn("var a_turn: float = 0.0", src)
        self.assertIn("var a_pitch: float = 0.0            # radians per physics tick", src)

    def test_shipped_mouse_look_writes_the_same_two_floats(self):
        src = (REPO / "repos" / "openfire" / "scripts" / "player" / "player.gd").read_text(encoding="utf-8")
        self.assertIn("_yaw -= event.relative.x * sens", src)
        self.assertIn("_pitch = clamp(_pitch - event.relative.y * sens", src)

    def test_model_frozen_vs_look_bridge_agree_without_a_look(self):
        rng = random.Random(5)
        a, b = BridgeModel(True), BridgeModel(False)
        for _ in range(500):
            msg = {"cmd": "step", "a": rng.randrange(58), "ads": False}
            a._send(dict(msg))
            b._send(dict(msg))
            self.assertEqual((a.yaw, a.pitch), (b.yaw, b.pitch))


# =========================================================================== C. adapter
def _old_adapter_module():
    try:
        src = subprocess.run(["git", "-C", str(REPO), "show", f"{BASE_COMMIT}:ufa/adapters/openfire/adapter.py"],
                             capture_output=True, check=True).stdout
    except Exception:          # no git: the comparison is skipped, not faked
        return None
    mod = types.ModuleType("of_adapter_41f20cc3")
    mod.__file__ = str(REPO / "ufa" / "adapters" / "openfire" / "adapter.py")   # same REPO_ROOT
    exec(compile(src.decode("utf-8"), "of_adapter_41f20cc3.py", "exec"), mod.__dict__)
    return mod


OLD = _old_adapter_module()


def _all_actions():
    for mv in range(5):
        for tn in range(5):
            for f in (0, 1):
                for p in (0, 1, 2):
                    for cr in (0, 1):
                        for j in (0, 1):
                            for u in (0, 1):
                                for nw in (0, 1):
                                    yield Action(move=mv, turn=tn, fire=f, pitch=p, crouch=cr,
                                                 jump=j, use=u, next_weapon=nw)


def raw_action(**kw):
    """An action object that skips the contract's own checks (NaN, turn with look), to test
    the adapter's defensive paths. The contract already refuses these upstream."""
    base = dict(move=0, turn=0, pitch=0, fire=0, jump=0, crouch=0, reload=0, use=0,
                next_weapon=0, aim=0, look=None)
    base.update(kw)
    return types.SimpleNamespace(**base)


class OffIsCensus(unittest.TestCase):
    def test_parse_off_values(self):
        for v in (None, False, 0, "", "0", "off", "no", "false", " OFF "):
            with self.subTest(v=v):
                self.assertFalse(M.smooth_look_on({M.SMOOTH_LOOK_KEY: v}))
        self.assertFalse(M.smooth_look_on({}))
        self.assertFalse(M.smooth_look_on(None))
        for v in (True, 1, "1", "on", "yes", "true", " On "):
            with self.subTest(v=v):
                self.assertTrue(M.smooth_look_on({M.SMOOTH_LOOK_KEY: v}))
        for v in ("maybe", 2, 0.5, [], {}):
            with self.subTest(v=v), self.assertRaises(ValueError):
                M.smooth_look_on({M.SMOOTH_LOOK_KEY: v})

    @unittest.skipIf(OLD is None, "git not available")
    def test_capabilities_equal_the_census_adapter(self):
        new = M.OpenFireAdapter()
        self.assertEqual(new.capabilities(), OLD.OpenFireAdapter().capabilities())
        ad, _ = launched({})
        old = OLD.OpenFireAdapter()
        self.assertEqual(ad.capabilities(), old.capabilities())
        self.assertFalse(ad.capabilities()["look"])
        self.assertNotIn(M.SMOOTH_LOOK_KEY, ad.capabilities())

    @unittest.skipIf(OLD is None, "git not available")
    def test_map_action_equals_the_census_adapter_on_every_action(self):
        for pol in ("core_first", "verb_first"):
            for latch in (False, True):
                new, old = M.OpenFireAdapter(), OLD.OpenFireAdapter()
                new.config = {"verb_policy": pol}
                old.config = {"verb_policy": pol}
                new._latch = old._latch = latch
                for a in _all_actions():
                    self.assertEqual(new.map_action(a), old.map_action(a), (pol, latch, a))
                    la = a.replace(look=(4.0, -2.0), turn=0, pitch=0)
                    self.assertEqual(new.map_action(la), old.map_action(la), (pol, latch, la))

    @unittest.skipIf(OLD is None, "git not available")
    def test_observation_equals_the_census_adapter(self):
        rng = random.Random(3)
        new, old = M.OpenFireAdapter(), OLD.OpenFireAdapter()
        for k in range(50):
            raw = BridgeModel(enemies=[enemy_at(rng.uniform(-180, 180), rng.uniform(-5, 8), rng.uniform(3, 60))],
                              yaw=rng.uniform(-4, 4), pitch=rng.uniform(-0.8, 0.8))._state()
            raw["tick"] = 100 + 8 * k
            self.assertEqual(new._to_canonical(copy.deepcopy(raw), []), old._to_canonical(copy.deepcopy(raw), []))

    def test_off_never_sends_a_look_field(self):
        ad, br = launched({})
        ad.reset(1)
        for look in ((4.0, 1.0), (60.0, 0.0), (200.0, -100.0)):
            ad.step(Action(look=look, fire=1))
        ad.step(raw_action(look=(float("nan"), 0.0)))
        self.assertTrue(all(set(m) == {"cmd", "a", "ads"} for m in br.sent))
        self.assertEqual(ad.look_audit["look_steps"], 0)

    def test_off_launch_needs_no_look_tree(self):
        ad, _ = launched({})        # runtime holds the FROZEN bridge
        self.assertFalse(ad._smooth)


class LaunchGuard(unittest.TestCase):
    def _try(self, cfg):
        made = []

        class Env:
            def __new__(cls, *a, **k):
                made.append("new")
                return BridgeModel()
        fake = _FakeMod(GODOT=sys.executable, RUNTIME=Path("."), OpenFireEnv=Env)
        ad = M.OpenFireAdapter()
        with mock.patch.object(M, "_load_bridge_env", return_value=fake), \
                mock.patch.object(M, "_port_pair_free", return_value=True):
            ad.launch(1, cfg)
        return ad, made

    def test_on_without_runtime_refused_before_any_process(self):
        made = []

        class Env:
            def __new__(cls, *a, **k):
                made.append("new")
                return BridgeModel()
        fake = _FakeMod(GODOT=sys.executable, RUNTIME=Path("."), OpenFireEnv=Env)
        with mock.patch.object(M, "_load_bridge_env", return_value=fake), \
                mock.patch.object(M, "_port_pair_free", return_value=True):
            with self.assertRaises(RuntimeError):
                M.OpenFireAdapter().launch(1, {M.SMOOTH_LOOK_KEY: True})
        self.assertEqual(made, [])

    def test_on_with_the_frozen_bridge_refused_before_any_process(self):
        tmp = Path(tempfile.mkdtemp(prefix="of_look_guard_"))
        (tmp / "bridge").mkdir()
        (tmp / "bridge" / "of_bridge.gd").write_bytes(FROZEN.encode())
        made = []

        class Env:
            def __new__(cls, *a, **k):
                made.append("new")
                return BridgeModel()
        fake = _FakeMod(GODOT=sys.executable, RUNTIME=tmp, OpenFireEnv=Env)
        with mock.patch.object(M, "_load_bridge_env", return_value=fake), \
                mock.patch.object(M, "_port_pair_free", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "not the look bridge"):
                M.OpenFireAdapter().launch(1, {M.SMOOTH_LOOK_KEY: "on", "runtime": str(tmp)})
            (tmp / "bridge" / "of_bridge.gd").unlink()
            with self.assertRaises(FileNotFoundError):
                M.OpenFireAdapter().launch(1, {M.SMOOTH_LOOK_KEY: "on", "runtime": str(tmp)})
        self.assertEqual(made, [])
        shutil.rmtree(tmp, ignore_errors=True)

    @unittest.skipUnless(HOOK_ONLY.exists(), "Round 0 hook only tree not on this machine")
    def test_on_with_the_round0_tree_refused(self):
        with self.assertRaisesRegex(RuntimeError, "not the look bridge"):
            M.check_look_tree(str(HOOK_ONLY))

    def test_on_with_the_look_bridge_launches(self):
        ad, br = launched({M.SMOOTH_LOOK_KEY: True})
        caps = ad.capabilities()
        self.assertTrue(caps["look"])
        self.assertEqual(caps[M.SMOOTH_LOOK_KEY]["bridge_sha256"], LH.LOOK_BRIDGE_SHA256)
        self.assertEqual(caps[M.SMOOTH_LOOK_KEY]["cap_deg_s"], 400.0)
        self.assertIn("look=True (smooth_look)", caps["notes"])
        self.assertNotIn("look=False", caps["notes"])
        # nothing else in the capabilities moves
        off, _ = launched({})
        c0, c1 = dict(off.capabilities()), dict(caps)
        for c in (c0, c1):
            c.pop("notes"); c.pop("look"); c.pop(M.SMOOTH_LOOK_KEY, None)
        self.assertEqual(c0, c1)
        self.assertEqual(caps["obs"], off.capabilities()["obs"])     # no new observation key


class WireAndMapping(unittest.TestCase):
    def setUp(self):
        self.ad, self.br = launched({M.SMOOTH_LOOK_KEY: True})
        self.ad.reset(1)

    def test_rate_conversion(self):
        w = M.look_rate((8.0, -4.0))
        self.assertAlmostEqual(w[0], math.radians(1.0), delta=1e-12)
        self.assertAlmostEqual(w[1], math.radians(-0.5), delta=1e-12)
        self.assertIsNone(M.look_rate(None))
        self.assertIsNone(M.look_rate((0.0, 0.0)))
        self.assertIsNone(M.look_rate((float("nan"), 1.0)))
        self.assertIsNone(M.look_rate((float("inf"), 0.0)))
        self.assertIsNone(M.look_rate(("x", 0.0)))

    def test_clamp_is_joint_and_keeps_direction(self):
        for dy, dp in ((100.0, 0.0), (-80.0, 60.0), (40.0, 40.0), (0.0, -90.0)):
            w = M.look_rate((dy, dp))
            self.assertLessEqual(math.hypot(*w), LH.LOOK_CAP_TICK * (1 + 1e-12))
            self.assertAlmostEqual(math.atan2(w[1], w[0]), math.atan2(dp, dy), delta=1e-10)
        # at the contract cap (53.33 deg per step) nothing is clamped
        w = M.look_rate((400.0 / 7.5, 0.0))
        self.assertAlmostEqual(w[0], LH.LOOK_CAP_TICK, delta=1e-12)
        self.assertLessEqual(w[0], LH.LOOK_CAP_TICK)

    def test_message_shape(self):
        self.ad.step(Action(move=1, look=(5.0, 2.0), fire=1))
        m = self.br.sent[-1]
        self.assertEqual(set(m), {"cmd", "a", "ads", "look"})
        self.assertEqual(m["a"], 11)                     # move forward + fire, no turn
        self.assertEqual(len(m["look"]), 2)
        self.assertTrue(all(isinstance(v, float) for v in m["look"]))
        self.assertIs(m["ads"], False)

    def test_look_replaces_turn_and_pitch(self):
        self.assertEqual(self.ad.map_action(Action(move=2, look=(3.0, 1.0))), 20)
        # the contract refuses turn or pitch with a look; the adapter still ignores them
        for t in range(5):
            for p in range(3):
                with self.subTest(turn=t, pitch=p):
                    a = self.ad.map_action(raw_action(move=2, turn=t, pitch=p, look=(3.0, 1.0)))
                    self.assertEqual(a, 20)

    def test_zero_or_bad_look_falls_back_to_the_frozen_mapping(self):
        self.assertEqual(self.ad.map_action(Action(move=1, look=(0.0, 0.0))), 10)
        for lk in ((0.0, 0.0), (float("nan"), 0.0), (float("inf"), 0.0)):
            a = raw_action(move=1, turn=1, look=lk)
            self.assertEqual(self.ad.map_action(a), 12)
        n0 = len(self.br.sent)
        self.ad.step(raw_action(turn=1, look=(float("nan"), 1.0)))
        self.assertEqual(set(self.br.sent[-1]), {"cmd", "a", "ads"})
        self.assertEqual(self.br.sent[-1]["a"], 2)
        self.assertEqual(self.ad.look_audit["look_nonfinite"], 1)
        self.assertEqual(len(self.br.sent), n0 + 1)

    def test_core_first_a_look_step_is_not_idle(self):
        self.ad.config["verb_policy"] = "core_first"
        a = Action(look=(4.0, 0.0), next_weapon=1)
        self.assertEqual(self.ad.map_action(a), 0)         # the look wins, verb waits
        self.assertEqual(self.ad.map_action(Action(next_weapon=1)), 56)
        self.ad.step(a)
        self.assertIn("look", self.br.sent[-1])

    def test_verb_first_drops_the_look(self):
        self.ad.config["verb_policy"] = "verb_first"
        a = Action(look=(4.0, 0.0), next_weapon=1)
        self.assertEqual(self.ad.map_action(a), 56)
        self.ad.step(a)
        self.assertNotIn("look", self.br.sent[-1])
        self.assertEqual(self.ad.look_audit["look_dropped_on_verb"], 1)

    def test_crouch_toggle_with_a_look(self):
        # crouch is a held state mirrored by a toggle verb; under core_first a look step
        # sends the core id and the toggle goes out on the next step without a look
        self.ad.config["verb_policy"] = "core_first"
        self.ad.step(Action(crouch=1, look=(2.0, 0.0)))
        self.assertIn("look", self.br.sent[-1])
        self.assertFalse(self.ad._latch)
        self.ad.step(Action(crouch=1))
        self.assertEqual(self.br.sent[-1]["a"], 52)
        self.assertTrue(self.ad._latch)

    def test_realised_view_matches_commanded_and_audit_is_clean(self):
        rng = random.Random(11)
        for _ in range(400):
            dy, dp = rng.uniform(-60, 60), rng.uniform(-20, 20)
            o0 = self.ad._to_canonical(self.br._state(), [])
            obs, _ = self.ad.step(Action(look=(dy, dp)))
            want = M.look_rate((dy, dp))
            got_y = wrap_deg(obs["self"]["yaw_deg"] - o0["self"]["yaw_deg"])
            self.assertAlmostEqual(got_y, math.degrees(want[0] * 8), places=6)
        self.assertEqual(self.ad.look_audit["mismatch"], 0)
        self.assertEqual(self.ad.look_audit["checked"], 400)
        self.assertLess(self.ad.look_audit["yaw_err_max_deg"], 1e-6)

    def test_rate_is_spread_evenly_over_the_ticks(self):
        self.br.ticks_seen.clear()
        y0 = self.br.yaw
        self.ad.step(Action(look=(8.0, 0.0)))
        ys = [y for y, _ in self.br.ticks_seen]
        self.assertEqual(len(ys), 8)
        steps = [ys[0] - y0] + [ys[k] - ys[k - 1] for k in range(1, 8)]
        for s in steps:
            self.assertAlmostEqual(math.degrees(s), 1.0, places=9)
        self.assertLessEqual(max(abs(math.degrees(s)) for s in steps) * 60, 400.0 + 1e-9)

    def test_shot_leaves_after_the_first_tick_increment(self):
        y0 = self.br.yaw
        self.ad.step(Action(look=(8.0, 0.0), fire=1))
        self.assertAlmostEqual(math.degrees(self.br.shot_view[0] - y0), 1.0, places=9)

    def test_signs_follow_the_contract(self):
        o0 = self.ad._to_canonical(self.br._state(), [])
        obs, _ = self.ad.step(Action(look=(6.0, 3.0)))
        self.assertAlmostEqual(wrap_deg(obs["self"]["yaw_deg"] - o0["self"]["yaw_deg"]), 6.0, places=6)
        self.assertAlmostEqual(obs["self"]["pitch_deg"] - o0["self"]["pitch_deg"], 3.0, places=6)
        # the discrete verbs give the same signs: turn 1 is left (+), pitch 1 is up (+)
        o1 = obs
        obs, _ = self.ad.step(Action(turn=1))
        self.assertGreater(wrap_deg(obs["self"]["yaw_deg"] - o1["self"]["yaw_deg"]), 0)
        obs2, _ = self.ad.step(Action(pitch=1))
        self.assertGreater(obs2["self"]["pitch_deg"], obs["self"]["pitch_deg"])

    def test_pitch_stops_at_the_body_clamp(self):
        for _ in range(10):
            obs, _ = self.ad.step(Action(look=(0.0, 30.0)))
        self.assertAlmostEqual(obs["self"]["pitch_deg"], math.degrees(0.80), places=9)
        self.assertEqual(self.ad.look_audit["mismatch"], 0)

    def test_yaw_wrap_across_pi(self):
        self.br.yaw = math.pi - math.radians(2.0)
        o0 = self.ad._to_canonical(self.br._state(), [])
        obs, _ = self.ad.step(Action(look=(5.0, 0.0)))
        self.assertAlmostEqual(wrap_deg(obs["self"]["yaw_deg"] - o0["self"]["yaw_deg"]), 5.0, places=6)
        self.assertEqual(self.ad.look_audit["mismatch"], 0)

    def test_no_stale_look_on_the_next_step(self):
        self.ad.step(Action(look=(10.0, 0.0)))
        y = self.br.yaw
        self.ad.step(Action())
        self.assertEqual(self.br.yaw, y)
        self.ad.step(Action(turn=1))
        self.assertAlmostEqual(self.br.yaw - y, 0.16, places=12)

    def test_dead_body_is_not_audited(self):
        self.br.alive = False
        self.ad.step(Action(look=(10.0, 0.0)))
        self.assertEqual(self.ad.look_audit["checked"], 0)

    def test_wrong_tree_at_runtime_shows_in_the_audit(self):
        ad, br = launched({M.SMOOTH_LOOK_KEY: True}, bridge=BridgeModel(look_aware=False))
        ad.reset(1)
        for _ in range(5):
            ad.step(Action(look=(10.0, 0.0)))
        self.assertEqual(ad.look_audit["mismatch"], 5)


# =========================================================================== D. the dead band
def _run(look_on, bearing, elev, dist, steps=6, sigma=0.0, start_yaw=0.0, start_pitch=0.0):
    """Drive the macro against one static enemy. Returns (fire flags, final error)."""
    ad, br = launched({M.SMOOTH_LOOK_KEY: True} if look_on else {},
                      bridge=BridgeModel(enemies=[enemy_at(bearing, elev, dist)], yaw=start_yaw, pitch=start_pitch))
    obs = ad.reset(1)
    res = ActionResolver(ad, seed=4, sigma_deg=sigma).configure(ad.capabilities())
    fires = []
    for _ in range(steps):
        act = res(Action(aim=1), obs)
        fires.append(act.fire)
        obs, _ = ad.step(act)
    return fires, res.macro.last.get("error_deg"), ad


# =========================================================================== C2. wire form (fix pass)
def _true_rate(dy, dp):
    """The unquantised rate pair the adapter computes before the wire form (clamped)."""
    y, p = math.radians(dy) / M.ACTION_REPEAT, math.radians(dp) / M.ACTION_REPEAT
    mag = math.hypot(y, p)
    if mag > LH.LOOK_CAP_TICK:
        y, p = y * LH.LOOK_CAP_TICK / mag, p * LH.LOOK_CAP_TICK / mag
    return y, p


def _range_of_looks():
    """Every kind of look the layer and the macro can produce, in degrees per step: the contract
    cap (400 deg/s = 53.33 per step) and beyond it, the macro's 1 degree noise scale, tiny
    tracking corrections, denormals, negative zero, and mixed signs."""
    cap = 400.0 / 7.5
    special = [0.0, -0.0, 5e-324, -5e-324, 1e-310, -1e-310, 2.2250738585072014e-308, 1e-300,
               1e-20, -1e-20, 1e-12, 1e-9, 5.7e-8, 5.73e-8, 1e-7, -1e-7, 4.6e-7, 1e-6, 2.5e-5,
               4.363323129985824e-05, 0.0002, -0.0002, 0.0005, 0.001, 0.0458, 0.05, 0.3, 1.0,
               3.0, 9.167, 27.5, cap - 1e-9, cap, cap + 1e-9, 60.0, 180.0, 565.0, 1e6]
    out = [(a, b) for a in special for b in (0.0, -0.0, 5e-324, 1e-9, -2.5e-5, 0.3, cap)]
    out += [(b, a) for a, b in out]
    rng = random.Random(1115)
    for _ in range(20000):
        mag = 10 ** rng.uniform(-12, 3)
        ang = rng.uniform(-math.pi, math.pi)
        out.append((mag * math.cos(ang), mag * math.sin(ang)))
    for _ in range(5000):
        out.append((rng.gauss(0, 1.0), rng.gauss(0, 1.0)))          # the macro's aim noise scale
    return out


class WireForm(unittest.TestCase):
    """Review P1-1: every number the adapter puts on the wire is in a form the bridge's parser
    takes, and a parse failure would quit the game."""

    def test_json_dumps_would_write_the_exponent_form(self):
        # the defect the fix removes: the frozen _send would serialise like this
        self.assertIn("e-05", json.dumps({"look": [4.363323129985824e-05, 0.0]}))
        self.assertIn("e-07", json.dumps([-8.726646259971648e-07]))

    def test_bridge_quits_on_a_failed_parse(self):
        # read from the derived bridge: the parser, its failure value and the quit
        recv = _func(PATCHED, "_recv_blocking")
        self.assertIn("var parsed = JSON.parse_string(line)", recv)
        self.assertIn("return parsed if parsed is Dictionary else {}", recv)
        phys = _func(PATCHED, "_physics_process")
        self.assertIn("\tvar msg := _recv_blocking()\n\tif msg.is_empty():\n\t\tget_tree().quit(0)", phys)
        # and the type test the look then passes
        self.assertIn("if typeof(lk[0]) in [TYPE_FLOAT, TYPE_INT] and typeof(lk[1]) in [TYPE_FLOAT, TYPE_INT]:",
                      phys)

    def test_every_look_has_a_fixed_form_line(self):
        n_sent = n_snapped = 0
        for dy, dp in _range_of_looks():
            w = M.look_rate((dy, dp))
            ty, tp = _true_rate(dy, dp)
            if w is None:
                # only a look whose both rate components are under the snap
                self.assertLess(abs(ty), M.WIRE_SNAP_RAD, (dy, dp))
                self.assertLess(abs(tp), M.WIRE_SNAP_RAD, (dy, dp))
                n_snapped += 1
                continue
            n_sent += 1
            line = M.step_line(12, w)
            self.assertTrue(line.endswith("}\n"))
            body = line[:-1]
            self.assertNotIn("e", body.replace('"step"', "").replace('"ads"', "").replace("false", "")
                             .replace('"cmd"', "").replace('"look"', ""), line)
            self.assertNotIn("E", body, line)
            for tok in NUMBER_TOKEN.findall(body):
                self.assertRegex(tok, r"^" + FIXED_NUMBER.pattern + r"$", line)
                self.assertNotRegex(tok, r"^-0(\.0+)?$", line)              # never a signed zero
            msg = json.loads(body)
            self.assertEqual(msg, {"cmd": "step", "a": 12, "ads": False, "look": w})
            self.assertEqual(json.loads(body)["look"], w)                    # exact round trip
            for v, t in zip(w, (ty, tp)):
                self.assertFalse(math.copysign(1.0, v) < 0 and v == 0.0)    # no -0.0 in the pair
                self.assertEqual(float(M.wire_number(v)), v)
                if v == 0.0:
                    self.assertLess(abs(t), M.WIRE_SNAP_RAD)
                else:
                    self.assertLess(abs(v - t), 1e-12 + 1e-15)               # truncation error only
                    self.assertLessEqual(abs(v), abs(t))                     # toward zero
            # the hook's own joint clamp (of_bridge.gd) then changes nothing
            self.assertLessEqual(math.hypot(*w), LH.LOOK_CAP_TICK)
        self.assertGreater(n_sent, 15000)
        self.assertGreater(n_snapped, 100)

    def test_the_cap_and_beyond_go_out_at_most_at_the_cap(self):
        for dy, dp in ((400.0 / 7.5, 0.0), (0.0, -400.0 / 7.5), (565.0, 0.0), (-1e6, 3.0), (60.0, 60.0)):
            w = M.look_rate((dy, dp))
            self.assertLessEqual(math.hypot(*w), LH.LOOK_CAP_TICK)
            self.assertGreater(math.hypot(*w), LH.LOOK_CAP_TICK - 2e-12)
            self.assertEqual(M.step_line(0, w).count("."), 2)

    def test_denormal_negative_zero_and_tiny_are_not_a_look(self):
        for look in ((5e-324, 0.0), (-0.0, 0.0), (0.0, -0.0), (-0.0, -5e-324), (1e-310, -1e-310),
                     (1e-7, 0.0), (0.0, -4.5e-7)):
            self.assertIsNone(M.look_rate(look), look)

    def test_one_tiny_component_is_sent_as_plain_zero(self):
        w = M.look_rate((5.0, 1e-9))
        self.assertEqual(w[1], 0.0)
        self.assertIn(", 0.0]}", M.step_line(0, w))
        w = M.look_rate((-1e-300, -0.3))
        self.assertEqual(w[0], 0.0)
        self.assertTrue(M.step_line(0, w).startswith('{"cmd": "step", "a": 0, "ads": false, "look": [0.0, -0.000654498469'))

    def test_line_matches_the_frozen_framing(self):
        w = M.look_rate((5.0, 2.0))
        hand = M.step_line(31, w)
        ref = json.dumps({"cmd": "step", "a": 31, "ads": False, "look": w}) + "\n"
        self.assertEqual(json.loads(hand), json.loads(ref))
        # identical text whenever json.dumps would not use the exponent form
        self.assertEqual(hand.replace(M.wire_number(w[0]), repr(w[0])).replace(M.wire_number(w[1]), repr(w[1])),
                         ref)

    def test_adapter_sends_only_fixed_form_numbers(self):
        ad, br = launched({M.SMOOTH_LOOK_KEY: True})
        ad.reset(1)
        looks = [(0.0002, 0.0), (0.0, 0.0002), (0.0458, -0.0172), (2.5e-5, 1e-6), (-1e-4, 3e-5),
                 (400.0 / 7.5, 0.0), (300.0, -20.0), (-359.0, 0.0), (5e-324, 0.3)]
        for lk in looks:
            ad.step(Action(look=lk, fire=1))
        self.assertEqual(len(br.raw_lines), len(looks))
        for line in br.raw_lines:
            self.assertNotRegex(line, r"[0-9][eE][-+]?[0-9]", line)
        self.assertEqual(ad.look_audit["mismatch"], 0)
        self.assertEqual(ad.look_audit["checked"], len(looks))

    def test_adapter_tiny_look_takes_the_frozen_path(self):
        ad, br = launched({M.SMOOTH_LOOK_KEY: True})
        ad.reset(1)
        ad.step(Action(look=(1e-8, -0.0), move=1))
        self.assertEqual(br.raw_lines, [])
        self.assertNotIn("look", br.sent[-1])
        self.assertEqual(br.sent[-1]["a"], 10)


class LookAuditInTheStream(unittest.TestCase):
    """Review P1-8: with the key on the tally is published as ``extra.look_audit``, which the round
    driver writes into every stream row and the final row. Off, nothing is added."""

    def test_on_publishes_episode_and_launch_tally(self):
        ad, br = launched({M.SMOOTH_LOOK_KEY: True})
        o = ad.reset(1)
        self.assertEqual(o["extra"]["look_audit"]["episode"]["checked"], 0)
        for _ in range(3):
            o, _ = ad.step(Action(look=(4.0, 1.0)))
        la = o["extra"]["look_audit"]
        self.assertEqual(la["episode"]["look_steps"], 3)
        self.assertEqual(la["episode"]["checked"], 3)
        self.assertEqual(la["launch"], ad.look_audit)
        self.assertIsNot(la["launch"], ad.look_audit)                    # a copy, not the live dict
        o = ad.reset(2)
        self.assertEqual(o["extra"]["look_audit"]["episode"]["look_steps"], 0)
        self.assertEqual(o["extra"]["look_audit"]["launch"]["look_steps"], 3)
        o, _ = ad.step(Action(look=(4.0, 1.0)))
        self.assertEqual(o["extra"]["look_audit"]["episode"]["look_steps"], 1)
        self.assertEqual(o["extra"]["look_audit"]["launch"]["look_steps"], 4)
        json.dumps(o["extra"]["look_audit"], allow_nan=False)

    def test_on_a_mismatch_shows_in_the_episode_tally(self):
        br = BridgeModel(look_aware=False)                            # a bridge that ignores looks
        ad, br = launched({M.SMOOTH_LOOK_KEY: True}, bridge=br)
        ad.reset(1)
        o, _ = ad.step(Action(look=(5.0, 0.0)))
        self.assertEqual(o["extra"]["look_audit"]["episode"]["mismatch"], 1)

    def test_off_adds_no_key(self):
        ad, br = launched({})
        o = ad.reset(1)
        self.assertNotIn("look_audit", o["extra"])
        o, _ = ad.step(Action(look=(4.0, 1.0), move=1))
        self.assertNotIn("look_audit", o["extra"])

    def test_not_an_oracle_key_name(self):
        src = (REPO / "ufa" / "coach" / "rounds" / "driver.py").read_text(encoding="utf-8")
        keys = re.search(r"^ORACLE_KEYS = \(([^)]*)\)", src, re.M).group(1)
        self.assertNotIn("look_audit", keys)
        self.assertIn('self._w.row({"t": self._t, "final_obs": self._prev})', src)
        self.assertIn('"obs": self._prev', src)


class DeadBand(unittest.TestCase):
    """Coach review 2026-11-14 openfire cause A: a target 3.0 to 4.58 deg off the 9.167 deg
    grid is never shot; at 25 to 40 m an enemy on the raised platform (elevation 3.9 to
    5.8 deg) is never shot because pitch can only be 0 or 9.17."""

    def test_yaw_dead_band_reproduced_with_the_opt_in_off(self):
        # the canonical yaw at Godot yaw 0 is 90 deg; the target is 4 deg off that grid point
        for off in (3.2, 4.0, 4.5, -4.0):
            fires, err, _ = _run(False, 90.0 + off, 0.0, 20.0)
            self.assertEqual(sum(fires), 0, off)
            self.assertGreater(err, 3.0)

    def test_yaw_dead_band_gone_with_the_opt_in_on(self):
        for off in (3.2, 4.0, 4.5, -4.0, 17.0, -33.0, 120.0):
            fires, err, ad = _run(True, 90.0 + off, 0.0, 20.0)
            self.assertGreater(sum(fires), 0, off)
            self.assertLess(err, 0.05)
            self.assertEqual(ad.look_audit["mismatch"], 0)

    def test_far_platform_pitch_dead_band(self):
        for dist in (25.0, 30.0, 40.0):
            for elev in (3.9, 4.8, 5.8):
                f_off, e_off, _ = _run(False, 90.0, elev, dist)
                f_on, e_on, _ = _run(True, 90.0, elev, dist)
                self.assertEqual(sum(f_off), 0, (dist, elev))
                self.assertGreater(e_off, 3.0)
                self.assertGreater(sum(f_on), 0, (dist, elev))
                self.assertLess(e_on, 0.05)

    def test_first_shot_needs_one_turning_step(self):
        fires, _, _ = _run(True, 90.0 + 4.0, 0.0, 20.0, steps=3)
        self.assertEqual(fires[0], 0)             # start view 4 deg off: the macro turns first
        self.assertEqual(fires[1], 1)

    def test_large_turns_respect_the_cap(self):
        fires, _, ad = _run(True, 90.0 + 170.0, 0.0, 20.0, steps=6)
        self.assertEqual(fires[:3], [0, 0, 0])    # 170 deg at 53.33 deg per step: 4 steps
        self.assertEqual(ad.look_audit["mismatch"], 0)

    def test_with_aim_noise_most_steps_fire(self):
        total, fired = 0, 0
        for seed_off in range(6):
            fires, _, _ = _run(True, 90.0 + 4.0 + seed_off, 4.8, 30.0, steps=60, sigma=1.0)
            total += len(fires) - 1
            fired += sum(fires[1:])
        self.assertGreater(fired / total, 0.8)
        f_off = sum(sum(_run(False, 90.0 + 4.0, 4.8, 30.0, steps=60, sigma=1.0)[0]) for _ in range(1))
        self.assertLess(f_off, 10)

    def test_through_the_human_like_layer(self):
        from ufa.humanlike import HumanLikeLayer
        br = BridgeModel(enemies=[enemy_at(94.0, 4.8, 30.0)])
        ad, _ = launched({M.SMOOTH_LOOK_KEY: True}, bridge=br)
        lay = HumanLikeLayer(ad, delay_steps=0, aim_kw={"sigma_deg": 0.0})
        lay._configure(ad.capabilities())
        self.assertTrue(lay.look_supported)
        self.assertTrue(lay.macro.look_supported)
        obs = lay.reset(1)
        fires = []
        for _ in range(5):
            applied = lay.resolve_action(Action(aim=1))
            self.assertIsNotNone(applied.look)
            obs, _ = lay.step(Action(aim=1))
            fires.append(lay.last_applied.fire)
        self.assertGreater(sum(fires), 0)
        self.assertEqual(lay.counters["look_violations"], 0)
        self.assertEqual(ad.look_audit["mismatch"], 0)
        self.assertTrue(all("look" in m for m in br.sent[:1]))


# =========================================================================== build script
@unittest.skipUnless(HOOK_ONLY.exists(), "Round 0 hook only tree not on this machine")
class BuildScript(unittest.TestCase):
    def test_dry_run_writes_nothing(self):
        spec = importlib.util.spec_from_file_location("of_build_look", LH.HERE / "hook" / "build_look_tree.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        existed = LOOK_TREE.exists()
        self.assertEqual(mod.main([]), 0)
        self.assertEqual(LOOK_TREE.exists(), existed)

    @unittest.skipUnless(LOOK_TREE.exists(), "look tree not built yet")
    def test_built_tree_differs_from_round0_in_the_bridge_only(self):
        self.assertEqual(LH.sha256_bytes((LOOK_TREE / "bridge" / "of_bridge.gd").read_bytes()), LH.LOOK_BRIDGE_SHA256)
        rep = json.loads(Path(str(LOOK_TREE) + ".BUILD.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["files_differing"], ["bridge/of_bridge.gd"])
        self.assertEqual(rep["source_root_after"], rep["source_root_sha256"])
        M.check_look_tree(str(LOOK_TREE))


# =========================================================================== E. engine only check (fix pass)
#: Recorded 2026-11-15 from ONE run of Godot_v4.6.2-stable_win64_console.exe --headless --script
#: res://check.gd in an EMPTY scratch project (no scene, no autoload, no game file), see the fix
#: record. Kept here so the generator's expectations cannot drift from what the engine printed.
ENGINE_RUN_2026_11_15 = ['CASE 0 OK look_on=true yaw=0.000005454153000 pitch=0.000000000000000 type=3', 'CASE 1 OK look_on=true yaw=0.000000000000000 pitch=0.000000436332000 type=3', 'CASE 2 OK look_on=true yaw=0.000021816615000 pitch=-0.000006544984000 type=3', 'CASE 3 OK look_on=true yaw=0.000000436332000 pitch=0.000000017453000 type=3', 'CASE 4 OK look_on=true yaw=0.010908307824000 pitch=0.004363323129000 type=3', 'CASE 5 OK look_on=true yaw=-0.002836160034000 pitch=0.001527163095000 type=3', 'CASE 6 OK look_on=true yaw=0.116355283466000 pitch=0.000000000000000 type=3', 'CASE 7 OK look_on=true yaw=0.116097574880000 pitch=-0.007739838325000 type=3', 'CASE 8 OK look_on=true yaw=0.000043633231300 pitch=-0.000000872664626 type=3', 'CASE 9 OK look_on=true yaw=-0.000000000000000 pitch=0.000100000000000 type=3', 'CASE 10 OK look_on=true yaw=0.000000000000000 pitch=0.000000000000000 type=3', 'CASE 11 OK look_on=true yaw=0.000001745329252 pitch=0.000000000000000 type=3', 'CASE 12 OK look_on=false yaw=0.020000000000000 pitch=0.000000000000000 type=-1', 'CASE 13 OK look_on=true yaw=0.000000000000000 pitch=0.000000000000000 type=3', 'ENGINE_CHECK_DONE 14']


class EngineCheck(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "of_engine_check", Path(M.__file__).parent / "hook" / "engine_check" / "make_engine_check.py")
        self.EC = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.EC)

    def test_blocks_are_verbatim_from_the_look_bridge(self):
        gd = self.EC.check_gd()
        b = self.EC.inserted_blocks()
        self.assertEqual(len(b["state"]) + len(b["parse"]) + len(b["apply"]), 26)   # 27 inserted lines less the reset line
        for name in ("state", "parse", "apply"):
            self.assertIn("\n".join(b[name]), PATCHED, name)
        self.assertIn("\n".join(b["state"]), gd)
        self.assertIn("\n".join(b["apply"]), gd)
        self.assertIn("\n".join(ln[2:] for ln in b["parse"]), gd)

    def test_project_has_no_scene_no_autoload_no_game_path(self):
        self.assertNotIn("run/main_scene", self.EC.PROJECT)
        self.assertNotIn("[autoload]", self.EC.PROJECT)
        gd = self.EC.check_gd()
        self.assertNotIn("res://", gd.replace("res://check.gd", ""))
        self.assertNotIn("load(", gd)
        self.assertTrue(gd.startswith("extends SceneTree\n"))

    def test_expectations_equal_the_recorded_engine_output(self):
        self.assertEqual(self.EC.expected(), ENGINE_RUN_2026_11_15)

    def test_sent_lines_in_the_check_are_the_adapter_lines(self):
        for c in self.EC.cases():
            if c["form"].startswith("fixed"):
                self.assertEqual(c["line"] + "\n", M.step_line(12, M.look_rate(c["look_deg"])))
                self.assertNotRegex(c["line"], r"[0-9][eE][-+]?[0-9]")


if __name__ == "__main__":
    unittest.main()
