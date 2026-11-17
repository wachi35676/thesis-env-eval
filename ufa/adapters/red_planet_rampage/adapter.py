"""UFA adapter for Red Planet Rampage v0.5.3 (Unity 2022.2.15f1, Mono, Mirror), tier T1.

The Windows release runs from a working copy in Unity ``-batchmode``, which creates no window
and takes no focus. ``hook/UfaHook.cs`` is loaded through the player's own
RuntimeInitializeOnLoads list, so Assembly-CSharp.dll stays identical to the release. The hook
walks the shipped menu path, holds the main thread between control steps (true lockstep, 8 frames
of 1/60 s per step) and speaks newline JSON on a local TCP port.

Frame conversion lives in ``_to_canonical``. Unity is left-handed with y up, so (x, y, z) in Unity
is (x, z, y) in the canonical z-up frame. The game's aim yaw grows clockwise from +z, so canonical
yaw is 90 minus it. The game's aim pitch already grows upward.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, item_row
from ufa.adapters.red_planet_rampage import c14 as _c14
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, make_event, wrap_deg

PORT_BLOCK = (41040, 41059)
SHOT_SIZE = (1280, 720)
EYE_HEIGHT = 1.837        # measured: camera above self.pos standing; extra.eye_height_now is live
TARGET_HEIGHT = 1.219     # measured: AiAimSpot is 1.2186 above the bot transform (feet), after 6 steps
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"
MAPS = ("CraterTown", "ThePit", "GrandCanyon", "MagmaVents")
#: Set True once hook/UfaHook.cs sends ``extra.ufa_items`` (queued hook change). Until then
#: the items group publishes a list only when the field is present and never claims it.
HOOK_SENDS_ITEMS = False


def _load_apply() -> Any:
    p = Path(__file__).resolve().parent / "hook" / "apply.py"
    spec = importlib.util.spec_from_file_location("red_planet_rampage_apply", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _memory_guard() -> None:
    r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"memory guard: {r.stdout.strip()}")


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


class RedPlanetRampageAdapter(Adapter):
    name = "red_planet_rampage"
    tier = "T1"
    engine = "unity-2022.2.15f1-mono"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._map = MAPS[0]
        self._fresh = False
        self._used = False
        self._cfg: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter_fixes groups, empty = census behaviour

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        cfg = dict(config or {})
        self._cfg = cfg
        self._fresh = bool(cfg.get("fresh_process", False))
        self._used = False
        self._map = str(cfg.get("map", MAPS[0]))
        if self._map not in MAPS:
            raise ValueError(f"unknown map {self._map!r}, shipped arenas are {MAPS}")
        bugs = [str(b) for b in (cfg.get("ufa_bugs") or [])]
        tree = cfg.get("tree")
        if tree:
            # armed-set build copy (bugs/build_tree.py), rollout 2026-11-08. The default runtime
            # below is used, and left untouched, whenever no tree is given.
            tree_p = Path(str(tree))
            exe = tree_p / "game" / "Red Planet Rampage.exe"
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
        net_port = find_free_port(port + 1, PORT_BLOCK[1])
        argv = [str(exe), "-batchmode", "-logFile", str(log), "-screen-fullscreen", "0",
                "-screen-width", str(SHOT_SIZE[0]), "-screen-height", str(SHOT_SIZE[1])]
        self._procs = ProcessGroup(label=self.name)
        env = {"UFA_PORT": str(port), "UFA_NET_PORT": str(net_port)}
        if tree:
            env["UFA_BUGS"] = ",".join(bugs)      # read once by UfaBugs; empty means nothing armed
        pop = self._procs.start(argv, cwd=str(exe.parent), env=env)
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=float(cfg.get("connect_timeout", 180)),
                                           io_timeout=float(cfg.get("io_timeout", 300)),
                                           alive=lambda: pop.poll() is None)
        hello = self._ch.recv()
        if not hello.get("ok"):
            raise RuntimeError(f"bad hello: {hello}")

    def reset(self, seed: int) -> dict[str, Any]:
        if self._fresh and self._used:
            self.close()
            self.launch(seed, self._cfg)
        self._used = True
        raw = self._ch.request({"cmd": "reset", "seed": int(seed), "map": self._map})
        if "error" in raw:
            raise RuntimeError(raw["error"])
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self, raw, obs, first=True)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = [action.move, action.turn, action.pitch, action.fire, action.jump, action.crouch]
        req: dict[str, Any] = {"cmd": "step", "a": a}
        if action.look is not None:
            # contract 1.1: a rate, applied by the hook one eighth per frame; turn and pitch are 0
            req["a"][1] = req["a"][2] = 0
            req["ly"], req["lp"] = float(action.look[0]), float(action.look[1])
        raw = self._ch.request(req)
        if "error" in raw:
            raise RuntimeError(raw["error"])
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self, raw, obs, first=False)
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
        if self._ch is None:
            return False
        tmp = Path(path).resolve()
        r = self._ch.request({"cmd": "screenshot", "path": str(tmp), "w": SHOT_SIZE[0], "h": SHOT_SIZE[1]})
        return bool(r.get("ok")) and tmp.exists()

    def ping(self) -> dict[str, Any]:
        return self._ch.request({"cmd": "ping"})

    # ---------------------------------------------------------------- conversion
    def _to_canonical(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        def v(u: list[float]) -> list[float]:
            return [u[0], u[2], u[1]]

        me = {
            "pos": v(raw["pos"]), "yaw_deg": wrap_deg(90.0 - raw["yaw"]), "pitch_deg": raw["pitch"],
            "vel": v(raw["vel"]), "hp": raw["hp"], "hp_max": float(raw["hp_max"]), "armor": None,
            "weapon": raw["weapon"], "ammo_mag": raw["ammo"], "ammo_reserve": None,
            "alive": bool(raw["alive"]), "crouched": bool(raw["crouched"]), "fov_deg": raw.get("fov"),
        }
        actors = [{"id": a["id"], "kind": "bot", "team": None, "pos": v(a["pos"]),
                   "hp": a["hp"], "alive": bool(a["alive"]), "hostile": True, "los": bool(a["los"]),
                   "aim_point": v(a["aim"])} for a in raw["actors"]]
        events = [make_event(e["type"], e["tick"], e["source"], e["target"], e["amount"], e["detail"])
                  for e in raw["events"]]
        extra = dict(raw["extra"], map=self._map, eye=v(raw["eye"]), magazine=raw["mag"])
        if fix_on(self._fix, "items") and isinstance(extra.get("ufa_items"), list):
            extra["items"] = unity_items(extra["ufa_items"])
        return {"tick": int(raw["tick"]), "game_time_s": float(raw["time"]), "self": me, "actors": actors,
                "events": events, "episode": {"done": bool(raw["done"]), "reason": raw["reason"]},
                "extra": extra}

    # ---------------------------------------------------------------- capabilities
    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions={"move": True, "turn": True, "pitch": True, "fire": True, "jump": True, "crouch": True},
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.crouched": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative", "events": "derived"},
            speed="lockstep", determinism="none", headless=True,
            units="game_units", units_per_m=None,
            fov_deg=True, los=True, eye_height=EYE_HEIGHT, look=True, target_height=TARGET_HEIGHT, aspect=SHOT_SIZE[0] / SHOT_SIZE[1],
            notes=("Windows player in -batchmode, no window. 8 frames of 1/60 s per step. "
                   "Reload is automatic and body specific, one gun, no use target in the arenas. "
                   "In-process resets are not deterministic past about 45 steps; config "
                   "fresh_process true relaunches per reset and repeats a run to 0.1 units."))
        caps["fire_release"] = True       # semi-automatic: a held trigger fires once (measured)
        if fix_on(self._fix, "scale"):
            # Unity's documented unit is one metre (the coach already assumed 1 for None, so
            # this only states the scale, it changes no number)
            caps["units_per_m"] = 1.0
        if fix_on(self._fix, "items") and HOOK_SENDS_ITEMS:
            caps["obs"]["extra.items"] = "authoritative"
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps


ADAPTER_CLASS = RedPlanetRampageAdapter
