"""UFA adapter for Open Quartz 2004.08.01, DarkPlaces engine, tier T1 (in-engine C hook).

The shipped paks and progs.dat (Quake 1.06 rules plus FrikBot X) run unchanged on a hooked Linux
build of DarkPlaces, because the release ships binaries only. See ``hook/apply.py`` and ADAPTER.md.

* one control step = 8 engine frames of 1/60 s = 133.3 ms of game time, the frame clock owned by
  the hook from inside ``Host_Main``, so the game runs as fast as the CPU allows;
* inputs are written into the client's ``kbutton_t`` state and ``cl.viewangles``, the path the
  keyboard and mouse use, and reach the shipped QuakeC through the normal loopback connection;
* the observation is read from the server's edicts, line of sight from the server's ``SV_Move``;
* events are derived per server frame from authoritative fields.

Xvfb display :342 in WSL with drawing skipped; a screenshot asks the hook to draw frames.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.adapters.open_quartz import c14 as _c14
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl, win_to_wsl_path)
from ufa.contract import Action, make_event, wrap_deg

WORK = Path(r"D:\fps-slr\adapters\work\R61888")
BASEDIR = WORK / "game"
BINARY = BASEDIR / "openquartz-ufa-glx"
MIRROR = "/root/ufa-R61888-run"          # ext4 copy made by hook/apply.py
USERDIR = "/tmp/ufa-R61888-home"
PORT_BLOCK = (40840, 40858)            # TCP for the hook, the last port of the block is UDP
GAME_UDP_PORT = 40859
XVFB_DISPLAY = 342
VID_W, VID_H = 640, 480
FRAMES_PER_STEP = 8
FRAME_S = 1.0 / 60.0

TURN = {0: 0.0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5}     # left increases yaw
PITCH = {0: 0.0, 1: 9.2, 2: -9.2}
MOVE = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, -1), 4: (0, 1)}  # (forward, side)
IMPULSE_NEXT_WEAPON = 10
#: Torso centre above origin: centre of the Quake player hull '-16 -16 -24' to '16 16 32'
#: (eye at view_ofs 22). See ADAPTER.md, "Contract 1.1 pass".
TARGET_HEIGHT = 4.0

#: defs.qc IT_* weapon bits, named as items.qc names the Open Quartz weapons
WEAPONS = {4096: "axe", 1: "shotgun", 2: "second_shotgun", 4: "glocks", 8: "mac10",
           16: "broken_rocket_launcher", 32: "rocket_launcher", 64: "thunder_snake"}
#: the hook's ammo array order (shells, nails, rockets, cells), defs.qc ammo_* fields
AMMO_NAMES = ("shells", "nails", "rockets", "cells")
#: the bits the hook masks out before it calls a gain a pickup (ufa_hook.c, ~8064)
AMMO_TYPE_BITS = 8064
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

#: Console text for one game: lockstep settings first, then the shipped deathmatch rules.
LOCKSTEP_CVARS = ("sys_ticrate 0.0166667; host_sleep 0; cl_maxfps 0; cl_maxidlefps 0; "
                  "cl_movement 0; cl_netfps 1000; vid_mouse 0; sv_public 0; "
                  "cl_curl_enabled 0; slowmo 1; showfps 0; sv_cullentities_trace 0")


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


class OpenQuartzAdapter(Adapter):
    name = "open_quartz"
    tier = "T1"
    engine = "darkplaces"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last_self: dict[str, Any] | None = None
        self._steps = 0
        self._ended = False
        self._t0: float | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour
        self._fx_prev: dict[str, Any] | None = None   # the last raw player fields, for pickup kinds

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "void1", "bots": 3, "skill": 1, "maxplayers": 4,
                       "warm_frames": 8, "max_steps": 0,
                       "mode": "deathmatch 1; coop 0; teamplay 0; fraglimit 0; timelimit 0; noexit 0",
                       "connect_timeout": 60.0, "render": False, **(config or {})}
        self._fix = enabled_groups(config)
        if not BINARY.exists():
            raise RuntimeError(f"hooked binary missing: run python ufa/adapters/open_quartz/hook/apply.py apply ({BINARY})")
        for _ in range(30):                       # memory guard (brief): wait for 6 GB, never < 4 GB
            if _mem_free_gb() >= 6.0:
                break
            time.sleep(60)
        if _mem_free_gb() < 4.0:
            raise RuntimeError("less than 4 GB free memory: refusing to start the game")
        lo, hi = self.config.get("port_block", PORT_BLOCK)
        port = find_free_port(lo, hi)
        run_wsl(f"rm -rf {USERDIR}; mkdir -p {USERDIR}", timeout=30)
        # Bug injection (rollout 2026-11-08): ``progs_dir`` names a WSL directory whose
        # progs.dat (a QuakeC build of the armed-set copy) is placed in the user game
        # directory, where DarkPlaces loads it before the paks. Absent, the shipped progs run.
        self.progs_sha256 = None
        if self.config.get("progs_dir"):
            pd = str(self.config["progs_dir"]).rstrip("/")
            r = run_wsl(f"mkdir -p {USERDIR}/id1 && cp {pd}/progs.dat {USERDIR}/id1/progs.dat && "
                        f"sha256sum {USERDIR}/id1/progs.dat", timeout=60)
            self.progs_sha256 = (r.stdout.split() or [None])[0]
            if not self.progs_sha256:
                raise RuntimeError(f"progs_dir has no progs.dat: {pd}")
        # The single guard list UFA_BUGS reaches the QuakeC as the cvar ufa_bugs, set once on
        # the command line and only when something is armed (an empty list adds nothing).
        bugs = [str(x) for x in (self.config.get("ufa_bugs") or [])]
        bug_args = ["+set", "ufa_bugs", ",".join(bugs)] if bugs else []
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config.get("display", XVFB_DISPLAY)), self._procs,
                          width=VID_W, height=VID_H)
        self._xvfb.start()
        env = dict(self._xvfb.env())
        env.update({"UFA_PORT": str(port), "LIBGL_ALWAYS_SOFTWARE": "1"})
        if self.config["render"]:
            env["UFA_RENDER"] = "1"
        # Ruling H20 (2), 2026-11-10: config "engine" (a WSL path) selects the private engine build with the
        # observation only item list (tools/h20_dp_engine.py), and config "item_list" (default off) asks it
        # for the list. Both absent, the launch and every observation are exactly as before.
        if self.config.get("item_list"):
            env["UFA_ITEMS"] = "1"
        base, binary = win_to_wsl_path(BASEDIR), win_to_wsl_path(BINARY)
        if run_wsl(f"test -x {MIRROR}/openquartz-ufa-glx", timeout=60).returncode == 0:
            base, binary = MIRROR, f"{MIRROR}/openquartz-ufa-glx"
        if self.config.get("engine"):
            binary = str(self.config["engine"])
        proc = self._procs.start(
            [binary, "-openquartz", "-basedir", base, "-userdir", USERDIR, "-nosound",
             "-nocdaudio", "-window", "-width", str(VID_W), "-height", str(VID_H),
             "+set", "vid_fullscreen", "0", "+set", "port", str(GAME_UDP_PORT),
             "+maxplayers", str(int(self.config["maxplayers"])), *bug_args],
            wsl=True, env=env, cwd=base, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)
        self._apply_mode()
        # The first map after launch loads every model and takes a different path through the
        # client (connect rather than reconnect). Burn it so all real episodes share one path.
        self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} 0 0", timeout=120.0)

    def _apply_mode(self) -> None:
        self._raw(f"C {LOCKSTEP_CVARS}; skill {int(self.config['skill'])}; {self.config['mode']}")

    def reset(self, seed: int) -> dict[str, Any]:
        self._apply_mode()
        raw = self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} "
                        f"{int(self.config['warm_frames'])} {int(self.config['bots'])}", timeout=120.0)
        if raw.get("status") != "ok" or raw.get("self") is None:
            raise RuntimeError(f"reset did not spawn the player: {raw.get('status')}")
        self._steps = 0
        self._last_self = None
        self._ended = False
        self._fx_prev = None
        # game_time_s is the engine's own sv.time since this reset (contract 1.1 pass)
        self._t0 = float(raw["sv_time"]) if raw.get("sv_time") is not None else None
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, None, "self", None,
                                           {"map": raw.get("map"), "seed": int(seed)}))
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        fwd, side = MOVE.get(action.move, (0, 0))
        imp = IMPULSE_NEXT_WEAPON if action.next_weapon else 0
        if action.look is not None:
            # Contract 1.1: the hook's per frame step adds dyaw/8 to cl.viewangles[YAW] and
            # subtracts dpitch/8 from Quake's down-positive pitch on each of the step's 8 frames,
            # a rate and never a snap (ruling R10). +dyaw is left, +dpitch is up. The hook bounds
            # pitch by the engine's own in_pitch_min/max (-90..90). turn and pitch are ignored while look is set.
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN.get(action.turn, 0.0), PITCH.get(action.pitch, 0.0)
        raw = self._raw(f"S {dyaw} {dpitch} {fwd} {side} "
                        f"{int(bool(action.fire))} {int(bool(action.jump))} "
                        f"{int(bool(action.use))} {imp}")
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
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

    @staticmethod
    def item_rows(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Ruling H20 (2): the engine hook's item list as contract 1.3 ``extra.items`` rows. id is
        the edict number, kind the QuakeC classname, available the hook's av flag (solid is
        SOLID_TRIGGER). respawn_s is null: the interval comes from params ``items.<kind>``. While
        the list is on, the player's own item bit field moves to ``extra.item_bits``."""
        return [{"id": int(r["id"]), "kind": str(r.get("c") or ""),
                 "pos": [float(v) for v in r["pos"]], "available": bool(r.get("av")), "respawn_s": None}
                for r in raw.get("it") or [] if isinstance(r, dict)]

    def capabilities(self) -> dict[str, Any]:
        caps = mark_caps(self._capabilities(), self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def _capabilities(self) -> dict[str, Any]:
        A = "authoritative"
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "next_weapon"],
            obs={"self.pos": A, "self.yaw_deg": A, "self.pitch_deg": A, "self.vel": A,
                 "self.hp": A, "self.hp_max": A, "self.armor": A, "self.weapon": A, "self.ammo_reserve": A,
                 "self.alive": A, "self.fov_deg": A, "actors": A, "actors.los": A, "events": "derived", "extra.score": A,
                 **({"extra.items": A} if self.config.get("item_list") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=32.0, fov_deg=True, los=True,
            eye_height=22.0, aspect=VID_W / VID_H, look=True, target_height=TARGET_HEIGHT,
            notes="See ADAPTER.md.")

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None or self._xvfb is None:
            return False
        try:
            self._raw("D", timeout=120.0)
            return self._xvfb.screenshot(path)
        except Exception:
            return False

    # ------------------------------------------------------------------ internals
    def _raw(self, line: str, timeout: float = 120.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.settimeout(timeout)
        self._ch.sock.sendall((line + "\n").encode("ascii", "replace"))
        reply = self._ch.recv(timeout)
        if reply.get("status") == "error":
            raise RuntimeError(f"hook error: {reply.get('error')}")
        return reply

    def _game_time(self, raw: dict[str, Any], frame: int) -> float:
        """sv.time read back from the server, minus its value at reset. Falls back to the frame
        count only if the hook omitted sv_time."""
        t = raw.get("sv_time")
        if t is not None and self._t0 is not None:
            return round(max(0.0, float(t) - self._t0), 6)
        return round(frame * FRAME_S, 6)

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        frame = int(raw.get("frame", 0))
        w, h = raw.get("vid_w") or VID_W, raw.get("vid_h") or VID_H
        fov_x = float(raw.get("fov_x") or 90.0)
        fov_y = math.degrees(2 * math.atan(math.tan(math.radians(fov_x) / 2) * h / w))
        s = raw.get("self")
        if s is not None:
            dead = bool(s["deadflag"]) or s["health"] <= 0 or s["cn"] != "player"
            ang = s["v_angle"]
            wnum = int(s["weapon"])
            me = {"pos": [float(v) for v in s["pos"]],
                  "yaw_deg": wrap_deg(float(ang[1])),
                  "pitch_deg": max(-90.0, min(90.0, -float(ang[0]))),
                  "vel": [float(v) for v in s["vel"]],
                  "hp": float(s["health"]), "hp_max": float(s["max_health"]) or None,
                  "armor": float(s["armor"]), "weapon": WEAPONS.get(wnum, f"weapon_{wnum}" if wnum else None),
                  "ammo_mag": None,
                  "ammo_reserve": None if wnum in (0, 4096) else int(s["currentammo"]),
                  "alive": not dead, "crouched": None, "fov_deg": fov_y}
            self._last_self = me
        elif self._last_self is not None:
            me = dict(self._last_self)
        else:
            me = {"pos": [0.0, 0.0, 0.0], "yaw_deg": 0.0, "pitch_deg": 0.0, "vel": None,
                  "hp": 0.0, "hp_max": None, "armor": None, "weapon": None, "ammo_mag": None,
                  "ammo_reserve": None, "alive": False, "crouched": None, "fov_deg": fov_y}
        actors = [{"id": int(a["id"]), "kind": "bot" if a["bot"] else "player", "team": None,
                   "pos": [float(v) for v in a["pos"]], "hp": float(a["health"]),
                   "alive": not a["deadflag"] and a["health"] > 0, "hostile": True,
                   "los": bool(a["los"]), "name": a.get("name"), "armor": a.get("armor")}
                  for a in raw.get("actors", [])]
        events = [make_event(e["type"], int(e.get("tick", frame)), e.get("source"), e.get("target"),
                             e.get("amount"), e.get("detail")) for e in raw.get("events", [])]
        if fix_on(self._fix, "events"):
            # adapter fix "events": the hook's pickup detail is null, so the kind is derived
            # from the step's change in the player fields the hook already sends
            for ev in events:
                if ev["type"] == "pickup" and ev["detail"] is None:
                    kinds = pickup_kinds(self._fx_prev, s)
                    ev["detail"] = {"kind": kinds[0] if kinds else None, "kinds": kinds,
                                    "derived": "step_delta"}
        if s is not None:
            self._fx_prev = s
        done = bool(raw.get("intermission"))
        if done and not self._ended:
            self._ended = True
            events.append(make_event("round_end", frame, None, None, None, {"reason": "intermission"}))
        return {
            "tick": frame, "game_time_s": self._game_time(raw, frame),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": "intermission" if done else None},
            "extra": {"map": raw.get("map"), "sv_time": raw.get("sv_time"), "rng": raw.get("rng"),
                      "edicts": raw.get("edicts"),
                      "frags": None if s is None else s.get("frags"),
                      # contract 1.3: the game's own frag counter, as the scoreboard keeps it
                      "score": {"self": None if s is None else s.get("frags"), "kills": None, "teams": None},
                      **({"items": self.item_rows(raw), "item_bits": None if s is None else s.get("items")}
                         if self.config.get("item_list") else
                         # adapter fix "events" (coach review open_quartz): the player's item bit
                         # field leaves the contract 1.3 key extra.items (a list of item rows) and
                         # goes to extra.item_bits, as the item_list branch already does
                         {"item_bits": None if s is None else s.get("items")} if fix_on(self._fix, "events") else
                         {"items": None if s is None else s.get("items")}),
                      "ammo": None if s is None else s.get("ammo"),
                      "classname": None if s is None else s.get("cn"),
                      "eye_height_now": None if s is None else s.get("view_ofs"),
                      "units": "quake", "control_step": self._steps,
                      "frames_per_step": FRAMES_PER_STEP},
        }


ADAPTER_CLASS = OpenQuartzAdapter
