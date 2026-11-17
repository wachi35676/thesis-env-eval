"""UFA adapter for IRONSIGHT (uid R00918), a three.js Conquest FPS on Harbour Reach.

Tier T1: ``hook/ufa_hook.ts`` is compiled into a working copy of the game
(``hook/apply_hook.py``, one import and one call added to main.ts) and exposes
``window.__ufa``. The adapter serves that build locally, drives headless Microsoft
Edge (SwiftShader) over the Chrome DevTools Protocol with a small stdlib WebSocket
client (copied from the ashworth_station adapter), and calls ``__ufa.reset/step``.

Stepping is lockstep through the engine's own ``stepSimOnly``: 8 ticks at 1/60 s per
control step, exactly 133.3 ms of game time. Nothing renders during steps; the
screenshot path renders on demand with zero dt, so it adds no tick.

``reset(seed)`` runs the game's own harness reset chain in the page (no reload) and
rewinds the tick counter, so an episode starts from the same absolute tick.

Frame conversion (three.js is y-up, the player looks along (-sin yaw, 0, -cos yaw)):
  canonical (x, y, z) = (x3, -z3, y3);  yaw_deg = wrap(90 + deg(yaw)).
"""
from __future__ import annotations

import base64
import ctypes
import functools
import http.server
import json
import math
import os
import socket
import struct
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, PITCH_DEG, TURN_DEG, make_event, wrap_deg, EVENT_TYPES

from ufa.adapters.ironsight.hook import apply_hook
from ufa.adapters.ironsight import c14 as _c14

PORT_BLOCK = (40620, 40639)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
FPS = 60.0
MIN_FREE_GB = 6.0
HARD_FREE_GB = 4.0
#: The perception threshold of src/ai/perception.ts: above it a body counts as seen.
LOS_VIS = 0.25
TARGET_HEIGHT = 1.36
TEAM_NAMES = {0: "coalition", 1: "insurgent", 2: "neutral"}
#: contract move value -> (moveX, moveZ); +moveZ forward, +moveX right.
MOVE = {0: (0, 0), 1: (0, 1), 2: (0, -1), 3: (-1, 0), 4: (1, 0)}


def _fix_friendly(e: dict[str, Any]) -> dict[str, Any]:
    """Adapter fix group ``events`` (coach review 2026-11-14, I7). The hook marks the agent's own
    hits and kills on a team mate with source ``friendly_fire`` and ``detail.friendly_fire``, while
    the meter and the training reward read ``detail.friendly`` on a kill whose source is ``self``.
    A team kill is restated as source ``self`` with ``detail.friendly`` True, so it is counted as a
    friendly kill and never as a kill. Hits and damage keep their source (so the meter's own hit
    and damage counts, which read source ``self``, stay unchanged) and gain ``detail.friendly``."""
    d = e.get("detail")
    if e.get("source") != "friendly_fire" or not isinstance(d, dict) or not d.get("friendly_fire"):
        return e
    out = {**e, "detail": {**d, "friendly": True}}
    if out["type"] == "kill":
        out["source"] = "self"
    return out


