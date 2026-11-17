"""UFA adapter for LinkinLand (uid R62496), tier T1.

LinkinLand 3.0.10 is a single player first person shooter on a custom Java software
renderer (Java2D/AWT, no OpenGL): monsters home on the player through the walls of an
indoor level, the player has eight weapons, and dead monsters resurrect.

Attachment (hook/): a Java hook class plus a small source patch, compiled into a WORKING
COPY at ``D:\\fps-slr\\adapters\\work\\R62496`` by ``hook/apply.sh``. The pristine download
under ``D:\\fps-slr\\games\\`` is never written. When ``UFA_HOOK_PORT`` is set the game shows
no loader dialog, starts no Engine thread and no audio, listens on 127.0.0.1:<port> inside
WSL, and runs its own ``MainFrame.up()`` in LOCKSTEP at the game's fixed 50 ms frame: a
control step advances 2 or 3 frames, so three control steps are exactly 400 ms. Inputs
reach the game through its own key and wheel handlers.

The game runs under Xvfb ``:336`` in WSL Ubuntu because its Swing frame needs a display.
Rendering happens only for screenshots unless ``config["render"]`` is true; no game rule
reads the frame buffer, and the two sorts that ``draw()`` does are still done every frame.
"""
from __future__ import annotations

import math
import os
import subprocess
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities,
                      win_to_wsl_path)
from ufa.contract import Action, make_event, validate_obs, wrap_deg, STEP_S
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, item_row, apply_scale_estimate
from ufa.adapters.linkinland import c14 as _c14

MEMGUARD = "D:/fps-slr/adapters/memguard.ps1"
PORT_BLOCK = (40720, 40740)
XVFB_DISPLAY = 336
WORK_WSL = "/mnt/d/fps-slr/adapters/work/R62496"
FRAME_S = 0.05                 # Engine.dt
SCREEN_W, SCREEN_H = 1000, 620  # MainFrame.WIDTH, HEIGHT (the 3D view)
BOTTOM_H = 100                 # MainFrame.BOTTOM_BORDER (the LIFE and AMMO panel)
SCREEN_DISTANCE = 300.0        # Renderer3D.SCREEN_DISTANCE
FOV_V_DEG = 2.0 * math.degrees(math.atan((SCREEN_H / 2.0) / SCREEN_DISTANCE))
EYE_HEIGHT = 310.0             # Game: MOVZ = YFOCUS + currentZ, YFOCUS = HEIGHT / 2
TARGET_HEIGHT = 343.0           # half the mesh height of 9 of the 12 arena monsters (687 tall); 3 are 438 tall (219)
LEVELS = {"easy": 0, "normal": 1, "hard": 2}
ITEM_NAMES = {18: "ammo", 19: "first_aid_kit"}   # DrawObject.AMMO_INDEX, FIRST_AID_KIT_INDEX
#: Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
#: items. The contract 1.3 kind of each shipped item index, a plain word derived from the
#: game's own name (the coach recognises health by the word, and "first_aid_kit" carries
#: none of its health words). The game's own name stays in the row as "type".
ITEM_KINDS = {18: "ammo", 19: "health"}
#: Adapter fixes group scale_estimate: the estimate, its source line and its plausibility
#: check live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).


def memory_guard() -> None:
    """Brief rule: run the shared guard script; it waits for 6 GB free, exits 1 if it never comes."""
    if os.name != "nt":
        return
    r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD], capture_output=True,
                       text=True, timeout=660)
    if r.returncode != 0:
        raise RuntimeError(f"memory guard refused the launch: {r.stdout[-200:]}{r.stderr[-200:]}")


