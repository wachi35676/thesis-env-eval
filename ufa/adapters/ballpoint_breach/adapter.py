"""UFA adapter for BALLPOINT BREACH (R52200), a three.js single-player wave shooter.

Tier T1 (browser family): a headless Microsoft Edge loads the game built from a
WORKING COPY (D:\\fps-slr\\adapters\\work\\R52200, see ``hook/apply_hook.py``).
``hook/driver.mjs`` (Node 22, no packages) serves ``dist``, attaches over the Chrome
DevTools Protocol, injects ``hook/init.js`` before the page scripts (seeded
Math.random, virtual clock, queued requestAnimationFrame) and ``hook/hook.js`` after
load (state reader, event taps, manual frame stepping), and exposes a JSON-lines
control port to this adapter.

Lockstep: one control step = 8 calls of the game's own ``updatePlaying(1/60)``,
i.e. exactly 133.3 ms of game time, with no rendering between steps.

Frame conversion (three.js is y-up, forward = -z at yaw 0):
  canonical (x, y, z) = (three.x, -three.z, three.y)
  yaw_deg   = deg(player.yaw) + 90, wrapped (counter-clockwise from +x)
  pitch_deg = deg(player.pitch) (positive up)
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, item_row, mark_caps
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import (PITCH_DEG, TURN_DEG, Action, empty_obs, make_event, validate_obs,
                          wrap_deg)
from ufa.adapters.ballpoint_breach import c14 as _c14

HERE = Path(__file__).resolve().parent
HOOK = HERE / "hook"
WORK = Path(r"D:\fps-slr\adapters\work\R52200")
DIST = WORK / "dist"
PORT_BLOCK = (40140, 40160)          # assignment: 40140..40159
EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
TARGET_HEIGHT = 1.2                   # enemy torso pivot above its feet (DoodleEnemy rig.torso.position.y 1.2, boss 1.15)
EYE_HEIGHT = 1.58                     # PlayerController camera offset above body position
#: Adapter fix ``items`` (2026-11-14). The game's supply points (SupplySystem, kinds
#: 'health', 'ammo' and 'mixed' from level/ArenaBuilder.ts line 41) reach Python only through
#: the bug tools' ``eval`` read (``bug_obs``) today. The default hook/hook.js state() sends no
#: supply list. Set this True once hook.js state() returns ``supplies`` (queued hook change,
#: see the 2026-11-14 fixes record); until then extra.items is claimed only with bug_obs.
HOOK_SENDS_SUPPLIES = False
#: 'mixed' crates give health and ammunition; a plain word the coach's health words match.
SUPPLY_KIND = {"health": "health", "ammo": "ammo", "mixed": "health_ammo_mixed"}


def supply_items(supplies: Any) -> list[dict[str, Any]]:
    """``extra.items`` rows from supply rows already in the contract frame (``pos``) with the
    game's own ``id``, ``kind``, ``cooldown`` and ``respawn_s`` (the shape ``bug_obs`` builds)."""
    rows = []
    for u in supplies or []:
        game_kind = str(u.get("kind"))
        rs = u.get("respawn_s")
        rows.append(item_row(u["id"], SUPPLY_KIND.get(game_kind, game_kind), u["pos"],
                             float(u["cooldown"]) <= 0,
                             None if rs is None else float(rs), game_kind=game_kind))
    return rows


def _free_mem_gb() -> float | None:
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
            capture_output=True, text=True, timeout=30).stdout.strip()
        return int(out) / (1024 * 1024)
    except Exception:
        return None


def memory_guard(log=print, min_start_gb: float = 4.0, want_gb: float = 6.0,
                 max_wait_s: float = 600.0) -> float | None:
    """Brief rule: wait while < 6 GB free, never start below 4 GB."""
    t0 = time.monotonic()
    while True:
        gb = _free_mem_gb()
        if gb is None or gb >= want_gb:
            return gb
        if time.monotonic() - t0 > max_wait_s:
            if gb >= min_start_gb:
                return gb
            raise RuntimeError(f"memory guard: only {gb:.1f} GB free")
        log(f"memory guard: {gb:.1f} GB free, waiting 60 s")
        time.sleep(60)


