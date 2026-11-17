"""UFA adapter for Ashworth Station (uid R41865), a three.js zombie-wave FPS.

Tier T1: an in-engine JS hook (``hook/ufa_hook.js``) is inserted into a working
copy of the game's single ``index.html`` and shares the game's own scope. The
adapter serves that copy over a local HTTP server, drives headless Microsoft
Edge through the Chrome DevTools Protocol (a small stdlib WebSocket client
below, no third-party packages), and calls ``window.__ufa.reset/step``.

Stepping is lockstep: the init script takes over ``requestAnimationFrame`` and
each control step runs the game's real ``frame()`` 8 times at 1/60 s, which is
exactly 133.3 ms of game time. GPU submission is skipped during steps (the scene
graph matrices are still updated, so the game's raycasts are unchanged) and done
only for screenshots.

Every ``reset(seed)`` reloads the page with ``?seed=N``; Math.random is seeded
before the game boots, so procedural textures, spawns and AI are reproducible.

Frame conversion (three.js is y-up, camera looks down -z at yaw 0):
  canonical (x, y, z) = (x3, -z3, y3);  yaw_deg = wrap(90 + deg(player.yaw)).
"""
from __future__ import annotations

import base64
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

from ufa.adapter_fixes import enabled_groups, fix_on, item_row, mark_caps
from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, PITCH_DEG, TURN_DEG, make_event, wrap_deg, EVENT_TYPES

from ufa.adapters.ashworth_station.hook import apply_hook
from ufa.adapters.ashworth_station import c14 as _c14

PORT_BLOCK = (40060, 40079)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
FPS = 60.0
EYE = 1.68
# Torso mesh centre of the commonest opponent (walker): model y 1.55 times scale 0.92 (index.html 2464, 2511).
TARGET_HEIGHT = 1.43
#: Adapter fix ``items`` (2026-11-14): the game's own floor pickup flags as plain words.
#: ``med`` is a medkit (+35 health, index.html dropMed and updatePickups), anything else an
#: ammunition box (dropAmmo). The coach's health words do not match ``med``.
PICKUP_KIND = {"med": "medkit", "ammo": "ammo"}


def pickup_items(pickups: Any) -> list[dict[str, Any]]:
    """``extra.items`` rows from the hook's ``pickups`` list (already in the contract frame).

    The game keeps no id per pickup. A dropped box never moves on the ground (updatePickups
    changes only its height, a bob of 0.045 m, and its spin), so the id is the kind plus the
    ground position to the centimetre, with ``#n`` added when two boxes share a spot. Every
    listed box can be collected (the game removes a box when taken or after 34 s)."""
    rows: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for q in pickups or []:
        game_kind = str(q.get("kind"))
        x, y, z = (float(v) for v in q["pos"])
        rid = f"{game_kind}@{x:.2f},{y:.2f}"
        n = seen.get(rid, 0)
        seen[rid] = n + 1
        if n:
            rid = f"{rid}#{n}"
        rows.append(item_row(rid, PICKUP_KIND.get(game_kind, game_kind), (x, y, z), True,
                             game_kind=game_kind))
    return rows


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
            if op == 0x9:                       # ping -> pong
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

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0].endswith("sw.js"):
            self.send_error(404)            # no service worker: every load comes from the copy
            return
        super().do_GET()

    def log_message(self, *a: Any) -> None:
        pass


# =================================================================== adapter

