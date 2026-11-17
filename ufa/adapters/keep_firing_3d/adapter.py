"""UFA adapter for Keep Firing 3D (Unity 6000.0.66f2, Mono), tier T1.

The Windows release runs from a working copy in Unity ``-batchmode``, which creates no window
and takes no focus. ``hook/UfaHook.cs`` is loaded through the player's own
RuntimeInitializeOnLoads list, so Assembly-CSharp.dll stays identical to the release. The hook
holds the main thread between control steps (true lockstep, 8 frames of 1/60 s per step) and
speaks newline JSON on a local TCP port.

Frame conversion lives in ``_to_canonical``. Unity is left-handed with y up, so
(x, y, z) in Unity is (x, z, y) in the canonical z-up frame. Unity's view yaw grows clockwise
from +z, so canonical yaw is 90 minus it. Unity's view pitch grows downward.
"""
from __future__ import annotations

import ctypes
import importlib.util
import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, mark_caps
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, STEP_S, make_event, wrap_deg
from ufa.adapters.keep_firing_3d import c14 as _c14

PORT_BLOCK = (40660, 40679)
FRAMES_PER_STEP = 8
MIN_FREE_GB = 6.0
HARD_FREE_GB = 4.0
SHOT_SIZE = (1280, 720)
TARGET_HEIGHT = 0.1       # torso centre above an enemy's pos (rigidbody position), see ADAPTER.md
EYE_HEIGHT = 0.5          # measured: camera minus body centre, in game units
# Opt-in adapter fix switch (ufa/adapter_fixes.py). This game has no 2026-11-14 fix, so the
# census groups (items, scale, events, scale_estimate, aim_target) must leave it exactly as
# before: no stamp and no change. Only the group this adapter honours is kept, contract_1_4,
# which today stamps the capabilities and changes nothing else. An unknown group still raises.
_FIX_GROUPS = frozenset({"contract_1_4"})


def _load_apply() -> Any:
    p = Path(__file__).resolve().parent / "hook" / "apply.py"
    spec = importlib.util.spec_from_file_location("keep_firing_3d_apply", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _free_gb() -> float:
    class MS(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong),
                    ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong),
                    ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                    ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong),
                    ("ex", ctypes.c_ulonglong)]
    m = MS()
    m.len = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail / 2 ** 30


def _memory_guard(timeout_s: float = 600.0) -> None:
    deadline = time.monotonic() + timeout_s
    while True:
        free = _free_gb()
        if free >= MIN_FREE_GB:
            return
        if time.monotonic() > deadline:
            if free >= HARD_FREE_GB:
                return
            raise RuntimeError(f"memory guard: only {free:.1f} GB free")
        time.sleep(60)


