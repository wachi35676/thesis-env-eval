"""UFA adapter for LibreQuake on the Ironwail engine, tier T1 (in-engine C hook).

The hook (``hook/ufa_hook.c``, applied by ``hook/apply.py`` to a WORKING COPY of the
Ironwail source and built in WSL Ubuntu) turns the Linux client into a lockstep server
for one TCP client when ``UFA_PORT`` is set:

* one control step = 8 engine frames of 1/60 s = 133.3 ms of game time, driven by
  ``Host_Frame`` from inside the engine, so the game runs as fast as the CPU allows;
* the player's inputs are written into the client's ``kbutton_t`` state and
  ``cl.viewangles``, the path the keyboard and mouse use;
* the observation is read from the integrated server's edicts (authoritative), and
  ``los`` is the same trace as the game's own ``visible()`` in ai.qc;
* events are derived per engine frame from authoritative counters, with attribution
  from a tap on the QuakeC ``T_Damage`` call.

The game is the single-player campaign as shipped: monsters are the opponents, there
are no deathmatch bots in the LibreQuake QuakeC. The player's death leads to the
game's own ``restart`` on the next button press. It runs under Xvfb :335 in WSL with
drawing skipped; a screenshot asks the hook to draw and grabs the virtual display.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.adapters.librequake import c14 as _c14
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, win_to_wsl_path)
from ufa.contract import Action, make_event, wrap_deg

WORK = Path(r"D:\fps-slr\adapters\work\R00045")
BINARY = WORK / "ironwail" / "Quake" / "ironwail"
DATA = WORK / "data"
PORT_BLOCK = (40700, 40719)
XVFB_DISPLAY = 335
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

#: console commands sent once after launch, each with a reason
SETUP = [
    "host_maxfps 60",            # disables Ironwail's renderer and network isolation, so
                                 # the server runs on every frame of the lockstep loop
    "host_framerate 0.016666668",  # a fixed frame time, free of the float drift of realtime
    "sv_autosave 0",             # Ironwail's quality-of-life saves are engine features that
    "sv_autoload 0",             # would replace the game's own restart after a death
    "vid_vsync 0",
    "scr_showfps 0",
]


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


class LibreQuakeAdapter(Adapter):
    name = "librequake"
    tier = "T1"
    engine = "ironwail (quakespasm family) running LibreQuake QuakeC"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last_self: dict[str, Any] | None = None
        self._steps = 0
        self._sv_prev: float | None = None        # last sv.time seen, the game's own clock
        self._game_s = 0.0                        # sv.time run since the reset, across restarts
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour
        self._fx_prev: dict[str, Any] | None = None   # the last raw player fields, for pickup kinds

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "lq_e0m6", "skill": 1, "warm_frames": 30, "max_steps": 0,
                       "connect_timeout": 90.0, "render": False, **(config or {})}
        self._fix = enabled_groups(config)
        if not BINARY.exists():
            raise RuntimeError(f"hooked binary missing: run python ufa/adapters/librequake/hook/apply.py apply ({BINARY})")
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
        env.update({"UFA_PORT": str(port), "LIBGL_ALWAYS_SOFTWARE": "1", "SDL_AUDIODRIVER": "dummy",
                    "HOME": win_to_wsl_path(WORK)})
        if self.config["render"]:
            env["UFA_RENDER"] = "1"
        # Injected-bug builds (ufa/adapters/librequake/bugs, rollout 2026-11-08): config
        # "data_dir" (a WSL path) and "game" select a build's own data directory and its mod
        # directory holding the rebuilt progs.dat. Absent, the launch is exactly as before.
        data = str(self.config["data_dir"]) if self.config.get("data_dir") else win_to_wsl_path(DATA)
        game_args = ["-game", str(self.config["game"])] if self.config.get("game") else []
        proc = self._procs.start(
            [win_to_wsl_path(BINARY), "-basedir", data, *game_args, "-nosound", "-nocdaudio", "-nojoy", "-nolan",
             "-window", "-width", str(VID_W), "-height", str(VID_H)],
            wsl=True, env=env, cwd=data, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)
        for cmd in SETUP:
            self._raw("C " + cmd)
        if self.config.get("bugs_bits") is not None:
            # the UFA_BUGS guard list, delivered as a bit mask on the engine's own spare cvar
            # scratch1 (pr_edict.c, registered for mods, unread by the LibreQuake QuakeC); the
            # QuakeC reads it once per map load in worldspawn. Sent before the first map load.
            bits = self.config["bugs_bits"]
            mask = 0
            for cid in self.config.get("ufa_bugs") or []:
                if cid not in bits:
                    raise RuntimeError(f"no guard bit for armed id {cid!r}")
                mask |= 1 << int(bits[cid])
            self._raw(f"C scratch1 {mask}")
        self._raw(f"C skill {int(self.config['skill'])}")
        # The first map after launch goes through the full connect path, every later one
        # through a disconnect first. Burn the first so that all real episodes share one path.
        self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} 0", timeout=180.0)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} {int(self.config['warm_frames'])}",
                        timeout=180.0)
        if raw.get("status") != "ok" or raw.get("self") is None:
            raise RuntimeError(f"reset did not spawn the player: {raw.get('status')}")
        self._steps = 0
        self._last_self = None
        self._sv_prev = None
        self._game_s = 0.0
        self._fx_prev = None
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, None, "self", None,
                                           {"map": raw.get("map"), "seed": int(seed)}))
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs, self.config)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        fwd, side = MOVE.get(action.move, (0, 0))
        imp = NEXT_WEAPON_IMPULSE if action.next_weapon else 0
        if action.look is not None:
            # contract 1.1 continuous look: the hook adds dyaw/8 and dpitch/8 to cl.viewangles on
            # each of the step's 8 frames (a rate, never a snap; ruling R10), flips pitch to
            # Quake's positive-down convention and clamps it to cl_minpitch/cl_maxpitch
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN.get(action.turn, 0.0), PITCH.get(action.pitch, 0.0)
        raw = self._raw(f"S {dyaw:.6f} {dpitch:.6f} {fwd} {side} "
                        f"{int(bool(action.fire))} {int(bool(action.jump))} {imp}")
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs, self.config)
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
        caps = mark_caps(self._capabilities(), self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def _capabilities(self) -> dict[str, Any]:
        A = "authoritative"
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "next_weapon"],
            obs={"self.pos": A, "self.yaw_deg": A, "self.pitch_deg": A, "self.vel": A,
                 "self.hp": A, "self.armor": A, "self.weapon": A, "self.ammo_reserve": A,
                 "self.alive": A, "self.fov_deg": A, "actors": A, "actors.los": A,
                 "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=32.0, fov_deg=True, los=True,
            eye_height=22.0, aspect=VID_W / VID_H, look=True,
            # torso centre above an actor's origin: the common monster hull is
            # setsize '-16 -16 -24' '16 16 40' (qcsrc), centre z +8
            target_height=8.0,
            notes=("Ironwail built for Linux with an in-engine C hook (UFA_PORT); lockstep 8 x 1/60 s "
                   "frames per step under Xvfb :335 with drawing skipped. Single-player maps with the "
                   "shipped monsters as opponents. Quake has no crouch, no reload and no use action "
                   "(doors open on touch), so those are no-ops. ammo_mag is null (no magazines). "
                   "units_per_m=32 is approximate. Events are derived per engine frame; attribution "
                   "comes from a tap on the QuakeC T_Damage call."))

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

    def _game_clock(self, raw: dict[str, Any]) -> float:
        """Seconds of sv.time run since the reset. sv.time restarts with the map after a death,
        so it is summed by difference; the part of a step spent inside that restart is not run
        by the engine and is not counted."""
        t = float(raw.get("sv_time") or 0.0)
        if t > 0.0:
            if self._sv_prev is not None and t > self._sv_prev:
                self._game_s += t - self._sv_prev
            self._sv_prev = t
        return round(self._game_s, 6)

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
        elif self._last_self is not None:
            # the map is restarting after a death: the body does not exist for a few frames
            me = dict(self._last_self)
            me["alive"] = False
        else:
            me = {"pos": [0.0, 0.0, 0.0], "yaw_deg": 0.0, "pitch_deg": 0.0, "vel": None,
                  "hp": 0.0, "hp_max": None, "armor": None, "weapon": None, "ammo_mag": None,
                  "ammo_reserve": None, "alive": False, "crouched": None, "fov_deg": fov_y}
        actors = []
        for a in raw.get("actors", []):
            actors.append({"id": int(a["id"]), "kind": "enemy_ai", "team": None,
                           "pos": [float(v) for v in a["pos"]], "hp": float(a["health"]),
                           "alive": not a["deadflag"] and a["health"] > 0, "hostile": True,
                           "los": bool(a["los"]), "name": a.get("name")})
        events = [make_event(e["type"], int(e.get("tick", frame)), e.get("source"),
                             e.get("target"), e.get("amount"), e.get("detail"))
                  for e in raw.get("events", [])]
        if fix_on(self._fix, "events"):
            # adapter fix "events" (coach review librequake note 4): the hook names a pickup only
            # by its new item bits ("items_0" for ammo and health). The kind is derived from the
            # step's change in the player fields the hook already sends, the hook's text kept.
            for ev in events:
                if ev["type"] == "pickup" and (ev["detail"] is None or isinstance(ev["detail"], str)):
                    kinds = pickup_kinds(self._fx_prev, s)
                    ev["detail"] = {"kind": kinds[0] if kinds else None, "kinds": kinds,
                                    "derived": "step_delta", "hook": ev["detail"]}
        if s is not None:
            self._fx_prev = s
        cm = raw.get("map")
        reason = None
        if raw.get("intermission"):
            reason = "intermission"
        elif cm and cm != self.config.get("map"):
            reason = "level_change"
        counts = raw.get("counts") or [None] * 4
        return {
            "tick": frame, "game_time_s": self._game_clock(raw),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": reason is not None, "reason": reason},
            "extra": {"map": cm, "sv_time": raw.get("sv_time"),
                      "killed_monsters": counts[0], "total_monsters": counts[1],
                      "found_secrets": counts[2], "total_secrets": counts[3],
                      # adapter fix "events" (coach review librequake F3, second half): the player's
                      # item bit field leaves the contract 1.3 key extra.items for extra.item_bits
                      **({"item_bits": None if s is None else s.get("items")} if fix_on(self._fix, "events")
                         else {"items": None if s is None else s.get("items")}),
                      "ammo": None if s is None else s.get("ammo"),
                      "view_ofs": None if s is None else s.get("view_ofs"),
                      "eye_height_now": None if s is None else float(s["view_ofs"]),
                      "units": "quake", "control_step": self._steps,
                      "frames_per_step": FRAMES_PER_STEP},
        }


ADAPTER_CLASS = LibreQuakeAdapter
