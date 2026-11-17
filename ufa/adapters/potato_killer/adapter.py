"""UFA adapter for Potato Killer (uid R63742), tier T1 (in-process hook).

Potato Killer (SMPK 1.0, GPL-3) is a small first person game written in Python 2.6 with
pygame and PyOpenGL: the player stands on a wrap-around (toroidal) heightfield, throws
knives, and potato enemies walk at the player from all sides.

Attachment (hook/): the game's own source is converted to Python 3 in a WORKING COPY at
``D:\\fps-slr\\adapters\\work\\R63742\\src`` (``hook/apply.sh``: 2to3 plus a few guarded
patches, the pristine tree is never written). ``hook/ufa_hook.py`` imports the game's own
``engine`` and ``pkgame`` packages, creates the game's own Device and Game on an Xvfb
display, and drives ``Game.update(dt)`` itself in LOCKSTEP, 8 ticks of 1/60 s per control
step (133.3 ms of game time), serving newline-delimited JSON on a local TCP port.
The game's wall-clock loop (``Device.run``) is not used, so no wall clock is involved.
Rendering happens only for screenshots, or every step when ``config["render"]`` is true.

Frame mapping (native: x, y up, z; forward at ax = 0 is +z; ax grows when turning left):
canonical X = z, Y = x, Z = y, yaw = ax, pitch = -ay. The world wraps every 32 tiles, so the
adapter reports an UNWRAPPED, continuous player position and puts every actor at its nearest
image relative to the player (position differences are therefore true shortest vectors).
"""
from __future__ import annotations

import math
import os
import subprocess
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port, make_capabilities
from ufa.contract import Action, make_event, validate_obs, wrap_deg, STEP_S
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.adapters.potato_killer import c14 as _c14

PORT_BLOCK = (40940, 40959)
XVFB_DISPLAY = 347
WORK_WSL = "/mnt/d/fps-slr/adapters/work/R63742"
VENV_PY = "/root/pk_venv/bin/python"
SUBTICKS_PER_STEP = 8
TARGET_HEIGHT = 1.0       # Enemy centre = pos + Enemy.height (1), the point KnifeProj.collide tests
EYE_HEIGHT = 0.5          # Movable.apply_camera: translate(0, -height/2), height = 1
#: Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
#: Adapter fixes group scale_estimate: the estimate, its source line and its plausibility
#: check live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).
#: events. The pass 3 hook presses on the 0 to 1 edge and throws on the 1 to 0 edge
#: (hook/ufa_hook.py, the fire_prev block). The pinned notes still describe the older
#: press and release in one step, so the corrected sentence replaces it under this group.
_FIRE_NOTE_OLD = "released on button up), so ammo is not modelled; fire is press+release per step. "
_FIRE_NOTE_NEW = ("released on button up), so ammo is not modelled; fire 1 presses the button on "
                  "the 0 to 1 edge and holds it, fire 0 releases it, and the knife leaves on the "
                  "release step. ")
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"


def memory_guard() -> None:
    """Brief rule: run memguard.ps1 (waits for 6 GB free, rc 1 if never reached) before any launch."""
    if os.name != "nt" or not os.path.exists(MEMGUARD):
        return
    r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD], capture_output=True,
                       text=True, timeout=700)
    if r.returncode != 0:
        raise RuntimeError("memory guard: " + (r.stdout or r.stderr).strip())


