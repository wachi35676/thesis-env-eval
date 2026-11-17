"""UFA adapter for unfa FPS ("FPS2 (unfa)", uid R16276), Godot 3.0, tier T1.

The game's own source tree (newer than the stale prebuilt .pck in the repository,
which has no enemies) runs under the official Godot 3.0.6 Windows runtime with
``--no-window --fixed-fps 60 --disable-render-loop``. The hook
(``hook/ufa_hook.gd``) is an external SceneTree main loop passed with ``-s``: it
loads the game's main scene unchanged, listens on a TCP port in this game's block
and advances exactly 8 physics ticks (133.3 ms of game time) per control step.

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
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import (PITCH_DEG, TURN_DEG, Action, make_event, validate_obs, wrap_deg)

from ufa.adapters.fps2_unfa.hook import apply as hook_apply
from ufa.adapters.fps2_unfa import c14 as _c14

GODOT = Path(r"D:\fps-slr\tools\godot\3.0.6\Godot_v3.0.6-stable_win64.exe")
PORT_BLOCK = (40520, 40539)
TICKS_PER_STEP = 8
TICK_S = 1.0 / 60.0
TARGET_HEIGHT = 1.0   # Character.tscn Body collision shape centre is 1.0 m above the actor origin (capsule r 0.4, lying along z, so it spans 0.6 to 1.4 m)
LOG_DIR = Path(r"D:\fps-slr\adapters\work\R16276\logs")


def _c(v: list[float]) -> list[float]:
    """Godot (x, y, z) -> canonical (x, -z, y)."""
    return [float(v[0]), float(-v[2]), float(v[1])]


def _pickup_kind(name: str) -> str:
    """adapter_fixes: the game's own pickup scene, from the node name the hook sends.

    Test01.tscn instances ``HealthPickup.tscn`` as HealthPickup, HealthPickup2 and
    HealthPickup3 (contents ``{"health": HealthSize}``) and the generic ``Pickup.tscn`` as
    Pickup and Pickup2 (empty ``contents`` in Pickup.gd). Trailing digits are Godot's
    duplicate suffix, so they are stripped."""
    return str(name).rstrip("0123456789") or str(name)


def items_from_pickups(pickups: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """adapter_fixes group items: ``extra.items`` rows from the hook's ``pickups`` list
    (name, active, Godot position), in the hook's own scene order."""
    return [item_row(k["name"], _pickup_kind(k["name"]), _c(k["pos"]), bool(k["active"]))
            for k in (pickups or [])]


