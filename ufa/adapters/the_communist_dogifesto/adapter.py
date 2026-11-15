"""UFA adapter for The Communist Dogifesto (uid R60082), tier T1.

A single player first person shooter in a custom C engine (procgl: OpenGL 3.3, SDL2,
GLEW). The player explores a space station on foot, picks up weapons and fights robot
dogs. The game runs at 120 ticks per second, so one control step is exactly 16 ticks.

Attachment (hook/): ``ufa_hook.c`` plus a few guarded lines compiled into a WORKING COPY
at ``D:\\fps-slr\\adapters\\work\\R60082\\src`` (built by ``hook/apply.sh``; the pristine
tree under ``D:\\fps-slr\\games\\`` is never written). When ``UFA_HOOK_PORT`` is set,
``main()`` skips the menu, listens on 127.0.0.1:<port> inside WSL and runs in LOCKSTEP
through the game's own ``bork_play_tick``. Keys go through the game's control table,
yaw and pitch through its ``mouse_motion`` path. No wall clock reaches the simulation.

Rendering is off by default. All hit logic is CPU side (bullets are stepped against
entity positions), so nothing in combat depends on a render pass: see ADAPTER.md.
"""
from __future__ import annotations

import os
import subprocess
import time
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import Action, STEP_S, make_event, validate_obs, wrap_deg

PORT_BLOCK = (41220, 41240)
XVFB_DISPLAY = 361
WORK_WSL = "/mnt/d/fps-slr/adapters/work/R60082/src"
TICKS_PER_STEP = 16
TICK_HZ = 120.0
FOV_V_DEG = 57.29578       # mat4_perspective(1.0 rad, ...) in pg_viewer_init
EYE_STAND = 0.81           # 0.9 * player half height 0.9 (bork_entity_get_eye)
# Every body's pos is the CENTRE of its box (the player's box is 0.9 half height, so the
# eye is 0.81 above pos, never above the feet).  A bullet hits an enemy when it comes
# within size[0] of the enemy's pos (bullet.c), so the torso centre is pos itself.
TARGET_HEIGHT = 0.0