class BallpointBreachAdapter(Adapter):
    name = "ballpoint_breach"
    tier = "T1"
    engine = "three.js (browser, headless Edge + CDP)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._t0_tick = 0
        self._t0_time = 0.0
        self._steps = 0
        self._done = False
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"max_steps": 0, "connect_timeout": 120.0, "log_path": None,
                       "port_block": PORT_BLOCK, "hook_dir": None, "dist_root": None, "ufa_bugs": [],
                       "bug_obs": False, **(config or {})}
        # Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
        self._fix = enabled_groups(config)
        # Bug tools (ufa/bugs, rollout 2026-11-08). All keys default to the shipped behaviour:
        # ``hook_dir`` runs another copy of hook/ (the bug tools' copy, whose driver also passes
        # UFA_BUGS into the page URL and answers an ``eval`` read); ``dist_root`` serves another
        # build (the patched or sabotage copy's dist); ``ufa_bugs`` is the single guard list,
        # given to the driver as the environment variable UFA_BUGS (empty: no variable);
        # ``bug_obs`` adds read-only observation facts after each step (needs that driver).
        hook_dir = Path(self.config["hook_dir"]) if self.config.get("hook_dir") else HOOK
        dist = Path(self.config["dist_root"]) if self.config.get("dist_root") else DIST
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        self._bug_obs = bool(self.config.get("bug_obs"))
        if self.config.get("dist_root") is None and not (DIST / "index.html").exists():
            subprocess.run([sys.executable, str(HOOK / "apply_hook.py"), "apply"], check=True)
        edge = next((p for p in EDGE_CANDIDATES if Path(p).exists()), None)
        node = shutil.which("node")
        if edge is None or node is None:
            raise RuntimeError(f"need Edge and Node (edge={edge}, node={node})")
        memory_guard()
        lo, hi = self.config["port_block"]
        http_port = find_free_port(lo, hi)
        cdp_port = find_free_port(http_port + 1, hi)
        ctl_port = find_free_port(cdp_port + 1, hi)
        profile = WORK.parent / f"R52200-edge-profile-{cdp_port}"
        profile.mkdir(parents=True, exist_ok=True)
        self._profile = str(profile)
        log = self.config.get("log_path") or str(WORK.parent / "R52200-driver.log")
        self._procs = ProcessGroup(label=self.name)
        edge_proc = self._procs.start(
            [edge, "--headless=new", f"--remote-debugging-port={cdp_port}",
             "--remote-debugging-address=127.0.0.1", f"--user-data-dir={profile}",
             "--no-first-run", "--no-default-browser-check", "--disable-extensions",
             "--disable-background-networking", "--disable-sync", "--mute-audio",
             "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
             "--disable-backgrounding-occluded-windows", "--enable-unsafe-swiftshader",
             "--use-angle=swiftshader", "--window-size=960,540", "about:blank"],
            log_path=log)
        drv = self._procs.start(
            [node, str(hook_dir / "driver.mjs"), "--dist", str(dist), "--hook", str(hook_dir),
             "--http", str(http_port), "--cdp", str(cdp_port), "--ctl", str(ctl_port)],
            cwd=hook_dir, log_path=log, env=({"UFA_BUGS": ",".join(bugs)} if bugs else None))
        self._ch = JsonLineChannel.connect(
            "127.0.0.1", ctl_port, timeout=float(self.config["connect_timeout"]), io_timeout=60.0,
            alive=lambda: drv.poll() is None)  # the Edge launcher stub may exit 0 and hand over to its real browser process; the driver exits when CDP closes
        hello = self._call({"cmd": "hello"})
        self._sens = float(hello.get("sens", 0.00185))

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed)})
        self._t0_tick = int(raw["tick"])
        self._t0_time = float(raw["game_time_s"])
        self._steps = 0
        self._done = False
        self._last = self._to_canonical(raw)
        self._add_bug_obs(self._last)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last

    def _add_bug_obs(self, obs: dict[str, Any]) -> None:
        """``bug_obs``: read-only facts for the bug oracles. ``reload_active`` from the
        weapon phase the hook already reports; the grapple state and the supply points read
        from the game object through the bug tools' driver (``eval``, no write)."""
        if not getattr(self, "_bug_obs", False):
            return
        ex = obs.setdefault("extra", {})
        ex["reload_active"] = ex.get("weapon_phase") == "reloading"
        r = self._call({"cmd": "eval", "expr": (
            "(()=>{const g=window.__UFA_GAME__;return {grapple:!!g.grapple.active,"
            "supplies:g.supplies.supplies.map(s=>({id:s.point.id,kind:s.point.kind,"
            "p:[s.point.position.x,s.point.position.y,s.point.position.z],cd:s.cooldown,"
            "rs:s.point.respawnSeconds}))};})()")})
        ex["grapple_active"] = bool(r.get("grapple"))
        ex["supplies"] = [{"id": u["id"], "kind": u["kind"], "pos": [float(u["p"][0]), float(-u["p"][2]), float(u["p"][1])],
                           "game_pos": u["p"], "available": float(u["cd"]) <= 0, "cooldown": u["cd"],
                           "respawn_s": u["rs"]} for u in r.get("supplies", [])]
        if fix_on(self._fix, "items"):
            ex["items"] = supply_items(ex["supplies"])

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if self._done and self._last is not None:
            # Episode already over: the game is frozen in its defeat/victory screen.
            obs = dict(self._last)
            obs["events"] = []
            return obs, []
        if getattr(action, "look", None) is not None:
            # Contract 1.1: a continuous look (dyaw, dpitch) in degrees for the step. turn and pitch
            # are 0 then. The hook spreads it evenly over the step's 8 updatePlaying calls as the
            # game's own lookX/lookY mouse delta, so PlayerController applies it per tick (rate,
            # never one snap) and clamps pitch to +-0.485 pi itself. Positive dyaw = left = yaw up.
            turn = math.radians(float(action.look[0]))
            pitch = math.radians(float(action.look[1]))
        else:
            turn = math.radians(TURN_DEG[action.turn])
            pitch = math.radians(PITCH_DEG[action.pitch])
        raw = self._call({"cmd": "step", "action": action.to_dict(), "turn": turn, "pitch": pitch})
        self._steps += 1
        self._last = self._to_canonical(raw)
        self._add_bug_obs(self._last)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        self._done = self._last["episode"]["done"]
        return self._last, self._last["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.request({"cmd": "close"}, timeout=5.0)
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None
        self._kill_profile_edge()

    def _kill_profile_edge(self) -> None:
        """Kill (by PID) any Edge process still using THIS run's profile directory."""
        prof = getattr(self, "_profile", None)
        if not prof or sys.platform != "win32":
            return
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | Where-Object "
              "{ $_.CommandLine -like '*" + prof.replace("'", "''") + "*' } | ForEach-Object "
              "{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
        try:
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=60)
        except Exception:
            pass
        self._profile = None

    def capabilities(self) -> dict[str, Any]:
        bug_obs = self.config.get("bug_obs")
        fixed = {
            **({"extra.reload_active": "authoritative"}
               if fix_on(self._fix, "events") and not bug_obs else {}),
            **({"extra.items": "authoritative"}
               if fix_on(self._fix, "items") and (bug_obs or HOOK_SENDS_SUPPLIES) else {})}
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "reload", "use", "next_weapon"],
            obs={**({"extra.reload_active": "authoritative"} if self.config.get("bug_obs") else {}),
                 "self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.fov_deg": "authoritative", "self.crouched": "absent",
                 "self.armor": "absent", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative", **fixed},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=16 / 9, look=True, target_height=TARGET_HEIGHT,
            notes=("Browser game under headless Edge, stepped through the game's own updatePlaying(1/60) "
                   "8 times per control step. No crouch exists in the game. `use` fires the grapple (Q). "
                   "`next_weapon` cycles the weapon wheel. Units are three.js world units, which the game "
                   "scales as metres (eye 1.58, walk 8.4/s). Enemies are AI (`enemy_ai`); all of them are "
                   "listed, los from the game's own ArenaQueries.hasLineOfSight from the camera."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=60.0)
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(f"game error: {str(reply['error'])[:500]}")
        return reply

    @staticmethod
    def _p(v: list[float]) -> list[float]:
        return [float(v[0]), float(-v[2]), float(v[1])]

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        obs = empty_obs()
        tick = int(raw["tick"]) - self._t0_tick
        obs["tick"] = tick
        obs["game_time_s"] = round(float(raw["game_time_s"]) - self._t0_time, 6)
        s = raw["self"]
        mode = raw["mode"]
        alive = float(s["hp"]) > 0 and mode != "defeat"
        obs["self"].update({
            "pos": self._p(s["pos"]), "vel": self._p(s["vel"]),
            "yaw_deg": wrap_deg(math.degrees(float(s["yaw"])) + 90.0),
            "pitch_deg": max(-90.0, min(90.0, math.degrees(float(s["pitch"])))),
            "hp": float(s["hp"]), "hp_max": float(s["hp_max"]), "armor": None,
            "weapon": s["weapon"],
            "ammo_mag": None if s["mag"] is None else int(s["mag"]),
            "ammo_reserve": None if s["reserve"] is None else int(s["reserve"]),
            "alive": bool(alive), "crouched": None, "fov_deg": float(s["fov"]),
        })
        obs["actors"] = [{
            "id": a["id"], "kind": "enemy_ai", "team": "enemy", "pos": self._p(a["pos"]),
            "hp": float(a["hp"]), "alive": bool(a["alive"]), "hostile": True, "los": a["los"],
            "type": a["kind"], "state": a["state"], "hp_max": float(a["hp_max"]),
        } for a in raw["actors"]]
        # Contract convention: the agent is "self" (the hook's own label is "player").
        me = lambda v: "self" if v == "player" else v
        obs["events"] = [make_event(e["type"], int(e["tick"]) - self._t0_tick, me(e.get("source")),
                                    me(e.get("target")),
                                    None if e.get("amount") is None else float(e["amount"]),
                                    e.get("detail"))
                         for e in raw["events"]]
        max_steps = int(self.config.get("max_steps") or 0)
        if mode == "defeat":
            obs["episode"] = {"done": True, "reason": "death"}
        elif mode == "victory":
            obs["episode"] = {"done": True, "reason": "victory"}
        elif max_steps and self._steps >= max_steps:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        ex = dict(raw.get("extra") or {})
        # Rifle is automatic. Shotgun, revolver and sniper (fireMode 'semi') and the katana ('melee')
        # act on the trigger's rising edge only (WeaponSystem.ts triggerPressed), so a held fire gives one shot.
        ex["fire_needs_release"] = s["weapon"] != "rifle"
        ex.update({"mode": mode, "grounded": s.get("grounded"), "weapon_phase": s.get("phase"),
                   "camera_yaw_deg": wrap_deg(math.degrees(float(s["cam_yaw"])) + 90.0),
                   "camera_pitch_deg": math.degrees(float(s["cam_pitch"])),
                   "eye": self._p(s["eye"]), "aspect": s.get("aspect"), "units": "three.js world units (metre scale)"})
        obs["extra"] = ex
        if self._fix:
            self._apply_fixes(obs, raw)
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    def _apply_fixes(self, obs: dict[str, Any], raw: dict[str, Any]) -> None:
        """Adapter fixes of 2026-11-14. ``events``: extra.reload_active from the weapon
        phase the hook always sends (the same rule ``bug_obs`` uses), and the pickup event's
        supply kind copied into ``detail.kind`` (the hook puts the kind in ``target``).
        ``items``: supply points when the hook sends them (``raw["supplies"]``, game frame,
        the shape of the bug tools' read: id, kind, p, cd, rs); see HOOK_SENDS_SUPPLIES."""
        ex = obs["extra"]
        if fix_on(self._fix, "events"):
            ex["reload_active"] = ex.get("weapon_phase") == "reloading"
            for e in obs["events"]:
                d = e.get("detail")
                if e.get("type") == "pickup" and isinstance(d, dict) and "kind" not in d                         and isinstance(e.get("target"), str):
                    d["kind"] = e["target"]
        if fix_on(self._fix, "items") and isinstance(raw.get("supplies"), list):
            ex["items"] = supply_items([
                {"id": u["id"], "kind": u["kind"], "pos": self._p(u["p"]), "cooldown": u["cd"],
                 "respawn_s": u.get("rs")} for u in raw["supplies"]])

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own WebGL frame (first person), rendered and captured by CDP."""
        if self._ch is None:
            return False
        r = self._call({"cmd": "screenshot", "path": str(Path(path).resolve())})
        return bool(r.get("ok"))


ADAPTER_CLASS = BallpointBreachAdapter
