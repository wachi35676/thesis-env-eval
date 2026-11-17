"""UFA adapter for Blue Nebula 1.6.1 (Red Eclipse 1.x fork, Cube 2 engine). Tier T1.

The game is built from its own source (tag v1.6.1) inside WSL Ubuntu with a small C++ hook
(``hook/ufa_hook.cpp``, inserted by ``hook/apply.sh`` into a working copy). The hook is
inert unless ``UFA_PORT`` is set. When armed it replaces the engine's wall clock with a
virtual clock and runs the main loop in lockstep: one control step = 133/134 ms of game
time split into 8 engine frames, driven over one local TCP connection with text commands
and one JSON reply per command. The game runs on an Xvfb display (:311) inside WSL, never
on the Windows desktop, and renders only frames that are asked for (screenshots).

Frame conversion (Cube 2 stores a left-handed world as rendered: mouse right increases yaw,
and yaw 0 faces +y with yaw 90 facing -x):
  canonical x = -cube_x / 8, y = cube_y / 8, z = cube_z / 8 (8 Cube units per metre,
  the game's own HUD scale); yaw_deg = 90 - cube_yaw; pitch is unchanged (positive up).
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port, \
    make_capabilities, run_wsl, win_to_wsl_path
from ufa.contract import (Action, PITCH_DEG, STEP_S, TURN_DEG, make_event, wrap_deg)
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.adapters.blue_nebula import c14 as _c14

PORT_BLOCK = (40220, 40239)
XVFB_DISPLAY = 311
WORK = "/root/ufa/R46012"
BINARY = f"{WORK}/bin/blue-nebula_ufa"
GAME_DIR = f"{WORK}/game"          # copy of the release's share/blue-nebula (config + data)
HOME_DIR = f"{WORK}/home"
UNITS_PER_M = 8.0
# torso hit box centre above the feet: gameent::hitboxes() puts torso at o.z - 0.45*height, and o is
# the eye, height above the feet, so the centre is 0.55*height = 0.55*14 units = 7.7 units = 0.9625 m
TARGET_HEIGHT_M = 0.55 * 14.0 / UNITS_PER_M

CS_ALIVE, CS_DEAD, CS_EDITING, CS_SPECTATOR, CS_WAITING = range(5)
A_PLAYER, A_BOT, A_TURRET = 0, 1, 2

# weapons.h fullauto, primary row (claw, pistol, sword, shotgun, smg, flamer, plasma, zapper, rifle,
# grenade, mine, rocket, melee): weapons::shoot clears AC_PRIMARY after one shot when this is 0
# (weapons.cpp:391), so a held key in the shipped game fires these once per press
FULLAUTO = (1, 0, 1, 0, 1, 1, 1, 1, 0, 0, 0, 0, 1)

MOVE_MAP = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, 1), 4: (0, -1)}   # (move, strafe), strafe +1 = left


def _free_gb() -> float | None:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-c",
                            "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                           capture_output=True, text=True, timeout=30)
        return int(r.stdout.strip()) / (1024.0 * 1024.0)
    except Exception:
        return None


def _memory_guard(wait_s: float = 60.0, tries: int = 10) -> None:
    """The fleet's rule: wait while under 6 GB free, never start a game under 4 GB."""
    free = None
    for _ in range(tries):
        free = _free_gb()
        if free is None or free >= 6.0:
            return
        time.sleep(wait_s)
    if free is not None and free < 4.0:
        raise RuntimeError(f"only {free:.1f} GB free, refusing to start the game")


