"""UFA adapter for forest_chung (NGUYEN Chung, custom WebGL JavaScript), tier T1.

The game is a first person hack and slash forest: the agent walks on foot, skeleton warriors
and a skeleton rider approach and strike in melee, and the agent swings a sword or an axe
(space). ``hook/driver.mjs`` runs the working copy in a HEADLESS Edge through Playwright and
injects ``hook/ufa_hook.js``, which freezes the clock, stops the requestAnimFrame loop and calls
the game tick() 4 times per control step (133.3 ms of game time), so the game runs in
LOCKSTEP and faster than real time.

Frame: the game is z up with x, y on the ground and o1 the yaw counter-clockwise from +x
(``x += cos(o1)``), so the canonical frame needs no conversion. ``fire`` is a sword swing.
There is no strafe, jump, crouch, reload or use in foot mode, so those are declared unsupported.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, validate_obs

HERE = Path(__file__).resolve().parent
UID = "R62059"
WORK = Path(r"D:\fps-slr\adapters\work\R62059")
PLAYWRIGHT = Path(r"D:\fps-slr\games\R26664-dust-corridor\src\node_modules\playwright-core")
PORT_BLOCK = (40500, 40520)          # assignment 40500..40519
#: Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
#: Adapter fixes group scale_estimate: the estimate, its source line and its plausibility
#: check live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).
FOOT_EYE_UNITS = 0.27


def _ensure_site() -> Path:
    spec = importlib.util.spec_from_file_location("forest_chung_apply", HERE / "hook" / "apply.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.ensure()


class ForestChungAdapter(Adapter):
    name = "forest_chung"
    tier = "T1"
    engine = "custom-webgl-js"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._info: dict[str, Any] = {}
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"channel": "msedge", "boot_timeout": 240.0, "node": "node",
                       "log_path": str(WORK / "driver.log"), "site_root": None, "driver_path": None,
                       "ufa_bugs": [], **(config or {})}
        self._fix = enabled_groups(config)
        site = _ensure_site()
        # Private tools (ufa/bugs, rollout 2026-11-08). ``site_root`` serves a private copy of the game
        # (hook-only, patched or sabotage) instead of the default working copy, which the private tools
        # never write. ``driver_path`` runs a private copy of the driver, which accepts ``--bugs`` and
        # sets window.UFA_BUGS by an init script before any game script, only when the list is
        # non-empty. ``ufa_bugs`` is that single guard list.
        if self.config.get("site_root"):
            site = Path(self.config["site_root"])
            if not (site / "forest_chung.html").exists():
                raise RuntimeError(f"site_root has no forest_chung.html: {site}")
        driver = Path(self.config["driver_path"]) if self.config.get("driver_path") else HERE / "hook" / "driver.mjs"
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        if bugs and not self.config.get("driver_path"):
            raise RuntimeError("ufa_bugs needs driver_path (the default driver does not deliver the guard list)")
        lo, hi = PORT_BLOCK
        port = find_free_port(lo, hi)
        http_port = find_free_port(port + 1, hi)
        self._procs = ProcessGroup(label=self.name)
        argv = [self.config["node"], str(driver),
                "--port", str(port), "--http-port", str(http_port), "--site", str(site),
                "--playwright", str(PLAYWRIGHT), "--channel", str(self.config["channel"])]
        if bugs:
            argv += ["--bugs", ",".join(bugs)]
        proc = self._procs.start(argv, cwd=WORK, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=float(self.config["boot_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)
        self._info = self._call({"cmd": "info"})

    def reset(self, seed: int) -> dict[str, Any]:
        return self._check(self._call({"cmd": "reset", "seed": int(seed), "force_war": bool(self.config.get("force_war"))}))

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        obs = self._check(self._call({"cmd": "step", "action": action.to_dict()}))
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.request({"cmd": "close"}, timeout=10.0)
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        aspect = float(self._info.get("aspect") or 620 / 430)
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.fov_deg": "authoritative", "self.armor": "absent",
                 "self.ammo_mag": "absent", "self.ammo_reserve": "absent", "self.crouched": "absent",
                 "actors": "authoritative", "actors.los": "derived", "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units",
            units_per_m=None,
            fov_deg=True, los=True,
            eye_height=float(self._info.get("eyeHeight") or 0.27), aspect=aspect,
            look=True, target_height=0.25,
            notes=("Headless Edge, lockstep: 4 calls of the game tick() per step on a virtual "
                   "clock. Melee only: fire is a sword or axe swing (reach about 0.54 units). Hit "
                   "and kill events are derived from skeletonvie[] changes. los is a terrain ray "
                   "built on the game getterrainheight2; trees and rocks do not block it."))
        caps["fire_release"] = True   # sword and axe: one keydown is one swing
        return apply_scale_estimate(mark_caps(caps, self._fix), "forest_chung", self._fix)

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        try:
            r = self._call({"cmd": "screenshot", "path": str(Path(path).resolve())})
            return bool(r.get("ok")) and Path(path).exists()
        except Exception:
            return False

    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=120.0)
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _check(self, obs: dict[str, Any]) -> dict[str, Any]:
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs


ADAPTER_CLASS = ForestChungAdapter
