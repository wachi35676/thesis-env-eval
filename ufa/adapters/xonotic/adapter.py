"""UFA adapter for Xonotic 0.8.6, DarkPlaces engine, tier T1 (in-engine C hook).

The hook (``hook/ufa_hook.c``, applied by ``hook/apply.py`` to a WORKING COPY of the engine
source shipped inside the release zip and built in WSL Ubuntu) turns the GLX client with its
listen server into a lockstep server for one TCP client when ``UFA_PORT`` is set:

* one control step = 8 engine frames of 1/60 s = 133.3 ms of game time. The hook owns the
  engine's one clock (``Sys_DirtyTime``), so the QuakeC ``gettime()`` builtin and every engine
  timer run on game time, and the game runs as fast as the CPU allows;
* inputs are written into the client's ``kbutton_t`` state and ``cl.viewangles``, the path the
  keyboard and mouse use, and reach the shipped QuakeC through the normal loopback connection;
* the observation is read from the server's edicts, line of sight from ``SV_TraceLine``;
* events are derived per server frame from authoritative fields and the game's own hit stats.

Xvfb display :373 in WSL with drawing skipped; a screenshot asks the hook to draw frames.
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import time
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.adapters.xonotic import c14 as _c14
from ufa.base import (IS_WINDOWS, Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import Action, make_event, wrap_deg

GAME = "/root/ufa-N0317/game"          # ext4 mirror: the pk3s load slowly from /mnt/d
BINARY = GAME + "/xonotic-ufa-glx"
USERDIR = "/tmp/ufa-N0317-home"
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"
PORT_BLOCK = (41460, 41478)            # TCP for the hook; the last port of the block is UDP
GAME_UDP_PORT = 41479
XVFB_DISPLAY = 373
VID_W, VID_H = 640, 480
FRAMES_PER_STEP = 8
FRAME_S = 1.0 / 60.0
#: torso centre above the edict origin: the shipped player box sv_player_mins "-16 -16 -24" to
#: sv_player_maxs "16 16 45" (xonotic-server.cfg in the data pk3). Bots use the same box.
TARGET_HEIGHT = 10.5

TURN = {0: 0.0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5}     # left increases yaw
PITCH = {0: 0.0, 1: 9.2, 2: -9.2}
MOVE = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, -1), 4: (0, 1)}  # (forward, side)
IMPULSE_NEXT_WEAPON = 10               # common/impulses/all.qh weapon_next_byid
IMPULSE_RELOAD = 20                    # common/impulses/all.qh weapon_reload

#: common/resources/all.inc netname -> index in the hook's ammo array
AMMO_INDEX = {"shells": 0, "bullets": 1, "rockets": 2, "cells": 3, "fuel": 4}
#: adapter fix "events" (coach review xonotic note 2): the health a body spawns with,
#: g_balance_health_start 100 in the shipped balance-xonotic.cfg. The hook's health_limit is
#: g_balance_health_limit 200, the overheal cap, which halves the meaning of a health fraction.
HEALTH_START = 100.0


def pickup_kinds(prev: Mapping[str, Any] | None, now: Mapping[str, Any] | None) -> list[str]:
    """adapter fix "events" (coach review xonotic X2): what a pickup event was, from the step's
    change in the fields the hook already sends. The hook's pickup detail is null. The tests
    are the hook's own (weapons set, items bits, the five ammo pools, health or armor up by 5
    or more), read across the step instead of across one frame."""
    if not prev or not now:
        return []
    kinds: list[str] = []
    if any(int(b) & ~int(a) for a, b in zip(prev.get("weapons") or [], now.get("weapons") or [])):
        kinds.append("weapon")
    if float(now.get("armor") or 0) >= float(prev.get("armor") or 0) + 5:
        kinds.append("armor")
    if float(now.get("health") or 0) >= float(prev.get("health") or 0) + 5:
        kinds.append("health")
    for name, i in AMMO_INDEX.items():
        a, b = (prev.get("ammo") or [])[i:i + 1], (now.get("ammo") or [])[i:i + 1]
        if a and b and float(b[0]) > float(a[0]):
            kinds.append("ammo_" + name)
    if int(now.get("items") or 0) & ~int(prev.get("items") or 0):
        kinds.append("item")
    return kinds

#: Console text for one game: lockstep settings first, then the shipped deathmatch rules.
LOCKSTEP_CVARS = ("sys_ticrate 0.0166667; cl_maxfps 0; cl_maxidlefps 0; "
                  "cl_movement 0; cl_netfps 1000; vid_mouse 0; sv_public 0; "
                  "cl_curl_enabled 0; slowmo 1; showfps 0; sv_cullentities_trace 0; "
                  'g_playerstats_gamereport_uri ""')


def _memguard() -> None:
    """The brief's memory guard: never start a game unless memguard.ps1 exits 0."""
    if not IS_WINDOWS or shutil.which("powershell") is None:
        return
    r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD], capture_output=True,
                       text=True, timeout=660)
    if r.returncode != 0:
        raise RuntimeError(f"memguard refused the game start: {r.stdout.strip()}")


