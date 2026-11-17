"""UFA adapter for Greywatch (uid R40000), a Babylon.js WebGPU Conquest FPS.

Tier T1: a JS hook (``hook/ufa_hook.js``) is inserted into a WORKING COPY of the
game's production client and attaches through the game's own debug handle
``window.__celshock``. The adapter serves the copy over local HTTP and drives
headless Microsoft Edge (real GPU through ANGLE, WebGPU is mandatory) with the
Chrome DevTools Protocol. Offline Conquest against the game's own bots.

Lockstep: Game.tick() is called 8 times at 1/60 s per control step (133.3 ms).
Every tick is drawn by default (render_every=1), exactly as the shipped loop does.

Frame conversion (Babylon is left handed, y up, forward = (sin yaw, 0, cos yaw)):
  canonical (x, y, z) = (bx, bz, by);  yaw_deg = wrap(90 - deg(yaw));
  pitch_deg = -deg(pitch).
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

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, EVENT_TYPES, PITCH_DEG, TURN_DEG, make_event, wrap_deg

from ufa.adapters.greywatch.cdp import CDP
from ufa.adapters.greywatch import c14 as _c14
from ufa.adapters.greywatch.hook import apply_hook

PORT_BLOCK = (40560, 40579)
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
FPS = 60.0
STEP_TIMEOUT_S = 300.0
# Handicap fix of 2026-11-15 (docs/fps-expansion/coach-v3/handicap-fixes/greywatch.md).
# Launch config key ``ads_on_aim`` (default off): hold the game's own aim down sights input
# on every step whose action carries a look, which is the aim macro driving the view.
ADS_KEY = "ads_on_aim"
ADS_JS = Path(__file__).resolve().parent / "hook" / "ufa_ads.js"


class _Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?")[0].endswith("sw.js"):
            self.send_error(404)
            return
        super().do_GET()

    def log_message(self, *a: Any) -> None:
        pass


def _free_gb() -> float:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
        capture_output=True, text=True, timeout=60).stdout
    return float(out.strip()) / (1024.0 * 1024.0)


def memory_guard(max_wait_s: float = 1800.0) -> float:
    """The brief's rule: below 6 GB free wait 60 s and re-check; never start below 4 GB."""
    deadline = time.monotonic() + max_wait_s
    while True:
        gb = _free_gb()
        if gb >= 6.0:
            return gb
        if time.monotonic() > deadline:
            raise RuntimeError(f"memory guard: only {gb:.2f} GB free after waiting, not starting")
        time.sleep(60)


