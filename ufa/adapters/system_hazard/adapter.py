"""UFA adapter for System Hazard (Unity 2017.3.1f1, Mono), tier T1.

The Windows release runs from a working copy in Unity ``-batchmode``, which creates no window and
takes no focus. ``hook/UfaHook.cs`` is loaded by a one call patch at the top of GameManager.Awake,
and the game's calls to Input, Time.time, PlayerPrefs and persistentDataPath are redirected to a
shim that forwards to the engine unless UFA_PORT is set. The hook holds the main thread between
control steps (true lockstep, 8 frames of 1/60 s per step) and speaks newline JSON on local TCP.

Frame conversion lives in ``_to_canonical``. Unity is left-handed with y up, so (x, y, z) in Unity
is (x, z, y) in the canonical z-up frame. Yaw and pitch are computed from the camera's forward
vector, the direction LaserGun.Shot fires along.
"""
from __future__ import annotations

import importlib.util
import math
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, item_row
from ufa.adapters.system_hazard import c14 as _c14
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, make_event, wrap_deg

PORT_BLOCK = (41200, 41219)
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"
#: Set True once hook/UfaHook.cs sends ``extra.ufa_items`` (queued hook change). Until then
#: the items group publishes a list only when the field is present and never claims it.
HOOK_SENDS_ITEMS = False
SHOT_SIZE = (1280, 720)
EYE_HEIGHT = 1.783        # measured: camera above the feet, standing
TARGET_HEIGHT = 1.65      # measured: walker body collider centre above its transform (pos), see ADAPTER.md
# Every actor also carries aim_height, the centre of the collider LaserGun.Shot can hit, read live
# from the game (walker 1.65, ranged 0.55, turret 0.36), so TARGET_HEIGHT is only the fallback.


def _load_apply() -> Any:
    p = Path(__file__).resolve().parent / "hook" / "apply.py"
    spec = importlib.util.spec_from_file_location("system_hazard_apply", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _memory_guard() -> None:
    r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"memory guard refused: {r.stdout.strip()}")


def unity_items(rows: list[Any]) -> list[dict[str, Any]]:
    """adapter_fixes group items: consumer for the queued hook field ``extra.ufa_items``, rows
    ``{id, kind, pos, available}`` with ``pos`` in Unity (x, y-up, z), converted to the
    canonical (x, z, y). Inactive until the hook is rebuilt with the field."""
    out = []
    for r in rows:
        if isinstance(r, dict) and isinstance(r.get("pos"), (list, tuple)) and len(r["pos"]) == 3:
            u = r["pos"]
            out.append(item_row(r.get("id"), str(r.get("kind")), [u[0], u[2], u[1]], r.get("available")))
    return out