class XonoticAdapter(Adapter):
    name = "xonotic"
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
        self.progs_sha256: str | None = None
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour
        self._fx_prev: dict[str, Any] | None = None   # the last raw player fields, for pickup kinds

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "stormkeep", "bots": 3, "skill": 4, "maxplayers": 8,
                       "warm_frames": 60, "max_steps": 0,
                       "mode": "fraglimit_override 0; timelimit_override 0; g_warmup 0",
                       "connect_timeout": 180.0, "render": False, **(config or {})}
        self._fix = enabled_groups(config)
        if "yes" not in run_wsl(f"test -x {BINARY} && echo yes", timeout=30).stdout:
            raise RuntimeError(f"hooked binary missing: run python ufa/adapters/xonotic/hook/apply.py apply ({BINARY})")
        _memguard()
        lo, hi = self.config.get("port_block", PORT_BLOCK)
        port = find_free_port(lo, hi)
        run_wsl(f"rm -rf {USERDIR}; mkdir -p {USERDIR}", timeout=30)
        # Bug injection (rollout 2026-11-08): ``progs_dir`` names a WSL directory whose
        # progs.dat (a QuakeC build of the armed-set copy) is placed in the user data
        # directory, where DarkPlaces loads it before the pk3s. Absent, the shipped progs run.
        if self.config.get("progs_dir"):
            pd = str(self.config["progs_dir"]).rstrip("/")
            r = run_wsl(f"mkdir -p {USERDIR}/data && cp {pd}/progs.dat {USERDIR}/data/progs.dat && "
                        f"sha256sum {USERDIR}/data/progs.dat", timeout=60)
            self.progs_sha256 = (r.stdout.split() or [None])[0]
            if not self.progs_sha256:
                raise RuntimeError(f"progs_dir has no progs.dat: {pd}")
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config.get("display", XVFB_DISPLAY)), self._procs,
                          width=VID_W, height=VID_H)
        self._xvfb.start()
        env = dict(self._xvfb.env())
        env.update({"UFA_PORT": str(port), "LIBGL_ALWAYS_SOFTWARE": "1"})
        # The menu fetches update.xonotic.org at startup. A dead proxy keeps runs offline.
        env.update({k: "http://127.0.0.1:9" for k in ("http_proxy", "https_proxy", "all_proxy")})
        if self.config["render"]:
            env["UFA_RENDER"] = "1"
        # Ruling H20 (2), 2026-11-10: config "engine" (a WSL path) selects the private engine build with the
        # observation only item list (tools/h20_dp_engine.py), and config "item_list" (default off) asks it
        # for the list. Both absent, the launch and every observation are exactly as before.
        if self.config.get("item_list"):
            env["UFA_ITEMS"] = "1"
        argv = [str(self.config.get("engine") or BINARY), "-xonotic", "-basedir", GAME, "-userdir", USERDIR, "-nosound",
                "-nocdaudio", "-window", "-width", str(VID_W), "-height", str(VID_H),
                "+set", "vid_fullscreen", "0", "+set", "port", str(GAME_UDP_PORT),
                "+maxplayers", str(int(self.config["maxplayers"]))]
        # The single guard list UFA_BUGS reaches the QuakeC as the cvar ufa_bugs, set once on
        # the command line and only when something is armed (an empty list adds nothing).
        bugs = [str(x) for x in (self.config.get("ufa_bugs") or [])]
        if bugs:
            argv += ["+set", "ufa_bugs", ",".join(bugs)]
        if self.config.get("aslr_off", True):
            argv = ["setarch", "x86_64", "-R", *argv]
        proc = self._procs.start(argv, wsl=True, env=env, cwd=GAME,
                                 log_path=self.config.get("log_path"))
        self._wait_listening(port, proc)
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)
        self._apply_mode()
        # The first map after launch loads every model and takes a different path through the
        # client (connect rather than reconnect). Burn it so all real episodes share one path.
        self._raw(f"R {int(seed) & 0x7fffffff} {self.config['map']} 0", timeout=300.0)

    def _wait_listening(self, port: int, proc: Any) -> None:
        """Poll ss inside WSL first: the relay accepts early and then drops the connection."""
        deadline = time.monotonic() + float(self.config["connect_timeout"])
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError("game exited during startup")
            if f":{port}" in run_wsl(f"ss -ltn | grep -F :{port} || true", timeout=20).stdout:
                return
            time.sleep(0.25)
        raise TimeoutError(f"hook never listened on {port}")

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
        imp = IMPULSE_NEXT_WEAPON if action.next_weapon else (IMPULSE_RELOAD if action.reload else 0)
        if action.look is not None:
            # Contract 1.1: the hook's apply_step_frame adds dyaw/8 and dpitch/8 to cl.viewangles
            # on each of the step's 8 engine frames, a rate and never a snap (ruling R10). +dyaw
            # raises YAW (left), +dpitch is subtracted from Quake's down-positive pitch (up), and
            # the hook bounds pitch by the engine in_pitch_min/max (-90, 90). turn and pitch are ignored for this step.
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN.get(action.turn, 0.0), PITCH.get(action.pitch, 0.0)
        return self._send(dyaw, dpitch, fwd, side,
                          action.fire, action.jump, action.crouch, action.use, imp)

    def _send(self, dyaw: float, dpitch: float, fwd: int = 0, side: int = 0, fire: int = 0,
              jump: int = 0, crouch: int = 0, use: int = 0,
              imp: int = 0) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = self._raw(f"S {dyaw} {dpitch} {fwd} {side} {int(bool(fire))} {int(bool(jump))} "
                        f"{int(bool(crouch))} {int(bool(use))} {imp}")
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
        try:
            run_wsl(f"rm -rf {USERDIR} /tmp/.X{XVFB_DISPLAY}-lock", timeout=20)
        except Exception:
            pass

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
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={"self.pos": A, "self.yaw_deg": A, "self.pitch_deg": A, "self.vel": A,
                 "self.hp": A, "self.hp_max": A, "self.armor": A, "self.weapon": A,
                 "self.ammo_mag": A, "self.ammo_reserve": A, "self.alive": A, "self.crouched": A,
                 "self.fov_deg": A, "actors": A, "actors.los": A, "events": "derived",
                 "extra.score": A,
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
        count only if the hook ever omitted sv_time."""
        t = raw.get("sv_time")
        if t is not None and self._t0 is not None:
            return round(max(0.0, float(t) - self._t0), 6)
        return round(frame * FRAME_S, 6)

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        frame = int(raw.get("frame", 0))
        # DarkPlaces measures fov across a 4:3 view; the render is 4:3, so it is horizontal.
        w, h = raw.get("vid_w") or VID_W, raw.get("vid_h") or VID_H
        fov_x = float(raw.get("fov") or 90.0)
        fov_y = math.degrees(2 * math.atan(math.tan(math.radians(fov_x) / 2) * h / w))
        s = raw.get("self")
        if s is not None:
            dead = bool(s["deadflag"]) or s["health"] <= 0 or s["cn"] != "player"
            ang = s["v_angle"]
            if fix_on(self._fix, "aim_target") and s.get("cl_angle"):
                # adapter fix "aim_target" (coach review xonotic X1, waits for question 8): the
                # client view cl.viewangles [pitch, yaw], which the hook already sends, instead of
                # the server v_angle that trails it by one engine frame. Same pitch convention.
                ang = [s["cl_angle"][0], s["cl_angle"][1]]
            idx = AMMO_INDEX.get(s.get("aname") or "")
            clip = int(s["clip_size"])
            me = {"pos": [float(v) for v in s["pos"]],
                  "yaw_deg": wrap_deg(float(ang[1])),
                  "pitch_deg": max(-90.0, min(90.0, -wrap_deg(float(ang[0])))),
                  "vel": [float(v) for v in s["vel"]],
                  "hp": float(s["health"]),
                  "hp_max": (HEALTH_START if fix_on(self._fix, "events") else float(s["health_limit"]) or None),
                  "armor": float(s["armor"]), "weapon": s.get("wname"),
                  "ammo_mag": int(s["clip_load"]) if clip > 0 else None,
                  "ammo_reserve": None if idx is None else int(s["ammo"][idx]),
                  "alive": not dead, "crouched": bool(s["crouch"]), "fov_deg": fov_y}
            self._last_self = me
        elif self._last_self is not None:
            me = dict(self._last_self)
        else:
            me = {"pos": [0.0, 0.0, 0.0], "yaw_deg": 0.0, "pitch_deg": 0.0, "vel": None,
                  "hp": 0.0, "hp_max": None, "armor": None, "weapon": None, "ammo_mag": None,
                  "ammo_reserve": None, "alive": False, "crouched": None, "fov_deg": fov_y}
        my_team = None if s is None else s.get("team")
        teamplay = bool(raw.get("teamplay"))
        actors = [{"id": int(a["id"]), "kind": "bot" if a["bot"] else "player",
                   "team": a["team"] if teamplay else None,
                   "pos": [float(v) for v in a["pos"]], "hp": float(a["health"]),
                   "alive": not a["deadflag"] and a["health"] > 0,
                   "hostile": a["team"] != my_team if teamplay else True,
                   "los": bool(a["los"]), "name": a.get("name"), "armor": a.get("armor")}
                  for a in raw.get("actors", [])]
        events = [make_event(e["type"], int(e.get("tick", frame)), e.get("source"), e.get("target"),
                             e.get("amount"), e.get("detail")) for e in raw.get("events", [])]
        if fix_on(self._fix, "events"):
            for ev in events:
                if ev["type"] == "pickup" and ev["detail"] is None:
                    kinds = pickup_kinds(self._fx_prev, s)
                    ev["detail"] = {"kind": kinds[0] if kinds else None, "kinds": kinds,
                                    "derived": "step_delta"}
        if s is not None:
            self._fx_prev = s
        done = bool(raw.get("intermission"))
        if done and not self._ended:           # the shipped end of a match, with limits armed
            self._ended = True
            events.append(make_event("round_end", frame, None, None, None,
                                     {"reason": "intermission", "frags": None if s is None else s.get("frags")}))
        return {
            "tick": frame, "game_time_s": self._game_time(raw, frame),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": "intermission" if done else None},
            "extra": {"map": raw.get("map"), "sv_time": raw.get("sv_time"), "rng": raw.get("rng"),
                      "edicts": raw.get("edicts"),
                      "eye_height_now": None if s is None else s.get("view_ofs"),
                      "frags": None if s is None else s.get("frags"),
                      # contract 1.3: the game's own frag counter (totalfrags), as the scoreboard keeps it
                      "score": {"self": None if s is None else s.get("frags"), "kills": None, "teams": None},
                      **({"items": self.item_rows(raw), "item_bits": None if s is None else s.get("items")}
                         if self.config.get("item_list") else
                         # adapter fix "events": the player's item bit field leaves the contract 1.3
                         # key extra.items and goes to extra.item_bits, as the item_list branch does
                         {"item_bits": None if s is None else s.get("items")} if fix_on(self._fix, "events") else
                         {"items": None if s is None else s.get("items")}),
                      "weapons_mask": None if s is None else s.get("weapons"),
                      "weapon_id": None if s is None else s.get("wid"),
                      "switch_weapon_id": None if s is None else s.get("swid"),
                      "ammo": None if s is None else s.get("ammo"),
                      "hit_total": None if s is None else s.get("hit_total"),
                      "classname": None if s is None else s.get("cn"),
                      "units": "quake", "control_step": self._steps,
                      "frames_per_step": FRAMES_PER_STEP},
        }


ADAPTER_CLASS = XonoticAdapter
