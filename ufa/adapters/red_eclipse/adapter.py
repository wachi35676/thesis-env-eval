"""UFA adapter for Red Eclipse 2.0.0 (Tesseract derived Cube 2 family). Tier T1.

The game is built from the source tree carried in the official 2.0.0 release, inside WSL
Ubuntu, with a small C++ hook (``hook/ufa_hook.cpp``, inserted by ``hook/apply.sh`` into a
working copy on D:). The hook is inert unless ``UFA_PORT`` is set. When armed it replaces
the engine clock with a virtual clock and runs the main loop in lockstep: one control step
is 133 or 134 ms of game time split into 8 engine frames, driven over one local TCP
connection with text commands and one JSON reply per command. The game runs on an Xvfb
display (:351) in WSL, never on the Windows desktop, and renders only requested frames.

Frame conversion (the Cube world is left-handed as rendered: mouse right increases yaw, and
yaw 0 faces +y with yaw 90 facing -x):
  canonical x = -cube_x / 8, y = cube_y / 8, z = cube_z / 8 (the game's own HUD shows
  distance as units / 8 metres, hud.cpp); yaw_deg = 90 - cube_yaw; pitch is unchanged.
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port, \
    make_capabilities, run_wsl, win_to_wsl_path
from ufa.contract import Action, PITCH_DEG, TURN_DEG, make_event, wrap_deg

PORT_BLOCK = (41020, 41039)
XVFB_DISPLAY = 351
GAME_DIR = "/mnt/d/fps-slr/adapters/work/N0306/game"
BINARY = f"{GAME_DIR}/bin/redeclipse_ufa"
HOME_DIR = "/mnt/d/fps-slr/adapters/work/N0306/home"
UNITS_PER_M = 8.0
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"

CS_ALIVE, CS_DEAD, CS_EDITING, CS_SPECTATOR, CS_WAITING = range(5)
A_PLAYER, A_BOT = 0, 1

MOVE_MAP = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, 1), 4: (0, -1)}   # (move, strafe), strafe +1 = left

# primary fire is full auto (click and hold) for these weapon indices, from the shipped
# `fullauto` row in src/game/weapons.h (claw, pistol, sword, shotgun, smg, flamer, plasma,
# zapper, rifle, grenade, mine, rocket, melee). Every other weapon fires once per press.
FULLAUTO = (1, 0, 1, 0, 1, 1, 1, 1, 0, 0, 0, 0, 1)

# torso centre above the feet: gameent::torsotag() puts it at the eye minus 0.45 of the body
# height, and the eye sits at the body height above the feet, so 0.55 x 27 units (game.h).
TARGET_HEIGHT_M = 0.55 * 27.0 / UNITS_PER_M


class RedEclipseAdapter(Adapter):
    name = "red_eclipse"
    tier = "T1"
    engine = "tesseract-redeclipse2 (Red Eclipse 2.0.0)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._raw: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}
        self._ep_steps = 0
        self._prev_fire = 0          # the agent's own fire input on the previous step
        self._press_pending = False  # a semi-automatic press that has not yet produced a shot

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "auster", "mode": 2, "mutators": 1, "frames_per_step": 8,
                       "max_steps": 0, "width": 640, "height": 480, "connect_timeout": 300.0,
                       "reset_timeout": 300.0, "render_every_step": False, "resets": 1,
                       "init": "", "log_path": None, "memory_guard": True,
                       # opt-in diagnostic only (pass 3): a spawn attempt on every dead step
                       # without a press. Default off, the shipped spawn on a fire or jump press.
                       "autorespawn": False, **(config or {})}
        if self.config["memory_guard"]:
            r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD], capture_output=True,
                               text=True, timeout=660)
            if r.returncode != 0:
                raise RuntimeError(f"memory guard refused the launch: {r.stdout.strip()}")
        port = find_free_port(*PORT_BLOCK)
        self._procs = ProcessGroup(label=self.name)
        w, h = int(self.config["width"]), int(self.config["height"])
        self._xvfb = Xvfb(XVFB_DISPLAY, self._procs, width=w, height=h)
        self._xvfb.start()
        run_wsl(f"mkdir -p {HOME_DIR}", timeout=20)
        init = ("name ufabot; playerloadweap \"4 8\"; maxfps 0; menufps 0; showloadoutmenu 0; waitmode 0; specmode 0; intermmode 0; ui_profile_welcome = 0; "
                "ui_profile_controls = 0; " + str(self.config["init"]))
        env = {**self._xvfb.env(), "SDL_AUDIODRIVER": "dummy", "UFA_PORT": str(port),
               "UFA_FRAMES": str(int(self.config["frames_per_step"])),
               "LIBGL_ALWAYS_SOFTWARE": "1",
               "UFA_AUTORESPAWN": "1" if self.config.get("autorespawn") else "0"}
        proc = self._procs.start(
            ["setarch", "x86_64", "-R", BINARY, f"-h{HOME_DIR}", "-df0", f"-dw{w}", f"-dh{h}", f"-x{init}"],
            cwd=GAME_DIR, env=env, wsl=True, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)
        for _ in range(int(self.config["resets"])):
            self.reset(seed)

    def reset(self, seed: int) -> dict[str, Any]:
        c = self.config
        line = f"reset {int(seed)} {int(c['mode'])} {int(c['mutators'])} {c['map']}"
        if self._ep_steps > 0:
            # One map change does not clear everything an episode leaves in the server: the next
            # run differed (a self hit dealt no damage) unless one empty reset came between them.
            self._cmd(line, timeout=float(c["reset_timeout"]))
        raw = self._cmd(line, timeout=float(c["reset_timeout"]))
        self._ep_steps = 0
        self._prev_fire = 0
        self._press_pending = False
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, detail={"map": raw.get("map"), "seed": int(seed)}))
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        mv, st = MOVE_MAP[action.move]
        if action.look is not None:
            # contract 1.1 continuous look: the hook adds one eighth before each of the step's 8
            # frames (a rate, never a one-frame snap, ruling R10); turn and pitch are 0 by contract
            dyaw_cube = -float(action.look[0])    # canonical left (+) is Cube yaw decrease
            dpitch = float(action.look[1])        # both positive up; fixangles() clamps pitch
        else:
            dyaw_cube = -TURN_DEG[action.turn]    # canonical left (+) is Cube yaw decrease
            dpitch = PITCH_DEG[action.pitch]
        fire = self._fire_input(int(action.fire))
        render = 2 if self.config.get("render_every_step") else 0
        raw = self._cmd(f"step {mv} {st} {dyaw_cube:.4f} {dpitch:.4f} {fire} {action.jump} "
                        f"{action.crouch} {action.reload} {action.use} {action.next_weapon} {render}")
        self._ep_steps += 1
        if any(e.get("type") == "weapon_fired" for e in raw.get("events", [])):
            self._press_pending = False
        obs = self._to_canonical(raw)
        self._last = obs
        return obs, obs["events"]

    def _semi(self) -> bool:
        w = int(((self._raw or {}).get("p") or {}).get("weap", -1))
        return 0 <= w < len(FULLAUTO) and not FULLAUTO[w]

    def _fire_input(self, fire: int) -> int:
        """Fire is a held trigger (contract.py). Since the pass 3 follow-up the hook itself
        presses primary on the 0 to 1 edge, holds it while fire stays 1 and releases it on 1 to 0,
        as a held shipped key does, so a semi-automatic weapon clears its own press after one
        shot. The agent's level is passed on unchanged. The pass 2 adapter-side guard, which
        depended on a weapon_fired event arriving, is retired."""
        self._prev_fire = fire
        return 1 if fire else 0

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
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative",
                 "self.crouched": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=27.0 / UNITS_PER_M, look=True, target_height=TARGET_HEIGHT_M, aspect=float(self.config.get("width", 640)) / float(self.config.get("height", 480)),
            notes="see ADAPTER.md")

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
            "ammo_reserve": int(p["store"]) if p.get("store", -1) >= 0 else None,
            "alive": alive,
            "crouched": bool(p["crouch"]),
            "fov_deg": fov if 0.0 < fov < 180.0 else None,
        }
        actors = []
        for a in raw.get("actors", []):
            at = int(a["actortype"])
            kind = "bot" if at == A_BOT else ("enemy_ai" if at > A_BOT else "player")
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
            # the hook names the agent "player"; the contract's agent id is "self"
            src = "self" if e.get("source") == "player" else e.get("source")
            tgt = "self" if e.get("target") == "player" else e.get("target")
            events.append(make_event(e["type"], int(e["tick"]), src, tgt,
                                     e.get("amount"), e.get("detail")))
        done, reason = False, None
        if raw.get("intermission"):
            done, reason = True, "intermission"
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._ep_steps >= ms:
            done, reason = True, "max_steps"
        eye = float(p["height"]) / UNITS_PER_M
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
                      "zoomed": bool(p.get("zoom")), "eye_height_now": eye, "eye_height_m": eye,
                      "hfov_deg": raw.get("curfov"), "state": p["state"], "step": raw.get("step"),
                      "fire_needs_release": bool(0 <= int(p["weap"]) < len(FULLAUTO) and not FULLAUTO[int(p["weap"])])},
        }

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render one frame in the game and save it with the engine's own screenshot command."""
        if self._ch is None:
            return False
        name = f"ufa_re_shot_{os.getpid()}"
        try:
            self._cmd(f"shot {name}", timeout=120.0)
        except Exception:
            return False
        out = win_to_wsl_path(Path(path).resolve())
        # the engine writes relative to its home directory and appends the image extension
        run_wsl(f"f=$(ls {HOME_DIR}/{name}* {GAME_DIR}/{name}* 2>/dev/null | head -1); "
                f"[ -n \"$f\" ] && convert \"$f\" png:'{out}' && rm -f \"$f\"; echo rc=$?", timeout=60)
        return Path(path).exists() and Path(path).stat().st_size > 0


ADAPTER_CLASS = RedEclipseAdapter
