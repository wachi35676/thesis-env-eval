"""UFA adapter for Turf War: Taipei (uid R48980), a three.js round-based team FPS.

Tier T1: ``hook/ufa_hook.js`` is injected into the page with
Page.addScriptToEvaluateOnNewDocument. The game is built from a WORKING COPY
(one dev-handle patch in src/main.ts, see hook/apply_hook.py), served over a
local HTTP server and driven in headless Microsoft Edge through the Chrome
DevTools Protocol (a small stdlib WebSocket client below).

The game is started in its own ``?bench`` dev mode, which runs a solo Elimination
match against bots and SKIPS the Terms and Privacy clickwrap. The Play button
(which calls acceptTerms) is never clicked. ``?capture`` stops the game's own
requestAnimationFrame loop, and the hook steps the real ``Game.frame`` four times
at dt = 1/30 per control step (the simulation's TICK_RATE is 30, so each frame is
one tick and a control step is 133.3 ms of game time): lockstep, faster than real
time, no GPU submission during steps.

Frame conversion (three.js is y-up, the camera looks down -z at yaw 0):
  canonical (x, y, z) = (x3, -z3, y3);  yaw_deg = wrap(90 + deg(yaw)).

Every ``reset(seed)`` reloads the page with ``?seed=N`` (Math.random is seeded at
document start), waits for the solo match to deploy, and advances the game's own
warm-up and buy freeze to the first live round.
"""
from __future__ import annotations

import base64
import functools
import http.server
import json
import math
import os
import shutil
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

from ufa.adapters.turf_war_taipei.hook import apply_hook
from ufa.adapters.turf_war_taipei import c14 as _c14

HERE = Path(__file__).resolve().parent
PORT_BLOCK = (41280, 41299)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
TICKS_PER_S = 30.0
HP_MAX = 100.0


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



def _fix_friendly(e: dict[str, Any]) -> dict[str, Any]:
    """Adapter fix group ``events`` (coach review 2026-11-14, I7). The hook marks the agent's own
    hits and kills on a team mate with source ``friendly`` (and ``detail.friendly_fire`` or
    ``detail.team_kill``), while the meter and the training reward read ``detail.friendly`` on a
    kill whose source is ``self``. A team kill is restated as source ``self`` with
    ``detail.friendly`` True, so it is counted as a friendly kill and never as a kill. Hits and
    damage keep their source (the meter's own hit and damage counts stay unchanged) and gain
    ``detail.friendly``. Damage taken from a team mate is not touched."""
    d = e.get("detail")
    if e.get("source") != "friendly" or e.get("type") not in ("kill", "hit", "damage_dealt") \
            or not isinstance(d, dict):
        return e
    out = {**e, "detail": {**d, "friendly": True}}
    if out["type"] == "kill":
        out["source"] = "self"
    return out


# =================================================================== adapter