def _free_gb() -> float:
    class MS(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("phys", ctypes.c_ulonglong),
                    ("avail", ctypes.c_ulonglong), ("pf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong),
                    ("v", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ae", ctypes.c_ulonglong)]
    m = MS()
    m.len = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.avail / 2**30


def _memory_guard(max_wait_s: float = 600.0) -> None:
    deadline = time.monotonic() + max_wait_s
    while _free_gb() < MIN_FREE_GB:
        if time.monotonic() > deadline:
            if _free_gb() < HARD_FREE_GB:
                raise RuntimeError("memory guard: under 4 GB free, refusing to start the game")
            return
        time.sleep(60)


# =================================================================== CDP over WebSocket

class _WS:
    """Minimal RFC 6455 client: text frames, client masking, no extensions."""

    def __init__(self, url: str, timeout: float = 30.0) -> None:
        assert url.startswith("ws://")
        rest = url[5:]
        hostport, path = rest.split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake closed")
            buf += chunk
        head, self._buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(f"websocket handshake failed: {head[:200]!r}")

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(65536, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("websocket closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text: str) -> None:
        data = text.encode("utf-8")
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data)) if n < 4096 else \
            (int.from_bytes(data, "little") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "little")).to_bytes(n, "little")
        self.sock.sendall(bytes(hdr) + masked)

    def recv(self) -> str:
        parts: list[bytes] = []
        while True:
            b0, b1 = self._read(2)
            op = b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if b1 & 0x80:
                mk = self._read(4)
                payload = bytes(c ^ mk[i & 3] for i, c in enumerate(self._read(n)))
            else:
                payload = self._read(n)
            if op == 0x8:
                raise ConnectionError("websocket closed by peer")
            if op == 0x9:                       # ping, no pong needed for a local CDP socket
                continue
            if op in (0x1, 0x2, 0x0):
                parts.append(payload)
                if b0 & 0x80:
                    return b"".join(parts).decode("utf-8")

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


class _CDP:
    def __init__(self, ws_url: str) -> None:
        self.ws = _WS(ws_url)
        self._id = 0

    def call(self, method: str, params: Mapping[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        self._id += 1
        mid = self._id
        self.ws.sock.settimeout(timeout)
        self.ws.send(json.dumps({"id": mid, "method": method, "params": dict(params or {})}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method}: {msg['error']}")
                return msg.get("result", {})

    def eval(self, expr: str, timeout: float = 60.0) -> Any:
        r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                           "awaitPromise": True}, timeout=timeout)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            txt = (d.get("exception") or {}).get("description") or d.get("text")
            raise RuntimeError(f"page exception: {txt}")
        return (r.get("result") or {}).get("value")

    def close(self) -> None:
        self.ws.close()


# =================================================================== static server

class _Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a: Any) -> None:
        pass


# =================================================================== adapter

class IronsightAdapter(Adapter):
    name = "ironsight"
    tier = "T1"
    engine = "three.js + Rapier (browser, headless Edge via CDP)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: _CDP | None = None
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._http_port = 0
        self._steps = 0
        self._aspect = 16 / 9
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"max_steps": 0, "width": 1280, "height": 720, "boot_timeout": 300.0,
                       "angle": "d3d11", "reload_on_reset": True, "log_path": None, **(config or {})}
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
        # Rollout 2026-11-08 (bug injection): ``src_root`` names a private hooked tree whose
        # ``dist`` is served instead of the adapter's own working copy, and ``ufa_bugs`` is the
        # armed cause list delivered as ``window.UFA_BUGS`` before any game script runs.
        # With neither key the launch is exactly as before.
        src_root = self.config.get("src_root")
        if src_root:
            self._manifest = {"src_root": str(src_root)}
            dist = Path(src_root) / "dist"
            if not (dist / "index.html").exists():
                raise RuntimeError(f"no built dist under {src_root}")
        else:
            self._manifest = apply_hook.apply()
            dist = apply_hook.DIST
        _memory_guard()
        lo, hi = PORT_BLOCK
        self._http_port = find_free_port(lo, hi)
        handler = functools.partial(_Handler, directory=str(dist))
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self._http_port), handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        cdp_port = find_free_port(self._http_port + 1, hi)
        edge = next((p for p in EDGE_CANDIDATES if Path(p).exists()), None)
        if edge is None:
            raise RuntimeError("msedge.exe not found")
        profile = (Path(src_root).parent / f"profile-{cdp_port}") if src_root else apply_hook.WORK / f"profile-{cdp_port}"
        profile.mkdir(parents=True, exist_ok=True)
        w, h = int(self.config["width"]), int(self.config["height"])
        argv = [edge, "--headless=new", f"--remote-debugging-port={cdp_port}",
                "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-sync", "--disable-features=msEdgeSidebarV2,Translate",
                *self._gpu_args(), "--enable-webgl", "--ignore-gpu-blocklist",
                "--disable-frame-rate-limit", "--js-flags=--max-old-space-size=8192",
                "--mute-audio", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                "--disable-background-timer-throttling",
                "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
                f"--window-size={w},{h}", "about:blank"]
        self._procs = ProcessGroup(label=self.name)
        proc = self._procs.start(argv, log_path=self.config.get("log_path"))
        deadline = time.monotonic() + 30
        page_ws = None
        while time.monotonic() < deadline and page_ws is None:
            if proc.poll() is not None:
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
        self._cdp = _CDP(page_ws)
        self._cdp.call("Page.enable")
        self._cdp.call("Runtime.enable")
        if "ufa_bugs" in self.config and self.config["ufa_bugs"] is not None:
            armed = [str(x) for x in self.config["ufa_bugs"]]
            self._cdp.call("Page.addScriptToEvaluateOnNewDocument",
                           {"source": f"window.UFA_BUGS = {json.dumps(armed)};"})
        self._cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        self._cdp.call("Emulation.setDeviceMetricsOverride",
                       {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
        self._wait_ready()
        # Burn-in: the very first reset after boot starts from a physics world that has
        # never stepped.
        self._cdp.eval(f"__ufa.reset({int(seed) & 0x7FFFFFFF}); 1", timeout=120)
        for _ in range(4):
            self.step(Action())

    def _wait_ready(self) -> None:
        cdp = self._need()
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{self._http_port}/index.html"})
        deadline = time.monotonic() + float(self.config["boot_timeout"])
        probe = ("JSON.stringify(globalThis.__HARNESS__ ? [__HARNESS__.ready, __HARNESS__.status, "
                 "!!globalThis.__ufa] : [false, 'no harness', false])")
        status = "?"
        time.sleep(0.3)
        while True:
            try:
                ready, status, hooked = json.loads(cdp.eval(probe, timeout=30))
            except (RuntimeError, TypeError, socket.timeout):
                ready, hooked = False, False
            if ready and hooked:
                return
            if str(status).startswith("boot failed"):
                raise RuntimeError(status)
            if time.monotonic() > deadline:
                raise TimeoutError(f"game did not boot, last status {status!r}")
            time.sleep(0.5)

    def _gpu_args(self) -> list[str]:
        if self.config["angle"] == "swiftshader":
            return ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
        return [f"--use-angle={self.config['angle']}", "--enable-gpu"]

    def reset(self, seed: int) -> dict[str, Any]:
        cdp = self._need()
        if self.config["reload_on_reset"]:      # exact replay, at the cost of a page boot
            self._wait_ready()
        raw = json.loads(cdp.eval(f"JSON.stringify(__ufa.reset({int(seed) & 0x7FFFFFFF}))", timeout=120))
        self._steps = 0
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cdp = self._need()
        mx, mz = MOVE[action.move]
        if action.look is not None:
            # Contract 1.1: a continuous look. The hook divides it by the 8 ticks of the step and
            # feeds each tick's share to the game's own look intent (a per tick rate, never a snap).
            # Canonical dyaw>0 is left = yaw increases; dpitch>0 is up = pitch increases, so the
            # values pass through unchanged. The game clamps pitch to +-85 deg itself.
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN_DEG[action.turn], PITCH_DEG[action.pitch]
        a = {"moveX": mx, "moveZ": mz, "dyaw": dyaw, "dpitch": dpitch,
             "fire": action.fire, "crouch": action.crouch, "jump": action.jump,
             "reload": action.reload, "use": action.use}
        raw = json.loads(cdp.eval(f"JSON.stringify(__ufa.step({json.dumps(a)}))"))
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "time_limit"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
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
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative",
                 "events.pickup": "derived",
                 **({"extra.score": "authoritative", "extra.reload_active": "authoritative"}
                    if self.config.get("bugs_obs") else {}),
                 # fix group events (A6): reload_active is published every step, not only under bugs_obs
                 **({"extra.reload_active": "authoritative"}
                    if fix_on(self._fix, "events") and not self.config.get("bugs_obs") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=1.6, aspect=self._aspect, look=True,
            # torso hit box centre: 0.755 of the 1.8 m stand capsule (src/ai/hitbox.ts ZONES)
            target_height=TARGET_HEIGHT,
            notes=("Conquest on Harbour Reach with bots on both teams. No weapon switch exists "
                   "for the player in the shipped game. Episode ends on match end or max_steps; "
                   "the player respawns 5 s after death. Runs headless in Edge."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _need(self) -> _CDP:
        if self._cdp is None:
            raise RuntimeError("adapter not launched")
        return self._cdp

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"])
        p = raw["player"]
        x3, y3, z3 = p["pos"]
        vx, vy, vz = p["vel"]
        w = raw["weapon"] or {}
        self._aspect = float(raw.get("aspect") or self._aspect)
        actors = []
        for a in raw["actors"]:
            ax, ay, az = a["pos"]
            fx, _fy, fz = a["forward"]
            vis = a["vis"]
            actors.append({"id": a["id"], "kind": "bot", "team": TEAM_NAMES.get(a["team"], str(a["team"])),
                           "pos": [float(ax), float(-az), float(ay)], "hp": float(max(0.0, a["hp"])),
                           "alive": bool(a["alive"]), "hostile": bool(a["hostile"]),
                           "los": None if vis is None else vis > LOS_VIS,
                           "name": a["name"], "stance": a.get("stance"), "behaviour": a["behaviour"], "squad": a["squad"],
                           "target": a["target"], "entity": a["entity"], "downed": a["downed"], "visibility": vis,
                           "yaw_deg": wrap_deg(math.degrees(math.atan2(-fz, fx)))})
            if a.get("aim_height") is not None:
                actors[-1]["aim_height"] = float(a["aim_height"])
        # Contract: the agent is the string "self" in source and target (the hook says "player").
        agent = lambda v: "self" if v == "player" else v
        events = [make_event(e["type"], int(e["tick"]), agent(e.get("source")), agent(e.get("target")),
                             None if e.get("amount") is None else float(e["amount"]), e.get("detail"))
                  for e in raw["events"] if e["type"] in EVENT_TYPES]
        if fix_on(self._fix, "events"):
            events = [_fix_friendly(e) for e in events]
        done = bool(raw["ended"]) or raw["match"]["phase"] == "Ended"
        obs = {
            "tick": tick, "game_time_s": float(raw.get("simTime", tick / FPS)),
            "self": {"pos": [float(x3), float(-z3), float(y3)],
                     "yaw_deg": wrap_deg(90.0 + math.degrees(p["yaw"])),
                     "pitch_deg": math.degrees(p["pitch"]),
                     "vel": [float(vx), float(-vz), float(vy)],
                     "hp": float(max(0.0, p["hp"])), "hp_max": 100.0, "armor": None,
                     "weapon": w.get("def"), "ammo_mag": w.get("ammo"), "ammo_reserve": w.get("reserve"),
                     "alive": bool(p["alive"]), "crouched": p["stance"] != "Stand",
                     "fov_deg": float(raw["fov"])},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": "match_end" if done else None},
            "extra": {"match": raw["match"], "downed": p["downed"], "team": TEAM_NAMES.get(p["team"]),
                      "stance": p["stance"], "grounded": p["grounded"], "move_mode": p["move"],
                      "stamina": p["stamina"], "suppression": p["suppression"],
                      "eye_height": p["eye"], "eye_height_now": float(p["eye"]), "reloading": w.get("reloading"), "map": "Harbour Reach"},
        }
        if fix_on(self._fix, "events"):
            obs["extra"]["reload_active"] = None if raw.get("weapon") is None else bool(raw["weapon"].get("reloading"))
        if self.config.get("bugs_obs"):
            obs = self._bugs_obs(raw, obs)
        return obs

    def _bugs_obs(self, raw: dict[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
        """Rollout 2026-11-08, only with config ``bugs_obs``: contract 1.3 keys and the
        private hook variant's observation additions (``ufa_x``) for the bug oracles."""
        x = raw.get("ufa_x") or {}
        sc = x.get("score") or {}
        obs["extra"]["score"] = {"self": sc.get("score"), "kills": sc.get("kills"), "teams": None}
        obs["extra"]["reload_active"] = None if raw.get("weapon") is None else bool(raw["weapon"].get("reloading"))
        obs["extra"]["ufa_x"] = x
        obs["extra"]["hp_raw"] = float(raw["player"]["hp"])
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own WebGL frame, captured from the headless page."""
        if self._cdp is None:
            return False
        try:
            self._cdp.eval("__ufa.render()", timeout=120)
            r = self._cdp.call("Page.captureScreenshot", {"format": "png"}, timeout=60)
            Path(path).write_bytes(base64.b64decode(r["data"]))
            return True
        except Exception:
            return False


ADAPTER_CLASS = IronsightAdapter