class KeepFiring3DAdapter(Adapter):
    name = "keep_firing_3d"
    tier = "T1"
    engine = "unity-6000.0.66f2-mono"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._nographics = False
        self._last_tick = 0
        self._fix: frozenset[str] = frozenset()   # adapter fixes, empty = census behaviour

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config) & _FIX_GROUPS   # see _FIX_GROUPS, first so a bad name stops here
        cfg = dict(config or {})
        self._nographics = bool(cfg.get("nographics", False))
        bugs = [str(b) for b in (cfg.get("ufa_bugs") or [])]
        tree = cfg.get("tree")
        if tree:
            # armed-set build copy (bugs/build_tree.py), rollout 2026-11-08. The default runtime
            # below is used, and left untouched, whenever no tree is given.
            tree_p = Path(str(tree))
            exe = tree_p / "game" / "Keep Firing 3D" / "Keep Firing 3D.exe"
            if not exe.exists():
                raise RuntimeError(f"tree {tree_p} is not built (run bugs/build_tree.py)")
            log = tree_p / "player.log"
        else:
            if bugs:
                raise RuntimeError("ufa_bugs needs a patched tree (config key 'tree')")
            apply_mod = _load_apply()
            exe = apply_mod.ensure()
            log = Path(apply_mod.WORK) / "player.log"
        _memory_guard()
        port = find_free_port(*PORT_BLOCK)
        argv = [str(exe), "-batchmode", "-logFile", str(log), "-screen-width", str(SHOT_SIZE[0]),
                "-screen-height", str(SHOT_SIZE[1])]
        if self._nographics:
            argv.append("-nographics")
        self._procs = ProcessGroup(label=self.name)
        env = {"UFA_PORT": str(port)}
        if tree:
            env["UFA_BUGS"] = ",".join(bugs)      # read once by UfaBugs; empty means nothing armed
        pop = self._procs.start(argv, cwd=str(exe.parent), env=env)
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=float(cfg.get("connect_timeout", 90)),
                                           io_timeout=float(cfg.get("io_timeout", 120)),
                                           alive=lambda: pop.poll() is None)
        hello = self._ch.recv()
        if not hello.get("ok"):
            raise RuntimeError(f"bad hello: {hello}")

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._ch.request({"cmd": "reset", "seed": int(seed)})
        self._last_tick = 0
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = [action.move, action.turn, action.pitch, action.fire, action.jump]
        msg: dict[str, Any] = {"cmd": "step", "a": a}
        if action.look is not None:
            # turn and pitch are 0 here (Action enforces it); the hook spreads the look over 8 frames
            msg["lk"] = [float(action.look[0]), float(action.look[1])]
        raw = self._ch.request(msg)
        if "error" in raw:
            raise RuntimeError(raw["error"])
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs, obs["events"]

    def close(self) -> None:
        ch, self._ch = self._ch, None
        if ch is not None:
            try:
                ch.request({"cmd": "close"}, timeout=5.0)
            except Exception:
                pass
            ch.close()
        procs, self._procs = self._procs, None
        if procs is not None:
            time.sleep(0.5)
            procs.close()

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None or self._nographics:
            return False
        tmp = Path(path).resolve()
        r = self._ch.request({"cmd": "screenshot", "path": str(tmp), "w": SHOT_SIZE[0], "h": SHOT_SIZE[1]})
        return bool(r.get("ok")) and tmp.exists()

    # ---------------------------------------------------------------- conversion
    def _to_canonical(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        def v(u: list[float]) -> list[float]:
            return [u[0], u[2], u[1]]

        tick = int(raw["tick"])
        pitch_u, yaw_u = raw["look"]
        me = {
            "pos": v(raw["pos"]), "yaw_deg": wrap_deg(90.0 - yaw_u), "pitch_deg": -pitch_u,
            "vel": v(raw["vel"]), "hp": raw["hp"],
            "hp_max": raw["hp_max"] if raw["hp_max"] >= 0 else None, "armor": None,
            "weapon": "gun", "ammo_mag": None, "ammo_reserve": None,
            "alive": bool(raw["alive"]), "crouched": None, "fov_deg": raw.get("fov"),
        }
        actors = [{"id": a["id"], "kind": "enemy_ai", "team": "enemy", "pos": v(a["pos"]),
                   "hp": a["hp"], "alive": True, "hostile": True, "los": bool(a["los"]),
                   "name": a["name"]} for a in raw["actors"]]
        events = [make_event(e["type"], e["tick"], e["source"], e["target"], e["amount"], e["detail"])
                  for e in raw["events"]]
        return {"tick": tick, "game_time_s": float(raw["clock"]), "self": me, "actors": actors,
                "events": events, "episode": {"done": bool(raw["done"]), "reason": raw["reason"]},
                "extra": dict(raw["extra"], grounded=bool(raw["grounded"]), map="Game",
                              eye_height_now=raw["eye"][1] - raw["pos"][1], fixed_clock_s=raw["fclock"],
                              unscaled_clock_s=raw["uclock"], real_clock_s=raw["rclock"])}

    # ---------------------------------------------------------------- capabilities
    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions={"move": True, "turn": True, "pitch": True, "fire": True, "jump": True},
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None,
            look=True, target_height=TARGET_HEIGHT,
            fov_deg=True, los=True, eye_height=EYE_HEIGHT, aspect=SHOT_SIZE[0] / SHOT_SIZE[1],
            notes=("Windows player in -batchmode, no window. 8 frames of 1/60 s per step. "
                   "The game has no ammo, reload, crouch, use or weapon switch."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps


ADAPTER_CLASS = KeepFiring3DAdapter