class BlueNebulaAdapter(Adapter):
    name = "blue_nebula"
    tier = "T1"
    engine = "cube2-redeclipse1 (Blue Nebula 1.6.1)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._raw: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census behaviour
        self._ep_steps = 0
        self._prev_fire = 0          # the agent's own fire input on the previous step
        self._press_pending = False  # a semi-automatic press that has not yet produced a shot
        self._init = ""
        self._last_reset_wall_s: float | None = None

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "abuse", "mode": 2, "mutators": 0, "frames_per_step": 8,
                       "max_steps": 0, "width": 640, "height": 480, "connect_timeout": 90.0,
                       "reset_timeout": 240.0, "render_every_step": False,
                       "log_path": None,
                       # "reconnect" (default, reset fix 2026-11-05): a reset after a played episode
                       # leaves the local game and starts a new one, as launch does. "inprocess" is
                       # the earlier reset (two map changes), kept only as a named diagnostic.
                       "reset_mode": "reconnect",
                       # rollout 2026-11-08 bug keys. Defaults are the adapter's own runtime and an
                       # empty cause list, so a launch without them is unchanged.
                       "binary": BINARY, "home_dir": HOME_DIR, "ufa_bugs": [], "claim_items": False,
                       **(config or {})}
        self._fix = enabled_groups(config)
        if _c14.on(self):          # fix group contract_1_4 (off by default): fail closed before any start
            _c14.check_launch(config, self.config)
        _memory_guard()
        lo, hi = PORT_BLOCK
        port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        w, h = int(self.config["width"]), int(self.config["height"])
        self._xvfb = Xvfb(XVFB_DISPLAY, self._procs, width=w, height=h)
        self._xvfb.start()
        _wait_display_free(XVFB_DISPLAY)
        home = str(self.config["home_dir"])
        run_wsl(f"mkdir -p {home}", timeout=20)
        # waitmode, specmode and intermmode 0 turn off SpecTV, a viewing mode whose camera draws from
        # the shared RNG. servermaster "" stops any master server contact (config/version.cfg sets one).
        # sv_demoautorec 0 stops the demo recorder, the one path that reads the wall clock in play
        # (server::sendpackets). A 3,000 step trace was byte identical with it on and off.
        init = ('name ufabot; playerloadweap "3 4"; maxfps 0; menufps 0; waitmode 0; specmode 0; '
                'intermmode 0; servermaster ""; sv_demoautorec 0')
        self._init = init
        env = {**self._xvfb.env(), "SDL_AUDIODRIVER": "dummy", "UFA_PORT": str(port),
               "UFA_FRAMES": str(int(self.config["frames_per_step"])),
               "LIBGL_ALWAYS_SOFTWARE": "1"}
        bugs = _bugs_str(self.config.get("ufa_bugs"))
        if bugs:
            env["UFA_BUGS"] = bugs        # read once by the guarded game code; absent when nothing is armed
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.env(env)
        log = self.config.get("log_path")
        proc = self._procs.start(
            ["setarch", "x86_64", "-R", str(self.config["binary"]), f"-h{home}", "-df0", f"-dw{w}", f"-dh{h}", f"-x{init}"],
            cwd=GAME_DIR, env=env, wsl=True, log_path=log)
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)
        # two discarded resets: the first two map loads after launch leave different state
        # from every later one, so without them the first episodes could never repeat
        self.reset(seed)
        self.reset(seed)

    def reset(self, seed: int) -> dict[str, Any]:
        c = self.config
        line = f"reset {int(seed)} {int(c['mode'])} {int(c['mutators'])} {c['map']}"
        t0 = time.monotonic()
        if self._ep_steps > 0:
            if c.get("reset_mode", "reconnect") == "reconnect":
                # Reset fix (2026-11-05). The local server keeps the agent's own client across a map
                # change, and with it the session totals (totalfrags, totaldeaths, timeplayed) that the
                # shipped team balance reads (teambalance 6 with teambalancestyle 6, combined K/D), so
                # bots are teamed and spawned differently after play than after launch. Leaving the
                # local game with the shipped `disconnect` command drops that client; the next map
                # starts a new local game with a new client, exactly as launch does. Then the launch
                # sequence is repeated: the init script and the two discarded map loads.
                self._cmd("cmd disconnect 1", timeout=60.0)
                self._cmd("cmd " + self._init, timeout=60.0)
                self._cmd(line, timeout=float(c["reset_timeout"]))
                self._cmd(line, timeout=float(c["reset_timeout"]))
            else:
                # diagnostic only: one empty map change after a played episode (the earlier reset)
                self._cmd(line, timeout=float(c["reset_timeout"]))
        raw = self._cmd(line, timeout=float(c["reset_timeout"]))
        self._last_reset_wall_s = round(time.monotonic() - t0, 3)
        self._ep_steps = 0
        self._prev_fire = 0
        self._press_pending = False
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, detail={"map": raw.get("map"), "seed": int(seed)}))
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs, self.config)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        mv, st = MOVE_MAP[action.move]
        if action.look is not None:
            # contract 1.1 continuous look: the hook spreads it evenly over the step's 8 frames
            # (a rate, never a one-frame snap, ruling R10); turn and pitch are 0 by contract
            dyaw_cube = -float(action.look[0])     # canonical left (+) is Cube yaw decrease
            dpitch = float(action.look[1])         # both positive up; the hook clamps to +/- 89.9
        else:
            dyaw_cube = -TURN_DEG[action.turn]     # canonical left (+) is Cube yaw decrease
            dpitch = PITCH_DEG[action.pitch]
        fire = self._fire_input(int(action.fire))
        render = 2 if self.config.get("render_every_step") else 0
        raw = self._cmd(f"step {mv} {st} {dyaw_cube:.4f} {dpitch:.4f} {fire} {action.jump} "
                        f"{action.crouch} {action.reload} {action.use} {action.next_weapon} {render}")
        self._ep_steps += 1
        if any(e.get("type") == "weapon_fired" for e in raw.get("events", [])):
            self._press_pending = False
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs, self.config)
        self._last = obs
        return obs, obs["events"]

    def _semi(self) -> bool:
        w = int(((self._raw or {}).get("p") or {}).get("weap", -1))
        return 0 <= w < len(FULLAUTO) and not FULLAUTO[w]

    def _fire_input(self, fire: int) -> int:
        """The hook calls doaction(AC_PRIMARY, fire) on every step (pass 3 audit finding, after
        Red Eclipse). A held key in the shipped game presses once, and a semi-automatic weapon
        then clears the press when it shoots, so a held trigger on such a weapon is passed on
        only until its one shot has gone. Full-auto weapons keep the press while fire is held."""
        held = fire and self._prev_fire
        self._prev_fire = fire
        if not fire:
            self._press_pending = False
            return 0
        if not self._semi():
            return 1
        if not held:
            self._press_pending = True
            return 1
        return 1 if self._press_pending else 0

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._send_text("quit")
                self._ch.recv(timeout=5.0)
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            try:
                time.sleep(0.5)
            except Exception:
                pass
            self._procs.close()
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.crouched": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative",
                 **({"extra.items": "authoritative"} if (self.config.get("claim_items")
                                                           or fix_on(self._fix, "items")) else {})},
            speed="lockstep", determinism="expected", headless=True,
            # positions are already metres (``_pos`` divides by UNITS_PER_M), so the true scale is
            # 1 unit per metre. The census declared UNITS_PER_M (8), kept when the scale fix is off.
            units="m", units_per_m=(1.0 if fix_on(self._fix, "scale") else UNITS_PER_M),
            fov_deg=True, los=True,
            eye_height=1.75, look=True, target_height=TARGET_HEIGHT_M, aspect=float(self.config.get("width", 640)) / float(self.config.get("height", 480)),
            notes=("Built from source with a guarded C++ hook (UFA_PORT); virtual clock, 8 engine frames "
                   "per 133.3 ms step; runs on Xvfb :311 in WSL with Mesa llvmpipe. Bots come from the map's "
                   "waypoints in the offline game. armor and ammo_reserve are null: Blue Nebula has no armour "
                   "and no reserve pool (magazine reloads from an unlimited store). use is the game's "
                   "own `use` action (pick up / interact). self.pos is the feet; the eye is self.pos + "
                   "extra.eye_height_now (1.75 m standing, 1.225 m crouched). Deterministic for one binary on "
                   "one machine: sound is off and cosmetic draws use a private stream when armed. "
                   "Hit zones are the game's geometric defaults, not animated model tags, because "
                   "rendering is skipped. look (contract 1.1) is applied as a rate over the step's 8 frames. "
                   "See ADAPTER.md sections 4, 6 and 8."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps, self.config) if _c14.on(self) else caps

    # ------------------------------------------------------------------ io
    def _send_text(self, line: str) -> None:
        assert self._ch is not None
        self._ch.sock.settimeout(self._ch.io_timeout)
        self._ch.sock.sendall((line + "\n").encode("utf-8"))

    def _cmd(self, line: str, timeout: float = 60.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._send_text(line)
        reply = self._ch.recv(timeout=timeout)
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def console(self, script: str) -> dict[str, Any]:
        """Run one CubeScript console command in the game (debugging and setup)."""
        return self._cmd("cmd " + script)

    # ------------------------------------------------------------------ conversion
    @staticmethod
    def _pos(o: list[float], height: float = 0.0) -> list[float]:
        return [-o[0] / UNITS_PER_M, o[1] / UNITS_PER_M, (o[2] - height) / UNITS_PER_M]

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        obs = self._to_canonical_census(raw)
        return apply_fixes(obs, self._fix) if self._fix else obs

    def _to_canonical_census(self, raw: dict[str, Any]) -> dict[str, Any]:
        self._raw = raw
        p = raw["p"]
        alive = p["state"] == CS_ALIVE
        team_mode = bool(raw.get("team_mode"))
        vel = [-(p["vel"][0] + p["falling"][0]) / UNITS_PER_M, (p["vel"][1] + p["falling"][1]) / UNITS_PER_M,
               (p["vel"][2] + p["falling"][2]) / UNITS_PER_M]
        fov = float(raw.get("fovy") or 0.0)
        me = {
            "pos": self._pos(p["o"], p["height"]),
            "yaw_deg": wrap_deg(90.0 - float(p["yaw"])),
            "pitch_deg": max(-90.0, min(90.0, float(p["pitch"]))),
            "vel": vel,
            "hp": float(p["health"]),
            "hp_max": float(p["maxhealth"]),
            "armor": None,
            "weapon": p["weapname"] if p["weap"] >= 0 else None,
            "ammo_mag": int(p["ammo"]) if p["ammo"] >= 0 else None,
            "ammo_reserve": None,
            "alive": alive,
            "crouched": bool(p["crouch"]),
            "fov_deg": fov if 0.0 < fov < 180.0 else None,
        }
        actors = []
        for a in raw.get("actors", []):
            at = int(a["actortype"])
            kind = "bot" if at == A_BOT else ("enemy_ai" if at >= A_TURRET else "player")
            a_alive = a["state"] == CS_ALIVE
            hostile = (a["team"] != p["team"]) if team_mode else True
            actors.append({
                "id": f"c{a['cn']}", "kind": kind, "team": a["team"],
                "pos": self._pos(a["o"], a["height"]), "hp": float(a["health"]),
                "alive": a_alive, "hostile": hostile,
                "los": bool(a["los"]) if (a_alive and alive) else False,
                "name": a.get("name"), "frags": a.get("frags"),
            })
        events = []
        for e in raw.get("events", []):
            t = e["type"]
            # the hook names the agent "player"; the contract's agent id is "self" (02:45 addition)
            src = "self" if e.get("source") == "player" else e.get("source")
            tgt = "self" if e.get("target") == "player" else e.get("target")
            events.append(make_event(t, int(e["tick"]), src, tgt,
                                     e.get("amount"), e.get("detail")))
        done, reason = False, None
        if raw.get("intermission"):
            done, reason = True, "intermission"
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._ep_steps >= ms:
            done, reason = True, "max_steps"
        return {
            "tick": int(raw["tick"]),
            "game_time_s": float(raw["millis"]) / 1000.0,
            "self": me,
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": raw.get("map"), "gamemode": raw.get("gamemode"),
                      "mutators": raw.get("mutators"), "gamestate": raw.get("gamestate"),
                      "timeremaining_s": raw.get("timeremaining_s"), "frags": p.get("frags"),
                      "deaths": p.get("deaths"), "points": p.get("points"), "team": p.get("team"),
                      "zoomed": bool(p.get("zoom")),
                      "fire_needs_release": bool(0 <= int(p["weap"]) < len(FULLAUTO)
                                                 and not FULLAUTO[int(p["weap"])]), "eye_height_m": float(p["height"]) / UNITS_PER_M,
                      "eye_height_now": float(p["height"]) / UNITS_PER_M,
                      "hfov_deg": raw.get("curfov"), "state": p["state"], "step": raw.get("step"),
                      # rollout 2026-11-08, present only with the private rollout hook build
                      **({"spawn_protect_s": float(raw["protect"]) / 1000.0} if "protect" in raw else {}),
                      **({"items": [{"id": int(it["i"]), "kind": str(it["w"]), "pos": self._pos(it["o"]),
                                     "available": bool(it["s"]), "respawn_s": None}
                                    for it in raw["items"]]} if "items" in raw else {})},
        }

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render one frame in the game and save it with the engine's own screenshot command."""
        if self._ch is None:
            return False
        name = f"ufa_bn_shot_{os.getpid()}"
        try:
            self._cmd(f"shot {name}", timeout=60.0)
        except Exception:
            return False
        out = win_to_wsl_path(Path(path).resolve())
        # the engine writes relative to its home directory and appends the image extension
        run_wsl(f"f=$(ls {HOME_DIR}/{name}* {GAME_DIR}/{name}* 2>/dev/null | head -1); "
                f"[ -n \"$f\" ] && convert \"$f\" png:'{out}' && rm -f \"$f\"; echo rc=$?", timeout=60)
        return Path(path).exists() and Path(path).stat().st_size > 0


