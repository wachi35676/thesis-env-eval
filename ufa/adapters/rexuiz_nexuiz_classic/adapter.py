"""UFA adapter for Rexuiz (Nexuiz Classic), DarkPlacesRM engine, tier T1 (in-engine C hook).

The hook (``hook/ufa_hook.c``, applied by ``hook/apply.py`` to a WORKING COPY of the engine source
and built in WSL Ubuntu) turns the SDL client with its listen server into a lockstep server for
one TCP client when ``UFA_PORT`` is set:

* one control step = 4 engine frames of 1/30 s = 133.3 ms of game time. The shipped tick is
  0.032 s, so 1/30 s is the whole-number division of a control step closest to it;
* inputs are written into the client's ``kbutton_t`` state and ``cl.viewangles``, the path the
  keyboard and mouse use, and reach the shipped QuakeC through the normal loopback connection;
* the observation is read from the server's edicts, line of sight from ``SV_TraceLine``;
* events are derived per server frame from authoritative fields.

Xvfb display :353 in WSL with drawing skipped; a screenshot asks the hook to draw frames.
"""
from __future__ import annotations

import math
import os
import time
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import Action, make_event, wrap_deg

RUNDIR = "/root/ufa-R64445-run"          # ext4 tree made by hook/apply.py
BINARY = f"{RUNDIR}/rexuiz-ufa-sdl"
USERDIR = "/tmp/ufa-R64445-home"
PORT_BLOCK = (41060, 41078)              # TCP for the hook, the last port of the block is UDP
GAME_UDP_PORT = 41079
XVFB_DISPLAY = 353
VID_W, VID_H = 640, 480
FRAMES_PER_STEP = 4
TICRATE = 1.0 / 30.0
#: Torso centre above origin: centre of the shipped player box, PL_MIN z -24 and PL_MAX z
#: g_player_maxsz 45 (qcsrc/server/player.qc, cfg/player.in). See ADAPTER.md, "Contract 1.1 pass".
TARGET_HEIGHT = 10.5

TURN = {0: 0.0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5}     # left increases yaw
PITCH = {0: 0.0, 1: 9.2, 2: -9.2}
MOVE = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, -1), 4: (0, 1)}  # (forward, side)
IMPULSE_NEXT_WEAPON = 10
IMPULSE_RELOAD = 20

#: qcsrc/common/weapon.qh WEAPON_*
WEAPONS = {1: "laser", 2: "shotgun", 3: "uzi", 4: "grenade_launcher", 5: "electro", 6: "crylink",
           7: "nex", 8: "hagar", 9: "rocket_launcher", 10: "porto", 11: "minstanex", 12: "hook",
           13: "hlac", 14: "tuba", 15: "camping_rifle", 16: "fireball", 17: "supershotgun",
           18: "zapper", 19: "melee"}

#: Console text for one game: lockstep settings first, then the shipped deathmatch rules.
LOCKSTEP_CVARS = ("sv_threaded 0; host_sleep 0; cl_maxfps 0; "
                  "cl_maxidlefps 0; cl_movement 0; cl_netfps 1000; vid_mouse 0; sv_public 0; "
                  "sv_dlc_repository \"\"; slowmo 1; showfps 0; sv_cullentities_trace 0")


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


