"""UFA adapter for Project IGI Web (uid R00398), a Babylon.js prototype FPS.

Tier T1: a JS hook (``hook/ufa_hook.js``) is built into a WORKING COPY of the game
(one statement added to ``src/main.ts`` exposes the game's own scene, camera, enemy
list and ``shoot`` function; ``index.html`` carries the hook). The adapter serves
the rebuilt ``dist`` over local HTTP and drives headless Microsoft Edge with the
Chrome DevTools Protocol.

Lockstep: the shipped render loop is held, ``scene.render()`` is called 8 times
per control step with ``engine.getDeltaTime()`` pinned to 1/60 s, so one step is
8/60 s = 133.3 ms of game time.

The game has no health, damage, ammo, kills or death. The player cannot be hurt
and the enemies cannot be hurt. The adapter reports that honestly: ``hp`` is the
constant 100 the game gives enemies and nothing for the player (see ADAPTER.md).

Frame conversion (Babylon is left handed, y up, forward = (sin yaw, 0, cos yaw)):
  canonical (x, y, z) = (bx, bz, by);  yaw_deg = wrap(90 - deg(rotation.y));
  pitch_deg = -deg(rotation.x).
"""
from __future__ import annotations

import base64
import functools
import http.server
import json
import math
import os
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, EVENT_TYPES, PITCH_DEG, TURN_DEG, make_event, wrap_deg

from ufa.adapters.project_igi_web.cdp import CDP
from ufa.adapters.project_igi_web.hook import apply_hook

PORT_BLOCK = (40960, 40979)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
FPS = 60.0
STEP_TIMEOUT_S = 120.0
FALL_LIMIT_Y = -30.0      # the arena has no walls; below this the adapter ends the episode


class _Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a: Any) -> None:
        pass


class _Server(http.server.ThreadingHTTPServer):
    # The module build requests about 130 chunks at once; the default backlog of 5 resets some.
    request_queue_size = 256
    daemon_threads = True


