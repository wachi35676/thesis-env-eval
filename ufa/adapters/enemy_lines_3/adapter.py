"""UFA adapter for Enemy Lines 3 (uid N0000), tier T1.

Enemy Lines 3 is a single player first person shooter in a custom C++ engine
(OpenGL, SDL 1.2): robots fall into a 40 x 40 tile arena, chase the player and tear
down walls; the player has a laser gun and a jetpack.

Attachment (hook/): a small C++ hook compiled into a WORKING COPY of the game at
``D:\\fps-slr\\adapters\\work\\N0000\\src`` (built by ``hook/apply.sh``; the pristine
tree under ``D:\\fps-slr\\games\\`` is never written). When ``UFA_HOOK_PORT`` is set the
game skips its menu, listens on 127.0.0.1:<port> inside WSL, and runs in LOCKSTEP:
each ``step`` command advances exactly 133 or 134 ms of game time (400 ms per three
steps) in 8 fixed sub ticks, with no wall clock in the simulation. ``game_time_s`` is
summed from the game's own ``Game::ticks_``. The hook replies
with the game's own state (player, every entity, energies, level) and the events
raised at the game's own code sites (laser fired, entity hit, robot contact damage,
pickup, level goal, end of game).

The game runs under Xvfb ``:322`` in WSL Ubuntu. Rendering is done only when it is
needed: before each shot (the game's own hit test is GL depth picking at the screen
centre) and for screenshots, unless ``config["render"]`` is true.
"""
from __future__ import annotations

import ctypes
import math
import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, item_row, mark_caps
from ufa.adapters.enemy_lines_3 import c14 as _c14
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port, make_capabilities, run_wsl
from ufa.contract import Action, make_event, validate_obs, wrap_deg, STEP_S

PORT_BLOCK = (40440, 40460)
XVFB_DISPLAY = 322
WORK_WSL = "/mnt/d/fps-slr/adapters/work/N0000"
SUBTICKS_PER_STEP = 8
FOV_V_DEG = 60.0          # gluPerspective(60, w/h, ...) in main.cc setmode()
EYE_HEIGHT = 0.5          # Game::rotrans translates the camera 0.5 above pos
# Robot model (models/robot.cc) spans y -0.003 .. 0.464 above its pos, unscaled in
# Entity::draw; legs to 0.197, body 0.197 .. 0.321, head 0.349 .. 0.464.
TARGET_HEIGHT = 0.26      # body centre of a robot above its pos

# e_entitytype (entitytype.h)
ET_NAMES = {0: "none", 1: "player", 2: "monster", 3: "monster2", 4: "gladiator", 5: "falling",
            6: "key", 7: "drop_start", 8: "extra_life", 9: "extra_jump", 10: "extra_laser",
            11: "extra_score", 12: "extra_poison", 13: "supercharge_life",
            14: "supercharge_jump", 15: "supercharge_laser", 16: "floating",
            17: "skip_kills", 18: "skip_time", 19: "skip_keys", 20: "skip_defend"}
COMBATANT_TYPES = {2, 3, 4}
# Adapter fixes 2026-11-14, group items: the game's own pick test is ``type > ET_FALLING``
# within 1.0 of the player while the entity is active (entity.cc Entity::act lines 154 to
# 163), so exactly those entities are collectable items.
ET_FALLING = 5
LEVEL_TYPES = {0: "none", 1: "kills", 2: "time", 3: "keys", 4: "defend"}
SUPERCHARGE = {0: "none", 1: "life", 2: "jump", 3: "laser", 4: "wire", 5: "freeze", 6: "nolaser"}
DIFFICULTY = {"easy": 1, "medium": 2, "hard": 4, "nightmare": 10}
DEATH_SOURCE = {"robot_contact": "robot", "self_key_shot": "self", "poison_pickup": "poison",
                "defend_tile_destroyed": "robot"}


def _free_gb() -> float | None:
    """Free physical memory in GB on the Windows host (None if unknown)."""
    if os.name != "nt":
        return None

    class MS(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
    m = MS()
    m.dwLength = ctypes.sizeof(MS)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):  # type: ignore[attr-defined]
        return None
    return m.ullAvailPhys / 1e9


def memory_guard(max_wait_s: float = 900.0) -> float | None:
    """Brief rule: wait while < 6 GB free; never start a game below 4 GB."""
    deadline = time.monotonic() + max_wait_s
    while True:
        gb = _free_gb()
        if gb is None or gb >= 6.0:
            return gb
        if time.monotonic() > deadline:
            if gb < 4.0:
                raise RuntimeError(f"memory guard: only {gb:.1f} GB free, refusing to start the game")
            return gb
        time.sleep(60)


