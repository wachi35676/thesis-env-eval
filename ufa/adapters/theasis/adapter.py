"""UFA adapter for Theasis (uid R00162), a Babylon.js 4 first person shooter against 19 monsters.

Tier T1: the shipped webpack bundle is copied to a working directory and patched with three
textual edits (see ``hook/apply_hook.py``): the Engine object is exposed as ``window.__ufaG``, the
page reload at victory is neutralised, and the world setup callback runs once after every asset has
loaded instead of once per asset. ``hook/ufa_init.js`` takes over requestAnimationFrame,
performance.now, Date.now, alert and Math.random; ``hook/ufa_hook.js`` runs control steps and
reads authoritative state from the game's own objects. The adapter serves that copy over a local
HTTP server (``/assets`` read only from the pristine tree), drives headless Microsoft Edge through
the Chrome DevTools Protocol (a small stdlib WebSocket client below) and calls
``window.__ufa.reset/step``.

Stepping is lockstep: each control step runs the game's real render loop 8 times at 1/60 s of
virtual time (133.3 ms). GPU drawing is skipped during steps by setting the camera layerMask to 0
(the game's per frame logic, physics, animation and picking all still run) and is done only for
screenshots.

Frame conversion: Babylon is left handed, y up, and a camera with rotation.y = 0 looks along +z.
canonical (x, y, z) = (x3, z3, y3);  yaw_deg = wrap(90 - deg(rotation.y));  pitch_deg = -deg(rotation.x).
"""
from __future__ import annotations

import base64
import http.server
import json
import math
import os
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, PITCH_DEG, TURN_DEG, make_event, wrap_deg, EVENT_TYPES

from ufa.adapters.theasis.hook import apply_hook
from ufa.adapters.theasis import c14 as _c14

PORT_BLOCK = (41240, 41259)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
FPS = 60.0
STAND_EYE = 2.0
HP_MAX = 20.0
#: Adapter fixes group scale_estimate: the estimate, its source line and its plausibility
#: check live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).
START_CHECK_GRACE_S = 2.0   # wall clock wait for a late level root before a load counts as bad
MAX_RELAUNCHES = 3         # Edge relaunches per reset before reset gives up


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
    """Serves the working copy; /assets/ comes read only from the pristine tree (1.7 GB, not copied)."""

    root: Path | None = None          # bug tools: a private copy to serve instead of WORK_SRC

    def translate_path(self, path: str) -> str:
        p = urllib.parse.unquote(path.split("?")[0]).lstrip("/")
        if p.startswith("assets/"):
            return str(apply_hook.PRISTINE / p)
        return str((self.root or apply_hook.WORK_SRC) / p)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a: Any) -> None:
        pass


class _Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request: Any, client_address: Any) -> None:  # the browser aborts transfers
        pass


def _kind(name: str) -> str:
    n = name.lower()
    for k in ("skull", "skeleton", "zombie", "dragon"):
        if n.startswith(k):
            return k
    return "monster"


# =================================================================== adapter

