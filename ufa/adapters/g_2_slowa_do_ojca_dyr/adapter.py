"""UFA adapter for "2 slowa do ojca dyr" (uid R62073), a C# XNA 4.0 FPS.

The game's XNA framework is absent, so the GPL source (SVN r29) is compiled against FNA,
the open source XNA reimplementation, on Mono in WSL, on Xvfb. hook/UfaHook.cs sits inside
the game behind UFA_HOOK=1 and speaks JSON lines over local TCP. See ADAPTER.md.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl, win_to_wsl_path)
from ufa.contract import Action, make_event
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.adapters.g_2_slowa_do_ojca_dyr import c14 as _c14

PORT_BLOCK = (40000, 40020)
DISPLAY = 300
RUN_DIR = "/root/ufa_R62073/run"
ARCHIVE = "/mnt/d/fps-slr/adapters/work/R62073/run"
HOOK_DIR = Path(__file__).resolve().parent / "hook"
TICK_S = 166667e-7          # XNA's default fixed step
FOV_DEG = 45.0              # MathHelper.PiOver4 in ComponentPlay.Update
HP_MAX = 5.0                # HumanPlayer constructor
ASPECT = 640.0 / 360.0
TARGET_HEIGHT = -0.21       # bounding-sphere centre of both enemy models (hunter, thief), measured; ADAPTER.md section 8
#: Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
#: Adapter fixes group scale_estimate: the estimate, its source line and its plausibility
#: check live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).
EYE_ABOVE_FLOOR = 0.5
EYE_NOW = 0.0               # extra.eye_height_now: the camera sits exactly at Player.x, y, z
#: aim_target (waits for SYNTHESIS question 8). The game's shot is a 2D line test in the
#: floor plane (getPlayerShotedBy), so pitch can neither hit nor miss. With the target point
#: at the eye's own height the macro's pitch error is zero and the 3 degree trigger test is
#: decided by yaw alone, which is what decides a hit. Today -0.21 puts the pitch error over
#: 3 degrees for every target nearer than 4 units.
TARGET_HEIGHT_AIM_FIX = 0.0
# Handicap repair 2026-11-15 (student answer to follow up question 1, option A: the bSerene
# repair in both games), launch config key "aim_eye_level", OFF by default. The aim macro
# (ufa/aim.py) decides the trigger on hypot(yaw error, pitch error) from the eye to actor pos +
# target_height. The eye is self.pos (extra.eye_height_now 0.0), so target_height -0.21 puts the
# aim point 0.21 below the eye and the pitch error from a level view is atan(0.21 / d), over the
# 3 degree tolerance at every horizontal distance under 4.007 units. The game's shot
# (ComponentPlay.getPlayerShotedBy) is a line test in the floor plane, x and y only, so that
# pitch error can never decide a hit. The view can pitch here, unlike bSerene, so the error
# goes once the macro has pitched onto the low point, but it refuses the first check of every
# engagement that starts from a level or otherwise mismatched view (the view starts level, and
# the coach levels it beyond 10 degrees), and whenever the low point moves more than the
# tolerance between steps, which happens only very close in.
# With the key on, every enemy actor publishes the contract's optional per actor key
# aim_height = eye z minus the actor's pos z, so the aim point is level with the eye on every
# step (also across floors of different block height) and the trigger is decided by yaw, as the
# game's own hit test is. target_height in the capabilities is left alone, so the human-like
# layer's view test point does not change. Same repair as ufa/adapters/bserene_alifegames.
AIM_EYE_LEVEL_KEY = "aim_eye_level"
_SWITCH_TRUE = {"1", "true", "on", "yes"}
_SWITCH_FALSE = {"0", "false", "off", "no", ""}
AREAS = {1: "data/level1.xml", 2: "data/levelOpen.xml", 3: "data/levelCross.xml",
         4: "data/levelLab.xml"}   # the game's data.db table `areas`


def parse_eye_level(config: Mapping[str, Any] | None) -> bool:
    """The aim_eye_level switch from a launch config. Absent means off (Rounds 0 and 1)."""
    v = (config or {}).get(AIM_EYE_LEVEL_KEY)
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    st = str(v).strip().lower()
    if st in _SWITCH_TRUE:
        return True
    if st in _SWITCH_FALSE:
        return False
    raise ValueError(f"{AIM_EYE_LEVEL_KEY}: expected a boolean switch, got {v!r}")


def wrap180(d: float) -> float:
    d = (d + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


class TwoSlowaAdapter(Adapter):
    name = "g_2_slowa_do_ojca_dyr"
    tier = "T1"
    engine = "custom-xna4-csharp-on-fna-mono"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._prev_pos: list[float] | None = None
        self._prev_ticks = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()
        self._eye_level = False             # handicap repair 2026-11-15, off = Rounds 0 and 1

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"mode": "survival", "area": 1, "arcade_level": 1,
                       "connect_timeout": 90.0, "log_path": None, "work_run": RUN_DIR, "ufa_bugs": [],
                       **(config or {})}
        self._fix = enabled_groups(config)
        self._eye_level = parse_eye_level(config)
        self._ensure_build()
        self._stop_own_display()
        self._procs = ProcessGroup(label=self.name)
        xv = Xvfb(DISPLAY, self._procs, width=640, height=360)
        xv.start()
        port = find_free_port(*PORT_BLOCK)
        env = {**xv.env(), "UFA_HOOK": "1", "UFA_PORT": str(port), "LC_ALL": "C",
               "FNA_PLATFORM_BACKEND": "SDL2", "SDL_AUDIODRIVER": "dummy",
               "LIBGL_ALWAYS_SOFTWARE": "1", "LD_LIBRARY_PATH": str(self.config["work_run"])}
        # Rollout 2026-11-08 (ufa/bugs): work_run selects the run folder of a build (hook-only,
        # patched or sabotage); UFA_BUGS, the single guard list, is set only when the list is
        # not empty, so every guarded branch takes the shipped path.
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        if bugs:
            env["UFA_BUGS"] = ",".join(bugs)
        proc = self._procs.start(["mono", "game.exe"], cwd=str(self.config["work_run"]), env=env, wsl=True,
                                 log_path=self.config["log_path"])
        deadline = time.monotonic() + float(self.config["connect_timeout"])
        while True:      # the Windows relay accepts early, so wait for the real listener first
            r = run_wsl(f"ss -ltn 'sport = :{port}' | grep -c LISTEN", timeout=15)
            if r.stdout.strip() not in ("", "0"):
                break
            if proc.poll() is not None:
                raise ConnectionError("game exited before listening")
            if time.monotonic() > deadline:
                raise TimeoutError(f"no hook listener on {port}")
            time.sleep(0.3)
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=20.0, io_timeout=60.0,
                                           alive=lambda: proc.poll() is None)

    def _ensure_build(self) -> None:
        r = run_wsl(f"test -e {RUN_DIR}/game.exe && echo ok || "
                    f"(test -e {ARCHIVE}/game.exe && mkdir -p {RUN_DIR} && "
                    f"cp -r {ARCHIVE}/. {RUN_DIR}/ && echo ok)", timeout=120)
        if "ok" not in r.stdout:
            raise RuntimeError("no build found; run hook/apply.sh in WSL first")

    def reset(self, seed: int) -> dict[str, Any]:
        mode = 1 if self.config["mode"] == "arcade" else 0
        area = int(self.config["arcade_level"] if mode else self.config["area"])
        level = AREAS.get(int(self.config["area"]), AREAS[1])
        raw = self._call(["reset", int(seed) & 0x7FFFFFFF, mode, level, area])
        self._prev_pos, self._prev_ticks = None, 0
        return self._to_canonical(raw)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        dyaw, dpitch = action.look if action.look is not None else (0.0, 0.0)
        obs = self._to_canonical(self._call(["step", action.move, action.turn, action.pitch,
                                             1 if action.fire else 0,
                                             float(dyaw), float(dpitch)]))
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send(["close"])
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None
            self._stop_own_display()

    def _stop_own_display(self) -> None:
        """ProcessGroup left this Xvfb behind once in about ten closes (cause not traced).

        Display 300 belongs to this game alone, so stop the holder of its lock, by PID,
        after checking that the PID really is an Xvfb on this display.
        """
        script = (f"p=$(tr -d ' ' < /tmp/.X{DISPLAY}-lock 2>/dev/null); "
                  f"[ -n \"$p\" ] && tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | "
                  f"grep -q '^Xvfb :{DISPLAY} ' && kill -TERM \"$p\"; "
                  f"for i in 1 2 3 4 5 6 7 8 9 10; do [ -e /tmp/.X{DISPLAY}-lock ] || break; "
                  f"sleep 0.1; done; true")
        try:
            run_wsl(script, timeout=15)
        except Exception:
            pass

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived",
                 "self.hp": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units",
            units_per_m=None,
            fov_deg=True, los=True,
            eye_height=0.0, aspect=ASPECT, turn_deg={"slow": 9.167, "fast": 27.5},
            look=True,
            target_height=(TARGET_HEIGHT_AIM_FIX if fix_on(self._fix, "aim_target") else TARGET_HEIGHT),
            notes="Rebuilt from GPL source against FNA on Mono, real content files, on Xvfb. "
                  "No jump, crouch, reload, use, weapon switch or ammo exist in the game. "
                  "The shot test ignores pitch: it is a 2D line test. look is applied as a rate, "
                  "1/8 of the step's delta on each of the 8 ticks, where the game adds its mouse delta.")
        caps["fire_release"] = True     # the handgun fires once per press, on the press edge
        if self._eye_level:
            caps[AIM_EYE_LEVEL_KEY] = {
                "on": True, "version": "g2-aim-eye-level-2026-11-15",
                "basis": "two dimensional shot test (ComponentPlay.getPlayerShotedBy, x and y only), "
                         "so enemy actors publish aim_height = eye z - pos z; same repair as bserene_alifegames"}
        caps = apply_scale_estimate(mark_caps(caps, self._fix), "g_2_slowa_do_ojca_dyr", self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None:
            return False
        reply = self._ch.request(["shot", win_to_wsl_path(Path(path).resolve())], timeout=60.0)
        return bool(reply.get("ok"))

    # ------------------------------------------------------------------ internals
    def _call(self, msg: list[Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=60.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        x, y, z, xy, lz, life, score = raw["self"]
        ticks = int(raw["ticks"])
        pos = [x, y, z]
        vel = None
        if self._prev_pos is not None and ticks > self._prev_ticks:
            dt = (ticks - self._prev_ticks) * TICK_S
            vel = [(a - b) / dt for a, b in zip(pos, self._prev_pos)]
        self._prev_pos, self._prev_ticks = pos, ticks
        actors = [{"id": i, "kind": "enemy_ai", "team": "enemy", "pos": [ax, ay, az],
                   "hp": float(hp), "alive": hp > 0, "hostile": True, "los": bool(los),
                   "type": typ, "yaw_deg": wrap180(90.0 - math.degrees(ayaw))}
                  for i, typ, ax, ay, az, ayaw, hp, los in raw["actors"]]
        if self._eye_level:
            eye_z = z + EYE_NOW             # what ufa/aim.py AimMacro.eye() computes here
            for a in actors:
                if a["hostile"]:
                    a["aim_height"] = eye_z - a["pos"][2]
        events = [make_event(t, tk, "self" if s == 0 else (None if s < 0 else s),
                             "self" if tg == 0 and t != "objective" else (None if tg < 0 else tg),
                             a, d)
                  for t, tk, s, tg, a, d in raw["events"]]
        obs = {
            "tick": ticks, "game_time_s": float(raw["gtime"]),
            "self": {"pos": pos, "yaw_deg": wrap180(90.0 - math.degrees(xy)),
                     "pitch_deg": max(-90.0, min(90.0, math.degrees(lz) - 90.0)),
                     "vel": vel, "hp": float(life), "hp_max": HP_MAX, "armor": None,
                     "weapon": "handgun", "ammo_mag": None, "ammo_reserve": None,
                     "alive": life > 0, "crouched": None, "fov_deg": FOV_DEG},
            "actors": actors, "events": events,
            "episode": {"done": bool(raw["ended"]), "reason": raw["reason"] or None},
            "extra": {"eye_height_now": EYE_NOW, "score": score, "map": raw["map"],
                      "gifts": [{"pos": g[:3], "owner": None if g[3] < 0 else g[3]}
                                for g in raw["gifts"]]},
        }
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs


ADAPTER_CLASS = TwoSlowaAdapter