class GreywatchAdapter(Adapter):
    name = "greywatch"
    tier = "T1"
    engine = "Babylon.js WebGPU (browser, headless Edge via CDP)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._cdp: CDP | None = None
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._http_port = 0
        self._nav = 0
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()
        self._ads = False

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "", "max_steps": 0, "width": 1280, "height": 720,
                       "render_every": 1, "boot_timeout": 240.0, "log_path": None,
                       "src_root": None, "ufa_bugs": [], **(config or {})}
        # Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
        self._fix = enabled_groups(config)
        self._ads = bool((config or {}).get(ADS_KEY, False))
        self._manifest = apply_hook.apply()
        # Bug tools (ufa/bugs, rollout 2026-11-08). ``src_root`` serves a private built copy (its
        # dist/ folder) instead of the default working copy, which the bug tools never write.
        # ``ufa_bugs`` is the single guard list, set as globalThis.UFA_BUGS by a CDP script before
        # any page script, and only when non-empty, so a disarmed page is the hook-only page.
        root = Path(self.config["src_root"]) if self.config.get("src_root") else apply_hook.WORK_DIST
        if (root / "dist" / "index.html").exists():
            root = root / "dist"
        if not (root / "index.html").exists():
            raise RuntimeError(f"src_root has no index.html: {root}")
        self._bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        self.free_gb_at_launch = memory_guard()
        lo, hi = PORT_BLOCK
        self._http_port = find_free_port(lo, hi)
        handler = functools.partial(_Handler, directory=str(root))
        self._httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self._http_port), handler)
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
                "--disable-sync", "--use-angle=d3d11", "--enable-unsafe-webgpu", "--mute-audio",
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
        if self._bugs:
            self._cdp.call("Page.addScriptToEvaluateOnNewDocument",
                           {"source": "globalThis.UFA_BUGS=Object.freeze(" + json.dumps(self._bugs) + ");"})
        self._cdp.call("Emulation.setDeviceMetricsOverride",
                       {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})

    def reset(self, seed: int) -> dict[str, Any]:
        cdp = self._need()
        self._nav += 1
        qs = f"?seed={int(seed) & 0x7FFFFFFF}&n={self._nav}"
        if self.config["map"]:
            qs += f"&map={self.config['map']}"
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
        opt = {"render_every": int(self.config["render_every"]),
               "sync": bool(self.config.get("sync", True))}
        raw = json.loads(cdp.eval(f"__ufa.boot({json.dumps(opt)})",
                                  timeout=float(self.config["boot_timeout"])))
        if self._ads:
            self._wire_ads(cdp)
        self._steps = 0
        self._last = None
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cdp = self._need()
        if action.look is not None:
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN_DEG[action.turn], PITCH_DEG[action.pitch]
        a = {"move": action.move, "dyaw": dyaw, "dpitch": dpitch,
             "fire": action.fire, "jump": action.jump, "crouch": action.crouch,
             "reload": action.reload, "use": action.use, "next_weapon": action.next_weapon}
        if self._ads:
            a["ads"] = self.ads_wanted(action)
        # A step cannot be retried, so a rare stall is waited out, then fails loudly.
        raw = json.loads(cdp.eval(f"__ufa.step({json.dumps(a)})", timeout=STEP_TIMEOUT_S))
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
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "derived", "extra.reload_active": "authoritative",
                 # extra.score is claimed only when the private hook copy that reads the game's
                 # ScoreBook is served (config score_obs, rollout 2026-11-08 bug tools).
                 **({"extra.score": "authoritative"} if self.config.get("score_obs") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True, eye_height=1.55,
            look=True, target_height=0.9,
            aspect=float(self.config.get("width", 1280)) / float(self.config.get("height", 720)),
            notes=("Offline Conquest in headless Edge on a real GPU. WebGPU is mandatory. The agent "
                   "redeploys automatically after death, so an episode ends with the round, not with "
                   "a life. Same seed and same render_every reproduce; bot paths depend on "
                   "render_every, see ADAPTER.md section 4. ammo_reserve is null, the game has no "
                   "reserve pool. No pickups exist. Grenades and aiming down sights are not in the "
                   "canonical action set."))
        if self._ads:
            caps[ADS_KEY] = True
            caps["notes"] += (" ads_on_aim is on: the game's own aim down sights input is held on "
                              "every step the aim macro drives the view (a non empty look), released "
                              "while a bolt is held shut, in a vehicle and while dead. self.fov_deg "
                              "is the live camera fov and narrows with the sight.")
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    @staticmethod
    def ads_wanted(action: Action) -> bool:
        """``ads_on_aim``: aim down sights on a step whose action carries a look. For the
        coach and random arms only the aim macro (``ufa/aim.py``) issues a look, the coach
        turning with discrete turns, so this is the step where the macro has a target and is
        turning onto it. A policy that issues looks itself (the PPO pilot, ``ufa/pilot``)
        would aim down sights on every turn, so the key is meant for the coach rounds only."""
        return action.look is not None

    @staticmethod
    def _wire_ads(cdp: CDP) -> None:
        """Install the ADS wrapper of ``hook/ufa_ads.js`` on the booted page. A page whose
        hook lacks the handles it needs fails loudly rather than running without ADS."""
        r = cdp.eval(ADS_JS.read_text(encoding="utf-8"), timeout=10)
        if r != "ok":
            raise RuntimeError(f"ads_on_aim: wrapper not installed ({r!r})")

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
        actors = [{"id": b["id"], "kind": "bot", "team": b["team"],
                   "pos": [float(b["pos"][0]), float(b["pos"][2]), float(b["pos"][1])],
                   "hp": float(max(0.0, b["hp"])), "alive": bool(b["alive"]),
                   "hostile": bool(b["hostile"]), "los": b["los"],
                   "center": [float(b["center"][0]), float(b["center"][2]), float(b["center"][1])]}
                  for b in raw["bots"]]
        events = [make_event(e["type"], int(e["tick"]), e.get("source"), e.get("target"),
                             None if e.get("amount") is None else float(e["amount"]), e.get("detail"))
                  for e in raw["events"] if e["type"] in EVENT_TYPES]
        done = raw["winner"] is not None or raw["state"] == "roundover"
        if fix_on(self._fix, "events"):
            self._fix_events(raw, events)
        obs = {
            "tick": tick, "game_time_s": float(raw["clock"]),
            "self": {"pos": pos, "yaw_deg": wrap_deg(90.0 - math.degrees(raw["yaw"])),
                     "pitch_deg": -math.degrees(raw["pitch"]), "vel": vel,
                     "hp": float(max(0.0, raw["hp"])), "hp_max": float(raw["hpMax"]), "armor": None,
                     "weapon": raw["weapon"], "ammo_mag": int(raw["ammo"]), "ammo_reserve": None,
                     "alive": bool(raw["alive"]), "crouched": bool(raw["crouched"]),
                     "fov_deg": math.degrees(float(raw["fov"]))},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": "round_end" if done else None},
            "extra": {"state": raw["state"], "map": raw["map"], "team": raw["team"],
                      "tickets": raw["tickets"], "winner": raw["winner"], "points": raw["points"],
                      "grounded": raw["grounded"], "fire_needs_release": bool(raw.get("fireNeedsRelease")),
                      "eye_height_now": float(raw["eye"][1]) - float(raw["pos"][1]), "reloading": raw["reloading"],
                      "mag_size": raw["mag"], "floor_y": raw["floorY"],
                      "in_vehicle": bool(raw["seat"]), "frames_rendered": raw["rendered"],
                      "render_errors": raw["renderErrors"], "render_error": raw["renderError"],
                      # rollout 2026-11-08: the private hook copy adds the agent's own score row
                      # (the game's ScoreBook, observation only); contract 1.3 shape when present.
                      **({"score": {"self": raw["score"]["points"], "kills": int(raw["score"]["kills"]),
                                    "teams": None}, "score_deaths": raw["score"]["deaths"]}
                         if isinstance(raw.get("score"), dict) else {}),
                      "reload_active": bool(raw["reloading"])},
        }
        if fix_on(self._fix, "events"):
            # The hook passes the flag positions in the engine's axis order (x, height, z);
            # the contract frame is (x, y, height). The engine order is kept as game_pos.
            obs["extra"]["points"] = [{**q, "pos": [float(q["pos"][0]), float(q["pos"][2]), float(q["pos"][1])],
                                       "game_pos": q["pos"]} for q in raw["points"]]
        return obs

    @staticmethod
    def _fix_events(raw: dict[str, Any], events: list[dict[str, Any]]) -> None:
        """``events`` fix: the contract's ``friendly`` flag on the agent's kill events. The
        hook names the victim ``"bot<n>"``, n its index in the game's bot list, which is also
        the actor ``id``; a victim on the agent's own team (``raw["team"]``) is a friendly
        kill. A victim the hook did not list this step (set aside) is left without the flag."""
        teams = {f"bot{b['id']}": b.get("team") for b in raw.get("bots") or []}
        for e in events:
            if e.get("type") != "kill" or e.get("source") != "self":
                continue
            t = e.get("target")
            if t not in teams:
                continue
            d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
            d.setdefault("friendly", teams[t] == raw.get("team"))
            e["detail"] = d

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own WebGPU frame and HTML HUD, from the headless page."""
        if self._cdp is None:
            return False
        try:
            self._cdp.eval("__ufa.draw()")
            r = self._cdp.call("Page.captureScreenshot", {"format": "png"})
            Path(path).write_bytes(base64.b64decode(r["data"]))
            return True
        except Exception:
            return False


ADAPTER_CLASS = GreywatchAdapter