class TheasisAdapter(Adapter):
    name = "theasis"
    tier = "T1"
    engine = "Babylon.js 4 (browser, headless Edge via CDP)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: _CDP | None = None
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._http_port = 0
        self._nav = 0
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self.edge_pid: int | None = None
        self.edge_launches = 0          # Edge processes started by this adapter object
        self.episodes_in_process = 0    # resets accepted in the current Edge process
        self.resets = 0
        self.recoveries: list[dict[str, Any]] = []
        self.last_reset_check: dict[str, Any] | None = None
        self._load_log: list[dict[str, Any]] = []   # every page load: start check result (diagnosis)
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"max_steps": 0, "width": 1280, "height": 720,
                       "boot_timeout": 180.0, "log_path": None, "src_root": None, "ufa_bugs": [],
                       **(config or {})}
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
        self._manifest = apply_hook.apply()
        # Bug tools (ufa/bugs, rollout 2026-11-08). ``src_root`` serves a private copy of the
        # working copy (its dist/ folder; assets still come read only from the pristine tree)
        # instead of the default working copy, which the bug tools never write. ``ufa_bugs`` is the
        # single guard list, set as window.UFA_BUGS by a CDP script before any page script, and
        # only when non-empty, so a disarmed page is byte for byte the hook-only page.
        root = Path(self.config["src_root"]) if self.config.get("src_root") else apply_hook.WORK_SRC
        if not (root / "dist" / "index.html").exists():
            raise RuntimeError(f"src_root has no dist/index.html: {root}")
        self._bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        handler = type("_RootHandler", (_Handler,), {"root": root})
        lo, hi = PORT_BLOCK
        self._http_port = find_free_port(lo, hi)
        self._httpd = _Server(("127.0.0.1", self._http_port), handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        try:
            self._start_edge()
        except BaseException:
            self.close()
            raise

    def _start_edge(self) -> None:
        """Start one headless Edge with its CDP page session (also used by the relaunch recovery)."""
        lo, hi = PORT_BLOCK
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
                "--disable-sync", "--disable-features=msEdgeSidebarV2,Translate",
                "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--mute-audio",
                "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", f"--window-size={w},{h}", "about:blank"]
        self._procs = ProcessGroup(label=self.name)
        try:
            proc = self._procs.start(argv, log_path=self.config.get("log_path"))
            self.edge_pid = proc.pid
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
            self._cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
            self._cdp.call("Emulation.setDeviceMetricsOverride",
                           {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
            if getattr(self, "_bugs", None):
                self._cdp.call("Page.addScriptToEvaluateOnNewDocument",
                               {"source": "window.UFA_BUGS=Object.freeze(" + json.dumps(self._bugs) + ");"})
        except BaseException:
            self._stop_edge()          # never leave an Edge behind on a failed start
            raise
        self.edge_launches += 1

    def _stop_edge(self) -> None:
        """Close the Edge started by ``_start_edge`` and kill its whole process tree by PID."""
        if self._cdp is not None:
            try:
                self._cdp.call("Browser.close", timeout=5)
            except Exception:
                pass
            self._cdp.close()
            self._cdp = None
        if self._procs is not None:
            time.sleep(0.5)
            self._procs.close()        # taskkill /T /F on the recorded PID
            self._procs = None
        self.edge_pid = None

    def _load(self, seed: int) -> tuple[dict[str, Any], dict[str, Any]]:
        """Navigate to a fresh page, wait for readiness and the settling frames; return raw state and start check."""
        cdp = self._need()
        self._nav += 1
        qs = f"?seed={int(seed) & 0xFFFFFFFF}&n={self._nav}"
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{self._http_port}/dist/index.html{qs}"})
        deadline = time.monotonic() + float(self.config["boot_timeout"])
        while True:
            ok = False
            try:
                ok = cdp.eval(f"location.search==={json.dumps(qs)} && !!(window.__ufa && window.__ufa.ready())",
                              timeout=10)
            except RuntimeError:
                ok = False
            if ok:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("game did not finish loading (window.__ufa.ready() false)")
            time.sleep(0.25)
        # Babylon's animation clock (scene._animationTimeLast) starts on the first frame with no pending
        # asset requests, and the weapon fire lock ends on that clock. Pending loads finish in real time,
        # so reset waits for them to drain (and stay drained) before the settling frames run.
        calm = 0
        while calm < 4:
            calm = calm + 1 if cdp.eval("__ufa.pending()") == 0 else 0
            if time.monotonic() > deadline:
                raise TimeoutError("pending asset requests did not drain")
            time.sleep(0.15)
        # Start check before any frame runs: every enemy and all its ancestors enabled and in the scene graph.
        # A short wall clock grace lets a late loader promise enable the level root; no frame runs meanwhile.
        grace = time.monotonic() + START_CHECK_GRACE_S
        pre = json.loads(cdp.eval("JSON.stringify(__ufa.startCheck())"))
        first = pre
        polls = 0
        while not pre["good"] and time.monotonic() < grace:
            time.sleep(0.25)
            polls += 1
            pre = json.loads(cdp.eval("JSON.stringify(__ufa.startCheck())"))
        raw = json.loads(cdp.eval("JSON.stringify(__ufa.reset())"))
        post = json.loads(cdp.eval("JSON.stringify(__ufa.startCheck())"))
        chk = {"good": bool(pre["good"] and post["good"]), "pre_settle": pre, "post_settle": post,
               "first_poll_good": bool(first["good"]), "grace_polls": polls,
               "first_poll_bad": [b.get("name") for b in first["bad"]],
               "first_poll_roots": first["gltf_roots"]}
        self._load_log.append({"nav": self._nav, "good": chk["good"], "first_poll_good": chk["first_poll_good"],
                               "grace_polls": polls, "first_poll_bad": chk["first_poll_bad"],
                               "roots_first": first["gltf_roots"], "roots_final": pre["gltf_roots"],
                               "console_first": first["console"]})
        return raw, chk

    def reset(self, seed: int) -> dict[str, Any]:
        """Load a page and accept it only when the start check is good.

        Recovery (readiness fix, 2026-11-05): a bad start (an enemy or one of its ancestors disabled,
        disposed or outside the scene graph) is reloaded once in the same Edge; if the reload repeats the
        fault, this Edge is closed and a fresh one launched for the reset. Every recovery is recorded in
        ``extra.reset_check`` of the reset observation and in ``self.recoveries``.
        """
        self._need()
        attempts: list[dict[str, Any]] = []
        faults_here = 0                        # faulty loads in the current Edge process for this reset
        relaunches = 0
        while True:
            raw, chk = self._load(seed)
            if chk["good"]:
                break
            bad = chk["pre_settle"]["bad"] or chk["post_settle"]["bad"]
            entry = {"attempt": len(attempts) + 1, "edge_pid": self.edge_pid,
                     "episodes_in_process_before": self.episodes_in_process,
                     "bad_enemies": [b.get("name") for b in bad],
                     "load_errors": chk["pre_settle"].get("load_errors"),
                     "first_bad_chain": bad[0].get("chain") if bad else None,
                     "gltf_roots": chk["pre_settle"]["gltf_roots"],
                     "console": chk["pre_settle"]["console"], "errors": chk["pre_settle"]["errors"]}
            faults_here += 1
            if faults_here == 1:
                entry["action"] = "reload"
                attempts.append(entry)
                continue
            if relaunches >= MAX_RELAUNCHES:
                entry["action"] = "give_up"
                attempts.append(entry)
                self.recoveries.append({"seed": int(seed), "reset_index": self.resets, "attempts": attempts,
                                        "edge_relaunches": relaunches})
                raise RuntimeError(f"bad start (disabled enemies or failed asset load) persisted after {relaunches} Edge relaunches: "
                                   f"{entry['bad_enemies']}")
            entry["action"] = "relaunch_edge"
            attempts.append(entry)
            self._stop_edge()
            self._start_edge()
            relaunches += 1
            faults_here = 0
            self.episodes_in_process = 0
        self.resets += 1
        info = {"good": True, "recovered": bool(attempts), "faulty_loads": len(attempts),
                "reloads": sum(1 for a in attempts if a["action"] == "reload"),
                "edge_relaunches": relaunches, "attempts": attempts,
                "episodes_in_process_before": self.episodes_in_process, "edge_launches": self.edge_launches,
                "load": self._load_log[-1] if self._load_log else None}
        if attempts:
            self.recoveries.append({"seed": int(seed), "reset_index": self.resets - 1, "attempts": attempts,
                                    "edge_relaunches": relaunches})
        self.episodes_in_process += 1
        self.last_reset_check = info
        self.clock_started = bool(self._need().eval("__ufa.clockStarted()"))
        self._steps = 0
        obs = self._to_canonical(raw)
        obs["extra"]["reset_check"] = info
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cdp = self._need()
        a = {"move": action.move, "dyaw": TURN_DEG[action.turn], "dpitch": PITCH_DEG[action.pitch],
             "fire": action.fire, "next_weapon": action.next_weapon}
        if action.look is not None:
            a["look"] = [float(action.look[0]), float(action.look[1])]
            a["dyaw"] = a["dpitch"] = 0.0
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
        self._stop_edge()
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
            actions=["move", "turn", "pitch", "fire", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units",
            units_per_m=None,
            fov_deg=True, los=True,
            eye_height=STAND_EYE, look=True, target_height=0.0,
            aspect=float(self.config.get("width", 1280)) / float(self.config.get("height", 720)),
            notes=("Browser game in headless Edge, patched bundle plus a JS hook. No jump, crouch, reload "
                   "or use action exists (pickups are collected by walking within 4 units). Move is W/S/A/D "
                   "key events with the game's own camera inertia; turn and pitch set camera.rotation. "
                   "19 monsters (5 skulls that shoot, 5 skeletons, 5 zombies and 4 dragons that melee) are "
                   "listed every step with the game's own occlusion test. Health never ends the game, so "
                   "the adapter ends the episode at health <= 0. Every reset reloads the page."))
        caps["fire_release"] = True    # the game fires from pointer-down only, once per press, every weapon
        caps = apply_scale_estimate(mark_caps(caps, self._fix), "theasis", self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _need(self) -> _CDP:
        if self._cdp is None:
            raise RuntimeError("adapter not launched")
        return self._cdp

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        fr = int(raw["frame"])
        p = raw["player"]
        x3, y3, z3 = p["pos"]
        vx, vy, vz = raw["vel"]
        eye = float(raw["eye"])
        cw = int(p["cw"])
        health = float(p["health"])
        actors = []
        for e in raw["actors"]:
            ex, ey, ez = e["pos"]
            actors.append({"id": e["name"], "kind": "enemy_ai", "team": "monsters",
                           "pos": [float(ex), float(ez), float(ey)], "hp": float(max(0.0, e["hp"])),
                           "alive": not e["destroyed"], "hostile": True, "los": e["los"],
                           "name": e["name"], "monster": _kind(e["name"]),
                           "half_height": float(e["half_h"])})
        events = []
        for ev in raw["events"]:
            if ev["type"] not in EVENT_TYPES:
                continue
            events.append(make_event(ev["type"], int(ev["frame"]), ev.get("source"), ev.get("target"),
                                     None if ev.get("amount") is None else float(ev["amount"]),
                                     ev.get("detail")))
        all_dead = all(not a["alive"] for a in actors)
        done, reason = False, None
        if health <= 0:
            done, reason = True, "death"
        elif all_dead or raw.get("won"):
            done, reason = True, "victory"
        if done:
            events.append(make_event("round_end", fr, None, None, None, reason))
        return {
            "tick": fr, "game_time_s": int(raw.get("eframe", fr)) / FPS,
            "self": {"pos": [float(x3), float(z3), float(y3) - eye],
                     "yaw_deg": wrap_deg(90.0 - math.degrees(p["rot"][1])),
                     "pitch_deg": -math.degrees(p["rot"][0]),
                     "vel": [float(vx), float(vz), float(vy)],
                     "hp": float(max(0.0, health)), "hp_max": HP_MAX, "armor": None,
                     "weapon": raw["wnames"][cw], "ammo_mag": int(raw["ammo"][cw]),
                     "ammo_reserve": None, "alive": health > 0,
                     "crouched": False, "fov_deg": math.degrees(float(p["fov"]))},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"eye_height_now": eye, "energy": float(p["energy"]),
                      "ammo_all": [int(v) for v in raw["ammo"]], "weapon_index": cw,
                      "pickups_left": int(raw["pick_left"]), "gate_open": bool(raw["gateOpen"]),
                      "enemies_left": sum(1 for a in actors if a["alive"]),
                      "health_raw": health, "page_errors": raw.get("errors") or []},
        }

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own WebGL frame (plus its HUD), captured from the headless page."""
        if self._cdp is None:
            return False
        try:
            self._cdp.eval("__ufa.render()")
            time.sleep(0.3)
            self._cdp.eval("__ufa.render()")
            r = self._cdp.call("Page.captureScreenshot", {"format": "png"})
            Path(path).write_bytes(base64.b64decode(r["data"]))
            return True
        except Exception:
            return False


ADAPTER_CLASS = TheasisAdapter