class PotatoKillerAdapter(Adapter):
    name = "potato_killer"
    tier = "T1"
    engine = "Python 3 port of Python 2.6 pygame/PyOpenGL (in-process hook)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._prev_pos: list[float] | None = None
        self._steps = 0
        self._last: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"width": 640, "height": 480, "render": False, "max_steps": 0,
                       "port_block": PORT_BLOCK, "display": XVFB_DISPLAY,
                       "connect_timeout": 90.0, "log_path": None, "debug_validate": False,
                       **(config or {})}
        self._fix = enabled_groups(config)
        memory_guard()
        w, h = int(self.config["width"]), int(self.config["height"])
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config["display"]), self._procs, width=w, height=h)
        self._xvfb.start()
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        env = {**self._xvfb.env(), "UFA_HOOK_PORT": str(port), "UFA_W": str(w), "UFA_H": str(h),
               "SDL_AUDIODRIVER": "dummy", "PYTHONHASHSEED": "0"}
        # opt-in diagnostics, off by default (shipped behaviour): config keys, not defaults
        if self.config.get("deterministic_tiebreak"):
            env["UFA_DETERMINISTIC_TIEBREAK"] = "1"
        if self.config.get("reset_weapon_timer"):
            env["UFA_RESET_WEAPON_TIMER"] = "1"
        # Armed-set rollout 2026-11-08 (bugs/ARMED-SET-2026-11-08.md). config "game_dir" names a
        # private armed-set copy of the working tree (a WSL path), config "ufa_bugs" the armed
        # cause ids, delivered as the environment variable UFA_BUGS. With neither key the default
        # working copy runs exactly as before and UFA_BUGS is not set.
        cwd = WORK_WSL + "/src"
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        if self.config.get("game_dir"):
            cwd = str(self.config["game_dir"])
            env["UFA_BUGS"] = ",".join(bugs)
        elif bugs:
            raise RuntimeError("ufa_bugs needs an armed-set game tree (config key 'game_dir')")
        self._proc = self._procs.start([VENV_PY, "ufa_hook.py"], wsl=True, cwd=cwd,
                                       env=env, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0,
                                           alive=lambda: self._proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._cmd(f"reset {int(seed) & 0x7fffffff}")
        self._prev_pos = None
        self._steps = 0
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        render = 1 if self.config.get("render") else 0
        look = action.look
        if look is not None:     # contract 1.1: turn and pitch are 0 here, aim is already resolved
            raw = self._cmd(f"step {action.move} 0 0 {action.fire} {action.jump} {render} "
                            f"{float(look[0]):.6f} {float(look[1]):.6f}")
        else:
            raw = self._cmd(f"step {action.move} {action.turn} {action.pitch} {action.fire} "
                            f"{action.jump} {render}")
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
            try:
                self._ch.close()
            except Exception:
                pass
            self._ch = None
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "absent",
                 "self.ammo_reserve": "absent", "self.armor": "absent",
                 "self.crouched": "absent", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "derived",
                 "events": "derived", "episode": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units",
            units_per_m=None,
            fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, look=True, target_height=TARGET_HEIGHT,
            aspect=float(self.config.get("width", 640)) / float(self.config.get("height", 480)),
            notes=("Single player vs potato enemies (enemy_ai) that walk straight at the player. "
                   "The world is a 32 x 32 torus: self.pos is unwrapped (continuous) and actor "
                   "positions are the nearest image relative to the player. Units are map tiles "
                   "(metric scale unknown). The only weapon is a thrown knife (reload 0.2 s, "
                   "released on button up), so ammo is not modelled; fire is press+release per "
                   "step. fov_deg is the game's own vertical fov: 45 while alive, 90 when dead "
                   "(draw.perspective(90 - 45 * alive)). Terrain hills occlude: actors.los is a "
                   "24-sample heightfield ray from the eye to the enemy's centre using the "
                   "game's own Map.get_at (cacti are not counted as occluders). No crouch, "
                   "reload, use or weapon switch exist. Events are derived by differencing "
                   "authoritative counters after each of the 8 ticks. look is applied as a rate, 1/8 of "
                   "the step's dyaw and dpitch per tick."))
        caps["fire_release"] = True    # the knife throws on button release, 0.2 s reload
        if fix_on(self._fix, "events"):
            caps["notes"] = caps["notes"].replace(_FIRE_NOTE_OLD, _FIRE_NOTE_NEW)
        caps = apply_scale_estimate(mark_caps(caps, self._fix), "potato_killer", self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _cmd(self, line: str) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.sendall((line + "\n").encode("ascii"))
        # config "reply_timeout" (seconds, default 60 as before): the armed-set runs of 2026-11-09 saw
        # a first reset take over 60 s of wall time on a loaded host. Wall time only, no game effect.
        reply = self._ch.recv(float(self.config.get("reply_timeout") or 60.0))
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    @staticmethod
    def _pos(x: float, y: float, z: float) -> list[float]:
        # native (x, y up, z) -> canonical (X, Y, Z up) = (z, x, y): a proper rotation
        return [round(z, 4), round(x, 4), round(y, 4)]

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"])
        px, py, pz = raw["p"]
        pos = self._pos(px, py, pz)
        vx, vy, vz = raw["vel"]
        vel = [round(vz, 4), round(vx, 4), round(vy, 4)]
        self._prev_pos = pos
        alive = bool(raw["alive"])
        actors = []
        for eid, ex, ey, ez, ealive, los, _eyaw in raw["ents"]:
            actors.append({"id": int(eid), "kind": "enemy_ai", "team": "potatoes",
                           "pos": self._pos(ex, ey, ez), "hp": 1.0 if ealive else 0.0,
                           "alive": bool(ealive), "hostile": True, "los": bool(los)})
        events = []
        for etype, amount, detail, target, t in raw["ev"]:
            src: Any = "self"
            tgt: Any = target if target >= 0 else None
            if etype == "damage_taken":
                src, tgt = (target if target >= 0 else "enemy"), "self"
            elif etype == "death":
                src, tgt = None, "self"
            elif etype == "round_start":
                src, tgt = None, None
            events.append(make_event(etype, int(t), source=src, target=tgt,
                                     amount=float(amount), detail=detail))
        max_steps = int(self.config.get("max_steps") or 0)
        done, reason = False, None
        if not alive:
            done, reason = True, "death"
        elif max_steps and self._steps >= max_steps:
            done, reason = True, "max_steps"
        obs = {
            "tick": tick, "game_time_s": round(float(raw["t"]), 4),
            "self": {"pos": pos, "yaw_deg": round(wrap_deg(math.degrees(raw["ax"])), 4),
                     "pitch_deg": round(-math.degrees(raw["ay"]), 4), "vel": vel,
                     "hp": float(raw["life"]), "hp_max": 100.0,
                     "armor": None, "weapon": "knife", "ammo_mag": None,
                     "ammo_reserve": None, "alive": alive, "crouched": None,
                     "fov_deg": float(raw["fov"])},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"score": int(raw["score"]), "map_size": int(raw["map"]),
                      "eye_height_now": float(raw["eye_h"]),
                      "knives_in_flight": int(raw["knives"]),
                      "enemies_on_map": int(raw["n_enemies"]),
                      "world": "torus (wraps every map_size tiles); pos is unwrapped"},
        }
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render the agent's current first person view; capture the Xvfb screen
        (the game window fills the virtual screen exactly)."""
        if self._ch is None or self._xvfb is None:
            return False
        try:
            self._cmd("draw")
        except Exception:
            return False
        return self._xvfb.screenshot(path)


ADAPTER_CLASS = PotatoKillerAdapter
