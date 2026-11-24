"""UFA adapter for AssaultCube v1.3.0.2 (Lockdown Edition RC1, Cube engine derivative).

Tier T1. A C++ hook (``hook/ufa_hook.cpp``) is compiled into a WORKING COPY of the game
(``D:\\fps-slr\\adapters\\work\\N0041\\ac``) by ``hook/apply.sh``. The hook is inert unless
``UFA_PORT`` is set; when set it replaces the shipped real-time main loop with a lockstep loop
on a virtual clock and serves one TCP connection (127.0.0.1:UFA_PORT inside WSL, reachable from
Windows through WSL localhost forwarding).

The client runs in WSL Ubuntu on Xvfb display :304 (offscreen, never on the desktop). The match
is the game's own offline Bot Deathmatch (mode 8, BDM) on ``ac_complex`` with the shipped bots
(``source/src/bot/``) added through the game's own ``addbot`` command.

Frame conversion (Cube is left-handed seen from above: forward = (cos(yaw-90), sin(yaw-90))):
  canonical x = ac x, canonical y = -ac y, z = ac z (up);
  canonical yaw = 90 - ac yaw (wrapped); pitch has the same sign (positive up);
  ``self.pos`` is the feet (ac eye minus the current eyeheight), units are AssaultCube units
  (one world grid square; standing eye height 4.5 units, about 2.8 units per metre).
"""
from __future__ import annotations

import os
import struct
import subprocess
import time
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, win_to_wsl_path)
from ufa.contract import PITCH_DEG, TURN_DEG, Action, make_event, wrap_deg
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa import items_claim_r20261124 as _items   # erratum 2026-11-24, H417 option C

UID = "N0041"
PORT_BLOCK = (40080, 40099)
XVFB_DISPLAY = 304
WORK_WSL = "/mnt/d/fps-slr/adapters/work/N0041/ac"
BINARY = "./bin_unix/linux_64_client_ufa"
HOME_DIR = "home_ufa"          # relative to WORK_WSL, created by the client on first run
HOOK_DIR = Path(__file__).resolve().parent / "hook"

STAND_EYE = 4.5                # playerent maxeyeheight (entity.h)
UNITS_PER_M = 2.8              # standing eye 4.5 units ~ 1.6 m (approximate, no official scale)
CS_ALIVE, CS_DEAD = 0, 1
HP_MAX = 100.0
# Torso centre above an actor's feet: the body hit cylinder in weapon.cpp intersect() runs from
# the feet to the eye (height eyeheight = 4.5 standing), so its middle is 2.25 units up.
TARGET_HEIGHT = 2.25


def _free_gb() -> float:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                           capture_output=True, text=True, timeout=30)
        return int(r.stdout.strip()) / 1024 / 1024
    except Exception:
        return 99.0


