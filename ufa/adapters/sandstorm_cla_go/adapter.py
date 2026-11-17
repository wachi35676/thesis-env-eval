"""UFA adapter for Sandstorm / Cla-Go (uid R49872), a three.js first person tactical shooter.

Tier T1: an in-engine JS hook (``hook/ufa_hook.js``) is inserted inline right after
``js/main.js`` in a working copy of the game's ``index.html``. The adapter serves
that copy over a local HTTP server, drives headless Microsoft Edge through the
Chrome DevTools Protocol (a small stdlib WebSocket client below, no third-party
packages) and calls ``window.__ufa.reset/step``.

Stepping is lockstep: the init script takes over ``requestAnimationFrame`` and
``performance.now``; each control step runs the game's real ``Engine.frame()``
8 times at exactly 1/60 s (the game's own 128 Hz fixed tick accumulates inside),
which is 133.3 ms of game time. Only the final GPU composer pass is skipped
during steps (the CPU side of ``Game.render`` still runs, because the hit boxes
follow the skeleton matrices it updates).

The page boots once per launch (the game loads from ``?test=1`` so the engine
runs without pointer lock). ``reset(seed)`` reseeds Math.random and starts a
fresh ``Game`` through the game's own ``Engine.startGame()``.

Frame conversion (three.js is y-up, yaw 0 looks down -z, yaw grows to the left):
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

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, PITCH_DEG, TURN_DEG, make_event, wrap_deg, EVENT_TYPES

from ufa.adapters.sandstorm_cla_go.hook import apply_hook
from ufa.adapters.sandstorm_cla_go import c14 as _c14

PORT_BLOCK = (41120, 41139)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
FPS = 60.0
STAND_EYE = 64 * 0.0254          # PHYS.standEye
TARGET_H = 1.30                  # measured: game.aimPoint(chest) minus actor pos, standing, 9 bots, 1.29 to 1.31 m

# Opt in armour purchase in the buy period (Round 2 handicap fix, student answer of 2026-11-15 to
# plain question 3, option B, reworked by the student decision of 2026-11-15 "Buy armour only, keep
# the pistol"). OFF unless the launch config key ``buy`` lists item ids. Only the shipped shop's
# ARMOUR entries are accepted: ``kevlar`` (650) and ``helmet`` (kevlar plus helmet, 1000), the
# EQUIP table of js/weapons.js lines 93 to 97 (kevlar line 94, helmet line 95), sold in the
# buy menu at js/weapons.js line 104. Start money is 800 (js/game.js line 1038), so in the
# first round kevlar is affordable and the helmet is not (the game itself refuses it).
# No weapon id is accepted, so the starting pistol is never dropped or replaced (a weapon buy
# drops the old one, js/game.js line 604; an armour buy only sets armour, game.js lines 608 and
# 609). Any other id is refused at launch. The purchase goes through the game's own
# ``Game.buy(player, id, true)`` (js/game.js lines 591 to 613), the call the shipped menu makes for
# a human click or digit key (js/hud.js lines 289 to 298), so the game's own checks decide: buy
# time and buy zone (``mode.canBuy``, game.js line 1106), money (``buyState``, game.js 577 to 590).
# The purchase is made at the FIRST control step at which the game's own ``canBuy`` holds, before
# that step's frames run. ``reset`` is untouched, so the reset observation is the unchanged spawn
# state.
ARMOUR_ITEMS = ("kevlar", "helmet")
BUY_VERSION = "sandstorm-buy-armour-2026-11-15"


def buy_items(config: Mapping[str, Any] | None) -> list[str]:
    """The opt in purchase list of the launch config key ``buy``. Absent, None, False or empty
    means no purchase, the census behaviour. Any id that is not a shipped armour item is refused,
    weapon ids included, so the starting pistol can never be replaced."""
    raw = (config or {}).get("buy")
    if not raw:
        return []
    if isinstance(raw, str):
        raw = [raw]
    items = [str(b) for b in raw]
    bad = [b for b in items if b not in ARMOUR_ITEMS]
    if bad:
        raise ValueError(f"buy: {bad!r} refused. Only the shipped armour items {ARMOUR_ITEMS} may be "
                         "bought (student decision 2026-11-15: buy armour only, keep the pistol)")
    return items


def buy_step_expr(step_args: Mapping[str, Any], items: list[str]) -> str:
    """One page expression for a step while the purchase is pending. If the game's own ``canBuy``
    holds, each item is bought through ``Game.buy`` with the menu's ``ui`` flag, with the primary
    and secondary read before and after, and then the hook's own step runs with the same action.
    If ``canBuy`` does not hold the step is the plain hook step, and ``open`` says whether the
    buy period can still come (alive, round not over, buy time left)."""
    return ("(function(){var g=(window.__engine||Engine).game,P=g.player,md=g.mode,out=null,"
            "can=!g.over&&!!(md&&md.canBuy&&md.canBuy(P));"
            "if(can){out=[];var ids=" + json.dumps(list(items)) + ";"
            "for(var i=0;i<ids.length;i++){var id=ids[i],m0=P.money,"
            "s0=P.inv.secondary?P.inv.secondary.id:null,p0=P.inv.primary?P.inv.primary.id:null,"
            "st=g.buyState(P,id),ok=g.buy(P,id,true);"
            "out.push({id:id,ok:!!ok,state_ok:!!st.ok,money_before:m0,money_after:P.money,"
            "secondary_before:s0,secondary_after:P.inv.secondary?P.inv.secondary.id:null,"
            "primary_before:p0,primary_after:P.inv.primary?P.inv.primary.id:null,"
            "armor:P.armor,helmet:!!P.helmet,phase:md.phase});}"
            "if(HUD.buyOpen)HUD.closeBuy();}"
            "var open=!g.over&&!!P.alive&&!!(md&&md.buyTimeLeft&&md.buyTimeLeft()>0);"
            "var s=__ufa.step(" + json.dumps(dict(step_args)) + ");"
            "return JSON.stringify({raw:s,buy:out,open:open});})()")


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

class _Server(http.server.ThreadingHTTPServer):
    # The default listen backlog is 5. Edge opens a burst of parallel connections for the
    # ~30 scripts, and on a busy machine the overflow is reset (scripts load with status 0 and
    # the game dies with "X is not defined"). A deep backlog removes that failure.
    request_queue_size = 256
    daemon_threads = True


class _Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a: Any) -> None:
        pass


def _fix_team_kill(e: dict[str, Any]) -> dict[str, Any]:
    """Adapter fix group ``events`` (coach review 2026-11-14, I7). The hook marks the agent's kill
    of a team mate with ``detail.team_kill`` and its damage to one with ``detail.team_hit`` and
    ``detail.friendly_fire``, while the meter and the training reward read ``detail.friendly`` on a
    kill. The flag is copied to ``detail.friendly`` so a team kill counts as a friendly kill.
    Sources are already ``self`` and are not changed."""
    d = e.get("detail")
    if not isinstance(d, dict) or e.get("source") != "self":
        return e
    if (e["type"] == "kill" and d.get("team_kill") is True) or \
            (e["type"] in ("hit", "damage_dealt") and (d.get("team_hit") or d.get("friendly_fire"))):
        return {**e, "detail": {**d, "friendly": True}}
    return e


# =================================================================== adapter

class SandstormClaGoAdapter(Adapter):
    name = "sandstorm_cla_go"
    tier = "T1"
    engine = "three.js (browser, headless Edge via CDP)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: _CDP | None = None
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._http_port = 0
        self._steps = 0
        self._last: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()
        self._buy: list[str] = []
        self._buy_pending = False                 # from reset until the first step inside the buy period
        self.buy_log: list[dict[str, Any]] = []   # this episode's purchases, never in the observation

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"max_steps": 0, "width": 1280, "height": 720, "boot_timeout": 90.0,
                       "log_path": None, "mode": "comp", "team": "CT", "diff": "normal",
                       "size": 5, "skip_freeze": False, "end_on_death": True, "src_root": None,
                       "ufa_bugs": [], **(config or {})}
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
        self._buy = buy_items(config)          # opt in armour purchase, empty = census behaviour
        # ``hook_variant`` (2026-11-07, rulings E4 and E5): absent or None is the default hook
        # (ufa_hook.js in the hook-only copy ``src``), exactly as before. "gates" serves
        # ufa_hook_gates.js from its own hook-only copy ``src-gates``, so it never touches ``src``.
        variant = self.config.get("hook_variant")
        self._manifest = apply_hook.apply(variant) if variant else apply_hook.apply()
        # Bug tools (ufa/bugs, contract 1.3): ``src_root`` selects the served copy of the game
        # (hook-only by default, else a patched or sabotage copy that the patch controller wrote
        # from the hook-only copy); ``ufa_bugs`` is the single guard list, delivered to the page
        # as ``window.UFA_BUGS`` through the URL before the game boots. Empty means nothing armed.
        hook_only = apply_hook.work_src(variant)
        root = Path(self.config["src_root"]) if self.config.get("src_root") else hook_only
        if root.resolve() != hook_only.resolve():
            apply_hook.sync_page(root, variant)
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        for b in bugs:
            if not b or "," in b or "&" in b or "#" in b:
                raise ValueError(f"bad bug id {b!r}")
        self._bugs = bugs
        # ``port_block`` (lo, hi) moves the HTTP and DevTools ports off the shipped block, so a
        # bug-tool run can never share ports with a pilot training process of this adapter
        # (orchestrator note 2026-11-05: a port clash killed a training run). Default unchanged.
        lo, hi = tuple(self.config.get("port_block") or PORT_BLOCK)
        self._port_hi = hi
        self._http_port = find_free_port(lo, hi)
        handler = functools.partial(_Handler, directory=str(root))
        self._httpd = _Server(("127.0.0.1", self._http_port), handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        cdp_port = find_free_port(self._http_port + 1, hi)
        edge = next((p for p in EDGE_CANDIDATES if Path(p).exists()), None)
        if edge is None:
            raise RuntimeError("msedge.exe not found")
        profile = apply_hook.WORK / f"profile-{cdp_port}-{os.getpid()}-{int(time.time())}"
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
        # boot the game once per launch (up to 3 page loads if a script fails to load)
        url = f"http://127.0.0.1:{self._http_port}/index.html?test=1&seed=1"
        if self._bugs:
            url += "&ufa_bugs=" + ",".join(self._bugs)
        last_err = "no attempt"
        for attempt in range(3):
            self._cdp.call("Page.navigate", {"url": url + f"&n={attempt}"})
            t_end = time.monotonic() + float(self.config["boot_timeout"])
            ok: Any = False
            while True:
                try:
                    ok = self._cdp.eval(
                        "(function(){var f=document.getElementById('fatal');"
                        "if(f&&!f.classList.contains('hidden'))return 'FATAL:'+f.textContent;"
                        "return !!(window.__ufa&&window.__ufa.ready());})()", timeout=10)
                except RuntimeError:
                    ok = False
                if ok is True or (isinstance(ok, str) and ok.startswith("FATAL:")):
                    break
                if time.monotonic() > t_end:
                    ok = "FATAL:boot timeout"
                    break
                time.sleep(0.5)
            if ok is True:
                if _c14.on(self):      # fix group contract_1_4 (off by default): page script, no file
                    _c14.install(self._cdp)
                return
            last_err = str(ok)[6:300]
        raise RuntimeError("game failed to boot after 3 loads: " + last_err)

    def reset(self, seed: int) -> dict[str, Any]:
        cdp = self._need()
        c = self.config
        o = {"seed": int(seed) & 0xFFFFFFFF, "mode": c["mode"], "team": c["team"], "diff": c["diff"],
             "size": int(c["size"]), "skip_freeze": bool(c["skip_freeze"]), "end_on_death": bool(c["end_on_death"])}
        raw = json.loads(cdp.eval(f"JSON.stringify(__ufa.reset({json.dumps(o)}))", timeout=120))
        if self._buy:                       # opt in: buy at the first step inside the buy period
            self._buy_pending = True
            self.buy_log = []
        self._steps = 0
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.reset_state(self)
            _c14.post_obs(self, raw, obs)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cdp = self._need()
        if action.look is not None:
            dyaw, dpitch = float(action.look[0]), float(action.look[1])   # rate, spread over 8 frames in the hook
        else:
            dyaw, dpitch = TURN_DEG[action.turn], PITCH_DEG[action.pitch]
        a = {"move": action.move, "dyaw": dyaw, "dpitch": dpitch,
             "fire": action.fire, "jump": action.jump, "crouch": action.crouch,
             "reload": action.reload, "use": action.use, "next_weapon": action.next_weapon}
        if _c14.on(self):          # fix group contract_1_4 (off by default): zoom and drop bits
            a.update(_c14.step_args(self))
        if self._buy and self._buy_pending:
            out = json.loads(cdp.eval(buy_step_expr(a, self._buy)))
            raw = out["raw"]
            if out["buy"] is not None:
                for b in out["buy"]:
                    if (b["secondary_after"] != b["secondary_before"]
                            or b["primary_after"] != b["primary_before"]):
                        raise RuntimeError("buy changed a weapon, which the student decision of "
                                           f"2026-11-15 forbids: {b!r}")
                    b["step"] = self._steps
                self.buy_log = list(out["buy"])
                self._buy_pending = False
            elif not out["open"]:
                self.buy_log = [{"id": i, "ok": False, "missed": True, "step": self._steps}
                                for i in self._buy]
                self._buy_pending = False
        else:
            raw = json.loads(cdp.eval(f"JSON.stringify(__ufa.step({json.dumps(a)}))"))
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "time_limit"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self, raw, obs)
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
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative",
                 "extra.score": "authoritative",
                 "extra.reload_active": "authoritative", "extra.phase": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=STAND_EYE, look=True, target_height=TARGET_H,
            aspect=float(self.config.get("width", 1280)) / float(self.config.get("height", 720)),
            notes=("Browser game in headless Edge, hook inline after js/main.js. Default mode is the shipped "
                   "5v5 bomb-defusal ('comp', agent on CT against 4 CT bots versus 5 T bots), one episode is "
                   "one round (8 s freeze, 115 s live, plant or defuse changes the clock) or ends on the "
                   "agent's death. TDM and range modes are selectable with config 'mode'. The buy menu is not "
                   "an action: the agent keeps its start loadout. use is held E (plant with C4 equipped, "
                   "defuse, pickup swap). Audio is disabled. Eye height is reported live in "
                   "extra.eye_height_now. All other combatants are listed every step (los marks the "
                   "visible ones, hostile marks the enemy team)."))
        if self._buy:
            caps["buy"] = {"version": BUY_VERSION, "items": list(self._buy),
                           "when": ("once per episode, at the first control step at which the game's own "
                                    "canBuy holds, before that step's frames. reset is unchanged"),
                           "path": "Game.buy(player, id, true), the shipped buy menu's own call",
                           "weapons": "none bought, the starting pistol is kept"}
            caps["notes"] = caps["notes"] + (" Opt in config 'buy' " + json.dumps(self._buy) +
                                             ": the adapter buys these armour items once per episode at the "
                                             "first step inside the buy period, through the game's own buy "
                                             "call under its own checks. No weapon is bought.")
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
        x3, y3, z3 = p["pos"]
        vx, vy, vz = p["vel"]
        my_team = p["team"]
        actors = []
        for e in raw["actors"]:
            ex, ey, ez = e["pos"]
            actors.append({"id": int(e["id"]), "kind": "bot", "team": e["team"],
                           "pos": [float(ex), float(-ez), float(ey)], "hp": float(max(0.0, e["hp"])),
                           "alive": bool(e["alive"]), "hostile": e["team"] != my_team, "los": e["los"],
                           "name": e["name"], "yaw_deg": wrap_deg(90.0 + math.degrees(e["yaw"])),
                           "weapon": e["weapon"], "crouched": e["ducked"]})
        events = []
        for ev in raw["events"]:
            if ev["type"] not in EVENT_TYPES:
                continue
            det = ev.get("detail")
            if isinstance(det, dict) and det.get("pos3") is not None:
                bx, by, bz = det["pos3"]
                det = {k: v for k, v in det.items() if k != "pos3"}
                det["pos"] = [float(bx), float(-bz), float(by)]
            events.append(make_event(ev["type"], int(ev["frame"]), ev.get("source"), ev.get("target"),
                                     None if ev.get("amount") is None else float(ev["amount"]), det))
        if fix_on(self._fix, "events"):
            events = [_fix_team_kill(e) for e in events]
        # Floor weapons (the game's own drop list, C4 excluded), NOT claimed as extra.items:
        # this game has no item respawn (no PKR mechanic), and a dropped pistol swap would
        # put the generic coach's collect rule in an endless swap loop, so the list stays an
        # unclaimed game fact for the bug oracles only.
        drops = []
        for it in raw.get("items") or []:
            ix, iy, iz = it["pos3"]
            drops.append({"id": int(it["id"]), "kind": str(it["kind"]), "pos": [float(ix), float(-iz), float(iy)],
                          "at_rest": bool(it["rest"])})
        drops.sort(key=lambda r: r["id"])
        sc = raw.get("score")
        teams = {"CT": sc.get("CT"), "T": sc.get("T")} if isinstance(sc, dict) else None
        done = bool(raw["over"])
        reason = raw["reason"] if done else None
        return {
            "tick": fr, "game_time_s": float(raw["gtime"]),
            "self": {"pos": [float(x3), float(-z3), float(y3)],
                     "yaw_deg": wrap_deg(90.0 + math.degrees(p["yaw"])),
                     "pitch_deg": math.degrees(p["pitch"]),
                     "vel": [float(vx), float(-vz), float(vy)],
                     "hp": float(max(0.0, p["hp"])), "hp_max": 100.0, "armor": float(max(0.0, p["armor"])),
                     "weapon": raw["weapon"],
                     "ammo_mag": None if raw["ammo"] is None else int(raw["ammo"]),
                     "ammo_reserve": None if raw["reserve"] is None else int(raw["reserve"]),
                     "alive": bool(p["alive"]), "crouched": bool(p["ducked"]), "fov_deg": float(p["fov"])},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"eye_height_now": float(p["eye"]), "team": my_team, "mode": raw["mode"],
                      "phase_name": raw["phase"], "round": raw["round"],
                      "time_left_s": raw["timeLeft"], "frozen": raw["frozen"], "money": p["money"],
                      "helmet": p["helmet"], "sliding": p["sliding"], "on_ground": p["onGround"],
                      "scoped": p["scoped"], "planting": p["planting"], "defusing": p["defusing"],
                      "sprinting": p["sprinting"], "slot": p["slot"], "fire_needs_release": bool(p["needsRelease"]), "has_c4": p["hasC4"],
                      "has_defuser": p["hasDefuser"], "reloading": p["reloading"],
                      "in_site": raw["inSite"], "in_buy_zone": raw["inBuyZone"], "bomb": raw["bomb"],
                      "kills": raw["kills"], "deaths": raw["deaths"], "game_time_exact_s": raw["gtime"],
                      "aspect": float(p["aspect"]),
                      # contract 1.3 keys (PROTOCOL A9), read from game state, observation only
                      "drops": drops,
                      "score": {"self": None, "kills": int(raw["kills"]), "teams": teams},
                      "reload_active": bool(p["reloading"]),
                      "phase": {"name": raw["phase"], "index": raw["round"]},
                      "score_teams": sc,
                      # extra game facts for the bug oracles (observation only)
                      "can_buy": raw.get("canBuy"), "hud": raw.get("hud"),
                      "defuse_t": raw.get("defuseT"), "defuser_is_agent": raw.get("defuserIsAgent"),
                      "inv": raw.get("inv")},
        }

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own WebGL frame (plus its HTML HUD), captured from the headless page."""
        if self._cdp is None:
            return False
        try:
            self._cdp.eval("__ufa.render()", timeout=120)
            r = self._cdp.call("Page.captureScreenshot", {"format": "png"}, timeout=120)
            Path(path).write_bytes(base64.b64decode(r["data"]))
            return True
        except Exception:
            return False


ADAPTER_CLASS = SandstormClaGoAdapter