def memory_guard() -> None:
    """Run the shared guard script; refuse to start the game if it fails."""
    if os.name != "nt":
        return
    r = subprocess.run(["powershell", "-NoProfile", "-File",
                        r"D:\fps-slr\adapters\memguard.ps1"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("memory guard refused: " + r.stdout.strip())


class CommunistDogifestoAdapter(Adapter):
    name = "the_communist_dogifesto"
    tier = "T1"
    engine = "custom C (procgl: OpenGL 3.3, SDL2)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._proc: Any = None
        self._t0 = 0
        self._steps = 0
        self.config: dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"width": 800, "height": 600, "render": False, "max_steps": 0,
                       "port_block": PORT_BLOCK, "display": XVFB_DISPLAY,
                       "connect_timeout": 300.0, "log_path": None, "debug_validate": False,
                       "start_weapon": False, "work_wsl": WORK_WSL, "ufa_bugs": [],
                       **(config or {})}
        memory_guard()
        w, h = int(self.config["width"]), int(self.config["height"])
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config["display"]), self._procs, width=w, height=h)
        self._xvfb.start()
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        # Pass 3: the start is as shipped by default (the steel pipe lies 2 units away
        # and must be picked up with `use`).  start_weapon=True is a named opt-in
        # diagnostic that collects it at reset through the game's own pickup_item.
        start_env = {} if self.config.get("start_weapon") else {"UFA_NO_START_WEAPON": "1"}
        # Contract 1.3 pass: the single guard list of injected causes (ufa/bugs).  An
        # empty list sets nothing, so every guarded branch takes the shipped path.
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        if bugs:
            start_env["UFA_BUGS"] = ",".join(bugs)
        env = {**self._xvfb.env(), "UFA_HOOK_PORT": str(port), "SDL_AUDIODRIVER": "dummy",
               "LIBGL_ALWAYS_SOFTWARE": "1", **start_env,
               **dict(self.config.get("game_env") or {})}
        # work_wsl selects the build tree (hook-only, patched or sabotage copy, ufa/bugs)
        self._proc = self._procs.start(["./procgame"], wsl=True, cwd=str(self.config["work_wsl"]),
                                       env=env,
                                       log_path=self.config.get("log_path"))
        # the Windows relay accepts early and drops: wait for the listener inside WSL
        deadline = time.monotonic() + float(self.config["connect_timeout"])
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError("game exited before its hook listened")
            r = run_wsl(f"ss -ltn | grep -q 127.0.0.1:{port} && echo up", timeout=20)
            if "up" in r.stdout:
                break
            time.sleep(0.3)
        else:
            raise TimeoutError("hook never listened")
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=30.0, io_timeout=120.0,
                                           alive=lambda: self._proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._cmd(f"reset {int(seed) & 0x7fffffff}")
        self._t0 = int(raw["t"])
        self._steps = 0
        return self._to_canonical(raw)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        render = 1 if self.config.get("render") else 0
        line = (f"step {action.move} {action.turn} {action.pitch} {action.fire} "
                f"{action.jump} {action.crouch} {action.reload} {action.use} "
                f"{action.next_weapon} {render}")
        if action.look is not None:
            # contract 1.1: the hook spreads this over the step's 16 ticks as a rate;
            # turn and pitch are 0 whenever look is set (Action enforces it)
            line += f" {float(action.look[0]):.6f} {float(action.look[1]):.6f}"
        raw = self._cmd(line)
        self._steps += 1
        obs = self._to_canonical(raw)
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.sock.sendall(b"close\n")
                self._ch.recv(5.0)
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "absent", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.crouched": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative", "episode": "authoritative",
                 "extra.reload_active": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=EYE_STAND, look=True, target_height=TARGET_HEIGHT,
            aspect=float(self.config.get("width", 800)) / float(self.config.get("height", 600)),
            notes=("Single player against robot dogs (enemy_ai). Units: one map tile is 2 game "
                   "units, the player is 1.8 units tall; metric scale unknown. headless means "
                   "virtual display only. See ADAPTER.md for the start weapon rule."))

    # ------------------------------------------------------------------ internals
    def _cmd(self, line: str) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.sendall((line + "\n").encode("ascii"))
        reply = self._ch.recv(120.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        ticks = int(raw["t"]) - self._t0
        hp = float(raw["hp"])
        alive = hp > 0
        actors = []
        for aid, tname, x, y, z, ehp, hp_max, ealive, los, aware in raw["ents"]:
            actors.append({"id": int(aid), "kind": "enemy_ai", "team": "robots",
                           "pos": [x, y, z], "hp": float(ehp), "alive": bool(ealive),
                           "hostile": True, "los": bool(los), "type": tname,
                           "hp_max": float(hp_max), "aware": bool(aware)})
        events = []
        for etype, amount, detail, target, t, source in raw["ev"]:
            tgt: Any = "self" if target == -2 else (None if target < 0 else int(target))
            events.append(make_event(etype, int(t) - self._t0, source=source, target=tgt,
                                     amount=float(amount), detail=detail or None))
        done, reason = bool(raw["done"]), raw["reason"]
        max_steps = int(self.config.get("max_steps") or 0)
        if not done and max_steps and self._steps >= max_steps:
            done, reason = True, "max_steps"
        mag, res = int(raw["mag"]), int(raw["res"])
        vx, vy, vz = raw["v"]
        obs = {
            "tick": ticks, "game_time_s": round(ticks / TICK_HZ, 4),
            "self": {"pos": raw["p"], "yaw_deg": round(wrap_deg(_deg(raw["dir"][0])), 4),
                     "pitch_deg": round(max(-90.0, min(90.0, _deg(raw["dir"][1]))), 4),
                     "vel": [round(v * TICK_HZ, 4) for v in (vx, vy, vz)],
                     "hp": hp, "hp_max": 100.0, "armor": None, "weapon": raw["w"],
                     "ammo_mag": mag if mag >= 0 else None,
                     "ammo_reserve": res if res >= 0 else None, "alive": alive,
                     "crouched": bool(raw["crouch"]), "fov_deg": FOV_V_DEG},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"eye_height_now": float(raw["eye"]), "on_ground": bool(raw["ground"]),
                      "items": [{"id": i, "type": t, "pos": [x, y, z]}
                                for i, t, x, y, z in raw["items"]],
                      "doorpads": [{"id": i, "pos": [x, y, z], "door_locked": int(lk),
                                    "door_open": bool(op), "pad_on_locked_side": bool(side)}
                                   for i, x, y, z, lk, op, side in raw["pads"]],
                      "looked_item": raw["looked_item"], "looked_object": raw["looked_obj"],
                      "inventory_size": int(raw["inv"]), "menus_refused": int(raw["refused"]),
                      "flashlight_power": int(raw["flash"]),
                      "in_combat": bool(raw["combat"]),
                      # the held item fires once per PRESS (pipe, pistol, shotgun...)
                      "fire_needs_release": bool(raw.get("fhit", 0)),
                      # contract 1.3: the game's own reload state (d->reload_ticks > 0)
                      "reload_active": bool(raw["rl"]),
                      # private observation field, described in the adapter's private folder.
                      # duct, the game's own stand-up headroom test, the flashlight switch
                      "in_duct": bool(raw["duct"]), "can_uncrouch": bool(raw["unc"]),
                      "flashlight_on": bool(raw["fl"])},
        }
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render one first person frame and capture the Xvfb screen (never the desktop)."""
        if self._ch is None or self._xvfb is None:
            return False
        try:
            self._cmd("draw")
            self._cmd("draw")
        except Exception:
            return False
        return self._xvfb.screenshot(path)


def _deg(rad: float) -> float:
    return rad * 57.29577951308232


ADAPTER_CLASS = CommunistDogifestoAdapter