class RexuizAdapter(Adapter):
    name = "rexuiz_nexuiz_classic"
    tier = "T1"
    engine = "darkplaces-rm"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last_self: dict[str, Any] | None = None
        self._steps = 0
        self._ended = False
        self._t0 = 0.0
        self.config: dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "aggressor", "bots": 3, "skill": 4, "maxplayers": 8,
                       "warm_frames": 30, "burn_frames": 1800, "max_steps": 0,
                       "mode": "g_timelimit 0; g_scorelimit 0; g_leadlimit 0; g_warmup 0",
                       "connect_timeout": 120.0, "render": False, **(config or {})}
        for _ in range(30):                       # memory guard (brief): wait for 6 GB, never < 4 GB
            if _mem_free_gb() >= 6.0:
                break
            time.sleep(60)
        if _mem_free_gb() < 4.0:
            raise RuntimeError("less than 4 GB free memory: refusing to start the game")
        if run_wsl(f"test -x {BINARY}", timeout=60).returncode != 0:
            raise RuntimeError("hooked binary missing: run python "
                               "ufa/adapters/rexuiz_nexuiz_classic/hook/apply.py apply")
        lo, hi = self.config.get("port_block", PORT_BLOCK)
        port = find_free_port(lo, hi)
        run_wsl(f"rm -rf {USERDIR}; mkdir -p {USERDIR}", timeout=30)
        # Private injection (rollout 2026-11-08): ``progs_dir`` names a WSL directory whose
        # progs.dat (a QuakeC build of the private set copy) is placed in the user data
        # directory, where DarkPlaces loads it before the pk3s. Absent, the shipped progs run.
        self.progs_sha256 = None
        if self.config.get("progs_dir"):
            pd = str(self.config["progs_dir"]).rstrip("/")
            r = run_wsl(f"mkdir -p {USERDIR}/data && cp {pd}/progs.dat {USERDIR}/data/progs.dat && "
                        f"sha256sum {USERDIR}/data/progs.dat", timeout=60)
            self.progs_sha256 = (r.stdout.split() or [None])[0]
            if not self.progs_sha256:
                raise RuntimeError(f"progs_dir has no progs.dat: {pd}")
        # The single guard list UFA_BUGS reaches the QuakeC as the cvar ufa_bugs, set once on
        # the command line and only when something is set (an empty list adds nothing).
        bugs = [str(x) for x in (self.config.get("ufa_bugs") or [])]
        bug_args = ["+set", "ufa_bugs", ",".join(bugs)] if bugs else []
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config.get("display", XVFB_DISPLAY)), self._procs,
                          width=VID_W, height=VID_H)
        self._xvfb.start()
        env = dict(self._xvfb.env())
        env.update({"UFA_PORT": str(port), "LIBGL_ALWAYS_SOFTWARE": "1", "SDL_AUDIODRIVER": "dummy"})
        if self.config["render"]:
            env["UFA_RENDER"] = "1"
        # Ruling H20 (2), 2026-11-10: config "engine" (a WSL path) selects the private engine build with the
        # observation only item list (tools/h20_dp_engine.py), and config "item_list" (default off) asks it
        # for the list. Both absent, the launch and every observation are exactly as before.
        if self.config.get("item_list"):
            env["UFA_ITEMS"] = "1"
        proc = self._procs.start(
            [str(self.config.get("engine") or BINARY), "-rexuiz", "-basedir", RUNDIR, "-userdir", USERDIR, "-nosound",
             "-nocdaudio", "-window", "-width", str(VID_W), "-height", str(VID_H),
             "+set", "vid_fullscreen", "0", "+set", "sv_threaded", "0",
             "+set", "port", str(GAME_UDP_PORT),
             "+maxplayers", str(int(self.config["maxplayers"])), *bug_args],
            wsl=True, env=env, cwd=RUNDIR, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)
        self._apply_mode()
        # Burn one long map: the first map after launch loads every model and the DLC packs the
        # shipped QuakeC requests, builds the bot waypoint cache and takes a different client path
        # (connect rather than reconnect). Every real episode then shares one path.
        self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} {int(self.config['burn_frames'])}",
                  timeout=300.0)
        self._raw("D 30", timeout=300.0)          # the menu's first frames fetch its local packs
        # The first map after those frames still differs from every later one (measured: reset 1
        # diverged from resets 2 and 3 at step 0, and those matched across processes). Burn it too.
        self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} {int(self.config['warm_frames'])}",
                  timeout=300.0)

    def _apply_mode(self) -> None:
        self._raw(f"C {LOCKSTEP_CVARS}; bot_number {int(self.config['bots'])}; "
                  f"skill {int(self.config['skill'])}; {self.config['mode']}")

    def reset(self, seed: int) -> dict[str, Any]:
        self._apply_mode()
        raw = self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} {int(self.config['warm_frames'])}",
                        timeout=300.0)
        if raw.get("status") != "ok" or raw.get("self") is None:
            raise RuntimeError(f"reset did not spawn the player: {raw.get('status')}")
        self._steps = 0
        self._last_self = None
        self._ended = False
        self._t0 = float(raw.get("sv_time") or 0.0)
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, None, "self", None,
                                           {"map": raw.get("map"), "seed": int(seed)}))
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        fwd, side = MOVE.get(action.move, (0, 0))
        imp = IMPULSE_NEXT_WEAPON if action.next_weapon else (IMPULSE_RELOAD if action.reload else 0)
        if action.look is not None:
            # Contract 1.1: the hook's apply_step_frame adds dyaw/4 and dpitch/4 to cl.viewangles
            # on each of the step's 4 engine frames, a rate and never a snap (ruling R10). +dyaw
            # raises YAW (left), +dpitch is subtracted from Quake's down-positive pitch (up). The
            # hook bounds pitch by the shipped in_pitch_min/max (-90/90). turn and pitch are ignored when look is set.
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN.get(action.turn, 0.0), PITCH.get(action.pitch, 0.0)
        raw = self._raw(f"S {dyaw:.6f} {dpitch:.6f} {fwd} {side} "
                        f"{int(bool(action.fire))} {int(bool(action.jump))} {int(bool(action.crouch))} "
                        f"{int(bool(action.use))} {imp}")
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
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
        A = "authoritative"
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "next_weapon"],
            obs={"self.pos": A, "self.yaw_deg": A, "self.pitch_deg": A, "self.vel": A,
                 "self.hp": A, "self.hp_max": A, "self.armor": A, "self.weapon": A,
                 "self.ammo_mag": A, "self.ammo_reserve": A,
                 "self.alive": A, "self.crouched": A, "self.fov_deg": A, "actors": A,
                 "actors.los": A, "events": "derived", "extra.score": A,
                 **({"extra.items": A} if self.config.get("item_list") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=32.0, fov_deg=True, los=True,
            eye_height=35.0, aspect=VID_W / VID_H, look=True, target_height=TARGET_HEIGHT,
            notes="See ADAPTER.md.")

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None or self._xvfb is None:
            return False
        try:
            self._raw("D 3", timeout=120.0)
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

    @staticmethod
    def _ammo(s: Mapping[str, Any]) -> int | None:
        """The current weapon's ammo pool. ``items`` names the type (client-server/item.qh)."""
        items, ammo = int(s["items"]), s["ammo"]
        for bit, idx in ((256, 0), (512, 1), (1024, 2), (2048, 3)):      # IT_SHELLS .. IT_CELLS
            if items & bit:
                return int(ammo[idx])
        return None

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
            weapon = WEAPONS.get(wnum, f"weapon_{wnum}" if wnum else None)
            me = {"pos": [float(v) for v in s["pos"]],
                  "yaw_deg": wrap_deg(float(ang[1])),
                  "pitch_deg": max(-90.0, min(90.0, -wrap_deg(float(ang[0])))),
                  "vel": [float(v) for v in s["vel"]],
                  "hp": float(s["health"]), "hp_max": float(s["health_limit"]) or None,
                  "armor": float(s["armor"]), "weapon": weapon,
                  "ammo_mag": int(s["clip"]) if s.get("clipmax") else None,
                  "ammo_reserve": self._ammo(s),
                  "alive": not dead, "crouched": bool(s["crouch"]), "fov_deg": fov_y}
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
        done = bool(raw.get("intermission"))
        if done and not self._ended:
            self._ended = True
            events.append(make_event("round_end", frame, None, None, None, {"reason": "intermission"}))
        sv_time = float(raw.get("sv_time") or 0.0)
        return {
            "tick": frame, "game_time_s": round(sv_time - self._t0, 6),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": "intermission" if done else None},
            "extra": {"map": raw.get("map"), "sv_time": raw.get("sv_time"), "rng": raw.get("rng"),
                      "edicts": raw.get("edicts"), "ticrate": raw.get("ticrate"),
                      "slowmo": raw.get("slowmo"),
                      "frags": None if s is None else s.get("frags"),
                      # contract 1.3: the game's own kill counter (scorekeeper SP_KILLS), as the scoreboard keeps it
                      "score": {"self": None, "kills": None if s is None or s.get("frags") is None else int(s.get("frags")),
                                "teams": None},
                      **({"items": self.item_rows(raw), "item_bits": None if s is None else s.get("items")}
                         if self.config.get("item_list") else {"items": None if s is None else s.get("items")}),
                      "weapons_mask": None if s is None else s.get("weapons"),
                      "ammo": None if s is None else s.get("ammo"),
                      "classname": None if s is None else s.get("cn"),
                      "eye_height_now": None if s is None else s.get("view_ofs"),
                      "units": "quake", "control_step": self._steps,
                      "frames_per_step": FRAMES_PER_STEP},
        }


ADAPTER_CLASS = RexuizAdapter
