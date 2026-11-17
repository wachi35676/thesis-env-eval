"""Dungeon of Quake 0.1-alpha adapter, T1, in-process hook in the official win64 release.

The source of this game cannot be used here (see ADAPTER.md), so the shipped exe runs under Wine
in WSL on Xvfb and a small DLL (hook/ufahk.c) is loaded into it through one renamed import in a
working copy. The DLL gives a virtual clock, a frame gate at SwapBuffers, and reads and writes
the game's globals at fixed addresses. It speaks newline JSON on one local port.

Frames: game y is up, canonical z is up. Canonical (x, y, z) = game (x, -z, y). ``self.pos`` and
``actors[].pos`` are the feet: game positions are box centres, so half the box height is removed.
"""
from __future__ import annotations

import math
import os
import shlex
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl, win_to_wsl_path)
from ufa.contract import STEP_S, Action, make_event
from ufa.adapters.dungeon_of_quake import c14 as _c14

PORT_BLOCK = (40380, 40399)
DISPLAY = 319
WORK = "/root/r00105"
HERE = Path(__file__).resolve().parent

FRAMES_PER_STEP = 8
FRAME_S = 166667 / 1e7
PLAYER_HALF_Y = 2.25        # PLAYER_SIZE.y, box half height
EYE_ABOVE_CENTRE = 0.9      # PLAYER_HEAD_CENTER_OFFSET
EYE_HEIGHT = PLAYER_HALF_Y + EYE_ABOVE_CENTRE
HALF_Y = (3.7, 3.0)         # grunt, knight box half height
HP_MAX = 10.0
# torso point above an enemy's feet: midway between the knight (3.0) and grunt (3.7) box centres,
# inside both boxes (knight 6.0 tall, grunt 7.4 tall)
TARGET_HEIGHT = 3.35
WEAPONS = ("shotgun", "machinegun", "laserrifle")
KINDS = ("grunt", "knight")
TURN = {0: 0.0, 1: 9.2, 2: -9.2, 3: 27.5, 4: -27.5}
PITCH = {0: 0.0, 1: 9.2, 2: -9.2}
SHIPPED_MAPS = ("ARENA", "bridge", "example0", "just a jump", "parkour0", "test_bum")
# Adapter fixes group scale_estimate: the estimate, its source line and its plausibility check
# live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).


def to_can(v: list[float]) -> list[float]:
    return [v[0], -v[2], v[1]]


