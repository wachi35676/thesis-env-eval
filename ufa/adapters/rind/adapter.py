"""UFA adapter for Rind (uid R15687), tier T1.

Rind is a wave survival first person shooter in a custom C++20 Vulkan engine: robot
enemies (walkers, flyers, bashers, four bosses) climb into one arena, the player has a
laser gun that overheats, a punch, a grenade, a dash, a double jump and heal zones left
by dead enemies.

Attachment (hook/): a C++ hook compiled into a working copy of the game (``hook/apply.sh``;
the pristine tree under ``D:\\fps-slr\\games\\`` is never written). When ``UFA_HOOK_PORT`` is
set the game finishes Vulkan init, then replaces its frame loop with a lockstep command
server on 127.0.0.1:<port> inside WSL. One control step is 8 ticks of 1/60 s, each the
logic half of ``Renderer::drawFrame``; no pixels are drawn unless asked for. All game
timers read a virtual clock. Input reaches ``Player::registerInput`` and ``Player::rotate``,
the same code the keyboard and mouse reach.

The game runs under Xvfb ``:354`` in WSL Ubuntu on mesa lavapipe.
"""
from __future__ import annotations

import math
import os
import subprocess
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, item_row, mark_caps
from ufa.adapters.rind import c14 as _c14
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port, make_capabilities,
                      win_to_wsl_path)
from ufa.contract import Action, make_event, validate_obs, STEP_S

PORT_BLOCK = (41080, 41099)
XVFB_DISPLAY = 354
WORK_WSL = "/mnt/d/fps-slr/adapters/work/R15687"
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"
SUBTICKS_PER_STEP = 8
EYE_HEIGHT = 1.2          # camera sits at the Player root, 1.2 above the collider's feet
TARGET_HEIGHT = 0.7       # collider centre above its feet, measured: walker and flyer 0.7, basher 0.8
DIFFICULTY = {"easy": 0, "normal": 1, "hard": 2}

KINDS = (("groundEnemySpawner", "walker"), ("airEnemySpawner", "flyer"),
         ("bashingEnemySpawner", "basher"), ("flyingBossSpawner", "flying_boss"),
         ("bashingBossSpawner", "bashing_boss"), ("grenadeBossSpawner", "grenade_boss"),
         ("missileBossSpawner", "missile_boss"))


def heal_zone_items(zones: list[list[float]]) -> list[dict[str, Any]]:
    """Adapter fixes 2026-11-14, group items: the heal zones as contract 1.3 ``extra.items``.

    Every ``rind::TempTrigger`` is a heal zone: Enemy.cpp line 296 spawns one where an enemy
    dies (lifetime 4 s) and Player.cpp lines 560 to 585 treat any TempTrigger the body stands
    in as one, where ``use`` heals 10 (Player.cpp lines 908 to 913). The hook already sends
    their world positions (``zones``, UfaHook.cpp line 249). A zone never moves, so its
    position names it for its whole life; a repeat position gets a suffix to stay unique.
    """
    rows: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for z in zones:
        p = _pos(z)
        base = "heal_zone@%.2f,%.2f,%.2f" % (p[0], p[1], p[2])
        n = seen.get(base, 0)
        seen[base] = n + 1
        rows.append(item_row(base if n == 0 else f"{base}#{n}", "heal_zone", p, True))
    return rows


def _kind(name: str) -> str:
    for key, value in KINDS:
        if key in name:
            return value
    return "enemy"


def _pos(v: list[float]) -> list[float]:
    # native: x, z horizontal, y up, forward at rest is -z.
    # canonical: X = x, Y = -z, Z = y (a proper rotation; z up).
    return [round(v[0], 4), round(-v[2], 4), round(v[1], 4)]