class Fps2UnfaAdapter(Adapter):
    name = "fps2_unfa"
    tier = "T1"
    engine = "godot-3.0.6"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._prev: dict[str, Any] | None = None
        self._last: dict[str, Any] | None = None
        self._shooter: dict[str, tuple[int, str]] = {}   # victim -> (step index, shooter) of the latest bolt impact
        self._steps = 0
        self._eye_height: float | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter_fixes groups, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"render": False, "max_steps": 0, "connect_timeout": 60.0,
                       "resolution": "1280x720", "log_path": None, "game_root": None,
                       "ufa_bugs": [], **(config or {})}
        hook = hook_apply.apply()
        port = find_free_port(*PORT_BLOCK)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = self.config["log_path"] or str(LOG_DIR / f"godot-{int(time.time())}-{os.getpid()}.log")
        # bug injection (rollout 2026-11-08): ``game_root`` selects the source tree of a
        # build (hook-only, patched or sabotage copy). Default is the adapter's own copy.
        game = Path(self.config["game_root"]) if self.config.get("game_root") else hook_apply.GAME
        if not (game / "project.godot").exists():
            raise FileNotFoundError(f"no project.godot under game_root {game}")
        if _c14.on(self):          # fix group contract_1_4 (off by default): private copy, c14 hook
            game, hook = _c14.prepare(self, game, hook, hook_apply.GAME)
        bugs = self.config.get("ufa_bugs") or []
        if isinstance(bugs, str):
            bugs = [b for b in bugs.split(",") if b]
        argv = [str(GODOT), "--path", str(game), "--no-window", "--fixed-fps", "60",
                "--resolution", str(self.config["resolution"])]
        if not self.config["render"]:
            argv.append("--disable-render-loop")
        argv += ["-s", str(hook)]
        self._procs = ProcessGroup(label=self.name)
        # UFA_BUGS is always set (empty when nothing is armed), so an inherited value can
        # never arm a cause. The unpatched game never reads it.
        self._proc = self._procs.start(argv, cwd=str(hook_apply.WORK),
                                       env={"UFA_PORT": str(port),
                                            "UFA_BUGS": ",".join(str(b) for b in bugs)},
                                       log_path=log)
        proc = self._proc
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)
        hello = self._ch.recv(timeout=60.0)
        if "hello" not in hello:
            raise RuntimeError(f"unexpected greeting {hello!r}")

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed)})
        self._prev = None
        self._shooter = {}
        self._steps = 0
        obs = self._to_canonical(raw, reset=True)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = action.to_dict()
        lk = a.get("look")
        if lk is not None:
            # continuous look: the hook spreads it as a rate over the step's 8 ticks
            yaw_d, pit_d = float(lk[0]), float(lk[1])
        else:
            yaw_d, pit_d = TURN_DEG[a["turn"]], PITCH_DEG[a["pitch"]]
        msg = {"move": a["move"], "yaw_deg": yaw_d,
               "pitch_deg": pit_d, "fire": a["fire"], "jump": a["jump"]}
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
            self._ch.close()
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
            actions=["move", "turn", "pitch", "fire", "jump"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.ammo_mag": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            look=True, target_height=TARGET_HEIGHT,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=self._eye_height if self._eye_height is not None else 1.5,
            aspect=16 / 9,
            notes=("Godot 3.0.6 runtime, game source tree run unmodified with an external "
                   "SceneTree hook; --fixed-fps 60 lockstep, 8 ticks per step. The hook frees "
                   "leaked impact effects and escaped bolts and clears a growing debug label "
                   "(game leaks, no gameplay effect), and removes rotation rounding. Units assumed "
                   "metres (Godot/Blender convention, not stated by the game). The game has "
                   "no crouch (its crouch code is commented out), no reload, no use, one weapon. "
                   "Enemies are stationary turrets that fire when their front ray hits the "
                   "player. No respawn: death ends the episode."))
        # the blaster fires once per mouse button press event (Player.gd _input), so the
        # aim macro must release between shots
        caps["fire_release"] = True
        if fix_on(self._fix, "items"):
            caps["obs"]["extra.items"] = "authoritative"   # hook pickups: name, active, position
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps, self) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _recent_shooter(self, victim: str) -> str | None:
        """Shooter of a bolt impact on ``victim`` recorded this step or the one before (the hook
        records an impact one tick early, so the health drop can land a step later). Older
        records are stale: damage with no recent impact came from something else."""
        rec = self._shooter.get(victim)
        if rec is not None and self._steps - rec[0] <= 1:
            return rec[1]
        return None

    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=60.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, raw: dict[str, Any], reset: bool = False) -> dict[str, Any]:
        p = raw["player"]
        tick = int(raw["tick"])
        fx, _fy, fz = p["fwd"]
        yaw = wrap_deg(math.degrees(math.atan2(-fz, fx)))
        pitch = max(-90.0, min(90.0, float(p["cam_angle"])))
        self._eye_height = round(float(p["eye"][1]) - float(p["pos"][1]), 4)
        ammo = int(p["ammo"]) if p["ammo"] is not None and p["ammo"] >= 0 else None
        alive = bool(p["alive"])
        hp = float(p["health"])

        actors = []
        for e in raw.get("enemies", []):
            actors.append({"id": e["name"], "kind": "enemy_ai", "team": "enemies",
                           "pos": _c(e["pos"]), "hp": float(e["health"]),
                           "alive": bool(e["alive"]), "hostile": True, "los": bool(e["los"])})

        events: list[dict[str, Any]] = []
        prev = self._prev
        hits = raw.get("hits", []) or []
        done, reason = False, None
        if reset:
            events.append(make_event("round_start", tick, detail={"map": "test01"}))
        if prev is not None:
            pp = prev["player"]
            # weapon fired: authoritative ammo counter
            if ammo is not None and pp["ammo"] is not None and ammo < pp["ammo"]:
                events.append(make_event("weapon_fired", tick, source="self",
                                         amount=float(pp["ammo"] - ammo), detail={"weapon": "blaster"}))
            # bolt impacts. The hook records an impact one tick early, so the health
            # drop can land in the next step: attribute by the victim's latest shooter.
            for h in hits:
                victim, user = h.get("victim"), h.get("user")
                if victim is not None and user is not None:
                    self._shooter[victim] = (self._steps, user)
                if user == "Player" and h.get("hurtable") and victim != "Player":
                    events.append(make_event("hit", int(h.get("tick", tick)), source="self",
                                             target=victim, detail={"point": _c(h["point"])}))
            prev_en = {e["name"]: e for e in prev.get("enemies", [])}
            for e in raw.get("enemies", []):
                pe = prev_en.get(e["name"])
                if pe is None:
                    continue
                drop = float(pe["health"]) - float(e["health"])
                if drop > 0 and pe["alive"] and self._recent_shooter(e["name"]) == "Player":
                    events.append(make_event("damage_dealt", tick, source="self",
                                             target=e["name"], amount=drop))
                    if not e["alive"]:
                        events.append(make_event("kill", tick, source="self", target=e["name"]))
            php = float(pp["health"])
            if hp < php and pp["alive"]:
                src = self._recent_shooter("Player") or "environment"
                events.append(make_event("damage_taken", tick, source=("self" if src == "Player" else src), target="self",
                                         amount=php - hp,
                                         detail={"credited_to_agent": False}))
            if pp["alive"] and not alive:
                events.append(make_event("death", tick, target="self"))
            prev_pk = {k["name"]: k for k in prev.get("pickups", [])}
            for k in raw.get("pickups", []):
                pk = prev_pk.get(k["name"])
                if pk is not None and pk["active"] and not k["active"]:
                    kind = "health"
                    if fix_on(self._fix, "events"):
                        # adapter_fixes events: only HealthPickup nodes hold health, the
                        # generic Pickup nodes have empty contents (Pickup.gd)
                        kind = "health" if _pickup_kind(k["name"]) == "HealthPickup" else "pickup"
                    events.append(make_event("pickup", tick, source="self", target=k["name"],
                                             detail={"kind": kind}))
            prev_alive_enemies = sum(1 for e in prev.get("enemies", []) if e["alive"])
            alive_enemies = sum(1 for e in raw.get("enemies", []) if e["alive"])
            if prev_alive_enemies > 0 and alive_enemies == 0:
                events.append(make_event("round_end", tick, detail={"reason": "all_enemies_dead"}))
                done, reason = True, "all_enemies_dead"
        if not alive:
            done, reason = True, "death"
        elif float(p["pos"][1]) < -50.0:
            done, reason = True, "fell_out_of_world"
        mx = int(self.config.get("max_steps") or 0)
        if not done and mx > 0 and self._steps >= mx:
            done, reason = True, "max_steps"

        obs = {
            "tick": tick, "game_time_s": round(float(raw["game_t"]) if raw.get("game_t") is not None else tick * TICK_S, 6),
            "self": {"pos": _c(p["pos"]), "yaw_deg": yaw, "pitch_deg": pitch,
                     "vel": _c(p["vel"]), "hp": hp, "hp_max": float(p["health_max"]),
                     "armor": None, "weapon": "blaster",
                     "ammo_mag": ammo, "ammo_reserve": 0 if ammo is not None else None,
                     "alive": alive, "crouched": None, "fov_deg": float(p["fov"])},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": "test01", "on_floor": bool(p["on_floor"]),
                      "blaster_ready": bool(p.get("blaster_ready", True)),
                      "eye_pos": _c(p["eye"]),
                      "eye_height_now": self._eye_height,
                      "pickups": [{"id": k["name"], "available": bool(k["active"]),
                                   "pos": _c(k["pos"])} for k in raw.get("pickups", [])],
                      "impacts": [{"user": h.get("user"), "victim": h.get("victim"),
                                   "tick": h.get("tick")} for h in hits],
                      "effects_freed": raw.get("culled")},
        }
        if fix_on(self._fix, "items"):
            obs["extra"]["items"] = items_from_pickups(raw.get("pickups"))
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
        if self._ch is None:
            return False
        r = self._ch.request({"cmd": "screenshot", "path": str(Path(path).resolve()).replace("\\", "/")},
                             timeout=60.0)
        return bool(r.get("ok"))


ADAPTER_CLASS = Fps2UnfaAdapter