class SystemHazardAdapter(Adapter):
    name = "system_hazard"
    tier = "T1"
    engine = "unity-2017.3.1f1-mono"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._nographics = False
        self._fix: frozenset[str] = frozenset()   # adapter_fixes groups, empty = census behaviour

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        cfg = dict(config or {})
        self._nographics = bool(cfg.get("nographics", False))
        bugs = [str(b) for b in (cfg.get("ufa_bugs") or [])]
        tree = cfg.get("tree")
        if tree:
            # armed-set build copy (bugs/build_tree.py), rollout 2026-11-08. The default runtime
            # below is used, and left untouched, whenever no tree is given.
            work = Path(str(tree))
            exe = work / "game" / "SystemHazard_Gold.exe"
            if not exe.exists():
                raise RuntimeError(f"tree {work} is not built (run bugs/build_tree.py)")
        else:
            if bugs:
                raise RuntimeError("ufa_bugs needs a patched tree (config key 'tree')")
            apply_mod = _load_apply()
            exe = apply_mod.ensure()
            work = Path(apply_mod.WORK)
        _memory_guard()
        port = find_free_port(*PORT_BLOCK)
        data = work / "persist"
        (data / "Data" / "Slots").mkdir(parents=True, exist_ok=True)
        argv = [str(exe), "-batchmode", "-logFile", str(work / "player.log"),
                "-screen-fullscreen", "0", "-screen-width", str(SHOT_SIZE[0]),
                "-screen-height", str(SHOT_SIZE[1])]
        if self._nographics:
            argv.append("-nographics")
        env = {"UFA_PORT": str(port), "UFA_DATA": str(data)}
        if cfg.get("armed_start"):
            env["UFA_ARMED_START"] = "1"
        if tree:
            env["UFA_BUGS"] = ",".join(bugs)      # read once by UfaBugs; empty means nothing armed
        self._procs = ProcessGroup(label=self.name)
        pop = self._procs.start(argv, cwd=str(exe.parent), env=env)
        self.pid = pop.pid
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=float(cfg.get("connect_timeout", 180)),
                                           io_timeout=float(cfg.get("io_timeout", 300)),
                                           alive=lambda: pop.poll() is None)
        hello = self._ch.recv()
        if not hello.get("ok"):
            raise RuntimeError(f"bad hello: {hello}")

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._ch.request({"cmd": "reset", "seed": int(seed)})
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = [action.move, action.turn, action.pitch, action.fire, action.jump, action.crouch,
             action.reload, action.use]
        msg: dict[str, Any] = {"cmd": "step", "a": a}
        if action.look is not None:
            msg["look"] = [float(action.look[0]), float(action.look[1])]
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
            time.sleep(1.0)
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

        # self.pos is the feet: the bottom of the CharacterController. The body transform itself
        # sinks when the capsule shrinks in a crouch.
        feet = [raw["pos"][0], raw["feet"], raw["pos"][2]]
        fx, fy, fz = raw["fwd"]
        yaw_u = math.degrees(math.atan2(fx, fz))      # clockwise from +z
        pitch = math.degrees(math.asin(max(-1.0, min(1.0, fy))))
        me = {
            "pos": v(feet), "yaw_deg": wrap_deg(90.0 - yaw_u), "pitch_deg": pitch,
            "vel": v(raw["vel"]), "hp": raw["hp"], "hp_max": raw["hp_max"], "armor": None,
            "weapon": "laser_gun", "ammo_mag": raw["ammo"], "ammo_reserve": raw["mags"],
            "alive": bool(raw["alive"]), "crouched": bool(raw["crouched"]), "fov_deg": raw["fov"],
        }
        actors = [{"id": a["id"], "kind": "enemy_ai", "team": "enemy", "pos": v(a["pos"]),
                   "hp": a["hp"], "alive": True, "hostile": True, "los": bool(a["los"]),
                   "name": a["kind"], "centre": v(a["centre"]),
                   "aim_height": a["aim_height"]} for a in raw["actors"]]
        events = [make_event(e["type"], e["tick"], e["source"], e["target"], e["amount"], e["detail"])
                  for e in raw["events"]]
        extra = dict(raw["extra"], grounded=bool(raw["grounded"]), map="GamePlay",
                     frames=raw["frames"], eye=v(raw["eye"]),
                     eye_height_now=raw["eye"][1] - raw["feet"], aspect=raw["aspect"])
        if fix_on(self._fix, "items") and isinstance(extra.get("ufa_items"), list):
            extra["items"] = unity_items(extra["ufa_items"])
        return {"tick": int(raw["tick"]), "game_time_s": raw["t"], "self": me, "actors": actors,
                "events": events, "episode": {"done": bool(raw["done"]), "reason": raw["reason"]},
                "extra": extra}

    # ---------------------------------------------------------------- capabilities
    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions={"move": True, "turn": True, "pitch": True, "fire": True, "jump": True,
                     "crouch": True, "reload": True, "use": True},
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None,
            fov_deg=True, los=True, eye_height=EYE_HEIGHT, aspect=SHOT_SIZE[0] / SHOT_SIZE[1],
            look=True, target_height=TARGET_HEIGHT,
            notes=("Windows player in -batchmode, no window. 8 frames of 1/60 s per step. "
                   "One gun, so next_weapon is a no-op."))
        if fix_on(self._fix, "scale"):
            # Unity's documented unit is one metre (the coach already assumed 1 for None, so
            # this only states the scale, it changes no number)
            caps["units_per_m"] = 1.0
        if fix_on(self._fix, "items") and HOOK_SENDS_ITEMS:
            caps["obs"]["extra.items"] = "authoritative"
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps


ADAPTER_CLASS = SystemHazardAdapter
