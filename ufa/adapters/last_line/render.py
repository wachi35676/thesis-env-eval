"""Screenshot of the adapter's state, drawn by the game's own Babylon.js renderer.

The adapter itself runs the game's simulation headless in Node (no renderer). To get a
first-person frame, this module builds a WORKING COPY of the game with a small render hook
(see ``hook/apply_hook.py: build_web``), serves it, opens it in headless Microsoft Edge over
the DevTools protocol, starts a match, then hands the Node run's snapshot (the player's pose,
every actor's position, health and weapon, the safe zone) to ``BattleRoyaleSession.ufaApply``
and captures the page. Math.random is replaced by the same seeded generator the harness used
so the map layout and loot are identical. Edge is headless (no window); nothing touches the
Windows desktop.
"""
from __future__ import annotations

import base64
import functools
import http.server
import json
import os
import socket
import struct
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from ufa.base import ProcessGroup, find_free_port

from ufa.adapters.last_line.hook import apply_hook

PORT_BLOCK = (40680, 40699)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

MULBERRY = """
window.__ufaMul = function(seed){ let a = seed>>>0; return function(){ a=(a+0x6d2b79f5)>>>0; let t=a;
  t=Math.imul(t^(t>>>15),t|1); t^=t+Math.imul(t^(t>>>7),t|61); return ((t^(t>>>14))>>>0)/4294967296; }; };
"""


class _WS:
    """Minimal RFC 6455 client (text frames, client masking)."""

    def __init__(self, url: str, timeout: float = 30.0) -> None:
        rest = url[5:]
        hostport, path = rest.split("/", 1)
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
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
        n = len(data)
        hdr = bytearray([0x81])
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
        masked = (int.from_bytes(data, "little") ^ int.from_bytes((mask * (n // 4 + 1))[:n], "little")).to_bytes(n, "little")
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
            payload = self._read(n)
            if op == 0x8:
                raise ConnectionError("websocket closed by peer")
            if op == 0x9:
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
        r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True},
                      timeout=timeout)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise RuntimeError(f"page exception: {(d.get('exception') or {}).get('description') or d.get('text')}")
        return (r.get("result") or {}).get("value")

    def close(self) -> None:
        self.ws.close()


class _Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request: Any, client_address: Any) -> None:   # browser closing mid-request
        pass


class _Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a: Any) -> None:
        pass


def _screenshot_once(raw: Mapping[str, Any], config: Mapping[str, Any], path: str | os.PathLike[str],
                        width: int = 1280, height: int = 720, boot_timeout: float = 90.0,
                        angle: str | None = None) -> bool:
    angle = angle or str(config.get('render_angle', 'd3d11'))
    apply_hook.build_web()
    seed = int(raw["extra"]["prelude"].get("seed_used") or 1)
    edge = next((p for p in EDGE_CANDIDATES if Path(p).exists()), None)
    if edge is None:
        raise RuntimeError("msedge.exe not found")
    lo, hi = PORT_BLOCK
    http_port = find_free_port(lo + 10, hi)
    httpd = _Server(
        ("127.0.0.1", http_port), functools.partial(_Handler, directory=str(apply_hook.WEB_DIST)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    cdp_port = find_free_port(http_port + 1, hi)
    profile = apply_hook.WORK / f"profile-{cdp_port}"
    profile.mkdir(parents=True, exist_ok=True)
    group = ProcessGroup(label="last_line_render")
    cdp: _CDP | None = None
    try:
        argv = [edge, "--headless=new", f"--remote-debugging-port={cdp_port}",
                "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
                f"--use-angle={angle}", "--mute-audio", "--autoplay-policy=no-user-gesture-required",
                "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", f"--window-size={width},{height}", "about:blank"]
        proc = group.start(argv)
        deadline = time.monotonic() + 30
        ws_url = None
        while time.monotonic() < deadline and ws_url is None:
            if proc.poll() is not None:
                raise RuntimeError(f"edge exited early with {proc.returncode}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=2) as r:
                    for t in json.loads(r.read()):
                        if t.get("type") == "page":
                            ws_url = t["webSocketDebuggerUrl"]
                            break
            except Exception:
                time.sleep(0.3)
        if ws_url is None:
            raise RuntimeError("no CDP page target")
        cdp = _CDP(ws_url)
        cdp.call("Page.enable")
        cdp.call("Runtime.enable")
        cdp.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        cdp.call("Emulation.setDeviceMetricsOverride",
                 {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})
        cdp.call("Page.addScriptToEvaluateOnNewDocument",
                 {"source": MULBERRY + f"window.__ufaRandom = window.__ufaMul({seed});"})
        cdp.call("Page.navigate", {"url": f"http://127.0.0.1:{http_port}/index.html"})
        t_end = time.monotonic() + boot_timeout
        while time.monotonic() < t_end:        # menu loaded: the start button exists
            try:
                if cdp.eval("!!document.querySelector('[data-action=start]')", timeout=10):
                    break
            except RuntimeError:
                pass
            time.sleep(0.5)
        else:
            state = ""
            try:
                state = str(cdp.eval("document.body ? document.body.innerText.slice(0,300) : 'no body'", timeout=10))
            except Exception as e:  # noqa: BLE001
                state = f"eval failed: {e}"
            raise TimeoutError(f"menu did not load; page text: {state!r}")
        cdp.eval("document.querySelector('[data-action=start]').click()")
        t_end = time.monotonic() + boot_timeout
        while time.monotonic() < t_end:
            try:
                if cdp.eval("!!window.__ufaSession", timeout=10):
                    break
            except RuntimeError:
                pass
            time.sleep(0.5)
        else:
            raise TimeoutError("game session did not start")
        apply_js = (f"(()=>{{const s=window.__ufaSession; if(!s) return false; s.ufaApply({json.dumps(raw)}); "
                    "return true;})()")
        t_end = time.monotonic() + boot_timeout
        while not cdp.eval(apply_js):
            if time.monotonic() > t_end:
                raise TimeoutError("ufaApply: session vanished")
            time.sleep(0.5)
        time.sleep(1.0)
        cdp.eval(apply_js)   # re-apply after any frame stepping
        # the pause card shows because headless Edge holds no pointer lock; hide it for the capture
        cdp.eval("(()=>{const el=document.querySelector('[data-hud=pause]'); if(el){el.style.setProperty('display','none','important');} return true;})()")
        time.sleep(0.8)
        r = cdp.call("Page.captureScreenshot", {"format": "png"})
        Path(path).write_bytes(base64.b64decode(r["data"]))
        return True
    finally:
        if cdp is not None:
            try:
                cdp.call("Browser.close", timeout=5)
            except Exception:
                pass
            cdp.close()
        time.sleep(0.5)
        group.close()
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass


def screenshot_of_state(raw: Mapping[str, Any], config: Mapping[str, Any], path: str | os.PathLike[str],
                        attempts: int = 3) -> bool:
    """Headless Edge sometimes stalls loading the menu under GPU load, so retry a fresh browser."""
    last: Exception | None = None
    for _ in range(attempts):
        try:
            return _screenshot_once(raw, config, path)
        except Exception as e:  # noqa: BLE001
            last = e
    if last is not None:
        raise last
    return False
