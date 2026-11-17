"""UFA adapter for Astra Floor (uid R15350), a three.js zombie-wave FPS in a React app.

Tier T1. The game runs in headless Microsoft Edge from the WORKING COPY's own
vinext (Vite) dev server, inside this game's port block. The adapter drives the
page through the Chrome DevTools Protocol (stdlib WebSocket client, copied from
the ashworth_station sibling) and injects ``hook/ufa_hook.js`` before any page
script with Page.addScriptToEvaluateOnNewDocument. The only change to game
files is one guarded line in ``app/page.tsx`` (publishes the Game instance as
``window.__UFA_GAME__`` only when the hook set ``window.__UFA_HOOK__``) and one
guarded build-tool line in ``vite.config.ts``; see ``hook/apply_hook.py``.

Stepping is lockstep: the hook owns requestAnimationFrame, and each control
step runs the game's real ``frame()`` 8 times at 1/60 s (133.3 ms of game time).
GPU submission is skipped during steps and done only for screenshots.

Every ``reset(seed)`` reloads the page with ``?seed=N``; Math.random is seeded
before the game boots. The episode is the game's normal mode, from wave 1, with
the between-wave shop skipped unless ``config["buy"]`` lists items to buy.

Frame conversion (three.js is y-up, camera looks down -z at yaw 0):
  canonical (x, y, z) = (x3, -z3, y3);  yaw_deg = wrap(90 + deg(game.yaw)).
self.pos is at the feet (the eye is 1.7 m above it). Units are metres (arena 60 x 60).
"""
from __future__ import annotations

import base64
import ctypes
import json
import math
import os
import socket
import struct
import time
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, PITCH_DEG, TURN_DEG, make_event, wrap_deg, EVENT_TYPES

from ufa.adapters.astra_floor.hook import apply_hook
from ufa.adapters.astra_floor import c14 as _c14

HERE = Path(__file__).resolve().parent
HOOK_JS = HERE / "hook" / "ufa_hook.js"
WORK = Path(r"D:\fps-slr\adapters\work\R15350")
WORK_SRC = WORK / "src"
PORT_BLOCK = (40100, 40119)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
NODE_CANDIDATES = [r"C:\Program Files\nodejs\node.exe"]
FPS = 60.0
EYE = 1.7
TARGET_H = 1.2   # torso centre above an enemy pos (feet): torso joint 0.93 m (0.84 at scale 0.9) plus about 0.3 m of torso mesh
#: Handicap fix of 2026-11-15 (student decision, question 3 of
#: STUDENT-QUESTIONS-PLAIN-2026-11-14.md, option B). OFF by default. With the launch config key
#: ``shop_ammo`` set to True, the game's own shop item "ammo" ("Ammo Resupply", lib/game.ts
#: buy(), 100 credits, refused by the game when the ammunition is already full or the credits
#: are short) is bought at every between-wave shop, through the same ``config["buy"]`` path the
#: hook already has. Nothing else changes. With the key absent or False the adapter is the
#: Round 0 and Round 1 adapter byte for byte: same reset options, same capabilities.
SHOP_AMMO_KEY = "shop_ammo"
SHOP_AMMO_ITEM = "ammo"
HANDICAP_FIXES_VERSION = "handicap-fixes-2026-11-15"


def shop_ammo_on(config: Mapping[str, Any] | None) -> bool:
    """True when the launch config switches the shop ammunition fix on. Only a bool is accepted."""
    v = (config or {}).get(SHOP_AMMO_KEY, False)
    if not isinstance(v, bool):
        raise ValueError(f"{SHOP_AMMO_KEY} must be True or False, got {v!r}")
    return v


def shop_buy_list(config: Mapping[str, Any] | None) -> list[str]:
    """The list of shop items the hook buys at each wave break, in order.

    Off: exactly ``config["buy"]`` (default empty), as before. On: the ammunition refill is put
    first, unless the caller's own list already names it, so it is never bought twice per shop
    (the game would refuse the second one anyway, the ammunition being full).
    """
    buy = [str(b) for b in ((config or {}).get("buy") or [])]
    if shop_ammo_on(config) and SHOP_AMMO_ITEM not in buy:
        buy.insert(0, SHOP_AMMO_ITEM)
    return buy


