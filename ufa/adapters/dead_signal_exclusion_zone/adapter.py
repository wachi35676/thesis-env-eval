"""UFA adapter for Dead Signal: Exclusion Zone (three.js, TypeScript, browser). Tier T1.

The game is built from a WORKING COPY (D:\\fps-slr\\adapters\\work\\R26875\\game) with the hook
in ``hook/ufa_hook.ts`` applied by ``hook/apply_hook.py``. The hook is installed only when the
page URL carries ``?ufa``; it stops the game's own render loop and exposes ``window.__UFA``
(reset, step, state, render). The adapter:

  1. serves ``dist-ufa/`` with ``python -m http.server`` on a port in the game's block;
  2. starts headless Microsoft Edge (``--headless=new``, no window, no focus) with the Chrome
     DevTools Protocol on another port in the block, its own profile under the work folder;
  3. speaks CDP over a websocket (aiohttp) and calls ``__UFA.step(action, 8)``: eight 60 Hz
     simulation ticks = exactly 133.3 ms of game time per control step (lockstep).

Frame conversion (three.js is y-up, forward is -z at yaw 0, yaw grows turning left):
canonical (x, y, z) = (three.x, -three.z, three.y); yaw_deg = deg(yaw) + 90; pitch as is.
Units are metres (the game's PLAYER constants are metric: 1.75 m standing height).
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

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, make_event, wrap_deg

from ufa.adapters.dead_signal_exclusion_zone import c14 as _c14

HERE = Path(__file__).resolve().parent
WORK = Path(r"D:\fps-slr\adapters\work\R26875")
GAME = WORK / "game"
DIST = GAME / "dist-ufa"
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
PORT_BLOCK = (40340, 40360)
TICKS_PER_STEP = 8          # SIM_DT = 1/60 s; 8 ticks = 133.3 ms
SIM_DT = 1.0 / 60.0
EYE_HEIGHT = 1.75 - 0.12    # PLAYER.standHeight - PLAYER.eyeOffset (standing)
TARGET_HEIGHT = 0.8         # zombie torso centre above its feet (body box spans 0 to ~1.3 m)


def _free_gb() -> float:
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        return int(out) / 1024 / 1024
    except Exception:
        return 99.0


def memory_guard(log=print) -> None:
    """Brief rule: wait while < 6 GB free; never start below 4 GB."""
    for _ in range(30):
        gb = _free_gb()
        if gb >= 6.0:
            return
        log(f"[dead_signal] memory guard: {gb:.1f} GB free, waiting 60 s")
        time.sleep(60)
    if _free_gb() < 4.0:
        raise RuntimeError("memory guard: less than 4 GB free, not starting the game")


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


def _v3(d: Mapping[str, float]) -> list[float]:
    """three.js y-up -> canonical z-up."""
    return [float(d["x"]), float(-d["z"]), float(d["y"])]


class DeadSignalAdapter(Adapter):
    name = "dead_signal_exclusion_zone"
    tier = "T1"
    engine = "three.js"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: _Cdp | None = None
        self._last_raw: dict[str, Any] | None = None
        self._prev_ws = {"shots": 0, "hits": 0}
        self._t0 = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"width": 1280, "height": 720, "connect_timeout": 90.0,
                       "max_steps": 0, "log_dir": str(WORK / "logs"), "dist_root": None,
                       "ufa_bugs": [], "port_block": None, "bug_obs": False, **(config or {})}
        # Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default. ``events``
        # copies the hook's pickup ``detail.item`` ('crate', 'ammo_drop') into ``detail.kind``.
        # extra.reload_active by default needs the evaluated page script to return the reload
        # phase, a hook change that is queued, not done here (see the fixes record).
        self._fix = enabled_groups(config)
        # Bug tools (ufa/bugs, rollout 2026-11-08). All four keys default to the shipped behaviour:
        # ``dist_root`` serves another build folder (the patched or sabotage copy's dist-ufa);
        # ``ufa_bugs`` is the single guard list, delivered to the page as the URL parameter
        # ``ufa_bugs`` that the GUARD support block reads once at boot (empty: URL unchanged);
        # ``port_block`` moves the ports; ``bug_obs`` adds read-only observation facts
        # (extra.reload_active) read from the game state after each step.
        dist = Path(self.config["dist_root"]) if self.config.get("dist_root") else DIST
        self._dist = dist
        self._bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        self._bug_obs = bool(self.config.get("bug_obs"))
        if not (dist / "index.html").exists():
            raise RuntimeError(f"hooked build missing: run hook/apply_hook.py apply && build ({dist})")
        memory_guard()
        lo, hi = tuple(self.config.get("port_block") or PORT_BLOCK)
        http_port = find_free_port(lo, hi)
        cdp_port = find_free_port(http_port + 1, hi)
        logs = Path(self.config["log_dir"])
        logs.mkdir(parents=True, exist_ok=True)
        self._procs = ProcessGroup(label=self.name)
        self._procs.start([sys.executable, "-m", "http.server", str(http_port), "--bind", "127.0.0.1",
                           "-d", str(dist)], cwd=dist, log_path=logs / "http.log")
        # A fresh profile per launch: a just-closed Edge can hold the old profile's lock for a
        # moment, and a second Edge on a locked profile aborts (ProcessSingleton), which broke
        # close-and-relaunch. Old profiles of this adapter are removed first.
        for old in WORK.glob("edge-profile-*"):
            shutil.rmtree(old, ignore_errors=True)
        profile = WORK / f"edge-profile-{cdp_port}-{os.getpid()}-{int(time.time() * 1000)}"
        self._profile = profile
        w, h = int(self.config["width"]), int(self.config["height"])
        edge = self._procs.start([
            str(EDGE), "--headless=new", f"--remote-debugging-port={cdp_port}",
            "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
            f"--window-size={w},{h}", "--no-first-run", "--no-default-browser-check",
            "--disable-extensions", "--disable-sync", "--disable-background-networking",
            "--disable-component-update", "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
            "--mute-audio", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
            f"http://127.0.0.1:{http_port}/index.html?ufa"
            + ("&ufa_bugs=" + ",".join(self._bugs) if self._bugs else "")], log_path=logs / "edge.log")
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
            try:
                if self._cdp.eval("!!(window.__UFA && window.__UFA.ready())"):
                    break
                err = self._cdp.eval("(document.getElementById('error')||{}).className")
                if err is not None and "hidden" not in str(err):
                    raise RuntimeError("game error screen: " + str(self._cdp.eval(
                        "document.getElementById('error-text').textContent")))
            except RuntimeError as e:
                if "game error" in str(e):
                    raise
            time.sleep(0.3)
        else:
            raise RuntimeError("window.__UFA never became ready")
        self.http_port, self.cdp_port = http_port, cdp_port

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._js(self._wrap(f"__UFA.reset({int(seed) & 0xFFFFFFFF})"))
        self._t0 = raw["tick"]
        self._mt0 = float(raw["mission"]["time"])
        self._prev_ws = dict(raw["weaponStats"])
        self._steps = 0
        obs = self._to_canonical(raw)
        obs["events"] = [make_event("round_start", 0, None, None, None, {"seed": int(seed)})]
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = self._js(self._wrap(f"__UFA.step({json.dumps(action.to_dict())}, {TICKS_PER_STEP})"))
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs, obs["events"]

    def close(self) -> None:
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
        prof = getattr(self, "_profile", None)
        if prof is not None:
            for _ in range(20):
                shutil.rmtree(prof, ignore_errors=True)
                if not prof.exists():
                    break
                time.sleep(0.25)
            self._profile = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon"],
            obs={**({"extra.reload_active": "authoritative"} if self.config.get("bug_obs") else {}),
                 "self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative",
                 "events.weapon_fired": "derived", "events.hit": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, look=True, target_height=TARGET_HEIGHT, aspect=self.config.get("width", 1280) / self.config.get("height", 720),
            notes=("Single-player zombie extraction shooter; actors are the infected (enemy_ai), all of "
                   "them, visible or not. los is the game's own CollisionWorld.segmentBlocked from the "
                   "player eye to the zombie head. Crouch is a toggle in the game; the adapter presses it "
                   "when the held state differs. Turn and pitch are applied as a rate over the 8 ticks."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _wrap(self, expr: str) -> str:
        """With ``bug_obs`` the same evaluation also reads the active weapon's reload phase
        (read only, after the call returns, so the simulation is not touched)."""
        if not getattr(self, "_bug_obs", False):
            return expr
        return ("(() => { const r = " + expr + "; const w = __UFA.game.weapons.active; "
                "r.ufaReload = w ? w.reloadPhase !== 'none' : null; return r; })()")

    def _js(self, expr: str) -> dict[str, Any]:
        if self._cdp is None:
            raise RuntimeError("adapter not launched")
        raw = self._cdp.eval(expr)
        if not isinstance(raw, dict):
            raise RuntimeError(f"hook returned {raw!r}")
        self._last_raw = raw
        return raw

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"]) - self._t0
        evs: list[dict[str, Any]] = []
        for e in raw.get("events", []):
            evs.append(make_event(e["type"], int(e["tick"]) - self._t0, e.get("source"), e.get("target"),
                                  e.get("amount"), e.get("detail")))
            d = evs[-1].get("detail")
            if (fix_on(self._fix, "events") and e["type"] == "pickup" and isinstance(d, dict)
                    and "kind" not in d and isinstance(d.get("item"), str)):
                d["kind"] = d["item"]
        ws = raw["weaponStats"]
        ds, dh = ws["shots"] - self._prev_ws.get("shots", 0), ws["hits"] - self._prev_ws.get("hits", 0)
        self._prev_ws = dict(ws)
        if ds > 0:
            evs.append(make_event("weapon_fired", tick, "self", None, float(ds), {"weapon": raw["weapon"], "derived": True}))
        if dh > 0:
            evs.append(make_event("hit", tick, "self", None, float(dh), {"derived": True}))
        actors = []
        for a in raw["actors"]:
            actors.append({
                "id": a["id"], "kind": "enemy_ai", "team": "infected",
                "pos": [float(a["x"]), float(-a["z"]), float(a["y"])],
                "hp": float(a["hp"]), "alive": bool(a["alive"]), "hostile": True,
                "los": a["los"],
            })
        state = raw["state"]
        done = state != "playing"
        reason = None
        if done:
            reason = {"dead": "death", "timeout": "timeout", "victory": "victory"}.get(
                raw["mission"]["outcome"], state)
        alive_n = sum(1 for a in actors if a["alive"])
        return {
            "tick": tick,
            # engine clock: Mission.time, advanced by the game's own step(dt); not tick * dt
            "game_time_s": round(float(raw["mission"]["time"]) - getattr(self, "_mt0", 0.0), 6),
            "self": {
                "pos": _v3(raw["pos"]),
                "yaw_deg": wrap_deg(math.degrees(raw["yaw"]) + 90.0),
                "pitch_deg": math.degrees(raw["pitch"]),
                "vel": _v3(raw["vel"]),
                "hp": float(raw["health"]), "hp_max": float(raw["maxHealth"]),
                "armor": float(raw["armor"]),
                "weapon": raw["weapon"], "ammo_mag": raw["mag"], "ammo_reserve": raw["reserve"],
                "alive": bool(raw["alive"]), "crouched": bool(raw["crouched"]),
                "fov_deg": float(raw["fov"]),
            },
            "actors": actors,
            "events": evs,
            "episode": {"done": done, "reason": reason},
            "extra": {
                "map": "district9", "game_state": state, "eye_y": raw["eyeY"],
                "eye_height_now": float(raw["eyeY"]) - float(raw["pos"]["y"]),
                "mission": raw["mission"], "cash": raw["cash"], "grenades": raw["grenades"],
                "plates": raw["plates"], "stats": raw["stats"], "alive_infected": alive_n,
                "grounded": raw["grounded"], "sprinting": raw["sprinting"],
                # Only the rifle is auto (config.ts WEAPONS); pistol and shotgun fire once per
                # press (WeaponSystem.ts semiBuffer on consumeFire), so the aim macro must click.
                "fire_needs_release": raw["weapon"] != "rifle",
                **({"reload_active": raw.get("ufaReload")} if "ufaReload" in raw else {}),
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


ADAPTER_CLASS = DeadSignalAdapter