class AshworthStationAdapter(Adapter):
    name = "ashworth_station"
    tier = "T1"
    engine = "three.js (browser, headless Edge via CDP)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: _CDP | None = None
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._http_port = 0
        self._nav = 0
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"casual": False, "max_steps": 0, "width": 1280, "height": 720,
                       "boot_timeout": 120.0, "log_path": None, "src_root": None, "ufa_bugs": [],
                       **(config or {})}
        # Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
        self._fix = enabled_groups(config)
        self._manifest = apply_hook.apply()
        # Bug tools (ufa/bugs, rollout 2026-11-08). ``src_root`` serves a private copy of the
        # game (hook-only, patched or sabotage) instead of the default working copy, which is
        # never written by the bug tools. ``ufa_bugs`` is the single guard list. When it is
        # non-empty it is set as window.UFA_BUGS by a CDP script that runs before any page
        # script on every load. When it is empty nothing is injected, so the served page is
        # byte for byte the one the hook-only build serves.
        root = Path(self.config["src_root"]) if self.config.get("src_root") else apply_hook.WORK_SRC
        if not (root / "index.html").exists():
            raise RuntimeError(f"src_root has no index.html: {root}")
        self._bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        lo, hi = PORT_BLOCK
        self._http_port = find_free_port(lo, hi)
        handler = functools.partial(_Handler, directory=str(root))
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self._http_port), handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        cdp_port = find_free_port(self._http_port + 1, hi)
        edge = next((p for p in EDGE_CANDIDATES if Path(p).exists()), None)
        if edge is None:
            raise RuntimeError("msedge.exe not found")
        profile = apply_hook.WORK / f"profile-{cdp_port}-{os.getpid()}-{int(time.time()*1000) % 10**9}"   # unique per launch: a reused profile makes Edge hand off to the old instance and exit 0
        profile.mkdir(parents=True, exist_ok=True)
        w, h = int(self.config["width"]), int(self.config["height"])
        argv = [edge, "--headless=new", f"--remote-debugging-port={cdp_port}",
                "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-sync", "--disable-features=msEdgeSidebarV2,Translate",
                "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--mute-audio",
                "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", f"--window-size={w},{h}", "about:blank"]
        self._profile = profile
        self._procs = ProcessGroup(label=self.name)
        proc = self._procs.start(argv, log_path=self.config.get("log_path"))
        deadline = time.monotonic() + 30
        page_ws = None
        while time.monotonic() < deadline and page_ws is None:
            if proc.poll() not in (None, 0):      # rc 0 is Edge's launcher stub handing off; the browser keeps running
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
        self._cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        self._cdp.call("Emulation.setDeviceMetricsOverride",
                       {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
        if self._bugs:
            self._cdp.call("Page.addScriptToEvaluateOnNewDocument",
                           {"source": "window.UFA_BUGS=Object.freeze(" + json.dumps(self._bugs) + ");"})

    def reset(self, seed: int) -> dict[str, Any]:
        cdp = self._need()
        self._nav += 1
        qs = f"?seed={int(seed) & 0xFFFFFFFF}&n={self._nav}"
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{self._http_port}/index.html{qs}"})
        deadline = time.monotonic() + float(self.config["boot_timeout"])
        while True:
            ok = False
            try:
                ok = cdp.eval(f"location.search==={json.dumps(qs)} && !!window.__ufa", timeout=10)
            except RuntimeError:
                ok = False
            if ok:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("game did not boot (window.__ufa missing)")
            time.sleep(0.2)
        raw = json.loads(cdp.eval(f"JSON.stringify(__ufa.reset({json.dumps({'casual': bool(self.config['casual'])})}))"))
        self._steps = 0
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cdp = self._need()
        if action.look is not None:         # contract 1.1: continuous look, applied by the hook as a per-tick rate
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN_DEG[action.turn], PITCH_DEG[action.pitch]
        a = {"move": action.move, "dyaw": dyaw, "dpitch": dpitch,
             "fire": action.fire, "jump": action.jump, "reload": action.reload,
             "next_weapon": action.next_weapon}
        raw = json.loads(cdp.eval(f"JSON.stringify(__ufa.step({json.dumps(a)}))"))
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "time_limit"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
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
        self._kill_profile()
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None

    def _kill_profile(self) -> None:
        """Kill only the Edge processes launched with this adapter's own unique profile dir."""
        prof = getattr(self, "_profile", None)
        if prof is None:
            return
        import subprocess
        needle = str(prof).replace("'", "''")
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
              f"? {{ $_.CommandLine -like '*{needle}*' }} | % {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=60, capture_output=True)
        except Exception:
            pass
        self._profile = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "reload", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative",
                 "extra.score": "authoritative", "extra.reload_active": "authoritative",
                 "extra.phase": "authoritative",
                 **({"extra.items": "authoritative"} if fix_on(self._fix, "items") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=EYE, look=True, target_height=TARGET_HEIGHT, aspect=float(self.config.get("width", 1280)) / float(self.config.get("height", 720)),
            notes=("Browser game in headless Edge, hook in the game's scope. No crouch and no use "
                   "action exist in the game. Single player against zombie waves; the episode ends "
                   "on death (gameOver) or victory after wave 15. Every reset reloads the page."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _need(self) -> _CDP:
        if self._cdp is None:
            raise RuntimeError("adapter not launched")
        return self._cdp

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        fr = int(raw["frame"])
        p = raw["player"]
        x3, _y3, z3 = p["pos"]
        vx, vy, vz = p["vel"]
        gs = raw["gameState"]
        alive = gs != "over"
        actors = []
        for e in raw["enemies"]:
            ex, ey, ez = e["pos"]
            actors.append({"id": e["id"], "kind": "enemy_ai", "team": "zombies",
                           "pos": [float(ex), float(-ez), float(ey)], "hp": float(max(0.0, e["hp"])),
                           "alive": not e["dead"], "hostile": True, "los": e["los"],
                           "type": e["type"], "hp_max": e["max"],
                           "yaw_deg": wrap_deg(90.0 + math.degrees(e["yaw"]))})
            if e.get("aimh") is not None:      # crawlers lie prone: aim at their torso hit sphere, not the walker torso
                actors[-1]["aim_height"] = float(e["aimh"])
        events = []
        for ev in raw["events"]:
            if ev["type"] not in EVENT_TYPES:
                continue
            events.append(make_event(ev["type"], int(ev["frame"]), ev.get("source"), ev.get("target"),
                                     None if ev.get("amount") is None else float(ev["amount"]),
                                     ev.get("detail")))
            if ev["type"] == "round_end" and isinstance(ev.get("detail"), dict) and "wave" in ev["detail"]:
                # Derived (rollout 2026-11-08): the hook emits round_end when the game's own wave
                # state goes from fighting to intermission, which needs every zombie of the wave
                # dead. Only the agent's fire() can kill a zombie in this game (damageEnemy and
                # killEnemy have no other caller), so the clear is the agent's own objective step.
                events.append(make_event("objective", int(ev["frame"]), "self", None, None,
                                         {"kind": "wave_cleared", "wave": ev["detail"]["wave"]}))
        done = gs in ("over", "won")
        reason = {"over": "death", "won": "victory"}.get(gs)
        obs = {
            "tick": fr, "game_time_s": float(raw["gameT"]),
            "self": {"pos": [float(x3), float(-z3), float(p["y"])],
                     "yaw_deg": wrap_deg(90.0 + math.degrees(p["yaw"])),
                     "pitch_deg": math.degrees(p["pitch"]),
                     "vel": [float(vx), float(-vz), float(vy)],
                     "hp": float(max(0.0, p["hp"])), "hp_max": 100.0, "armor": None,
                     "weapon": raw["weapon"], "ammo_mag": int(raw["ammo"]),
                     "ammo_reserve": int(raw["reserve"]), "alive": alive, "crouched": None,
                     "fov_deg": float(p["fov"])},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"game_state": gs, "wave": raw["wave"],
                      # contract 1.3 (rollout 2026-11-08): score is the game's own `score`
                      # (index.html 2916, raised only in killEnemy), kills its stats.kills.
                      "score": {"self": raw["score"], "kills": int(raw["kills"]), "teams": None},
                      "score_value": raw["score"],
                      "reload_active": bool(raw["reloading"]),
                      "phase": {"name": raw["wave"]["state"], "index": int(raw["wave"]["num"])},
                      "kills": raw["kills"], "shots": raw["shots"], "hits": raw["hits"],
                      "train": raw["train"], "reloading": raw["reloading"],
                      "on_ground": p["onGround"], "casual": raw["casual"],
                      "pickups": [{"kind": q["kind"], "pos": [q["pos"][0], -q["pos"][2], q["pos"][1]]}
                                  for q in raw["pickups"]],
                      "eye_height_now": float(p["eye"]), "fire_needs_release": bool(raw.get("fireNeedsRelease")), "suspends": raw["suspends"], "waves_cleared": raw["waveCleared"]},
        }
        if fix_on(self._fix, "items"):
            obs["extra"]["items"] = pickup_items(obs["extra"]["pickups"])
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own WebGL frame (plus its HTML HUD), captured from the headless page."""
        if self._cdp is None:
            return False
        try:
            self._cdp.eval("__ufa.render()")
            r = self._cdp.call("Page.captureScreenshot", {"format": "png"})
            Path(path).write_bytes(base64.b64decode(r["data"]))
            return True
        except Exception:
            return False


ADAPTER_CLASS = AshworthStationAdapter