class RindAdapter(Adapter):
    name = "rind"
    tier = "T1"
    engine = "custom C++20 Vulkan (rind_engine, GLFW, mesa lavapipe under Xvfb)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._t0 = 0
        self._step0 = 0
        self._gt0 = 0.0
        self._steps = 0
        self._fire_held = False
        self.config: dict[str, Any] = {}
        self.aspect = 800.0 / 600.0
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"difficulty": "normal", "render": False, "gfx": False, "settle_steps": 20,
                       "max_steps": 0, "port_block": PORT_BLOCK, "display": XVFB_DISPLAY,
                       "connect_timeout": 420.0, "log_path": None, "debug_validate": False,
                       "lp_threads": 2, "alt_attacks": False, "exec_prefix": (),
                       **(config or {})}
        r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD], capture_output=True,
                           text=True, timeout=660)
        if r.returncode != 0:
            raise RuntimeError(f"memory guard: {r.stdout.strip()}")
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config["display"]), self._procs, width=800, height=600)
        self._xvfb.start()
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        env = {**self._xvfb.env(), "UFA_HOOK_PORT": str(port), "HOME": WORK_WSL + "/home",
               "VK_ICD_FILENAMES": "/usr/share/vulkan/icd.d/lvp_icd.json",
               "LP_NUM_THREADS": str(int(self.config["lp_threads"]))}
        # Bug injection (rollout 2026-11-08), both keys absent by default so the default run is
        # unchanged. ufa_bugs is the armed cause list, delivered as UFA_BUGS (comma separated) and
        # read once by the guarded build. bin_path runs a private bug build's binary
        # (ufa/adapters/rind/bugs/build_tree.sh) from the same working folder.
        bugs = self.config.get("ufa_bugs")
        if isinstance(bugs, (list, tuple)):
            bugs = ",".join(str(b) for b in bugs)
        if bugs:
            env["UFA_BUGS"] = str(bugs)
        exe = "./Rind"
        if self.config.get("bin_path"):
            bp = str(self.config["bin_path"])
            exe = bp if bp.startswith("/") else win_to_wsl_path(Path(bp))
        argv = [*self.config["exec_prefix"], exe]   # exec_prefix: for strace in dev checks
        self._proc = self._procs.start(argv, wsl=True, cwd=WORK_WSL + "/bin", env=env,
                                       log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0,
                                           alive=lambda: self._proc.poll() is None)
        self._cmd(f"gfx {1 if self.config.get('gfx') else 0}")

    def reset(self, seed: int) -> dict[str, Any]:
        diff = self.config.get("difficulty", "normal")
        diff = DIFFICULTY.get(diff, 1) if isinstance(diff, str) else int(diff)
        raw = self._cmd(f"reset {int(seed) & 0x7fffffff} {diff}")
        events = list(raw["ev"])
        # The player starts in the air at y = 5: let the body land before the first action.
        for _ in range(int(self.config.get("settle_steps", 20))):
            if raw["grounded"]:
                break
            raw = self._cmd("step 0 0 0 0 0 0 0 0 0")
            events.extend(raw["ev"])
        raw["ev"] = events
        self._t0, self._step0 = int(raw["t"]), int(raw["steps"])
        self._gt0 = float(raw["gt"])
        self._steps = 0
        self._fire_held = False
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        render = 1 if self.config.get("render") else 0
        # The game has no reload and no weapon list, so both fields are no-ops under the
        # contract. alt_attacks is an explicit opt-in that sends them to punch and grenade.
        alt = bool(self.config.get("alt_attacks"))
        punch, grenade = (action.reload, action.next_weapon) if alt else (0, 0)
        # The laser fires once per mouse press (Player::registerInput, MouseButtonPress), so a
        # held trigger is one shot: the press is sent only on the step fire goes 0 to 1 and the
        # aim macro clicks (caps fire_release). Contract 1.1 look goes as a rate tail; turn and
        # pitch are 0 while it is set.
        fire = 1 if (action.fire and not self._fire_held) else 0
        self._fire_held = bool(action.fire)
        look = getattr(action, "look", None)
        if look is not None:
            tail = f" 1 {float(look[0]):.6f} {float(look[1]):.6f}"
            turn, pitch = 0, 0
        else:
            tail, turn, pitch = "", action.turn, action.pitch
        raw = self._cmd(f"step {action.move} {turn} {pitch} {fire} {action.jump} "
                        f"{punch} {action.use} {grenade} {render}{tail}")
        self._steps += 1
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.sock.sendall(b"close\n")
                self._ch.recv(10.0)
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
            actions=["move", "turn", "pitch", "fire", "jump", "use"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "derived",
                 "self.ammo_reserve": "absent", "self.armor": "absent",
                 "self.crouched": "absent", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative", "episode": "authoritative",
                 **({"extra.items": "authoritative"} if fix_on(self._fix, "items") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=self.aspect, look=True, target_height=TARGET_HEIGHT,
            notes=("Single player against enemy AI, one arena, endless waves. use is the heal "
                   "(needs a heal zone). reload and next_weapon are unsupported no-ops: the game "
                   "has neither a reload nor a weapon list. Its punch and grenade therefore have "
                   "no contract field; config alt_attacks=True sends reload to punch and "
                   "next_weapon to grenade, off by default and outside the contract. "
                   "No crouch. Dash is reachable through the double jump, which sets the dash flag. "
                   "fire is a mouse press when the field goes 0 to 1; the game has no auto fire. "
                   "ammo_mag counts laser shots left before the gun overheats. actors.los is "
                   "Collider::raycastFirst, the test Player::shoot uses, from the eye to the body "
                   "centre. Metric scale unknown. Headless means a virtual display: Vulkan still "
                   "starts, but nothing is drawn in lockstep. look is applied as a rate over the "
                   "8 ticks. fire is one press when it goes 0 to 1, as the shipped mouse gives; "
                   "fire_release is declared so the aim macro clicks."))
        caps["fire_release"] = True
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _cmd(self, line: str) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.sendall((line + "\n").encode("ascii"))
        reply = self._ch.recv(120.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _tick_of_ms(self, ms: int) -> int:
        return int(round((ms - self._t0) * SUBTICKS_PER_STEP / (STEP_S * 1000.0)))

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        steps = int(raw["steps"]) - self._step0
        gtime = float(raw["gt"]) - self._gt0      # sum of the deltas Player::update received
        feet = raw["feet"]
        eye = raw["eye"]
        fx, fy, fz = raw["fwd"]
        alive = bool(raw["alive"])
        vel = _pos(raw["vel"])
        actors = []
        for eid, ename, centre, half_y, hp, hp_max, state, los in raw["ents"]:
            c = _pos(centre)
            actors.append({"id": int(eid), "kind": "enemy_ai", "team": "robots",
                           "pos": [c[0], c[1], round(c[2] - half_y, 4)],
                           "hp": float(hp), "alive": hp > 0, "hostile": True, "los": bool(los),
                           "centre": c, "type": _kind(ename), "hp_max": float(hp_max),
                           "state": state})
        events = []
        for etype, amount, detail, target, source, t_ms in raw["ev"]:
            events.append(make_event(etype, max(0, self._tick_of_ms(int(t_ms))),
                                     source=source or None,
                                     target="self" if etype in ("damage_taken", "death", "pickup")
                                     else (int(target) if target >= 0 else None),
                                     amount=float(amount), detail=detail))
        max_steps = int(self.config.get("max_steps") or 0)
        done, reason = False, None
        if not alive:
            done, reason = True, "death"
        elif max_steps and self._steps >= max_steps:
            done, reason = True, "max_steps"
        cooling = float(raw["cooling"])
        obs = {
            "tick": steps * SUBTICKS_PER_STEP, "game_time_s": round(gtime, 4),
            "self": {"pos": _pos(feet), "yaw_deg": round(math.degrees(math.atan2(-fz, fx)), 4),
                     "pitch_deg": round(math.degrees(math.asin(max(-1.0, min(1.0, fy)))), 4),
                     "vel": vel, "hp": max(0.0, float(raw["hp"])), "hp_max": float(raw["hp_max"]),
                     "armor": None, "weapon": "laser",
                     "ammo_mag": 0 if cooling > 0 else 9 - int(raw["shots_held"]),
                     "ammo_reserve": None, "alive": alive, "crouched": None,
                     "fov_deg": float(raw["fov"])},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"eye_height_now": round(eye[1] - feet[1], 4), "score": int(raw["score"]),
                      "virtual_clock_s": round((int(raw["t"]) - self._t0) / 1000.0, 3),
                      "grounded": bool(raw["grounded"]), "gun_cooling_s": round(cooling, 3),
                      "grenade_cooldown_s": round(float(raw["gren_cd"]), 3),
                      "strength": float(raw["strength"]), "protection": float(raw["protection"]),
                      "status": raw["status"] or None, "in_heal_zone": bool(raw["heal_zone"]),
                      "heal_zones": [_pos(z) for z in raw["zones"]],
                      "projectiles": [{"kind": k, "pos": _pos(p)} for k, p in raw["proj"]],
                      "enemy_deaths_not_by_agent": int(raw["others_died"])},
        }
        if fix_on(self._fix, "items"):
            obs["extra"]["items"] = heal_zone_items(raw["zones"])
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render the agent's current first person view and capture the Xvfb screen
        (the game window fills the virtual screen)."""
        if self._ch is None or self._xvfb is None:
            return False
        try:
            self._cmd("draw")
        except Exception:
            return False
        return self._xvfb.screenshot(path)


ADAPTER_CLASS = RindAdapter