class EnemyLines3Adapter(Adapter):
    name = "enemy_lines_3"
    tier = "T1"
    engine = "custom C++ (OpenGL, SDL 1.2)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._last: dict[str, Any] | None = None
        self._prev_pos: list[float] | None = None
        self._step0 = 0          # hook step count at the reset observation
        self._ms0 = 0            # hook game ms at the reset observation
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"width": 480, "height": 360, "difficulty": "easy", "render": False,
                       "settle_steps": 20, "max_steps": 0, "port_block": PORT_BLOCK,
                       "display": XVFB_DISPLAY, "connect_timeout": 60.0, "log_path": None,
                       "debug_validate": False, "work_src": WORK_WSL + "/src", "ufa_bugs": [],
                       **(config or {})}
        memory_guard()
        w, h = int(self.config["width"]), int(self.config["height"])
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config["display"]), self._procs, width=w, height=h)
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
        env = {**self._xvfb.env(), "UFA_HOOK_PORT": str(port),
               "LD_LIBRARY_PATH": WORK_WSL + "/deps/usr/lib/x86_64-linux-gnu"}
        # Rollout 2026-11-08 (ufa/bugs): the single guard list of injected causes. An empty
        # list sets nothing, so every guarded branch takes the shipped path.
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        if bugs:
            env["UFA_BUGS"] = ",".join(bugs)
        self._proc = self._procs.start(
            ["./enemylines3", "-width", str(w), "-height", str(h), "-offline", "-noaudio"],
            wsl=True, cwd=str(self.config["work_src"]), env=env, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0,
                                           alive=lambda: self._proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        diff = self.config.get("difficulty", "easy")
        diff = DIFFICULTY.get(diff, diff) if isinstance(diff, str) else int(diff)
        raw = self._cmd(f"reset {int(seed) & 0x7fffffff} {int(diff)}")
        events = list(raw["ev"])
        # Settle: the player may start in the air (defend levels drop it from y = 5).
        # Advance no-op steps until it rests; robots only arrive after ~12.5 s.
        last_y = raw["p"][1]
        for _ in range(int(self.config.get("settle_steps", 20))):
            raw = self._cmd("step 0 0 0 0 0 0")
            events.extend(raw["ev"])
            if abs(raw["p"][1] - last_y) < 1e-4:
                break
            last_y = raw["p"][1]
        raw["ev"] = [e for e in events if e[0] == "round_start"][:1] or events
        self._step0, self._ms0 = int(raw["steps"]), int(raw["t"])
        self._prev_pos = None
        self._steps = 0
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        render = 1 if self.config.get("render") else 0
        cmd = (f"step {action.move} {action.turn} {action.pitch} {action.fire} "
               f"{action.jump} {render}")
        if action.look is not None:
            # Contract 1.1 look. Canonical: +dyaw turns left, +dpitch looks up. Native:
            # canonical yaw = rot.y, canonical pitch = -rot.x, so dpitch flips sign.
            # The hook spreads it over the step's 8 sub ticks and clamps rot.x to +/-70.
            dy, dp = action.look
            cmd += f" {float(dy):.6f} {-float(dp):.6f}"
        raw = self._cmd(cmd)
        self._steps += 1
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last, self._last["events"]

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
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "absent", "self.armor": "absent",
                 "self.crouched": "absent", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "derived",
                 "events": "authoritative", "episode": "authoritative",
                 **({"extra.items": "authoritative"} if fix_on(self._fix, "items") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, look=True, target_height=TARGET_HEIGHT,
            aspect=float(self.config.get("width", 480)) / float(self.config.get("height", 360)),
            notes=("Single player; enemies are robots (enemy_ai). Units are map tiles (40 x 40 "
                   "arena, height levels 0..5); metric scale unknown. ammo_mag is the laser "
                   "energy (one unit per shot, regenerates). jump is the jetpack (one press "
                   "gives 400 ms of thrust, costs jetpack energy). No crouch, reload, use or "
                   "weapon switch exist in the game, so eye height is the constant 0.5 "
                   "(extra.eye_height_now). Level goals auto-advance to the next level. "
                   "actors.los is a ray march through the game's own tile map with the game's "
                   "own passability test (Map::isvalid), not an engine LOS call."))
        # Pass 3: the only weapon, the laser, fires once per mouse button down (game.cc
        # handle_game_event); the hook presses only on the fire 0 to 1 edge.
        caps["fire_release"] = True
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _cmd(self, line: str) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.sendall((line + "\n").encode("ascii"))
        reply = self._ch.recv(60.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    @staticmethod
    def _pos(x: float, y: float, z: float) -> list[float]:
        # native: x, z horizontal, y up; forward = (cos yaw, -sin yaw) in (x, z).
        # canonical: X = x, Y = -z, Z = y  (a proper rotation, right handed, z up)
        return [round(x, 4), round(-z, 4), round(y, 4)]

    def _tick_of_ms(self, ms: int) -> int:
        return int(round((ms - self._ms0) * SUBTICKS_PER_STEP / (STEP_S * 1000.0)))

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        steps = int(raw["steps"]) - self._step0
        tick = steps * SUBTICKS_PER_STEP
        gtime = (int(raw["t"]) - self._ms0) / 1000.0
        px, py, pz = raw["p"]
        pos = self._pos(px, py, pz)
        vel = None
        if self._prev_pos is not None:
            vel = [round((pos[i] - self._prev_pos[i]) / STEP_S, 4) for i in range(3)]
        self._prev_pos = pos
        rx, ry, _rz = raw["rot"]
        alive = bool(raw["alive"])
        actors, items = [], []
        fix_items = fix_on(self._fix, "items")
        for eid, et, ex, ey, ez, active, los, eyaw in raw["ents"]:
            p = self._pos(ex, ey, ez)
            if et in COMBATANT_TYPES:
                actors.append({"id": int(eid), "kind": "enemy_ai", "team": "robots", "pos": p,
                               "hp": 1.0 if active else 0.0, "alive": bool(active),
                               "hostile": True, "los": bool(los)})
            elif fix_items:
                # contract 1.3 row (kind, available), collectable entities only; the old
                # type, active and los keys stay beside them
                if int(et) > ET_FALLING:
                    items.append(item_row(int(eid), ET_NAMES.get(et, str(et)), p, bool(active),
                                          type=ET_NAMES.get(et, str(et)), active=bool(active),
                                          los=bool(los)))
            else:
                items.append({"id": int(eid), "type": ET_NAMES.get(et, str(et)), "pos": p,
                              "active": bool(active), "los": bool(los)})
        events = []
        for etype, amount, detail, target, t_ms in raw["ev"]:
            src: Any = "self"
            tgt: Any = target if target >= 0 else None
            if etype == "damage_taken":
                src, tgt = ("robot" if detail == "robot_contact" else "poison"), "self"
            elif etype == "death":
                # Never an agent kill. self_key_shot is the agent's own act, the rest are
                # robots or hazards; the cause stays in detail.
                src, tgt = DEATH_SOURCE.get(detail), "self"
            elif etype in ("hit", "damage_dealt", "kill"):
                # The laser picks any entity. A hit on a pickup or key is marked, because
                # it is not a hit on an opponent; only combatants get damage_dealt and kill.
                et = int(detail.rsplit(":", 1)[1])
                detail = f"laser:{ET_NAMES.get(et, et)}" + ("" if et in COMBATANT_TYPES else ":non_combatant")
            elif etype in ("objective", "round_start", "round_end", "level_change"):
                src, tgt = None, None
            if etype == "pickup":
                detail = ET_NAMES.get(int(amount), str(amount))
                amount = 1
            events.append(make_event(etype, self._tick_of_ms(int(t_ms)), source=src, target=tgt,
                                     amount=float(amount), detail=detail))
        max_steps = int(self.config.get("max_steps") or 0)
        done, reason = False, None
        if not alive:
            done, reason = True, "death"
        elif max_steps and self._steps >= max_steps:
            done, reason = True, "max_steps"
        obs = {
            "tick": tick, "game_time_s": round(gtime, 4),
            "self": {"pos": pos, "yaw_deg": round(wrap_deg(ry), 4),
                     "pitch_deg": round(-rx, 4), "vel": vel,
                     "hp": float(raw["life"]), "hp_max": float(raw["life_max"]),
                     "armor": None, "weapon": "laser", "ammo_mag": int(raw["laser"]),
                     "ammo_reserve": None, "alive": alive, "crouched": None,
                     "fov_deg": FOV_V_DEG},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"level": int(raw["level"]),
                      "level_type": LEVEL_TYPES.get(int(raw["ltype"]), str(raw["ltype"])),
                      "score": int(raw["score"]), "laser_max": int(raw["laser_max"]),
                      "jetpack": int(raw["jet"]), "jetpack_max": int(raw["jet_max"]),
                      "supercharge": SUPERCHARGE.get(int(raw["sc"]), str(raw["sc"])),
                      "supercharge_code": int(raw["sc"]),
                      "game_state": int(raw["state"]), "items": items,
                      "eye_height_now": EYE_HEIGHT, "level_clock_ms": int(raw["gticks"])},
        }
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render the agent's current first person view and capture the Xvfb screen
        (the game window fills the virtual screen exactly)."""
        if self._ch is None or self._xvfb is None:
            return False
        try:
            self._cmd("draw")
        except Exception:
            return False
        return self._xvfb.screenshot(path)


ADAPTER_CLASS = EnemyLines3Adapter
