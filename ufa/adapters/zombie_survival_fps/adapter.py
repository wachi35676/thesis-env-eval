"""UFA adapter for Zombie Survival FPS (three.js r128, one script.js, browser). Tier T1.

The game is served from a WORKING COPY (D:\\fps-slr\\adapters\\work\\R31169\\game) whose index.html
loads three.js locally and the hook ``hook/ufa_hook.js`` (script.js is not edited). The hook is
armed only by the URL flag ``?ufa``. The adapter:

  1. serves the working copy with ``python -m http.server`` on a port in the game's block;
  2. starts headless Microsoft Edge (``--headless=new``, no window, no focus) with the Chrome
     DevTools Protocol on another port in the block and its own profile;
  3. speaks CDP over a websocket (aiohttp) and calls ``__UFA.step(action, 8)``: eight 60 Hz
     ticks of the (virtualised) page clock = exactly 133.3 ms of game time per control step.

Frame conversion (three.js is y-up, forward is -z at yaw 0, yaw grows turning left):
canonical (x, y, z) = (three.x, -three.z, three.y); yaw_deg = deg(yaw) + 90; pitch as is.
``self.pos`` is the FEET point (z = 0); the camera is at ``extra.eye_height_now`` above it.
Units are game units (the game defines no metric scale).
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, mark_caps
from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, make_event, wrap_deg
from ufa.adapters.zombie_survival_fps import c14 as _c14

HERE = Path(__file__).resolve().parent
WORK = Path(r"D:\fps-slr\adapters\work\R31169")
GAME = WORK / "game"
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
MEMGUARD = Path(r"D:\fps-slr\adapters\memguard.ps1")
PORT_BLOCK = (41480, 41500)
TICKS_PER_STEP = 8          # 60 Hz ticks; 8 ticks = 133.3 ms
SIM_DT = 1.0 / 60.0
TARGET_HEIGHT = 0.0         # see ADAPTER.md: the game hits a 1.5 sphere around the zombie FEET point
EYE_HEIGHT = 2.0            # camera y is clamped to >= 2 by the game and never changes
# Opt-in adapter fix switch (ufa/adapter_fixes.py). This game has no 2026-11-14 fix, so the
# census groups (items, scale, events, scale_estimate, aim_target) must leave it exactly as
# before: no stamp and no change. Only the group this adapter honours is kept, contract_1_4,
# which today stamps the capabilities and changes nothing else. An unknown group still raises.
_FIX_GROUPS = frozenset({"contract_1_4"})


def memory_guard(log=print) -> None:
    """Run the shared guard script (6 GB physical and 6 GB commit). Never launch if it fails."""
    r = subprocess.run(["powershell", "-NoProfile", "-File", str(MEMGUARD)],
                       capture_output=True, text=True, timeout=700)
    if r.returncode != 0:
        raise RuntimeError("memory guard failed: " + (r.stdout + r.stderr).strip()[-300:])
    log("[zombie_survival_fps] " + r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "guard ok")


class _Cdp:
    """Minimal synchronous Chrome DevTools Protocol client over one page websocket."""

    def __init__(self, ws_url: str, timeout: float = 60.0) -> None:
        import aiohttp  # available in the project venv
        self._aiohttp = aiohttp
        self.loop = asyncio.new_event_loop()
        self.timeout = timeout
        self._id = 0
        self.session = None
        self.ws = None
        self.loop.run_until_complete(self._open(ws_url))

    async def _open(self, url: str) -> None:
        self.session = self._aiohttp.ClientSession()
        self.ws = await self.session.ws_connect(url, max_msg_size=0, heartbeat=None)

    async def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._id += 1
        mid = self._id
        await self.ws.send_str(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = await asyncio.wait_for(self.ws.receive(), timeout=self.timeout)
            if msg.type != self._aiohttp.WSMsgType.TEXT:
                raise RuntimeError(f"CDP socket closed: {msg.type}")
            d = json.loads(msg.data)
            if d.get("id") == mid:
                if "error" in d:
                    raise RuntimeError(f"CDP {method}: {d['error']}")
                return d.get("result", {})

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        return self.loop.run_until_complete(self._call(method, params))

    def eval(self, expr: str) -> Any:
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            ex = r["exceptionDetails"]
            raise RuntimeError("JS error: " + str(ex.get("exception", {}).get("description") or ex.get("text")))
        return r.get("result", {}).get("value")

    def close(self) -> None:
        async def _c() -> None:
            try:
                if self.ws is not None:
                    await self.ws.close()
            finally:
                if self.session is not None:
                    await self.session.close()
        try:
            self.loop.run_until_complete(asyncio.wait_for(_c(), 5))
        except Exception:
            pass
        try:
            self.loop.close()
        except Exception:
            pass


class ZombieSurvivalAdapter(Adapter):
    name = "zombie_survival_fps"
    tier = "T1"
    engine = "three.js"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: _Cdp | None = None
        self._t0 = 0
        self._steps = 0
        self._profile: Path | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config) & _FIX_GROUPS   # see _FIX_GROUPS, first so a bad name stops here
        self.config = {"width": 1280, "height": 720, "connect_timeout": 120.0,
                       "max_steps": 0, "log_dir": str(WORK / "logs"), **(config or {})}
        # Bug tools (ufa/bugs, rollout 2026-11-08). ``src_root`` serves a private copy of the game
        # (the hook-only, patched or sabotage tree of an armed set) instead of the default working
        # copy; its Edge profiles then live beside that copy, so the default folder is not touched.
        # ``ufa_bugs`` is the single guard list, delivered in the page URL (``&ufa_bugs=a,b``)
        # before script.js runs. Both absent or empty: the launch and the URL are exactly as before.
        src_root = self.config.get("src_root")
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        game_dir = Path(src_root) if src_root else GAME
        run_dir = (game_dir.parent / "run") if src_root else WORK
        if src_root and "log_dir" not in (config or {}):
            self.config["log_dir"] = str(run_dir / "logs")
        if not (game_dir / "vendor" / "ufa_hook.js").exists():
            raise RuntimeError("hook not applied: run hook/apply_hook.py apply")
        memory_guard()
        lo, hi = PORT_BLOCK
        http_port = find_free_port(lo, hi)
        cdp_port = find_free_port(http_port + 1, hi)
        logs = Path(self.config["log_dir"])
        logs.mkdir(parents=True, exist_ok=True)
        self._procs = ProcessGroup(label=self.name)
        self._procs.start([sys.executable, "-m", "http.server", str(http_port), "--bind", "127.0.0.1",
                           "-d", str(game_dir)], cwd=game_dir, log_path=logs / "http.log")
        run_dir.mkdir(parents=True, exist_ok=True)
        for old in run_dir.glob("edge-profile-*"):
            shutil.rmtree(old, ignore_errors=True)
        profile = run_dir / f"edge-profile-{cdp_port}-{os.getpid()}-{int(time.time() * 1000)}"
        self._profile = profile
        w, h = int(self.config["width"]), int(self.config["height"])
        edge = self._procs.start([
            str(EDGE), "--headless=new", f"--remote-debugging-port={cdp_port}",
            "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
            f"--window-size={w},{h}", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-sync", "--disable-background-networking",
            "--disable-component-update", "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
            "--mute-audio", "--autoplay-policy=no-user-gesture-required",
            "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
            f"http://127.0.0.1:{http_port}/index.html?ufa" + ("&ufa_bugs=" + ",".join(bugs) if bugs else "")],
            log_path=logs / "edge.log")
        deadline = time.monotonic() + float(self.config["connect_timeout"])
        ws_url = None
        while time.monotonic() < deadline and ws_url is None:
            if edge.poll() is not None:
                raise RuntimeError("Edge exited during start")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=3) as r:
                    for t in json.loads(r.read()):
                        if t.get("type") == "page" and f":{http_port}/" in t.get("url", ""):
                            ws_url = t["webSocketDebuggerUrl"]
            except Exception:
                pass
            if ws_url is None:
                time.sleep(0.3)
        if ws_url is None:
            raise RuntimeError("no DevTools page target")
        self._cdp = _Cdp(ws_url)
        while time.monotonic() < deadline:
            if self._cdp.eval("!!(window.__UFA && window.__UFA.ready())"):
                break
            time.sleep(0.3)
        else:
            raise RuntimeError("window.__UFA never became ready")
        self.http_port, self.cdp_port = http_port, cdp_port

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._js(f"__UFA.reset({int(seed) & 0xFFFFFFFF})")
        self._t0 = raw["tick"]
        self._steps = 0
        obs = self._to_canonical(raw)
        obs["events"] = [make_event("round_start", 0, None, None, None, {"seed": int(seed)})]
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = self._js(f"__UFA.step({json.dumps(action.to_dict())}, {TICKS_PER_STEP})")
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs, obs["events"]

    def close(self) -> None:
        try:
            if self._cdp is not None:
                try:
                    self._cdp.call("Browser.close")
                except Exception:
                    pass
                self._cdp.close()
                self._cdp = None
            if self._procs is not None:
                time.sleep(0.5)
                self._procs.close()
                self._procs = None
            prof = self._profile
            if prof is not None:
                for _ in range(20):
                    shutil.rmtree(prof, ignore_errors=True)
                    if not prof.exists():
                        break
                    time.sleep(0.25)
                self._profile = None
        except Exception:
            pass

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "derived",
                 "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, look=True, target_height=TARGET_HEIGHT,
            aspect=self.config.get("width", 1280) / self.config.get("height", 720),
            notes=("Single-player wave survival. Actors are the zombies, all of them, visible or not. "
                   "The game has no occluders in its logic (bullets, zombie AI and damage ignore scenery), "
                   "so los is true for every living zombie and says so honestly. Hit detection is a "
                   "distance test between the bullet and the zombie's FEET point (radius 1.5), so an "
                   "agent must pitch down to land a shot. No jump, crouch, reload or use in this game. "
                   "Game logic is per-frame, emulated at 60 Hz with the shipped two animate() loops. "
                   "look is applied as a rate over the 8 ticks. The rifle is single shot per press, "
                   "so fire_release is declared (the hook presses on the 0 to 1 edge and holds)."))
        caps["fire_release"] = True
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _js(self, expr: str) -> dict[str, Any]:
        if self._cdp is None:
            raise RuntimeError("adapter not launched")
        raw = self._cdp.eval(expr)
        if not isinstance(raw, dict):
            raise RuntimeError(f"hook returned {raw!r}")
        if raw.get("errors"):
            raise RuntimeError("game JS errors: " + "; ".join(raw["errors"][:3]))
        return raw

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"]) - self._t0
        evs: list[dict[str, Any]] = []
        for e in raw.get("events", []):
            evs.append(make_event(e["type"], int(e["tick"]) - self._t0, e.get("source"), e.get("target"),
                                  e.get("amount"), e.get("detail")))
        p = raw["pos"]
        v = raw["vel"]
        actors = []
        for a in raw["actors"]:
            actors.append({
                "id": a["id"], "kind": "enemy_ai", "team": "zombie",
                "pos": [float(a["x"]), float(-a["z"]), float(a["y"])],
                "hp": None if a["hp"] is None else float(a["hp"]),
                "alive": bool(a["alive"]), "hostile": True,
                "los": True if a["alive"] else None,
            })
        done = bool(raw["done"])
        reason = None
        if done:
            reason = "death" if raw["state"] == "gameOver" else raw["state"]
        g = raw["game"]
        alive_n = sum(1 for a in actors if a["alive"])
        return {
            "tick": tick,
            # read back from the game's own last frame timestamp (prevTime), not counted here
            "game_time_s": round(float(raw["clock_s"]), 6),
            "self": {
                "pos": [float(p["x"]), float(-p["z"]), 0.0],
                "yaw_deg": wrap_deg(math.degrees(raw["yaw"]) + 90.0),
                "pitch_deg": math.degrees(raw["pitch"]),
                "vel": [float(v["x"]), float(-v["z"]), 0.0],
                "hp": float(raw["health"]), "hp_max": float(raw["maxHealth"]),
                "armor": None,
                "weapon": raw["weapon"], "ammo_mag": raw["mag"], "ammo_reserve": None,
                "alive": bool(raw["alive"]), "crouched": None,
                "fov_deg": float(raw["fov"]),
            },
            "actors": actors,
            "events": evs,
            "episode": {"done": done, "reason": reason},
            "extra": {
                "eye_height_now": float(p["y"]), "game_state": raw["state"],
                "wave": g["wave"], "game_kill_counter": g["kills"],
                "zombies_this_wave": g["zombiesThisWave"], "zombies_spawned": g["spawned"],
                "wave_in_progress": g["waveInProgress"], "alive_zombies": alive_n,
                "health_packs": g["healthPacks"], "ammo_packs": g["ammoPacks"],
                "health_packs_collected": g["healthPacksCollected"],
                "ammo_packs_collected": g["ammoPacksCollected"],
                "machinegun_ammo": raw["machinegunAmmo"],
                "hit_radius_feet": 1.5, "virtual_timers": g["timers"],
            },
        }

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render the agent's first-person view in the game itself and capture the page."""
        if self._cdp is None:
            return False
        try:
            self._cdp.eval("__UFA.render()")
            r = self._cdp.call("Page.captureScreenshot", format="png")
            Path(path).write_bytes(base64.b64decode(r["data"]))
            return True
        except Exception:
            return False


ADAPTER_CLASS = ZombieSurvivalAdapter