class TurfWarTaipeiAdapter(Adapter):
    name = "turf_war_taipei"
    tier = "T1"
    engine = "three.js (browser, headless Edge via CDP, shared TypeScript match simulation)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: _CDP | None = None
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._http_port = 0
        self._nav = 0
        self._steps = 0
        self._profile: Path | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"max_steps": 0, "width": 1280, "height": 720, "boot_timeout": 240.0, "deploy_attempts": 4,
                       "size": "squad", "map": None, "log_path": None, "src_root": None, "hook_path": None,
                       "ufa_bugs": [], "ammo_source": "client", **(config or {})}
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
        apply_hook.apply()
        # Bug tools (ufa/bugs, rollout 2026-11-08). ``src_root`` serves a private built copy (its
        # dist-ufa folder or the folder itself) instead of the default working copy, which the bug
        # tools never write. ``hook_path`` injects a private copy of the hook (observation-only
        # additions) instead of hook/ufa_hook.js. ``ufa_bugs`` is the single guard list, set as
        # globalThis.UFA_BUGS by a CDP script before any page script, and only when non-empty, so
        # a disarmed page is the hook-only page byte for byte. ``ammo_source`` "server" reports the
        # agent's magazine, reserve and reload from the host's own soldier record (the private hook
        # supplies it) instead of the client prediction.
        root = Path(self.config["src_root"]) if self.config.get("src_root") else apply_hook.DIST
        if (root / "dist-ufa" / "index.html").exists():
            root = root / "dist-ufa"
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
        self._profile = apply_hook.WORK / f"profile-{cdp_port}"
        self._profile.mkdir(parents=True, exist_ok=True)
        w, h = int(self.config["width"]), int(self.config["height"])
        argv = [edge, "--headless=new", f"--remote-debugging-port={cdp_port}",
                "--remote-debugging-address=127.0.0.1", f"--user-data-dir={self._profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-sync", "--disable-features=msEdgeSidebarV2,Translate",
                "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--mute-audio",
                "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", f"--window-size={w},{h}", "about:blank"]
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
        self._cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        self._cdp.call("Emulation.setDeviceMetricsOverride",
                       {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
        hp = Path(self.config["hook_path"]) if self.config.get("hook_path") else HERE / "hook" / "ufa_hook.js"
        if self._bugs:
            self._cdp.call("Page.addScriptToEvaluateOnNewDocument",
                           {"source": "globalThis.UFA_BUGS=Object.freeze(" + json.dumps(self._bugs) + ");"})
        hook = hp.read_text(encoding="utf-8")
        self._cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": hook})

    def reset(self, seed: int) -> dict[str, Any]:
        cdp = self._need()
        self._nav += 1
        # ?bench is the game's own dev mode: solo Elimination, no clickwrap. The Play button is never used.
        qs = f"?bench&capture&ufa&seed={int(seed) & 0xFFFFFFFF}&size={self.config['size']}&n={self._nav}"
        if self.config.get("diag_clear_alive"):
            qs += "&diag_clear_alive"  # opt-in diagnostic, not shipped behaviour
        if self.config.get("map"):
            qs += f"&map={self.config['map']}"
        # The page occasionally fails to deploy (about 1 launch in 6 on a loaded machine: the match never
        # reaches a playable state). A fresh navigation recovers it, so retry a few times before giving up.
        attempts = int(self.config.get("deploy_attempts", 4))
        per_try = float(self.config["boot_timeout"]) / attempts
        diag = None
        for attempt in range(attempts):
            qs_try = qs + (f"&try={attempt}" if attempt else "")
            cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{self._http_port}/{qs_try}"})
            deadline = time.monotonic() + per_try
            ok = False
            while time.monotonic() < deadline:
                try:
                    ok = cdp.eval(f"location.search==={json.dumps(qs_try)} && !!window.__ufa && __ufa.ready()", timeout=10)
                except RuntimeError:
                    ok = False
                if ok:
                    break
                time.sleep(0.3)
            if ok:
                break
            try:
                diag = cdp.eval("JSON.stringify({s:location.search,lb:!!window.__lb,g:!!(window.__lb&&window.__lb.game),"
                                "txt:document.body.innerText.slice(0,200)})", timeout=10)
            except Exception as exc:  # noqa: BLE001
                diag = f"diag failed: {exc}"
        else:
            raise TimeoutError(f"game did not deploy after {attempts} attempts (last page state: {diag})")
        raw = json.loads(cdp.eval("JSON.stringify(__ufa.reset())", timeout=120))
        self._steps = 0
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cdp = self._need()
        if action.look is not None:         # continuous look: turn and pitch are 0; hook spreads it over 4 frames
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN_DEG[action.turn], PITCH_DEG[action.pitch]
        a = {"move": action.move, "dyaw": dyaw, "dpitch": dpitch,
             "fire": action.fire, "jump": action.jump, "crouch": action.crouch,
             "reload": action.reload, "use": action.use, "next_weapon": action.next_weapon}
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
        if self._profile is not None:
            shutil.rmtree(self._profile, ignore_errors=True)
            self._profile = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.crouched": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative", "events": "derived",
                 "extra.score": "authoritative", "extra.phase": "authoritative",
                 "extra.reload_active": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=1.62, look=True, target_height=1.2, aspect=float(self.config.get("width", 1280)) / float(self.config.get("height", 720)),
            notes=("Browser game in headless Edge, hook injected at document start, started through the game's "
                   "own ?bench dev mode (no Terms clickwrap, Play never clicked). One episode is one live round of "
                   "solo Elimination against bots on both teams; it ends on the agent's death, the round's end, or "
                   "max_steps. Events are derived from the host's MatchEvent stream, with friendly fire, self "
                   "damage and hazards marked in detail. Eye height is reported live in extra.eye_height_now. "
                   "Aim down sights is not an action. All other soldiers are listed every step (los marks the "
                   "visible ones)."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _need(self) -> _CDP:
        if self._cdp is None:
            raise RuntimeError("adapter not launched")
        return self._cdp

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        fr = int(raw["frame"])
        p, me, st = raw["player"], raw["me"], raw["st"]
        x3, y3, z3 = p["pos"]
        vx, vy, vz = p["vel"]
        my_team = me["team"]
        actors = []
        for o in raw["actors"]:
            ox, oy, oz = o["pos"]
            actors.append({"id": o["id"], "kind": "bot" if o["bot"] else "player", "team": f"t{o['team']}",
                           "pos": [float(ox), float(-oz), float(oy)], "hp": float(max(0.0, o["hp"])),
                           "alive": bool(o["alive"]), "hostile": o["team"] != my_team, "los": o["los"],
                           "name": o["name"], "weapon": o["weapon"], "yaw_deg": wrap_deg(90.0 + math.degrees(o["yaw"]))})
        events = []
        for ev in raw["events"]:
            if ev["type"] not in EVENT_TYPES:
                continue
            events.append(make_event(ev["type"], fr, ev.get("source"), ev.get("target"),
                                     None if ev.get("amount") is None else float(ev["amount"]), ev.get("detail")))
        if fix_on(self._fix, "events"):
            events = [_fix_friendly(e) for e in events]
        srv = raw.get("srv") if isinstance(raw.get("srv"), dict) else None
        if self.config.get("ammo_source") == "server" and srv is not None:
            mag, res, reloading = srv["ammo"], srv["reserve"], bool(srv["reloadLeft"] > 0)
        else:
            mag, res, reloading = raw["ammo"], raw["reserve"], bool(raw["reloading"])
        done, reason = False, None
        if not me["alive"]:
            done, reason = True, "death"
        elif st["roundPhase"] == "over":
            done, reason = True, "round_end"
        elif st["phase"] == "ended":
            done, reason = True, "match_end"
        return {
            "tick": fr, "game_time_s": float(raw["time"]),
            "self": {"pos": [float(x3), float(-z3), float(y3)],
                     "yaw_deg": wrap_deg(90.0 + math.degrees(p["yaw"])),
                     "pitch_deg": math.degrees(p["pitch"]),
                     "vel": [float(vx), float(-vz), float(vy)],
                     "hp": float(max(0.0, me["hp"])), "hp_max": HP_MAX, "armor": None,
                     "weapon": raw["weapon"], "ammo_mag": int(mag), "ammo_reserve": int(res),
                     "alive": bool(me["alive"]),
                     "crouched": bool(p["crouch"] > 0.5), "fov_deg": float(raw["fov"])},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"eye_height_now": float(p["eye"]), "team": f"t{my_team}", "map": st["map"], "mode": st["mode"],
                      "round": st["round"], "round_phase": st["roundPhase"], "match_phase": st["phase"],
                      # contract 1.3 (rollout 2026-11-08): phase is the host's round phase and round number,
                      # score the host's own soldier score and kill counters, reload_active the reload state.
                      "phase": {"name": st["roundPhase"], "index": int(st["round"])},
                      "score": {"self": None if srv is None else srv["score"], "kills": int(me["kills"]),
                                "teams": None},
                      "reload_active": reloading,
                      "scores": st["scores"], "round_time_left_s": float(max(0.0, st["phaseLeft"])),
                      "money": me["money"], "kills": raw["stats"]["kills"], "headshots": raw["stats"]["headshots"],
                      "shots": raw["stats"]["shots"], "hits": raw["stats"]["hits"],
                      "damage_dealt": raw["stats"]["dmg"], "reloading": raw["reloading"],
                      "ads": float(p["ads"]), "on_ground": p["grounded"], "sprint": p["sprint"],
                      "slot": raw["slot"], "melee": raw["melee"], "fire_needs_release": not raw["auto"],
                      **({"srv": srv} if srv is not None else {}),
                      # rollout 2026-11-08: the host's own fire gate for the agent (sim.ts fireShot
                      # line 254: no shot while reloadLeft or switchLeft exceed 0.12 s) and a
                      # semi-automatic weapon needing a fresh press. Null without the private hook.
                      "fire_ready": (None if srv is None else bool(srv["reloadLeft"] <= 0.12
                                     and srv["switchLeft"] <= 0.12 and raw["auto"]))},
        }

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


ADAPTER_CLASS = TurfWarTaipeiAdapter