class LinkinLandAdapter(Adapter):
    name = "linkinland"
    tier = "T1"
    engine = "custom Java software renderer (Java2D/AWT)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._last: dict[str, Any] | None = None
        self._prev_pos: list[float] | None = None
        self._prev_tick = 0
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "arena", "difficulty": "easy", "render": False, "max_steps": 0,
                       "cheats": [], "port_block": PORT_BLOCK, "display": XVFB_DISPLAY,
                       "connect_timeout": 240.0, "log_path": None, "debug_validate": False,
                       **(config or {})}
        self._fix = enabled_groups(config)
        memory_guard()
        self._procs = ProcessGroup(label=self.name)
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        diff = self.config["difficulty"]
        level = LEVELS.get(diff, diff) if isinstance(diff, str) else int(diff)
        env = {"UFA_HOOK_PORT": str(port), "UFA_MAP": str(self.config["map"]), "UFA_LEVEL": str(level)}
        # Bug injection (rollout 2026-11-08), both keys absent by default so the default run is
        # unchanged. ufa_bugs is the armed cause list, delivered as UFA_BUGS (comma separated) and
        # read once by the guarded build. classes_dir runs a private bug build's classes through
        # bugs/run_tree.sh (hook/run.sh with a private mirror) instead of the working copy's.
        script = WORK_WSL + "/run.sh"
        bugs = self.config.get("ufa_bugs")
        if isinstance(bugs, (list, tuple)):
            bugs = ",".join(str(b) for b in bugs)
        if bugs:
            env["UFA_BUGS"] = str(bugs)
        if self.config.get("classes_dir"):
            cd = str(self.config["classes_dir"])
            env["UFA_CLASSES"] = cd if cd.startswith("/") else win_to_wsl_path(Path(cd))
            script = win_to_wsl_path(Path(__file__).resolve().parent / "bugs" / "run_tree.sh")
        # run.sh mirrors the working copy to the WSL disk, starts Xvfb and the game, and takes
        # Xvfb down with the game: one process group, so close needs one kill.
        self._proc = self._procs.start(
            ["bash", script, str(int(self.config["display"])),
             *[str(c) for c in self.config["cheats"]]],
            wsl=True, env=env, log_path=self.config.get("log_path"), pid_timeout=60.0)
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0,
                                           alive=lambda: self._proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._cmd(f"reset {int(seed) & 0x7fffffff}")
        self._prev_pos = None
        self._prev_tick = 0
        self._steps = 0
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        render = 1 if self.config.get("render") else 0
        line = (f"step {action.move} {action.turn} {action.pitch} {action.fire} {action.jump} "
                f"{action.crouch} {action.reload} {action.next_weapon} {render}")
        if action.look is not None:
            # contract 1.1: canonical (+left, +up) degrees; the hook spreads them over the
            # step's 2 or 3 engine frames and clamps pitch to +/- 80 deg, as for turns
            dy, dp = action.look
            line += f" {float(dy):.6f} {float(dp):.6f}"
        raw = self._cmd(line)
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

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative", "self.armor": "absent",
                 "self.crouched": "authoritative", "self.fov_deg": "derived",
                 "actors": "authoritative", "actors.los": "derived",
                 "events": "authoritative", "episode": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units",
            units_per_m=None,
            fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=SCREEN_W / SCREEN_H,
            look=True, target_height=TARGET_HEIGHT,
            notes=("Single player against monsters (enemy_ai). Units are game units: blocks are "
                   "200 wide, the eye is 310 above the floor and walking is 800 units/s, so about "
                   "180 units per metre, an estimate only. No armour and no `use` exist. fov_deg "
                   "is computed from the renderer's projection. actors.los is a segment test "
                   "against the solid block meshes, because the game has no line of sight test; "
                   "the game's own shot test ignores walls, so a kill does not imply los. A "
                   "hidden-from-los monster still homes through walls. Melee weapons report null "
                   "ammo. Reset rebuilds the game object, which reloads the scene."))
        if fix_on(self._fix, "items"):
            caps["obs"]["extra.items"] = "authoritative"
        caps = apply_scale_estimate(mark_caps(caps, self._fix), "linkinland", self._fix)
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

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"])
        pos = [float(raw["x"]), float(raw["y"]), round(float(raw["z"]), 3)]
        vel = None
        if self._prev_pos is not None and tick > self._prev_tick:
            dt = (tick - self._prev_tick) * FRAME_S
            vel = [round((pos[i] - self._prev_pos[i]) / dt, 3) for i in range(3)]
        self._prev_pos, self._prev_tick = pos, tick
        life = float(raw["life"])
        dead = bool(raw["dead"])
        actors = []
        for mid, x, y, z, hp, vis, los, _idx, *_h in raw["m"]:
            actors.append({"id": int(mid), "kind": "enemy_ai", "team": "monsters",
                           "pos": [round(x, 3), round(y, 3), round(z, 3)], "hp": float(hp),
                           "alive": bool(vis), "hostile": True, "los": bool(los)})
        if fix_on(self._fix, "items"):
            # contract 1.3 rows: kind, available; the old type and active keys are kept
            items = [item_row(int(i), ITEM_KINDS.get(t, ITEM_NAMES.get(t, str(t))),
                              [round(x, 3), round(y, 3), round(z, 3)], bool(vis),
                              type=ITEM_NAMES.get(t, str(t)), active=bool(vis))
                     for i, t, x, y, z, vis in raw["it"]]
        else:
            items = [{"id": int(i), "type": ITEM_NAMES.get(t, str(t)),
                      "pos": [round(x, 3), round(y, 3), round(z, 3)], "active": bool(vis)}
                     for i, t, x, y, z, vis in raw["it"]]
        events = [make_event(t, int(k), source=s, target=g, amount=float(a), detail=d)
                  for t, k, s, g, a, d in raw["ev"]]
        max_steps = int(self.config.get("max_steps") or 0)
        done, reason = False, None
        if dead:
            done, reason = True, "death"
        elif max_steps and self._steps >= max_steps:
            done, reason = True, "max_steps"
        melee = bool(raw["melee"])
        obs = {
            "tick": tick, "game_time_s": round(tick * FRAME_S, 4),
            "self": {"pos": pos, "yaw_deg": round(wrap_deg(math.degrees(raw["vd"]) + 90.0), 4),
                     "pitch_deg": round(math.degrees(raw["sl"]), 4), "vel": vel,
                     "hp": life, "hp_max": float(raw["life_max"]), "armor": None,
                     "weapon": str(raw["weapon"]),
                     "ammo_mag": None if melee else int(raw["mag"]),
                     "ammo_reserve": None if melee else int(raw["res"]),
                     "alive": not dead, "crouched": bool(raw["crouch"]),
                     "fov_deg": round(FOV_V_DEG, 4)},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": raw["map"], "difficulty": self.config.get("difficulty"),
                      "eye_height_now": round(float(raw["eye"]) - pos[2], 3),
                      "weapon_slot": int(raw["slot"]),
                      "fire_needs_release": not bool(raw.get("auto", 0)),
                      "kills": int(raw["kills"]), "objects_destroyed": int(raw["destroyed"]),
                      "shots": int(raw["shots"]), "props_visible": int(raw["props"]),
                      "items": items},
        }
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game renders the agent's view and writes its own frame, HUD panel included."""
        if self._ch is None:
            return False
        p = Path(path).resolve()
        try:
            self._cmd("shot " + win_to_wsl_path(p))
        except Exception:
            return False
        return p.exists() and p.stat().st_size > 0


ADAPTER_CLASS = LinkinLandAdapter
