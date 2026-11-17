"""UFA adapter for Godot Small FPS (uid R48774), Godot 4.6, tier T1.

The game's own source tree (no releases exist) runs on a WORKING COPY under the
official Godot 4.6.3 Windows console runtime with ``--headless --fixed-fps 60``.
The hook (``hook/ufa_hook.gd``) is an extra SceneTree main loop passed with ``-s``:
it loads the game's main scene unchanged, listens on a TCP port inside this game's
block and advances exactly 8 physics ticks (133.3 ms of game time) per step.

For a rendered screenshot the same hook runs on the official Godot 4.6.3 Linux
build inside WSL on Xvfb display :327 (``config={"render": True}``); the Windows
binary is never given a window.

Godot frame: y up, -z forward, right handed. Canonical frame: z up. Mapping
(x, y, z)_godot -> (x, -z, y)_canonical keeps right-handedness, so a positive Godot
rotation about y (turning left) increases canonical yaw.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, item_row
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, win_to_wsl_path)
from ufa.contract import PITCH_DEG, TURN_DEG, Action, make_event, validate_obs, wrap_deg

from ufa.adapters.godot_small_fps.hook import apply as hook_apply
from ufa.adapters.godot_small_fps import c14 as _c14

GODOT_WIN = Path(r"D:\fps-slr\tools\godot\4.6.3\Godot_v4.6.3-stable_win64_console.exe")
GODOT_LINUX = Path(r"D:\fps-slr\tools\godot\4.6.3-linux\Godot_v4.6.3-stable_linux.x86_64")
PORT_BLOCK = (40540, 40560)
XVFB_DISPLAY = 327
TICKS_PER_STEP = 8
TICK_S = 1.0 / 60.0
LOG_DIR = Path(r"D:\fps-slr\adapters\work\R48774\logs")
TARGET_HEIGHT = 0.57         # robot origin to the centre of its wide upper collision cylinder (Robot.tscn)
KILL_CREDIT_TICKS = 300      # a robot that falls within 5 s of a player ball hit is a player kill
OBSX_SRC = Path(__file__).resolve().parent / "hook" / "ufa_hook_obsx.gd"


def _sync_file(src: Path, dst: Path) -> None:
    """Copy ``src`` to ``dst`` when the bytes differ (hook files in a bug tool game copy)."""
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        dst.write_bytes(src.read_bytes())


def items_from_healthpacks(packs: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """adapter_fixes group items: ``extra.items`` rows from the hook's ``healthpacks`` list.
    HealthPack.gd frees the node when it is used, so every listed pack is available."""
    return [item_row(h["name"], "HealthPack", _c(h["pos"]), True) for h in (packs or [])]


def _c(v: list[float]) -> list[float]:
    """Godot (x, y, z) -> canonical (x, -z, y)."""
    return [float(v[0]), float(-v[2]), float(v[1])]


class GodotSmallFpsAdapter(Adapter):
    name = "godot_small_fps"
    tier = "T1"
    engine = "godot-4.6.3"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._prev: dict[str, Any] | None = None
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self._eye_height: float | None = None
        self._frame0: int | None = None
        self._last_hit_tick: dict[str, int] = {}
        self.config: dict[str, Any] = {}
        self.armed: list[str] = []
        self._game_dir: Path | None = None
        self._fix: frozenset[str] = frozenset()   # adapter_fixes groups, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self._cfg_in = dict(config or {})
        self._resets = 0
        self.config = {"render": False, "fresh_reset": True, "max_steps": 0, "connect_timeout": 90.0,
                       "pace_realtime": False, "vclock": True, "resolution": "960x540", "log_path": None,
                       "tree": None, "obsx": False, "ufa_bugs": [],
                       **(config or {})}
        # Bug tools (ufa/bugs, rollout 2026-11-08): config "tree" runs a private game copy
        # (hook-only, patched or sabotage) instead of the default working copy, and "obsx"
        # runs the read-only observation extension hook/ufa_hook_obsx.gd. With neither set
        # the launch is exactly the adapter's default and the default copy is the only one
        # touched (by hook_apply.apply, as before).
        if self.config.get("tree"):
            game_dir = Path(self.config["tree"])
            if not (game_dir / "project.godot").exists():
                raise RuntimeError(f"config tree {game_dir} is not a Godot project")
            _sync_file(hook_apply.HOOK_SRC, game_dir / "ufa_hook.gd")
        else:
            hook_apply.apply()
            game_dir = hook_apply.GAME
        hook_script = "res://ufa_hook.gd"
        if self.config.get("obsx"):
            _sync_file(OBSX_SRC, game_dir / "ufa_hook_obsx.gd")
            hook_script = "res://ufa_hook_obsx.gd"
        if _c14.on(self):          # fix group contract_1_4 (off by default): private copy, c14 hook
            game_dir, hook_script = _c14.prepare(game_dir, hook_script, self.config, hook_apply.GAME)
        self._game_dir = game_dir
        port = find_free_port(*PORT_BLOCK)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = self.config["log_path"] or str(LOG_DIR / f"godot-{int(time.time())}-{os.getpid()}.log")
        env = {"UFA_PORT": str(port)}
        if self.config.get("debug"):
            env["UFA_DEBUG"] = "1"       # event path verification only
        if self.config["vclock"]:
            env["UFA_VCLOCK"] = "1"      # robot dart timer on the engine's physics clock
        if self.config["pace_realtime"]:
            env["UFA_PACE_US"] = str(int(round(TICK_S * 1e6)))
        bugs = self.config.get("ufa_bugs") or []
        if isinstance(bugs, str):
            bugs = [b for b in bugs.split(",") if b]
        self.armed = [str(b) for b in bugs]
        if self.armed:
            env["UFA_BUGS"] = ",".join(self.armed)   # read once at start by the guarded copy (Audio.gd)
        self._procs = ProcessGroup(label=self.name)
        if self.config["render"]:
            xv = Xvfb(XVFB_DISPLAY, self._procs)
            xv.start()
            env.update(xv.env())
            w, h = str(self.config["resolution"]).split("x")
            argv = [win_to_wsl_path(GODOT_LINUX), "--path", win_to_wsl_path(game_dir),
                    "--fixed-fps", "60", "--rendering-driver", "opengl3",
                    "--resolution", f"{w}x{h}", "-s", hook_script]
            self._proc = self._procs.start(argv, wsl=True, env=env, log_path=log)
        else:
            argv = [str(GODOT_WIN), "--headless", "--path", str(game_dir),
                    "--fixed-fps", "60", "-s", hook_script]
            self._proc = self._procs.start(argv, cwd=str(game_dir.parent), env=env, log_path=log)
        proc = self._proc
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)
        hello = self._ch.recv(timeout=120.0)
        if "hello" not in hello:
            raise RuntimeError(f"unexpected greeting {hello!r}")

    def reset(self, seed: int) -> dict[str, Any]:
        # An in-process scene reload makes the first ball contact with level geometry
        # vary at mm level from run to run (see ADAPTER.md 4). A fresh process is bit
        # identical, so every reset after the first relaunches unless fresh_reset=False.
        if self._resets > 0 and self.config.get("fresh_reset") and not self.config.get("render"):
            cfg = dict(self._cfg_in)
            self.close()
            self.launch(seed, cfg)
        self._resets += 1
        raw = self._call({"cmd": "reset", "seed": int(seed)})
        self._prev = None
        self._frame0 = None
        self._steps = 0
        self._last_hit_tick = {}
        obs = self._to_canonical(raw, reset=True)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = action.to_dict()
        lk = a.get("look")
        if lk is not None:
            # continuous look: the hook spreads it evenly over the step's 8 physics ticks
            # as mouse motion (a rate, never one snap). turn/pitch are 0 when look is set.
            yaw_deg, pitch_deg = float(lk[0]), float(lk[1])
        else:
            yaw_deg, pitch_deg = TURN_DEG[a["turn"]], PITCH_DEG[a["pitch"]]
        msg = {"move": a["move"], "yaw_deg": yaw_deg,
               "pitch_deg": pitch_deg, "fire": a["fire"], "jump": a["jump"],
               "crouch": a["crouch"]}
        raw = self._call({"cmd": "step", "action": msg})
        self._steps += 1
        obs = self._to_canonical(raw)
        self._last = obs
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "close"})
            except Exception:
                pass
            try:
                self._ch.close()
            except Exception:
                pass
            self._ch = None
        if self._proc is not None:
            try:
                self._proc.wait(timeout=5)
            except Exception:
                pass
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None
        self._proc = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.alive": "authoritative",
                 "self.crouched": "derived", "self.fov_deg": "authoritative",
                 "self.ammo_mag": "absent", "self.armor": "absent",
                 "actors": "authoritative", "actors.hp": "derived",
                 "actors.los": "authoritative", "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True, look=True, target_height=TARGET_HEIGHT,
            eye_height=self._eye_height if self._eye_height is not None else 1.7,
            aspect=16 / 9,
            notes=("Godot 4.6.3 runtime, game source run unmodified with an external SceneTree "
                   "hook (-s); --fixed-fps 60 lockstep, 8 ticks per step. Units are metres by "
                   "the game's own speeds (walk 6 m/s, gravity 15). One weapon, a ball launcher "
                   "with unlimited ammo (no reload); robots have no health and are 'killed' by "
                   "being knocked over (tilt > 40 deg), so actor hp is 1/0. Robots time their "
                   "darts on the engine physics clock (guarded patch, UFA_VCLOCK=1); shipped code uses the wall clock. Deterministic because reset relaunches the process (fresh_reset). No respawn: death ends the episode."))
        caps["fire_release"] = True   # one ball per press edge (Player.gd is_action_just_pressed)
        if fix_on(self._fix, "items"):
            caps["obs"]["extra.items"] = "authoritative"   # hook healthpacks (TheMap/Props/HealthPacks)
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=120.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _nearest_robot(self, raw: dict[str, Any], pos: list[float]) -> str | None:
        best, bd = None, 1e18
        for r in raw.get("robots", []):
            d = sum((a - b) ** 2 for a, b in zip(r["pos"], pos))
            if d < bd:
                best, bd = r["name"], d
        return best if bd < 4.0 else None

    def _to_canonical(self, raw: dict[str, Any], reset: bool = False) -> dict[str, Any]:
        p = raw["player"]
        tick = int(raw["tick"])
        fx, _fy, fz = p["fwd"]
        yaw = wrap_deg(math.degrees(math.atan2(-fz, fx)))
        pitch = max(-90.0, min(90.0, float(p["pitch"])))
        self._eye_height = round(float(p["eye"][1]) - float(p["pos"][1]), 4)
        alive = not bool(p["dead"])
        hp = float(p["health"])

        actors = []
        for r in raw.get("robots", []):
            ralive = not bool(r["defeated"])
            actors.append({"id": r["name"], "kind": "enemy_ai", "team": "robots",
                           "pos": _c(r["pos"]), "hp": 1.0 if ralive else 0.0,
                           "alive": ralive, "hostile": True, "los": bool(r["los"])})

        events: list[dict[str, Any]] = []
        done, reason = False, None
        if reset:
            events.append(make_event("round_start", tick, detail={"map": "TheMap"}))
        prev = self._prev
        if prev is not None:
            pp = prev["player"]
            nf = int(raw.get("fired", 0))
            for _ in range(nf):
                events.append(make_event("weapon_fired", tick, source="self",
                                         amount=1.0, detail={"weapon": "ball_gun"}))
            for h in raw.get("ball_hits", []) or []:
                self._last_hit_tick[h["victim"]] = int(h["tick"])
                events.append(make_event("hit", int(h["tick"]), source="self",
                                         target=h["victim"], detail={"ball": h.get("ball")}))
            prev_rb = {r["name"]: r for r in prev.get("robots", [])}
            for r in raw.get("robots", []):
                pr = prev_rb.get(r["name"])
                if pr is None or pr["defeated"] or not r["defeated"]:
                    continue
                lt = self._last_hit_tick.get(r["name"])
                by_player = lt is not None and tick - lt <= KILL_CREDIT_TICKS
                src = "self" if by_player else None
                events.append(make_event("damage_dealt", tick, source=src, target=r["name"],
                                         amount=1.0, detail={"knocked_over": True}))
                events.append(make_event("kill", tick, source=src, target=r["name"],
                                         detail={"attributed": "player_ball_hit_within_5s"
                                                 if by_player else "unattributed"}))
            php = float(pp["health"])
            if hp < php:
                src = self._nearest_robot(raw, p["last_attack_pos"]) or "robot"
                events.append(make_event("damage_taken", tick, source=src, target="self",
                                         amount=php - hp))
            prev_hp = {h["name"] for h in prev.get("healthpacks", [])}
            now_hp = {h["name"] for h in raw.get("healthpacks", [])}
            for name in sorted(prev_hp - now_hp):   # HealthPack.gd frees itself when used
                events.append(make_event("pickup", tick, source="self", target=name,
                                         amount=max(0.0, hp - php), detail={"kind": "health"}))
            if not pp["dead"] and not alive:
                events.append(make_event("death", tick, target="self"))
            prev_alive = sum(1 for r in prev.get("robots", []) if not r["defeated"])
            now_alive = sum(1 for r in raw.get("robots", []) if not r["defeated"])
            if prev_alive > 0 and now_alive == 0:
                events.append(make_event("round_end", tick, detail={"reason": "all_robots_down"}))
                done, reason = True, "all_robots_down"
        if not alive:
            done, reason = True, "death"
        elif float(p["pos"][1]) < -60.0:
            done, reason = True, "fell_out_of_world"
        mx = int(self.config.get("max_steps") or 0)
        if not done and mx > 0 and self._steps >= mx:
            done, reason = True, "max_steps"

        if self._frame0 is None or reset:
            self._frame0 = int(raw["physics_frames"])
        pps = float(raw.get("pps") or 60.0)
        obs = {
            "tick": tick,
            "game_time_s": round((int(raw["physics_frames"]) - self._frame0) / pps, 6),
            "self": {"pos": _c(p["pos"]), "yaw_deg": yaw, "pitch_deg": pitch,
                     "vel": _c(p["vel"]), "hp": hp, "hp_max": float(p["health_max"]),
                     "armor": None, "weapon": "ball_gun", "ammo_mag": None,
                     "ammo_reserve": None, "alive": alive,
                     "crouched": bool(p.get("crouch_held")), "fov_deg": float(p["fov"])},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": "TheMap", "on_floor": bool(p["on_floor"]),
                      "eye_pos": _c(p["eye"]), "eye_height_now": self._eye_height, "paused": bool(p.get("paused")),
                      "healthpacks": [{"id": h["name"], "pos": _c(h["pos"])}
                                      for h in raw.get("healthpacks", [])],
                      "robots_interested": [r["name"] for r in raw.get("robots", [])
                                            if r.get("interested")],
                      "balls_live": raw.get("balls_live"),
                      "physics_frames": raw.get("physics_frames")},
        }
        if fix_on(self._fix, "items"):
            obs["extra"]["items"] = items_from_healthpacks(raw.get("healthpacks"))
        if "ufa_x" in raw:
            # obsx (bug tools only): read-only game state from hook/ufa_hook_obsx.gd
            obs["extra"]["gsf"] = raw["ufa_x"]
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        self._prev = raw
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Write a first person PNG through the Linux build on Xvfb.

        The headless Windows runtime cannot draw. In that mode this stops the headless
        game (one game process at a time), plays a short scripted drive in render mode,
        captures the frame, then relaunches the headless game on a fresh episode.
        """
        if self._ch is None:
            return False
        target = str(Path(path).resolve())
        if self.config.get("render"):
            r = self._ch.request({"cmd": "screenshot", "path": win_to_wsl_path(target)}, timeout=60.0)
            return bool(r.get("ok"))
        cfg = dict(self.config)
        self.close()
        ok = False
        try:
            shot = GodotSmallFpsAdapter()
            try:
                shot.launch(1, {**cfg, "render": True, "log_path": None})
                shot.reset(1)
                for i in range(int(cfg.get("shot_steps", 30))):
                    shot.step(Action(move=1, fire=1 if i % 5 == 0 else 0))
                ok = shot.screenshot(target)
            finally:
                shot.close()
        finally:
            self.launch(1, cfg)
            self.reset(1)
        return ok


ADAPTER_CLASS = GodotSmallFpsAdapter