class AssaultCubeAdapter(Adapter):
    name = "assaultcube"
    tier = "T1"
    engine = "assaultcube-1.3 (cube)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._raw: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "ac_complex", "mode": 8, "bots": 3, "skill": "medium",
                       "render": False, "width": 640, "height": 480, "connect_timeout": 90.0,
                       "max_steps": 0, "memory_guard": True,
                       # rollout 2026-11-08 bug keys. Defaults are the adapter's own runtime and an
                       # empty cause list, so a launch without them is unchanged.
                       "binary": BINARY, "ufa_bugs": [], "claim_items": False,
                       **(config or {})}
        self._fix = enabled_groups(config)
        # erratum 2026-11-24 (H417 option C): the items group claims extra.items only on a build that
        # sends it. Decided once here from the binary the config names (ufa/items_claim_r20261124.py)
        self._items_build = _items.decide(self.name, self.config, self._fix, self.config["binary"], WORK_WSL)
        if self.config["memory_guard"]:
            for _ in range(10):
                if _free_gb() >= 6.0:
                    break
                time.sleep(60)
            if _free_gb() < 4.0:
                raise RuntimeError("memory guard: less than 4 GB free, not starting the game")
        self._procs = ProcessGroup(label=self.name)
        w, h = int(self.config["width"]), int(self.config["height"])
        self._xvfb = Xvfb(XVFB_DISPLAY, self._procs, width=w, height=h)
        _wait_display_free(XVFB_DISPLAY)
        self._xvfb.start()
        port = find_free_port(*PORT_BLOCK)
        env = {**self._xvfb.env(), "UFA_PORT": str(port), "LIBGL_ALWAYS_SOFTWARE": "1",
               "ALSOFT_DRIVERS": "null", "SDL_AUDIODRIVER": "dummy"}
        bugs = _bugs_str(self.config.get("ufa_bugs"))
        if bugs:
            env["UFA_BUGS"] = bugs        # read once by the guarded game code; absent when nothing is armed
        proc = self._procs.start([str(self.config["binary"]), f"--home={HOME_DIR}", "--init", "-t0", f"-w{w}", f"-h{h}"],
                                 cwd=WORK_WSL, env=env, wsl=True,
                                 log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        c = self.config
        raw = self._call(f"reset {int(seed)} {int(c['mode'])} {int(c['bots'])} {c['skill']} {c['map']}", 180.0)
        self._steps = 0
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, detail={"map": raw["map"], "mode": raw["mode"],
                                                                     "bots": int(c["bots"])}))
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        mv = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, 1), 4: (0, -1)}[action.move]
        if action.look is not None:               # contract 1.1: turn and pitch are 0 here
            dyaw_ac, dpitch = -float(action.look[0]), float(action.look[1])
        else:
            dyaw_ac = -TURN_DEG[action.turn]      # canonical left (+) is ac yaw decreasing
            dpitch = PITCH_DEG[action.pitch]
        # the hook spreads dyaw and dpitch evenly over the step's 8 engine frames (ruling R10)
        raw = self._call(f"step {mv[0]} {mv[1]} {dyaw_ac:.4f} {dpitch:.4f} {int(action.fire)} "
                         f"{int(action.jump)} {int(action.crouch)} {int(action.reload)} "
                         f"{int(action.next_weapon)} {1 if self.config.get('render') else 0}")
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        self._last = obs
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._send_raw("quit")
                self._ch.recv(timeout=5.0)
            except Exception:
                pass
            try:
                self._ch.close()
            except Exception:
                pass
            self._ch = None
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        w, h = int(self.config.get("width", 640)), int(self.config.get("height", 480))
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative",
                 **({"extra.items": "authoritative"} if (self.config.get("claim_items")
                                                           or fix_on(self._fix, "items")) else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=STAND_EYE, aspect=w / h, look=True, target_height=TARGET_HEIGHT,
            notes=("AssaultCube 1.3.0.2 rebuilt from the release source in WSL with a lockstep C++ "
                   "hook (UFA_PORT); offline Bot Deathmatch with the shipped bots. Events come from "
                   "the game's own cubescript hooks onHit/onKill/onPickup/onSpawn bound to a C++ "
                   "command, and weapon_fired from the pstatshots counter. The game has no use "
                   "action. A dead player is respawned through the game's own tryrespawn(). "
                   "fov_deg is the vertical fov derived from the horizontal dynfov() and the aspect. "
                   "Same-seed runs reproduce after the 2026-11-03 fixes, see ADAPTER.md section 4. Bot "
                   "heads have no hit sphere unless render is on, because the game only computes it in "
                   "the render pass. Audio and the package server ping are disabled by config. "
                   "Contract 1.1: look, and every discrete turn and pitch, are applied as a rate of "
                   "one eighth per engine frame over the step's 8 frames; target_height 2.25 is the "
                   "middle of the body hit cylinder; game_time_s is the engine's lastmillis."))
        caps = _items.drop(caps, getattr(self, "_items_build", None))   # erratum 2026-11-24, H417
        return mark_caps(caps, self._fix)

    # ------------------------------------------------------------------ internals
    def _call(self, line: str, timeout: float = 60.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._send_raw(line)
        reply = self._ch.recv(timeout=timeout)
        if not isinstance(reply, dict) or "error" in reply:
            raise RuntimeError(f"game error: {reply!r}")
        self._raw = reply
        return reply

    def _send_raw(self, line: str) -> None:
        """The hook speaks text commands; JsonLineChannel.send would JSON-quote them."""
        self._ch.sock.settimeout(30.0)
        self._ch.sock.sendall((line + "\n").encode())

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        obs = self._to_canonical_census(raw)
        return apply_fixes(obs, self._fix) if self._fix else obs

    def _to_canonical_census(self, raw: dict[str, Any]) -> dict[str, Any]:
        p = raw["p"]
        ox, oy, oz = p["o"]
        alive = p["state"] == CS_ALIVE
        team_mode = bool(raw.get("teammode"))
        selfd = {
            "pos": [ox, -oy, oz - float(p["eyeheight"])],
            "yaw_deg": wrap_deg(90.0 - p["yaw"]),
            "pitch_deg": max(-90.0, min(90.0, p["pitch"])),
            "vel": [p["vel"][0], -p["vel"][1], p["vel"][2]],
            "hp": float(p["health"]), "hp_max": HP_MAX, "armor": float(p["armour"]),
            "weapon": p["gunname"], "ammo_mag": int(p["mag"]), "ammo_reserve": int(p["ammo"]),
            "alive": alive, "crouched": bool(p["crouching"]), "fov_deg": float(raw["fovy"]),
        }
        actors = []
        for d in raw["others"]:
            dx, dy, dz = d["o"]
            dalive = d["state"] == CS_ALIVE
            actors.append({"id": f"c{d['cn']}", "kind": "bot" if d["type"] == 1 else "player",
                           "team": str(d["team"]),
                           "pos": [dx, -dy, dz - float(d["eyeheight"])], "hp": float(d["health"]),
                           "alive": dalive,
                           "hostile": (d["team"] != p["team"]) if team_mode else True,
                           "los": bool(d["los"]) if dalive else False,
                           "name": d["name"], "weapon": d["gunname"], "frags": d["frags"]})
        events = [make_event(e["type"], int(e["tick"]), *_agent_ids(e), e.get("amount"), e.get("detail"))
                  for e in raw.get("events", [])]
        done = bool(raw.get("intermission"))
        return {
            "tick": int(raw["tick"]), "game_time_s": raw["millis"] / 1000.0,
            "self": selfd, "actors": actors, "events": events,
            "episode": {"done": done, "reason": "intermission" if done else None},
            "extra": {"map": raw["map"], "mode": raw["mode"], "frags": p["frags"], "deaths": p["deaths"],
                      "shots": p["shots"], "onfloor": bool(p["onfloor"]), "fov_h_deg": raw["fovh"],
                      "fire_needs_release": bool(p.get("needs_release", 0)),
                      "eye_pos_ac": p["o"], "yaw_ac": p["yaw"], "eye_height_now": float(p["eyeheight"]),
                      **({"items": [{"id": int(it["id"]), "kind": str(it["kind"]),
                                     "pos": [float(it["o"][0]), -float(it["o"][1]), float(it["o"][2])],
                                     "available": bool(it["sp"]), "respawn_s": None}
                                    for it in raw["items"]]} if "items" in raw else {}),
                      "units": "assaultcube units (pos = feet; actor pos = feet)"},
        }

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render the agent's own first-person view in the game and write it as PNG."""
        if self._ch is None:
            return False
        out = Path(path).resolve()
        ppm = out.with_suffix(".ppm")
        r = self._call(f"shot {win_to_wsl_path(ppm)}", 60.0)
        if not r.get("ok") or not ppm.exists():
            return False
        _ppm_to_png(ppm, out)
        ppm.unlink(missing_ok=True)
        return out.exists()


def _agent_ids(e: Mapping[str, Any]) -> tuple[Any, Any]:
    """The hook names the agent "player"; the contract's agent id is "self" (contract 1.1 pass).
    Friendly fire by the agent (team modes only) carries source null from the hook, which the core
    would credit to the agent, so it is given the source "friendly_fire" instead."""
    src, tgt = e.get("source"), e.get("target")
    det = e.get("detail")
    if isinstance(det, Mapping) and det.get("friendly_fire") and src is None:
        src = "friendly_fire"
    return ("self" if src == "player" else src), ("self" if tgt == "player" else tgt)


def _ppm_to_png(src: Path, dst: Path) -> None:
    data = src.read_bytes()
    parts = data.split(b"\n", 3)
    w, h = (int(x) for x in parts[1].split())
    px = parts[3]
    raw = b"".join(b"\x00" + px[y * w * 3:(y + 1) * w * 3] for y in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    dst.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


ADAPTER_CLASS = AssaultCubeAdapter


# ------------------------------------------------------------------ adapter fixes 2026-11-14
# Off by default (ufa/adapter_fixes.py). Observation only, read from what the hook already sends.
#: The first argument of the game's own onPickup hook (source/src/entities.cpp, "0: clips, ammo
#: box, 2: grenade, health, 4: helmet, armour, 6: akimbo", that is e.type - I_CLIPS).
AC_PICKUP_KINDS = ("clips", "ammo", "grenade", "health", "helmet", "armour", "akimbo")
MELEE_WEAPONS = ("knife",)    # the knife uses no ammunition, the game keeps a magazine of 1


def apply_fixes(obs: dict[str, Any], groups: frozenset[str] | set[str]) -> dict[str, Any]:
    """The census observation with the switched on fix groups applied (a new dict).

    events : a pickup whose detail has only the hook's item number gets the plain ``kind``, a
             team hit marked ``friendly_fire`` also carries the contract word ``friendly``, and
             the knife reports a null magazine and reserve.
    """
    out = dict(obs)
    if fix_on(groups, "events"):
        evs = []
        for e in out.get("events") or []:
            d = e.get("detail")
            if isinstance(d, dict):
                nd = dict(d)
                it = nd.get("item")
                if (e.get("type") == "pickup" and not nd.get("kind") and isinstance(it, int)
                        and 0 <= it < len(AC_PICKUP_KINDS)):
                    nd["kind"] = AC_PICKUP_KINDS[it]
                if nd.get("friendly_fire") and "friendly" not in nd:
                    nd["friendly"] = True
                if nd != d:
                    e = {**e, "detail": nd}
            evs.append(e)
        out["events"] = evs
        s = dict(out.get("self") or {})
        if s.get("weapon") in MELEE_WEAPONS:
            s["ammo_mag"] = None
            s["ammo_reserve"] = None
        out["self"] = s
    return out


def _bugs_str(v: Any) -> str:
    """The armed cause list as UFA_BUGS (comma separated ids). Empty means nothing armed."""
    if not v:
        return ""
    if isinstance(v, str):
        return v
    return ",".join(str(x) for x in v)


def _wait_display_free(display: int, timeout_s: float = 30.0) -> None:
    """Wait while this adapter's own display lock is held by an Xvfb that is still exiting
    (rollout 2026-11-08). A harness wait only. It never kills a process. A stale lock of this adapter's own display, whose
    process is dead, is removed."""
    from ufa.base import run_wsl
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        # a lock whose Xvfb is gone (killed without cleanup) is stale: only this adapter uses this
        # display number, so its stale lock and socket are removed; a live Xvfb is never touched
        r = run_wsl(f"f=/tmp/.X{display}-lock; if [ -e $f ]; then p=$(tr -d ' ' < $f); "
                    f"if kill -0 $p 2>/dev/null; then echo busy; else rm -f $f /tmp/.X11-unix/X{display}; echo stale; fi; "
                    f"else echo free; fi", timeout=20)
        if "busy" not in str(r.stdout):
            return
        time.sleep(1.0)
