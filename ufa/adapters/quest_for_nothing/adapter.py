"""UFA adapter for Quest For Nothing (uid R29142), tier T1.

Quest For Nothing is a single player first person shooter in custom C23 (one translation
unit, SDL3 through dlopen, OpenGL 3.3): a procedural maze holds about 200 sprite monsters
and the win condition is to kill them all. There is one gun and it has no ammunition limit.

Attachment (hook/): ``ufa_hook.h`` is compiled into a WORKING COPY of the game at
``D:\\fps-slr\\adapters\\work\\R29142\\src`` (built by ``hook/apply.sh``; the pristine tree
under ``D:\\fps-slr\\games\\`` is never written). When ``UFA_HOOK_PORT`` is set the game
listens on 127.0.0.1:<port> inside WSL and runs in LOCKSTEP: each ``step`` command advances
exactly 16 calls of the game's own ``game_update`` at its shipped fixed step of 1/120 s.
The real clock is out of the simulation, and audio is never started. Rendering happens only
on request, and hits do not depend on it. The game runs under Xvfb ``:350`` in WSL Ubuntu.
"""
from __future__ import annotations

import math
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port, make_capabilities, run_wsl
from ufa.contract import (STEP_S, TURN_DEG, PITCH_DEG, Action, make_event, validate_obs, wrap_deg)

PORT_BLOCK = (41000, 41019)
XVFB_DISPLAY = 350
WORK_WSL = "/mnt/d/fps-slr/adapters/work/R29142"
FOV_V_DEG = 70.0          # m4_perspective_to_clip(view, 70, ...) in gfx_end, vertical
EYE_HEIGHT = 0.5          # m4_translate_y(&mtx_head, 0.5f) in player_update
HP_MAX = 10.0             # player_new
# Torso centre above a monster's pos (its feet): the game aims its own shots and the hook's
# los at pos + size.y / 2 (monster.h 108, 165). size.y is sprite height / 32 and varies per
# monster; 0.375 is the median (and the maximum) of size.y / 2 over 538 live monsters of seeds 1 to 3 after 5 steps (ADAPTER.md, pass 2).
# It is only the fallback: every actor now carries its own aim_height (pass 3).
TARGET_HEIGHT = 0.375
# Adapter fixes group scale_estimate: the estimate, its source line and its plausibility check
# live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).
WIDTH, HEIGHT = 800, 600  # SDL_CreateWindow in gfx_init
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"

MONSTER_STATES = {0: "idle", 1: "move", 2: "attack", 3: "shoot", 4: "flee", 5: "dead"}
EV_SOURCE = {"weapon_fired": "self", "hit": "self", "damage_dealt": "self", "kill": "self",
             "damage_taken": "monster"}


def memory_guard() -> None:
    """The project's memory guard: wait for 6 GB free, refuse the launch otherwise."""
    if os.name != "nt":
        return
    r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD],
                       capture_output=True, text=True, timeout=660)
    if r.returncode != 0:
        raise RuntimeError(f"memory guard refused the launch: {r.stdout.strip()}")


def native_to_canonical(x: float, y: float, z: float) -> list[float]:
    """Native: y up, x and z horizontal. Canonical X = x, Y = -z, Z = y (a proper rotation)."""
    return [round(x, 4), round(-z + 0.0, 4), round(y, 4)]


