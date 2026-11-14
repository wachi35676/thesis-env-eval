"""UFA adapter for AudioQuake (AGRIP), ZQuake engine, tier T1 (in-engine C hook).

The hook (``hook/ufa_hook.c``, applied by ``hook/apply.py`` to a WORKING COPY of the
ZQuake source and built in WSL Ubuntu) turns the Linux GL client into a lockstep
server for one TCP client when ``UFA_PORT`` is set:

* one control step = 8 engine frames of 1/60 s = 133.3 ms of game time, driven by
  ``Host_Frame`` from inside the engine, so the game runs as fast as the CPU allows;
* the player's inputs are written straight into the client's ``kbutton_t`` state and
  ``cl.viewangles`` (the same path the keyboard and mouse use);
* the observation is read from the integrated server's edicts (authoritative), the
  line-of-sight flag is the server's own ``SV_Trace`` from the player's eye;
* events are derived per engine frame from authoritative counters (health, frags,
  deadflag, ammo, ``attack_finished``, items, ``dmg_inflictor``).

The game runs under Xvfb display :306 inside WSL with drawing skipped (``ufa_norender``);
a screenshot asks the hook to draw one frame and grabs the virtual display.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, win_to_wsl_path)
from ufa.contract import Action, make_event, wrap_deg

WORK = Path(r"D:\fps-slr\adapters\work\R00305")
BINARY = WORK / "zquake" / "release-x86_64" / "zquake-glx"
DATA = WORK / "data"
PORT_BLOCK = (40120, 40140)
XVFB_DISPLAY = 306
VID_W, VID_H = 640, 480
FRAMES_PER_STEP = 8

TURN = {0: 0.0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5}     # left increases yaw
PITCH = {0: 0.0, 1: 9.2, 2: -9.2}
MOVE = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, -1), 4: (0, 1)}  # (forward, side)
NEXT_WEAPON_IMPULSE = 10

#: Quake items bit -> weapon name (QuakeC defs.qc IT_*)
WEAPONS = {1: "shotgun", 2: "super_shotgun", 4: "nailgun", 8: "super_nailgun",
           16: "grenade_launcher", 32: "rocket_launcher", 64: "lightning", 4096: "axe"}
#: the hook's ammo array order (shells, nails, rockets, cells), defs.qc ammo_* fields
AMMO_NAMES = ("shells", "nails", "rockets", "cells")
#: IT_SHELLS..IT_CELLS name only the current weapon's ammo type (the hook masks them too)
AMMO_TYPE_BITS = 0xF00
#: IT_ARMOR1..IT_ARMOR3 and IT_SUPERHEALTH (defs.qc), named by the armor and health rows
ARMOR_HEALTH_BITS = 8192 | 16384 | 32768 | 65536


def pickup_kinds(prev: Mapping[str, Any] | None, now: Mapping[str, Any] | None) -> list[str]:
    """adapter fix "events": what a pickup event was, from the step's change in the player
    fields the hook already sends (items bits, the ammo array, health, armor). The hook names
    no kind (its detail is null). Plain words derived from defs.qc names, in a fixed order."""
    if not prev or not now:
        return []
    gained = int(now.get("items") or 0) & ~int(prev.get("items") or 0) & ~AMMO_TYPE_BITS
    kinds = ["weapon_" + name for bit, name in sorted(WEAPONS.items()) if gained & bit]
    if float(now.get("armor") or 0) > float(prev.get("armor") or 0):
        kinds.append("armor")
    if float(now.get("health") or 0) > float(prev.get("health") or 0):
        kinds.append("health")
    for name, a, b in zip(AMMO_NAMES, prev.get("ammo") or [], now.get("ammo") or []):
        if float(b) > float(a):
            kinds.append("ammo_" + name)
    if gained & ~sum(WEAPONS) & ~ARMOR_HEALTH_BITS:
        kinds.append("item")
    return kinds


def _mem_free_gb() -> float:
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))  # type: ignore[attr-defined]
        return m.ullAvailPhys / 2 ** 30
    except Exception:
        return 99.0


class AudioQuakeAdapter(Adapter):
    name = "audioquake"
    tier = "T1"
    engine = "zquake"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._last_self: dict[str, Any] | None = None
        self._last_eye: float | None = None
        self._t0 = 0.0
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour
        self._fx_prev: dict[str, Any] | None = None   # the last raw player fields, for pickup kinds

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "agdm01", "warm_frames": 60, "max_steps": 0,
                       "mode": "deathmatch 1; coop 0; teamplay 0; maxclients 8; "
                               "fraglimit 0; timelimit 0",
                       "connect_timeout": 60.0, "render": False, **(config or {})}
        self._fix = enabled_groups(config)
        if not BINARY.exists():
            raise RuntimeError(f"hooked binary missing: run python ufa/adapters/audioquake/hook/apply.py apply ({BINARY})")
        # Ruling H20 (2), 2026-11-10: config "engine" (a WSL path) selects a private engine build, the
        # one with the observation only item list (bugs/make_h20.py), and config "item_list" (default
        # off) asks it for the list. Both absent, the launch and every observation are as before.
        for _ in range(10):                       # memory guard (brief): >= 6 GB, never < 4 GB
            if _mem_free_gb() >= 6.0:
                break
            time.sleep(60)
        if _mem_free_gb() < 4.0:
            raise RuntimeError("less than 4 GB free memory: refusing to start the game")
        lo, hi = self.config.get("port_block", PORT_BLOCK)
        port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config.get("display", XVFB_DISPLAY)), self._procs,
                          width=VID_W, height=VID_H)
        self._xvfb.start()
        env = dict(self._xvfb.env())
        env["UFA_PORT"] = str(port)
        if self.config["render"]:
            env["UFA_RENDER"] = "1"
        if self.config.get("item_list"):
            env["UFA_ITEMS"] = "1"
        # Injected-bug builds (ufa/adapters/audioquake/bugs, rollout 2026-11-08): config "data_dir"
        # (a WSL path) selects a build's own data directory. Absent, the launch is exactly as before.
        data = str(self.config["data_dir"]) if self.config.get("data_dir") else win_to_wsl_path(DATA)
        proc = self._procs.start(
            [str(self.config.get("engine") or win_to_wsl_path(BINARY)), "-basedir", data, "-game", "oq", "-nosound", "-nocdaudio",
             "-width", str(VID_W), "-height", str(VID_H), "-window",
             "-ip", "127.0.0.1", "-port", str(port),     # UDP sockets on loopback, in our block
             "+set", "cl_writecfg", "0"],
            wsl=True, env=env, cwd=data, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)
        self._raw("C " + str(self.config["mode"]))
        if self.config.get("bugs_bits") is not None:
            # the UFA_BUGS guard list as a bit mask on the user cvar ufa_bugs, which the QuakeC
            # reads once per map load in worldspawn. Sent before the first map load.
            bits = self.config["bugs_bits"]
            mask = 0
            for cid in self.config.get("ufa_bugs") or []:
                if cid not in bits:
                    raise RuntimeError(f"no guard bit for armed id {cid!r}")
                mask |= 1 << int(bits[cid])
            self._raw(f"C set ufa_bugs {mask}")
        # The first map after launch goes through the full connect path; every later one is a
        # reconnect, which consumes a different number of frames (and rand() calls). Burn the
        # first so that all real episodes share one path and the same seed replays exactly.
        self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} 0", timeout=120.0)

    def reset(self, seed: int) -> dict[str, Any]:
        self._raw("C " + str(self.config["mode"]))
        raw = self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} {int(self.config['warm_frames'])}",
                        timeout=120.0)
        if raw.get("status") != "ok" or raw.get("self") is None:
            raise RuntimeError(f"reset did not spawn the player: {raw.get('status')}")
        self._steps = 0
        self._last_self = None
        self._last_eye = None
        self._fx_prev = None
        self._t0 = float(raw["sv_time"])       # game_time_s counts from the reset observation
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, None, "self", None,
                                           {"map": raw.get("map"), "seed": int(seed)}))
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        fwd, side = MOVE.get(action.move, (0, 0))
        imp = NEXT_WEAPON_IMPULSE if action.next_weapon else 0
        if action.look is not None:
            # contract 1.1 look: the hook spreads dyaw/dpitch evenly over the step's 8 frames
            # (cmd_step adds dyaw/8 per frame, never one snap); turn and pitch are 0 here.
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN.get(action.turn, 0.0), PITCH.get(action.pitch, 0.0)
        raw = self._raw(f"S {dyaw:.6f} {dpitch:.6f} {fwd} {side} "
                        f"{int(bool(action.fire))} {int(bool(action.jump))} {int(bool(action.use))} {imp}")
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
                self._ch.sock.sendall(b"Q\n")
            except Exception:
                pass
            self._ch.close()
            self._ch = None
            time.sleep(0.3)
        if self._procs is not None:
            self._procs.close()
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        return mark_caps(self._capabilities(), self._fix)

    def _capabilities(self) -> dict[str, Any]:
        A = "authoritative"
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "next_weapon"],
            obs={"self.pos": A, "self.yaw_deg": A, "self.pitch_deg": A, "self.vel": A,
                 "self.hp": A, "self.armor": A, "self.weapon": A, "self.ammo_reserve": A,
                 "self.alive": A, "self.fov_deg": A, "actors": A, "actors.los": A,
                 "events": "derived",
                 **({"extra.items": A} if self.config.get("item_list") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=32.0, fov_deg=True, los=True,
            eye_height=22.0, aspect=VID_W / VID_H, look=True, target_height=4.0,
            notes=("ZQuake GL client with an in-engine C hook (UFA_PORT); lockstep 8 x 1/60 s frames "
                   "per step under Xvfb :306 with drawing skipped. Quake has no crouch, no reload "
                   "and no use action (doors open on touch; button1 only respawns), so those are "
                   "no-ops. ammo_mag is null (no magazines); ammo_reserve is the current weapon's "
                   "ammo. units_per_m=32 is approximate (player hull 56 units tall). Events are "
                   "derived per engine frame from authoritative server counters. game_time_s is "
                   "the engine's sv.time since reset. extra.eye_height_now is the edict's view_ofs "
                   "(22 while alive, the game has no stances). look is applied as a rate, dyaw/8 and "
                   "dpitch/8 per engine frame, pitch clamped to cl.minpitch/cl.maxpitch. "
                   "target_height=4 is the centre of the player bounding box (-24..+32), which "
                   "is the box the server traces shots against. No aim-down-sights in Quake."))

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None or self._xvfb is None:
            return False
        try:
            self._raw("D")
            return self._xvfb.screenshot(path)
        except Exception:
            return False

    # ------------------------------------------------------------------ internals
    def _raw(self, line: str, timeout: float = 60.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.settimeout(timeout)
        self._ch.sock.sendall((line + "\n").encode("ascii", "replace"))
        reply = self._ch.recv(timeout)
        if reply.get("status") == "error":
            raise RuntimeError(f"hook error: {reply.get('error')}")
        return reply

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        frame = int(raw.get("frame", 0))
        w, h = raw.get("vid_w") or VID_W, raw.get("vid_h") or VID_H
        fov_x = float(raw.get("fov_x") or 90.0)
        fov_y = math.degrees(2 * math.atan(math.tan(math.radians(fov_x) / 2) * h / w))
        s = raw.get("self")
        if s is not None:
            dead = bool(s["deadflag"]) or s["health"] <= 0
            ang = s["v_angle"]
            weapon = WEAPONS.get(int(s["weapon"]), f"weapon_{int(s['weapon'])}" if s["weapon"] else None)
            me = {"pos": [float(v) for v in s["pos"]],
                  "yaw_deg": wrap_deg(float(ang[1])),
                  "pitch_deg": max(-90.0, min(90.0, -float(ang[0]))),
                  "vel": [float(v) for v in s["vel"]],
                  "hp": float(s["health"]), "hp_max": float(s["max_health"]) or 100.0,
                  "armor": float(s["armor"]), "weapon": weapon,
                  "ammo_mag": None,
                  "ammo_reserve": int(s["currentammo"]) if weapon not in (None, "axe") else None,
                  "alive": not dead, "crouched": None, "fov_deg": fov_y}
            self._last_self = me
            self._last_eye = float(s["view_ofs"])
        elif self._last_self is not None:
            me = dict(self._last_self)
        else:
            me = {"pos": [0.0, 0.0, 0.0], "yaw_deg": 0.0, "pitch_deg": 0.0, "vel": None,
                  "hp": 0.0, "hp_max": None, "armor": None, "weapon": None, "ammo_mag": None,
                  "ammo_reserve": None, "alive": False, "crouched": None, "fov_deg": fov_y}
        teamplay = "teamplay 1" in str(self.config.get("mode", ""))
        actors = []
        for a in raw.get("actors", []):
            if a["client"]:
                kind = "bot" if a["bot"] else "player"
                hostile = None if teamplay else True   # free-for-all deathmatch: every bot is hostile
            else:
                kind, hostile = "enemy_ai", True
            actors.append({"id": int(a["id"]), "kind": kind, "team": a["team"] if teamplay else None,
                           "pos": [float(v) for v in a["pos"]], "hp": float(a["health"]),
                           "alive": not a["deadflag"] and a["health"] > 0, "hostile": hostile,
                           "los": bool(a["los"]), "name": a.get("name")})
        events = []
        ev_fix = fix_on(self._fix, "events")
        for e in raw.get("events", []):
            if e.get("type") is None:
                continue
            det = e.get("detail")
            if ev_fix and e["type"] == "pickup" and det is None:
                kinds = pickup_kinds(self._fx_prev, s)
                det = {"kind": kinds[0] if kinds else None, "kinds": kinds, "derived": "step_delta"}
            events.append(make_event(e["type"], int(e.get("tick", frame)), e.get("source"),
                                     e.get("target"), e.get("amount"), det))
        if s is not None:
            self._fx_prev = s
        done = bool(raw.get("intermission"))
        return {
            "tick": frame, "game_time_s": round(float(raw.get("sv_time") or 0.0) - self._t0, 6),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": "intermission" if done else None},
            "extra": {"map": raw.get("map"), "sv_time": raw.get("sv_time"),
                      "frags": None if s is None else s.get("frags"),
                      **({"items": self.item_rows(raw), "item_bits": None if s is None else s.get("items")}
                         if self.config.get("item_list") else
                         # adapter fix "events" (coach review audioquake F9): the player's item bit
                         # field leaves the contract 1.3 key extra.items (a list of item rows) and
                         # goes to extra.item_bits, as the item_list branch already does
                         {"item_bits": None if s is None else s.get("items")} if fix_on(self._fix, "events") else
                         {"items": None if s is None else s.get("items")}),
                      "ammo": None if s is None else s.get("ammo"),
                      "units": "quake", "control_step": self._steps,
                      "eye_height_now": self._last_eye,
                      "frags_no_victim": raw.get("frags_no_victim"),
                      "frames_per_step": FRAMES_PER_STEP},
        }


    @staticmethod
    def item_rows(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Ruling H20 (2): the engine hook's item list as contract 1.3 ``extra.items`` rows. id is
        the edict number, kind the QuakeC classname, available the hook's av flag (solid is
        SOLID_TRIGGER). respawn_s is null: the interval is a constant in each QuakeC touch
        function, so it comes from params ``items.<kind>.respawn_s``. While the list is on the
        player's own item bit field moves to ``extra.item_bits``."""
        return [{"id": int(r["id"]), "kind": str(r.get("c") or ""),
                 "pos": [float(v) for v in r["pos"]], "available": bool(r.get("av")),
                 "respawn_s": None}
                for r in raw.get("it") or [] if isinstance(r, dict)]


ADAPTER_CLASS = AudioQuakeAdapter