ENEMY_NAMES = ["Clot", "Gorefast", "Scrake", "Freshpound", "Bloat", "Crawler", "Husk",
               "Hans Volter", "Siren"]


def free_mem_gb() -> float:
    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MS()
    m.dwLength = ctypes.sizeof(MS)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullAvailPhys / 2**30


def memory_guard(max_wait_s: float = 600.0) -> float:
    """Brief rule: wait while < 6 GB free, never start below 4 GB."""
    t0 = time.monotonic()
    while True:
        gb = free_mem_gb()
        if gb >= 6.0:
            return gb
        if time.monotonic() - t0 > max_wait_s:
            if gb >= 4.0:
                return gb
            raise RuntimeError(f"memory guard: only {gb:.1f} GB free")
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


# =================================================================== adapter

class AstraFloorAdapter(Adapter):
    name = "astra_floor"
    tier = "T1"
    engine = "three.js in React (vinext dev server, headless Edge via CDP)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: _CDP | None = None
        self._http_port = 0
        self._nav = 0
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self._tick0 = 0
        self._clock0 = 0.0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()
        self._shop_ammo = False

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"difficulty": "normal", "buy": [], "max_steps": 0, "width": 960, "height": 540,
                       "boot_timeout": 240.0, "gl": "swiftshader", "log_dir": str(WORK / "logs"),
                       "src_root": None, "ufa_bugs": [], "port_block": None, "bug_obs": False,
                       **(config or {})}
        # Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default. ``events``
        # publishes extra.reload_active from the hook's ``reloading`` on every step, as
        # ``bug_obs`` already does, so the default observation carries it too.
        self._fix = enabled_groups(config)
        # Handicap fix of 2026-11-15, key ``shop_ammo`` (see SHOP_AMMO_KEY). Validated here so a
        # bad value fails at launch, before any game process starts.
        self._shop_ammo = shop_ammo_on(self.config)
        # Bug tools (ufa/bugs, rollout 2026-11-08). All four keys default to the shipped behaviour:
        # ``src_root`` serves another copy of the game tree (the patched or sabotage copy) with the
        # game's own dev server; ``ufa_bugs`` is the single guard list, delivered as the page URL
        # parameter ``ufa_bugs`` that the GUARD support block reads once per page load (empty: the
        # URL is unchanged); ``port_block`` moves the ports; ``bug_obs`` adds extra.reload_active
        # (the hook's own ``reloading`` flag) for the shared AMM gate.
        src_root = Path(self.config["src_root"]) if self.config.get("src_root") else WORK_SRC
        self._bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        rc = apply_hook.run("apply", WORK_SRC)
        if rc != 0:
            raise RuntimeError("could not apply the guarded hook to the working copy")
        self._mem_at_launch = memory_guard()
        log_dir = Path(self.config["log_dir"])
        log_dir.mkdir(parents=True, exist_ok=True)
        lo, hi = tuple(self.config.get("port_block") or PORT_BLOCK)
        self._procs = ProcessGroup(label=self.name)
        # 1. the game's own dev server (vinext on Vite), inside the port block
        self._http_port = find_free_port(lo, hi)
        node = next((p for p in NODE_CANDIDATES if Path(p).exists()), "node")
        cli = src_root / "node_modules" / "vinext" / "dist" / "cli.js"
        srv = self._procs.start([node, str(cli), "dev", "--port", str(self._http_port),
                                 "--hostname", "127.0.0.1"],
                                cwd=src_root, env={"UFA_INSPECTOR_PORT": "0", "BROWSER": "none",
                                                   "WRANGLER_SEND_METRICS": "false"},
                                log_path=log_dir / f"vinext-{self._http_port}.log")
        deadline = time.monotonic() + 180
        while True:
            if srv.poll() is not None:
                raise RuntimeError(f"vinext dev server exited early with {srv.returncode}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self._http_port}/", timeout=60) as r:
                    if r.status == 200:
                        break
            except Exception:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError("vinext dev server did not answer")
            time.sleep(1.0)
        # 2. headless Edge with a private profile, CDP inside the port block
        cdp_port = find_free_port(self._http_port + 1, hi)
        edge = next((p for p in EDGE_CANDIDATES if Path(p).exists()), None)
        if edge is None:
            raise RuntimeError("msedge.exe not found")
        profile = WORK / f"profile-{cdp_port}"
        profile.mkdir(parents=True, exist_ok=True)
        w, h = int(self.config["width"]), int(self.config["height"])
        gl = (["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
              if self.config["gl"] == "swiftshader" else [])
        argv = [edge, "--headless=new", f"--remote-debugging-port={cdp_port}",
                "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-sync", "--disable-features=msEdgeSidebarV2,Translate",
                *gl, "--mute-audio", "--autoplay-policy=no-user-gesture-required",
                "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", f"--window-size={w},{h}", "about:blank"]
        proc = self._procs.start(argv, log_path=log_dir / f"edge-{cdp_port}.log")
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
        self._cdp.call("Page.addScriptToEvaluateOnNewDocument",
                       {"source": HOOK_JS.read_text(encoding="utf-8")})

    def reset(self, seed: int) -> dict[str, Any]:
        cdp = self._need()
        self._nav += 1
        qs = f"?seed={int(seed) & 0xFFFFFFFF}&n={self._nav}"
        if getattr(self, "_bugs", None):
            qs += "&ufa_bugs=" + ",".join(self._bugs)
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{self._http_port}/{qs}"})
        deadline = time.monotonic() + float(self.config["boot_timeout"])
        while True:
            ok = False
            try:
                ok = cdp.eval(f"location.search==={json.dumps(qs)} && !!(window.__ufa && window.__ufa.ready)"
                              " && !!window.__UFA_GAME__ && !window.__UFA_GAME__.disposed", timeout=10)
            except RuntimeError:
                ok = False
            if ok:
                break
            if time.monotonic() > deadline:
                err = None
                try:
                    err = cdp.eval("String(window.__ufaBootError||'')+' hook='+(window.__UFA_HOOK__)"
                                   "+' game='+(!!window.__UFA_GAME__)")
                except Exception:
                    pass
                raise TimeoutError(f"game did not boot (window.__ufa missing): {err}")
            time.sleep(0.25)
        opts = {"difficulty": self.config["difficulty"], "buy": shop_buy_list(self.config)}
        if _c14.on(self):          # fix group contract_1_4 (off by default): page script, no file
            _c14.install(cdp)
        raw = json.loads(cdp.eval(f"JSON.stringify(__ufa.reset({json.dumps(opts)}))"))
        self._steps = 0
        self._tick0 = int(raw["frame"])
        self._clock0 = float(raw["clock"])
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cdp = self._need()
        a = {"move": action.move, "dyaw": TURN_DEG[action.turn], "dpitch": PITCH_DEG[action.pitch],
             "fire": action.fire, "jump": action.jump, "reload": action.reload, "use": action.use,
             "next_weapon": action.next_weapon}
        lk = getattr(action, "look", None)
        if lk is not None:
            a["look"] = [float(lk[0]), float(lk[1])]
            a["dyaw"] = 0.0
            a["dpitch"] = 0.0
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
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "reload", "use", "next_weapon"],
            obs={**({"extra.reload_active": "authoritative"} if (self.config.get("bug_obs") or fix_on(self._fix, "events")) else {}), "self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True, look=True,
            target_height=TARGET_H,
            eye_height=EYE, aspect=float(self.config.get("width", 960)) / float(self.config.get("height", 540)),
            notes=("Browser game in headless Edge served by the working copy's vinext dev server; hook in "
                   "the page through CDP. No crouch exists. 'use' is the game's medical kit (Q). "
                   "Single player against zombie waves; the shop between waves is skipped unless "
                   "config['buy'] lists items, so by default the pistol is the only weapon and next_weapon "
                   "has no effect. self.pos is at the feet; the eye is 1.7 above it. The episode "
                   "ends on death or on victory after the wave 7 boss. Every reset reloads the page. "
                   "actors.los uses the game's own Raycaster against its wall meshes, eye to head."))
        if getattr(self, "_shop_ammo", False):
            caps["notes"] += (" Handicap fix shop_ammo is ON: at every between-wave shop the game's "
                              "own Ammo Resupply (buy('ammo'), 100 credits) is bought before the next "
                              "wave; the game refuses it when ammunition is full or credits are short.")
            caps["handicap_fixes"] = {"version": HANDICAP_FIXES_VERSION,
                                      "keys": {SHOP_AMMO_KEY: True},
                                      "shop_buy": shop_buy_list(self.config)}
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _need(self) -> _CDP:
        if self._cdp is None:
            raise RuntimeError("adapter not launched")
        return self._cdp

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        fr = int(raw["frame"]) - self._tick0
        x3, y3, z3 = raw["pos"]
        vx, vy, vz = raw["vel"]
        mode = raw["mode"]
        actors = []
        for e in raw["enemies"]:
            ex, ey, ez = e["pos"]
            k = int(e["kind"])
            actors.append({"id": e["id"], "kind": "enemy_ai", "team": "zombies",
                           "pos": [float(ex), float(-ez), float(ey)], "hp": float(max(0.0, e["hp"])),
                           "alive": not e["dead"], "hostile": True, "los": e["los"],
                           "aim_height": (float(e["aim"]) if e.get("aim") is not None else None),
                           "type": ENEMY_NAMES[k] if 0 <= k < len(ENEMY_NAMES) else str(k),
                           "hp_max": float(e["max"]),
                           "yaw_deg": wrap_deg(90.0 + math.degrees(e["yaw"]))})
        events = []
        for ev in raw["events"]:
            if ev["type"] not in EVENT_TYPES:
                continue
            # contract convention: the agent is "self" (the hook calls it "player")
            src = "self" if ev.get("source") == "player" else ev.get("source")
            tgt = "self" if ev.get("target") == "player" else ev.get("target")
            events.append(make_event(ev["type"], int(ev["frame"]) - self._tick0, src, tgt,
                                     None if ev.get("amount") is None else float(ev["amount"]),
                                     ev.get("detail")))
        done = mode in ("dead", "won")
        reason = {"dead": "death", "won": "victory"}.get(mode)
        obs = {
            "tick": fr, "game_time_s": float(raw["clock"]) - self._clock0,
            "self": {"pos": [float(x3), float(-z3), float(y3)],
                     "yaw_deg": wrap_deg(90.0 + math.degrees(raw["yaw"])),
                     "pitch_deg": math.degrees(raw["pitch"]),
                     "vel": [float(vx), float(-vz), float(vy)],
                     "hp": float(max(0.0, raw["health"])), "hp_max": 100.0,
                     "armor": float(raw["armor"]) if raw["armor"] is not None else None,
                     "weapon": raw["weapon"], "ammo_mag": int(raw["ammo"]),
                     "ammo_reserve": int(raw["reserve"]), "alive": mode != "dead", "crouched": None,
                     "fov_deg": float(raw["fov"])},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"mode": mode, "wave": raw["wave"], "cash": raw["cash"], "kills": raw["kills"],
                      "remaining": raw["remaining"], "pending": raw["pending"],
                      "stamina": raw["stamina"], "grenades": raw["grenades"],
                      "medical_kits": raw["medicalKits"], "owned": raw["owned"],
                      "reloading": raw["reloading"],
                      **({"reload_active": bool(raw["reloading"])} if self.config.get("bug_obs") else {}), "eye_height_now": float(raw["eye_y"]) - float(y3),
                      "fire_needs_release": bool(raw.get("fireNeedsRelease")),
                      "page_errors": raw["errors"]},
        }
        if fix_on(self._fix, "events") and not self.config.get("bug_obs"):
            obs["extra"]["reload_active"] = bool(raw["reloading"])
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own WebGL frame plus its React HUD, captured from the headless page."""
        if self._cdp is None:
            return False
        try:
            self._cdp.eval("__ufa.render()")
            time.sleep(0.3)   # let React commit the HUD snapshot
            self._cdp.eval("__ufa.render()")
            r = self._cdp.call("Page.captureScreenshot", {"format": "png"})
            Path(path).write_bytes(base64.b64decode(r["data"]))
            return True
        except Exception:
            return False


ADAPTER_CLASS = AstraFloorAdapter