class QuestForNothingAdapter(Adapter):
    name = "quest_for_nothing"
    tier = "T1"
    engine = "custom C23 (SDL3, OpenGL 3.3)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._prev_pos: list[float] | None = None
        self._gt0 = 0.0
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"render": False, "max_steps": 0, "port_block": PORT_BLOCK,
                       "display": XVFB_DISPLAY, "connect_timeout": 60.0, "log_path": None,
                       "debug_validate": False, "work_src": WORK_WSL + "/src", "ufa_bugs": [],
                       **(config or {})}
        memory_guard()
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config["display"]), self._procs, width=WIDTH, height=HEIGHT)
        # Rollout 2026-11-08: the display is this game's own (README port/display block). A
        # previous launch's Xvfb can still be releasing its lock when the next launch starts,
        # so wait up to 60 s for our own lock to clear instead of failing the cell at once.
        # A lock whose owner pid no longer exists is stale and is removed (no process is killed).
        n = int(self.config["display"])
        for _ in range(30):
            try:
                if "busy" not in run_wsl(f"f=/tmp/.X{n}-lock; if [ -e $f ]; then p=$(tr -d ' ' < $f); "
                           f"if [ -n \"$p\" ] && [ ! -e /proc/$p ]; then rm -f $f /tmp/.X11-unix/X{n}; echo cleared; "
                           f"else echo busy; fi; else echo free; fi", timeout=20).stdout:
                    break
            except Exception:
                break
            time.sleep(2.0)
        self._xvfb.start()
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        env = {**self._xvfb.env(), "UFA_HOOK_PORT": str(port), "SDL_VIDEO_DRIVER": "x11",
               "SDL_AUDIO_DRIVER": "dummy", "LIBGL_ALWAYS_SOFTWARE": "1",
               "LD_LIBRARY_PATH": WORK_WSL + "/lib", **self.config.get("extra_env", {})}
        # Rollout 2026-11-08 (ufa/bugs): the single guard list of injected causes. An empty
        # list sets nothing, so every guarded branch takes the shipped path. work_src selects
        # the build tree (hook-only, patched or sabotage copy).
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        if bugs:
            env["UFA_BUGS"] = ",".join(bugs)
        self._proc = self._procs.start(["out/qfn"], wsl=True, cwd=str(self.config["work_src"]), env=env,
                                       log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0,
                                           alive=lambda: self._proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._cmd(f"reset {int(seed) & 0x7fffffff}")
        self._prev_pos = None
        self._gt0 = float(raw["gt"])
        self._steps = 0
        return self._to_canonical(raw)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        # Radians times 1000 is the unit of the game's mouse path; left and up are positive here
        # The hook spreads the value evenly over the step's 16 ticks (yaw/16 per game_update),
        # so a look is a rate, never one-tick assignment (ruling R10). The game clamps pitch
        # to +-90 deg itself (player_update, f_clamp of look.x).
        if action.look is not None:
            yaw = math.radians(float(action.look[0])) * 1000.0
            pitch = math.radians(float(action.look[1])) * 1000.0
        else:
            yaw = math.radians(TURN_DEG[action.turn]) * 1000.0
            pitch = math.radians(PITCH_DEG[action.pitch]) * 1000.0
        render = 1 if self.config.get("render") else 0
        raw = self._cmd(f"step {action.move} {yaw:.5f} {pitch:.5f} {action.fire} "
                        f"{action.jump} {render}")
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
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "absent",
                 "self.ammo_reserve": "absent", "self.armor": "absent",
                 "self.crouched": "absent", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "derived",
                 "events": "derived", "episode": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None,
            fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=WIDTH / HEIGHT, look=True,
            target_height=TARGET_HEIGHT,
            notes=("Single player against monsters (enemy_ai). pos is the feet. Units are the "
                   "game's own: a maze cell is 2 units and the walk speed is 2 units/s; the "
                   "metric scale is unknown. There is one gun with no ammunition and no reload. "
                   "No crouch, reload, use or weapon switch exist. actors.los repeats the game's "
                   "shot test from the eye to the monster's centre, wall pixels included, and "
                   "is false beyond the 15 unit far clip plane. self.hp is the raw unsigned "
                   "counter, which can wrap on overkill (see extra.health_wrapped)."))
        caps = mark_caps(caps, self._fix)
        caps = apply_scale_estimate(caps, "quest_for_nothing", self._fix)
        return caps

    # ------------------------------------------------------------------ internals
    def _cmd(self, line: str) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.sendall((line + "\n").encode("ascii"))
        return self._ch.recv(60.0)

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        ticks = int(raw["ticks"])
        steps = int(raw["steps"])
        # The reset observation is tick 0: the reset itself runs one idle tick
        tick = ticks - 1
        pos = native_to_canonical(*raw["p"])
        vel = None
        if self._prev_pos is not None:
            vel = [round((pos[i] - self._prev_pos[i]) / STEP_S, 4) for i in range(3)]
        self._prev_pos = pos

        # look.y = 0 faces native +z, which is canonical -Y, and look.y grows to the left
        yaw_deg = wrap_deg(math.degrees(raw["yaw"]) - 90.0)
        pitch_deg = -math.degrees(raw["pitch"])

        hp = float(raw["hp"])
        wrapped = hp > HP_MAX
        alive = hp > 0.0
        monsters_alive = int(raw["alive"])
        won = monsters_alive == 0

        actors = []
        counts: dict[str, int] = {}
        for i, (mx, my, mz, health, live, los, state, height) in enumerate(raw["a"]):
            name = MONSTER_STATES.get(int(state), str(state))
            counts[name] = counts.get(name, 0) + 1
            # aim_height (pass 3): the centre of this monster's own hit quad, size.y / 2 above
            # its feet, the point the game itself aims at (monster.h 108, 165). The quad spans 0
            # to size.y (mtx_sprite, monster.h 264-266), size.y = body_height / 32 with
            # body_height in [12, 32] px (monster_sprite.h 83), so size.y / 2 runs 0.1875 to 0.5
            # and the shared TARGET_HEIGHT 0.375 sits on the top edge of the smallest monster.
            # The centre column is opaque on every row (radius >= 1, monster_sprite.h 125-140),
            # so the hit test's alpha >= 0.9 (player.h 212) passes at this point.
            actors.append({"id": i, "kind": "enemy_ai", "team": "monsters",
                           "pos": native_to_canonical(mx, my, mz), "hp": float(health),
                           "alive": bool(live), "hostile": True, "los": bool(los),
                           "aim_height": round(float(height) / 2.0, 5),
                           "ai_state": name})

        events = []
        for etype, amount, target, ev_tick in raw["ev"]:
            source = EV_SOURCE.get(etype)
            tgt: Any = int(target) if target >= 0 else None
            if etype in ("damage_taken", "death"):
                tgt = "self"
            detail = None
            if etype == "round_end":
                detail = "win" if amount > 0 else "death"
                amount = None
            elif etype == "objective":
                detail = "all_monsters_dead"
            elif etype == "round_start":
                detail = f"monsters={int(amount)}"
                amount = None
            events.append(make_event(etype, max(0, int(ev_tick) - 1), source=source, target=tgt,
                                     amount=amount, detail=detail))
        if int(raw.get("dropped", 0)):
            events.append(make_event("error", tick, detail=f"events_dropped={raw['dropped']}"))

        max_steps = int(self.config.get("max_steps") or 0)
        done, reason = False, None
        if not alive:
            done, reason = True, "death"
        elif won:
            done, reason = True, "win"
        elif max_steps and self._steps >= max_steps:
            done, reason = True, "max_steps"

        obs = {
            # The engine's own clock G->time, in microseconds, not a tick count times a constant
            "tick": tick, "game_time_s": round((float(raw["gt"]) - self._gt0) / 1e6, 6),
            "self": {"pos": pos, "yaw_deg": round(yaw_deg, 4), "pitch_deg": round(pitch_deg, 4),
                     "vel": vel, "hp": hp, "hp_max": HP_MAX, "armor": None, "weapon": "gun",
                     "ammo_mag": None, "ammo_reserve": None, "alive": alive, "crouched": None,
                     "fov_deg": FOV_V_DEG},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"steps": steps, "monsters_alive": monsters_alive,
                      "monsters_total": int(raw["total"]), "kills": int(raw["total"]) - monsters_alive,
                      "monster_states": counts, "shoot_timeout": raw["st"],
                      "screen_shake": raw["ss"], "health_wrapped": wrapped,
                      "eye_height_now": EYE_HEIGHT, "engine_dt_s": raw["dt"]},
        }
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Draw the last simulated frame and capture the Xvfb screen, which the window fills."""
        if self._ch is None or self._xvfb is None:
            return False
        try:
            self._cmd("draw")
        except Exception:
            return False
        return self._xvfb.screenshot(path)


ADAPTER_CLASS = QuestForNothingAdapter