class ProjectIgiWebAdapter(Adapter):
    name = "project_igi_web"
    tier = "T1"
    engine = "Babylon.js (browser, headless Edge via CDP)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: CDP | None = None
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._http_port = 0
        self._nav = 0
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"max_steps": 0, "width": 1280, "height": 720, "boot_timeout": 120.0,
                       "log_path": None, **(config or {})}
        self._manifest = apply_hook.apply()
        lo, hi = PORT_BLOCK
        self._http_port = find_free_port(lo, hi)
        handler = functools.partial(_Handler, directory=str(apply_hook.DIST))
        self._httpd = _Server(("127.0.0.1", self._http_port), handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        cdp_port = find_free_port(self._http_port + 1, hi)
        edge = next((p for p in EDGE_CANDIDATES if Path(p).exists()), None)
        if edge is None:
            raise RuntimeError("msedge.exe not found")
        profile = apply_hook.WORK / f"profile-{cdp_port}"
        profile.mkdir(parents=True, exist_ok=True)
        w, h = int(self.config["width"]), int(self.config["height"])
        argv = [edge, "--headless=new", f"--remote-debugging-port={cdp_port}",
                "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-sync", "--use-angle=d3d11", "--mute-audio",
                "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", f"--window-size={w},{h}", "about:blank"]
        self._procs = ProcessGroup(label=self.name)
        proc = self._procs.start(argv, log_path=self.config.get("log_path"))
        deadline = time.monotonic() + 30
        page_ws = None
        while time.monotonic() < deadline and page_ws is None:
            if proc.poll() is not None and proc.returncode != 0:
                raise RuntimeError(f"edge exited early with {proc.returncode}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=2) as r:
                    for t in json.loads(r.read()):
                        if t.get("type") == "page":
                            page_ws = t["webSocketDebuggerUrl"]
                            break
            except Exception:
                time.sleep(0.3)
        if page_ws is None:
            raise RuntimeError("no CDP page target")
        self._cdp = CDP(page_ws)
        self._cdp.call("Page.enable")
        self._cdp.call("Runtime.enable")
        self._cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        self._cdp.call("Emulation.setDeviceMetricsOverride",
                       {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})

    def reset(self, seed: int) -> dict[str, Any]:
        cdp = self._need()
        self._nav += 1
        qs = f"?seed={int(seed) & 0x7FFFFFFF}&n={self._nav}"
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{self._http_port}/index.html{qs}"})
        deadline = time.monotonic() + 60
        while True:
            try:
                if cdp.eval(f"location.search==={json.dumps(qs)} && !!window.__ufa", timeout=10):
                    break
            except RuntimeError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError("page did not load the hook")
            time.sleep(0.2)
        raw = json.loads(cdp.eval(f"__ufa.boot({json.dumps({'timeout': 100000})})",
                                  timeout=float(self.config["boot_timeout"])))
        self._steps = 0
        self._last = None
        self._last = self._to_canonical(raw)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cdp = self._need()
        a = {"move": action.move, "dyaw": TURN_DEG[action.turn], "dpitch": PITCH_DEG[action.pitch],
             "fire": action.fire}
        raw = json.loads(cdp.eval(f"__ufa.step({json.dumps(a)})", timeout=STEP_TIMEOUT_S))
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if obs["self"]["pos"][2] < FALL_LIMIT_Y and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "out_of_bounds"}
        elif ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "time_limit"}
        self._last = obs
        return obs, obs["events"]

    def close(self) -> None:
        if self._cdp is not None:
            try:
                self._cdp.call("Browser.close", timeout=5)
            except Exception:
                pass
            self._cdp.close()
            self._cdp = None
        if self._procs is not None:
            time.sleep(0.5)
            self._procs.close()
            self._procs = None
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None

    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True, eye_height=2.0,
            aspect=float(self.config.get("width", 1280)) / float(self.config.get("height", 720)),
            notes=("Prototype with no combat. The player has no health and cannot be hurt, the five "
                   "enemies patrol and chase but have no attack, and shooting only pushes the physics "
                   "boxes. hp is a constant, no damage or kill event can occur. weapon_fired is the "
                   "only combat event. Enemies use the game's own fallback box model because the "
                   "online model is blocked. The arena has no walls, the adapter ends the episode "
                   "with reason out_of_bounds if the agent walks off the ground."))

    def _need(self) -> CDP:
        if self._cdp is None:
            raise RuntimeError("adapter not launched")
        return self._cdp

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"])
        px, py, pz = raw["pos"]
        pos = [float(px), float(pz), float(py)]
        last = self._last
        vel = None
        if last is not None and tick > last["tick"]:
            dt = (tick - last["tick"]) / FPS
            vel = [(a - b) / dt for a, b in zip(pos, last["self"]["pos"])]
        actors = [{"id": b["id"], "kind": "enemy_ai", "team": "enemy",
                   "pos": [float(b["pos"][0]), float(b["pos"][2]), float(b["pos"][1])],
                   "hp": float(b["hp"]), "alive": bool(b["alive"]),
                   "hostile": True, "los": bool(b["los"]),
                   "center": [float(b["center"][0]), float(b["center"][2]), float(b["center"][1])],
                   "state": b["state"]}
                  for b in raw["enemies"]]
        events = [make_event(e["type"], int(e["tick"]), e.get("source"), e.get("target"),
                             None if e.get("amount") is None else float(e["amount"]), e.get("detail"))
                  for e in raw["events"] if e["type"] in EVENT_TYPES]
        if tick == 0 and last is None:
            events.append(make_event("round_start", 0, None, None, None, {"map": "flat arena"}))
        return {
            "tick": tick, "game_time_s": tick / FPS,
            "self": {"pos": pos, "yaw_deg": wrap_deg(90.0 - math.degrees(raw["yaw"])),
                     "pitch_deg": -math.degrees(raw["pitch"]), "vel": vel,
                     "hp": 100.0, "hp_max": None, "armor": None,
                     "weapon": "gun", "ammo_mag": None, "ammo_reserve": None,
                     "alive": True, "crouched": False,
                     "fov_deg": math.degrees(float(raw["fov"]))},
            "actors": actors, "events": events,
            "episode": {"done": False, "reason": None},
            "extra": {"eye_height_now": float(raw["pos"][1]) - 0.0,
                      "no_damage_model": True, "shots": raw["shots"], "last_pick": raw["lastPick"],
                      "model_requests_blocked": raw["blocked"],
                      "render_errors": raw["renderErrors"], "render_error": raw["renderError"]},
        }

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._cdp is None:
            return False
        try:
            self._cdp.eval("__ufa.draw()")
            r = self._cdp.call("Page.captureScreenshot", {"format": "png"})
            Path(path).write_bytes(base64.b64decode(r["data"]))
            return True
        except Exception:
            return False


ADAPTER_CLASS = ProjectIgiWebAdapter