class DungeonOfQuakeAdapter(Adapter):
    name = "dungeon_of_quake"
    tier = "T1"
    engine = "custom Odin / raylib, official win64 release under Wine"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self.config: dict[str, Any] = {}
        self._last: dict[str, Any] | None = None
        self._map = "ARENA"
        self._tp0 = 0.0
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"map": "ARENA", "connect_timeout": 120.0, "max_steps": 0,
                       "width": 640, "height": 360, "draw": False, **(config or {})}
        self._map = str(self.config["map"])
        if self._map not in SHIPPED_MAPS:
            raise ValueError(f"map {self._map!r} is not one the release ships: {SHIPPED_MAPS}")
        # Bug injection (rollout 2026-11-08), all three keys absent by default so the default run
        # is unchanged. ufa_bugs is the armed cause list, delivered as UFA_BUGS (comma separated)
        # and read once by the guarded hook. game_dir and wine_prefix point at a private bug build
        # made by bugs/build_tree.sh, which replaces the adapter's own apply step for that launch.
        gdir = str(self.config.get("game_dir") or WORK + "/game")
        prefix = str(self.config.get("wine_prefix") or WORK + "/wp")
        if self.config.get("game_dir"):
            run_wsl(f"test -f {shlex.quote(gdir + '/UFAHK.dll')} && cp {shlex.quote(gdir + '/maps/' + self._map + '.dqm')} "
                    f"{shlex.quote(gdir + '/maps/_quickload.dqm')}", timeout=120, check=True)
        else:
            hook = win_to_wsl_path(HERE / "hook")
            run_wsl(f"sed 's/\\r$//' {shlex.quote(hook)}/apply.sh | bash -s -- {shlex.quote(hook)} "
                    f"&& cp {shlex.quote(WORK + '/game/maps/' + self._map + '.dqm')} "
                    f"{shlex.quote(WORK + '/game/maps/_quickload.dqm')}", timeout=300)
        lo, hi = PORT_BLOCK
        port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(DISPLAY, self._procs, width=int(self.config["width"]),
                          height=int(self.config["height"]))
        self._xvfb.start()
        env = {**self._xvfb.env(), "WINEPREFIX": prefix, "WINEARCH": "win64",
               "WINEDEBUG": "-all", "WINEDLLOVERRIDES": "mscoree,mshtml=",
               "LIBGL_ALWAYS_SOFTWARE": "1", "UFA_PORT": str(port)}
        if self.config["draw"]:
            env["UFA_DRAW"] = "1"
        bugs = self.config.get("ufa_bugs")
        if isinstance(bugs, (list, tuple)):
            bugs = ",".join(str(b) for b in bugs)
        if bugs:
            env["UFA_BUGS"] = str(bugs)
        proc = self._procs.start(["wine", "dq_ufa.exe"], cwd=gdir, env=env, wsl=True,
                                 log_path=self.config.get("log_path"))
        deadline = time.monotonic() + float(self.config["connect_timeout"])
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise ConnectionError("the game exited before its hook listened")
            r = run_wsl(f"ss -ltn | grep -c ':{port} ' || true", timeout=20)
            if r.stdout.strip() not in ("", "0"):
                break
            time.sleep(0.3)
        else:
            raise TimeoutError(f"the hook did not listen on {port}")
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=30.0, io_timeout=60.0,
                                           alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed)})
        self._last = self._to_canonical(raw, reset=True)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        look = getattr(action, "look", None)
        if look is not None:
            # contract 1.1: a rate, spread over the step's 8 frames by the hook (apply_frame)
            yaw, pitch = float(look[0]), float(look[1])
        else:
            yaw, pitch = TURN[int(action.turn)], PITCH[int(action.pitch)]
        msg = {"cmd": "step", "move": int(action.move), "yaw": yaw,
               "pitch": pitch, "fire": int(action.fire),
               "jump": int(action.jump), "next_weapon": int(action.next_weapon)}
        raw = self._call(msg)
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last, self._last["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "close"})
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            try:
                run_wsl(f"WINEPREFIX={WORK}/wp wineserver -k 2>/dev/null; true", timeout=20)
            except Exception:
                pass
            self._procs.close()
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "next_weapon"],
            obs={"self.pos": "authoritative", "self.vel": "authoritative",
                 "self.yaw_deg": "authoritative", "self.pitch_deg": "authoritative",
                 "self.hp": "authoritative", "self.ammo_mag": "authoritative",
                 "self.weapon": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None,
            fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=float(self.config.get("width", 640)) /
            float(self.config.get("height", 360)),
            look=True, target_height=TARGET_HEIGHT,
            notes="Official win64 release under Wine on Xvfb (headless means a virtual display). "
                  "Lockstep: 8 frames of 1/60 s on a virtual clock. No crouch, reload or use in "
                  "the game. Only the player damages enemies. Events are derived frame by frame "
                  "from game state inside the hook.")
        caps = mark_caps(caps, self._fix)
        caps = apply_scale_estimate(caps, "dungeon_of_quake", self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Draw one frame, grab it from the virtual display, then put the simulation back."""
        if self._ch is None or self._xvfb is None:
            return False
        self._call({"cmd": "shot"})
        return self._xvfb.screenshot(path)

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=60.0)
        if "error" in reply:
            raise RuntimeError(f"hook error: {reply['error']}")
        return reply

    def _to_canonical(self, r: dict[str, Any], reset: bool = False) -> dict[str, Any]:
        tick = int(r["tick"])
        if reset:
            self._tp0 = float(r["tp"])
        ld = r["l"]
        n = math.sqrt(sum(c * c for c in ld)) or 1.0
        yaw = math.degrees(math.atan2(-ld[2], ld[0]))
        if yaw <= -180.0:
            yaw += 360.0
        pitch = math.degrees(math.asin(max(-1.0, min(1.0, ld[1] / n))))
        p = to_can(r["p"])
        p[2] -= PLAYER_HALF_Y
        hp = float(r["hp"])
        gun = int(r["gun"])
        alive = hp > 0
        actors = []
        for k, i, x, y, z, h, los, vx, vy, vz, mov in r["es"]:
            live = h > 0
            actors.append({"id": f"{KINDS[k]}{i}", "kind": "enemy_ai", "team": "enemy",
                           "pos": [x, -z, y - HALF_Y[k]], "hp": h, "alive": live, "hostile": True,
                           "los": bool(los) if live else False,
                           "vel": [vx, -vz, vy], "moving": bool(mov), "class": KINDS[k]})
        events = []
        if reset:
            events.append(make_event("round_start", 0, "world", None, None, self._map))
        for e in r["ev"]:
            # contract: the agent is "self" in source and target; the hook names it "player"
            src = "self" if e["s"] == "player" else e["s"]
            tgt = "self" if e["g"] == "player" else (e["g"] or None)
            events.append(make_event(e["t"], e["tick"], src, tgt, e["a"], e["d"] or None))
        if fix_on(self._fix, "events") and alive and any(
                e["type"] == "death" and e["target"] == "self" for e in events):
            # Adapter fixes 2026-11-14, group events (SYNTHESIS A6): the game runs world_reset
            # in the frame after health reaches zero (player.odin 80 to 81, 368 to 371), so a
            # death inside the step's 8 frames is gone by the end of the step and hp > 0 again.
            # The hook's own death event (ufahk.c line 261) is the authority: report the body
            # dead on that observation, so the documented done on death rule applies.
            alive = False
        fin = bool(r["fin"])
        done, reason = False, None
        if fin:
            done, reason = True, "level_finished"
        elif not alive:
            done, reason = True, "death"
        return {
            "tick": tick, "game_time_s": float(r["tp"]) - self._tp0,
            "self": {"pos": p, "yaw_deg": yaw, "pitch_deg": pitch, "vel": to_can(r["v"]),
                     "hp": hp, "hp_max": HP_MAX, "armor": None,
                     "weapon": WEAPONS[gun] if 0 <= gun < 3 else None,
                     "ammo_mag": int(r["am"][gun]) if 0 <= gun < 3 else None,
                     "ammo_reserve": None, "alive": alive, "crouched": False,
                     "fov_deg": float(r["fov"])},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": self._map, "eye_height_now": EYE_HEIGHT, "on_ground": bool(r["gt"]),
                      "paused": bool(r["paused"]), "ammo": {w: r["am"][i] for i, w in enumerate(WEAPONS)},
                      "dead_enemies": int(r["dead"]), "gun_pickups_left": int(r["ngp"]),
                      "health_pickups_left": int(r["nhp"]),
                      "finish_pos": _feet(r["finish"]), "start_pos": _feet(r["start"]),
                      "engine_frames": int(r["frames"]),
                      "engine_timepassed_s": float(r["tp"])},
        }


def _feet(v: list[float]) -> list[float]:
    return to_can(v)


ADAPTER_CLASS = DungeonOfQuakeAdapter
