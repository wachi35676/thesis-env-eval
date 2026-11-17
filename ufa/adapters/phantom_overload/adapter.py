"""UFA adapter for Phantom Overload (uid R55855), Godot 4.7, tier T1.

The game's own source project runs on a WORKING COPY under the official Godot 4.7.2
Windows console runtime with ``--headless --fixed-fps 60``. The hook
(``hook/ufa_hook.gd``) is an extra SceneTree main loop passed with ``-s``: it starts a
world through the game's own ``Main.start_game`` (what Quickplay calls), listens on a TCP
port inside this game's block and advances exactly 8 physics ticks (133.3 ms of game
time) per control step.

For a rendered screenshot the same hook runs on the official Godot 4.7.2 Linux build in
WSL on Xvfb display :346 (``config={"render": True}``), from an ext4 mirror of the
working copy. The Windows binary is never given a window.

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

from ufa.adapters.phantom_overload.hook import apply as hook_apply
from ufa.adapters.phantom_overload import c14 as _c14

GODOT_WIN = Path(r"D:\fps-slr\tools\godot\4.7.2\Godot_v4.7.2-stable_win64_console.exe")
GODOT_LINUX = Path(r"D:\fps-slr\tools\godot\4.7.2-linux\Godot_v4.7.2-stable_linux.x86_64")
PORT_BLOCK = (40920, 40939)
XVFB_DISPLAY = 346
TICK_S = 1.0 / 60.0
LOG_DIR = Path(r"D:\fps-slr\adapters\work\R55855\logs")
WORLDS = {0: "City", 1: "Darkness", 2: "Desert", 3: "Forest"}


def items_from_world(pickups: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """adapter_fixes group items: ``extra.items`` rows from the hook's ``pickups_world``.
    Pickups/Pickup.gd only refills ammunition (``body.reload(ammo)``) and calls queue_free
    when taken, so every listed pickup is an available ammo pickup."""
    return [item_row(k["id"], "ammo", _c(k["pos"]), True, ammo=k.get("ammo"))
            for k in (pickups or [])]


def _c(v: list[float]) -> list[float]:
    """Godot (x, y, z) -> canonical (x, -z, y)."""
    return [float(v[0]), float(-v[2]), float(v[1])]


class PhantomOverloadAdapter(Adapter):
    name = "phantom_overload"
    tier = "T1"
    engine = "godot-4.7.2"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._prev: dict[str, Any] | None = None
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self._eye_height: float | None = None
        self._world = 3
        self.config: dict[str, Any] = {}
        self.armed: list[str] = []
        self.game_dir: Path | None = None
        self._fix: frozenset[str] = frozenset()   # adapter_fixes groups, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"render": False, "max_steps": 0, "connect_timeout": 90.0,
                       "world": 3, "resolution": "960x540", "log_path": None,
                       **(config or {})}
        self._world = int(self.config["world"])
        # Build selection for the bug tools (ufa/bugs, rollout 2026-11-08): config "tree" names a
        # private game copy (hook-only, patched or sabotage) that already carries this hook.
        # Without it the default working copy is used exactly as before. The armed list,
        # config "ufa_bugs", is delivered as the environment variable UFA_BUGS, read once at
        # start by the guarded copy's Globals autoload. Empty means every guard stays shut.
        tree = self.config.get("tree")
        if tree:
            if self.config["render"]:
                raise RuntimeError("config 'tree' is for the headless run only")
            game_dir = Path(str(tree))
            hk = game_dir / "ufa_hook.gd"
            if not hk.exists() or hk.read_bytes() != hook_apply.HOOK_SRC.read_bytes():
                raise RuntimeError(f"build tree {game_dir} lacks the current ufa_hook.gd")
        else:
            hook_apply.apply()
            game_dir = hook_apply.GAME
        hook_script = "res://ufa_hook.gd"
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            if self.config["render"]:
                _c14.render_record(self)    # render plays the shared copy's mirror: base hook only
            else:                           # headless: private copy, c14 hook
                game_dir, hook_script = _c14.prepare(self, game_dir, hook_script, hook_apply.GAME)
        self.game_dir = game_dir
        bugs = self.config.get("ufa_bugs") or []
        if isinstance(bugs, str):
            bugs = [b for b in bugs.split(",") if b]
        self.armed = [str(b) for b in bugs]
        port = find_free_port(*PORT_BLOCK)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = self.config["log_path"] or str(LOG_DIR / f"godot-{int(time.time())}-{os.getpid()}.log")
        env = {"UFA_PORT": str(port), "UFA_WORLD": str(self._world)}
        if tree:
            env["UFA_BUGS"] = ",".join(self.armed)
        self._procs = ProcessGroup(label=self.name)
        if self.config["render"]:
            hook_apply.mirror()
            xv = Xvfb(XVFB_DISPLAY, self._procs)
            xv.start()
            env.update(xv.env())
            env["XDG_DATA_HOME"] = hook_apply.MIRROR + "/xdg"
            w, h = str(self.config["resolution"]).split("x")
            argv = [win_to_wsl_path(GODOT_LINUX), "--path", hook_apply.MIRROR + "/game",
                    "--fixed-fps", "60", "--rendering-driver", "opengl3",
                    "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
                    "--resolution", f"{w}x{h}", "-s", "res://ufa_hook.gd"]
            self._proc = self._procs.start(argv, wsl=True, env=env, log_path=log)
        else:
            argv = [str(GODOT_WIN), "--headless", "--path", str(game_dir),
                    "--fixed-fps", "60", "--audio-driver", "Dummy", "-s", hook_script]
            self._proc = self._procs.start(argv, cwd=str(hook_apply.WORK), env=env, log_path=log)
        proc = self._proc
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)
        hello = self._ch.recv(timeout=120.0)
        if "hello" not in hello:
            raise RuntimeError(f"unexpected greeting {hello!r}")

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed), "world": self._world})
        self._prev = None
        self._steps = 0
        self._t0 = float(raw["player"]["time"])
        obs = self._to_canonical(raw, reset=True)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = action.to_dict()
        if a.get("look") is not None:
            # contract 1.1 look: a rate; the hook adds dyaw/8 and dpitch/8 each of the 8 ticks
            yaw_d, pit_d = float(a["look"][0]), float(a["look"][1])
        else:
            yaw_d, pit_d = TURN_DEG[a["turn"]], PITCH_DEG[a["pitch"]]
        msg = {"move": a["move"], "yaw_deg": yaw_d, "pitch_deg": pit_d, "fire": a["fire"]}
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
            actions=["move", "turn", "pitch", "fire"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "derived", "self.alive": "authoritative",
                 "self.ammo_mag": "authoritative", "self.fov_deg": "authoritative",
                 "self.armor": "absent", "self.crouched": "absent",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True, look=True,
            target_height=0.985,
            eye_height=self._eye_height if self._eye_height is not None else 1.66,
            aspect=16 / 9,
            notes=("Godot 4.7.2 runtime, game source run unmodified with an external SceneTree "
                   "hook (-s); --fixed-fps 60 lockstep, 8 ticks per step. Forest world by "
                   "default (config world 0 City, 1 Darkness, 2 Desert, 3 Forest), STANDARD mode "
                   "(8 round magazine, refilled by pickups). Phantoms are the only enemies: one "
                   "gun hit kills one, touching one kills the player. The player has no health "
                   "value: hp is 1 alive, 0 dead. No jump, crouch, reload, use or weapon switch. "
                   "Units are metres (walk 5 m/s, gravity 9.8). The game disables its World on "
                   "the headless display, so the hook sets Globals.headless=false, and sets "
                   "disable_multithreaded_worldgen=true (an existing debug option) for "
                   "determinism. The headless renderer logs RID errors for lights and meshes; "
                   "physics is unaffected. The game reads no wall clock. Death ends the episode."))
        caps["fire_release"] = True   # shipped Player._input fires on the press event only: one press, one shot
        if fix_on(self._fix, "items"):
            caps["obs"]["extra.items"] = "authoritative"   # hook pickups_world (Pickups/Pickup.gd)
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps, self) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=120.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, raw: dict[str, Any], reset: bool = False) -> dict[str, Any]:
        p = raw["player"]
        tick = int(raw["tick"])
        fx, _fy, fz = p["fwd"]
        yaw = wrap_deg(math.degrees(math.atan2(-fz, fx)))
        pitch = max(-90.0, min(90.0, float(p["pitch"])))
        eye_h = round(float(p["eye"][1]) - float(p["pos"][1]), 4)
        self._eye_height = eye_h
        alive = not bool(p["dead"])
        ammo = int(p["ammo"]) if p["ammo"] is not None else None

        actors = []
        for e in raw.get("phantoms", []):
            actors.append({"id": e["id"], "kind": "enemy_ai", "team": "phantoms",
                           "pos": _c(e["pos"]), "hp": 1.0, "alive": True,
                           "hostile": True, "los": bool(e["los"])})

        events: list[dict[str, Any]] = []
        done, reason = False, None
        if reset:
            events.append(make_event("round_start", tick, detail={
                "map": os.path.basename(str(raw.get("world", ""))), "world_seed": raw.get("world_seed")}))
        prev = self._prev
        if prev is not None:
            pp = prev["player"]
            log = raw.get("shot_log", []) or []
            n_fired = int(p["shots"]) - int(pp["shots"])
            for rec in log:
                if rec.get("fired"):
                    # ray_target: the phantom the gun's own RayCast3D reported at the press,
                    # read by the hook in the same tick and before Gun.fire() (rollout 2026-11-08)
                    events.append(make_event("weapon_fired", int(rec["tick"]), source="self",
                                             amount=1.0, detail={"weapon": "gun",
                                                                 "ray_target": rec.get("target") or None}))
                if rec.get("kill"):
                    tgt = rec.get("target") or None
                    events.append(make_event("hit", int(rec["tick"]), source="self", target=tgt))
                    events.append(make_event("damage_dealt", int(rec["tick"]), source="self",
                                             target=tgt, amount=1.0))
                    events.append(make_event("kill", int(rec["tick"]), source="self", target=tgt))
            if n_fired > sum(1 for r in log if r.get("fired")):
                events.append(make_event("weapon_fired", tick, source="self", amount=1.0,
                                         detail={"weapon": "gun", "inferred": True}))
            if int(p["pickups"]) > int(pp["pickups"]):
                gained = (ammo or 0) - (int(pp["ammo"]) if pp["ammo"] is not None else 0)
                events.append(make_event("pickup", tick, source="self",
                                         amount=float(max(gained, 0)), detail={"kind": "ammo"}))
            if pp["dead"] is False and not alive:
                src = prev.get("nearest") or None
                events.append(make_event("damage_taken", tick, source=src, target="self", amount=1.0))
                events.append(make_event("death", tick, source=src, target="self"))
        if not alive:
            done, reason = True, "death"
        elif float(p["pos"][1]) < -60.0:
            done, reason = True, "fell_out_of_world"
        mx = int(self.config.get("max_steps") or 0)
        if not done and mx > 0 and self._steps >= mx:
            done, reason = True, "max_steps"

        obs = {
            "tick": tick, "game_time_s": round(float(p["time"]) - getattr(self, "_t0", 0.0), 6),
            "self": {"pos": _c(p["pos"]), "yaw_deg": yaw, "pitch_deg": pitch,
                     "vel": _c(p["vel"]), "hp": 1.0 if alive else 0.0, "hp_max": 1.0,
                     "armor": None, "weapon": "gun",
                     "ammo_mag": ammo, "ammo_reserve": None,
                     "alive": alive, "crouched": None, "fov_deg": float(p["fov"])},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": os.path.basename(str(raw.get("world", ""))),
                      "eye_height_now": eye_h,
                      "on_floor": bool(p["on_floor"]),
                      "eye_pos": _c(p["eye"]),
                      "gun_ready": bool(p.get("gun_ready")),
                      "shots": int(p["shots"]), "kills": int(p["kills"]),
                      "pickups_taken": int(p["pickups"]), "alive_time": float(p["time"]),
                      "nearest_phantom": raw.get("nearest") or None,
                      "nearest_phantom_dist": raw.get("nearest_dist"),
                      "pickups": [{"id": k["id"], "pos": _c(k["pos"]), "ammo": k["ammo"]}
                                  for k in raw.get("pickups_world", [])],
                      "physics_frames": raw.get("physics_frames"),
                      # every Gun.fire() call the hook made this step, fired or refused by the
                      # gun's own cooldown or empty magazine: [tick, fired, ray target id or None]
                      "presses": [[int(r["tick"]), bool(r.get("fired")), r.get("target") or None]
                                  for r in (raw.get("shot_log", []) or []) if not reset],
                      "game_time_source": "Player.time_count (sum of engine physics delta, reset-relative)"},
        }
        if fix_on(self._fix, "items"):
            obs["extra"]["items"] = items_from_world(raw.get("pickups_world"))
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
            shot = PhantomOverloadAdapter()
            try:
                shot.launch(1, {**cfg, "render": True, "log_path": None, "connect_timeout": 180.0})
                shot.reset(1)
                for i in range(int(cfg.get("shot_steps", 20))):
                    shot.step(Action(move=1))
                ok = shot.screenshot(target)
            finally:
                shot.close()
        finally:
            self.launch(1, cfg)
            self.reset(1)
        return ok


ADAPTER_CLASS = PhantomOverloadAdapter