ADAPTER_CLASS = BlueNebulaAdapter


# ------------------------------------------------------------------ adapter fixes 2026-11-14
# Off by default (ufa/adapter_fixes.py). Observation only, read from what the hook already sends.
#: Melee tools of the shipped weapon table (claw, sword, melee in src/game/weapons.h). They use
#: no ammunition, so the events group reports a null magazine for them, never a count.
MELEE_WEAPONS = ("claw", "sword", "melee")


def apply_fixes(obs: dict[str, Any], groups: frozenset[str] | set[str]) -> dict[str, Any]:
    """The census observation with the switched on fix groups applied (a new dict).

    events : a pickup whose detail names no item (the hook writes the weapon ``none``) gets the
             ``kind`` of the item list row with the same entity id, and a melee tool reports a
             null magazine. The scale group acts in ``capabilities`` only, since positions are
             already metres (every position, velocity, eye and target height is divided by
             ``UNITS_PER_M`` here).
    """
    out = dict(obs)
    if fix_on(groups, "events"):
        ex = out.get("extra") or {}
        kinds = {r.get("id"): r.get("kind") for r in (ex.get("items") or []) if isinstance(r, dict)}
        evs = []
        for e in out.get("events") or []:
            d = e.get("detail")
            if (e.get("type") == "pickup" and isinstance(d, dict) and d.get("kind") in (None, "none")
                    and kinds.get(d.get("ent")) is not None):
                nd = {**d, "kind": kinds[d["ent"]]}
                if "kind" in d:
                    nd["kind_hook"] = d["kind"]
                e = {**e, "detail": nd}
            evs.append(e)
        out["events"] = evs
        s = dict(out.get("self") or {})
        if s.get("weapon") in MELEE_WEAPONS:
            s["ammo_mag"] = None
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
