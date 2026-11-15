"""UFA adapter for Xo Beta (uid R64399), a three.js and Rapier browser battle royale.

Tier T1. The game's own simulation (``Match`` in src/sim/match.ts) is renderer
independent and runs in Node, which is how the project's own ``npm run sim`` works.
``hook/ufa_bridge.ts`` is added to a working copy (no game file is edited), builds
the Match the way ``simRunner.ts`` does, gives the human slot an AgentController and
steps ``Match.fixedUpdate`` in lockstep: 8 ticks of 1/60 s per control step.

The nine opponents run the game's own BotController (vision cone, line of sight,
sound). Solo mode makes everyone hostile. The episode is one life: it ends when the
agent is eliminated or the match is decided.

Frame conversion (three.js is right handed, y up, forward at yaw 0 is -z):
  canonical (x, y, z) = (gx, -gz, gy);  yaw_deg = wrap(90 + deg(yaw));
  pitch_deg = deg(pitch) (positive up).
"""
from __future__ import annotations

import math
import os
import shutil
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, EVENT_TYPES, PITCH_DEG, TURN_DEG, make_event, wrap_deg

from ufa.adapters.xo_beta.hook import apply_hook

PORT_BLOCK = (41440, 41459)
TARGET_HEIGHT = 1.30       # torso centre above feet: body centre 1.015 + 0.3 (chest/abdomen hit boxes, physics.ts)
FOV_VERTICAL_DEG = 80.0     # src/core/settings.ts default `fov`, a three.js vertical fov

# Layer inputs of 2026-11-15 (instrument review C, P0-2). OFF by default, so the census and
# Rounds 0 and 1 are untouched. Switched on by the launch config key "layer_inputs" (True or
# "on") only; the environment switch UFA_LAYER_INPUTS was removed by orchestrator ruling the
# same night. Launch refuses the key while LAYER_INPUTS_HELD_OUT is True, until a dated
# decision (xo_beta is parked, not held out; see LAYER_INPUTS_HELD_OUT_MSG). When on, fov_deg is
# the shipped first person camera's own vertical fov, src/render/cameraRig.ts:
#   * sprint kick, lines 215 to 219 and 289 to 305: sprinting means grounded, not crouched and
#     a horizontal speed over MOVE.walkSpeed + 0.8 (balance.ts line 271, 6.6 m/s); the kick
#     follows it at rate 6 per second and adds kick * fov * 0.085; the camera fov follows its
#     target at rate 12 per second;
#   * transport, lines 517 to 525: aboard, the fov follows clamp(fov * 0.78, 55, 72) at rate
#     14 per second and the kick is cleared (resetAimState(false), lines 123 to 136);
#   * handoff, lines 268 to 284 and 551 to 557: for 0.7 s after leaving the transport the fov
#     is a smoothstep blend from the transport value.
# Aiming down sights and the scope are never reached: the bridge never sets cmd.adsHeld, so
# adsAmount stays 0 (src/sim/combat.ts line 426). The render frame is taken as one 1/60 s sim
# tick, 8 per control step, with the step end state held over the step.
LAYER_INPUTS_KEY = "layer_inputs"
#: Decision guard, orchestrator ruling 2026-11-15. The ruling was given for "a held out game",
#: but xo_beta is a PARKED game (ROUNDS-REGISTRATION.md section 19.5), not one of the 12 held
#: out games (section 19.3). The guard is kept anyway, as the conservative reading: the built
#: code stays, off by default, and launch refuses layer_inputs until the orchestrator (or the
#: student) has decided whether this parked game's camera fix enters a round. The flag keeps
#: the name it shares with world_of_padman. Lowered only by tests that exercise the built code.
LAYER_INPUTS_HELD_OUT = True
LAYER_INPUTS_HELD_OUT_MSG = ("the XO beta layer input fix is not yet decided. xo_beta is a parked "
                             "game (not held out), and switching the fix on changes what every "
                             "body can see, so it needs a dated decision by the orchestrator or the "
                             "student first. Until then the fix stays off. See "
                             "docs/fps-expansion/coach-v3/ROUND2-INSTRUMENT-DECISIONS-2026-11-15.md")
LAYER_INPUTS_VERSION = "layer-inputs-2026-11-15"
WALK_SPEED = 6.6            # src/core/balance.ts line 271
SPRINT_MARGIN = 0.8         # cameraRig.ts line 218
SPRINT_FOV_GAIN = 0.085     # cameraRig.ts line 298
TRANSPORT_FOV = min(72.0, max(55.0, FOV_VERTICAL_DEG * 0.78))   # cameraRig.ts line 523
FRAME_S = 1.0 / 60.0
FRAMES_PER_STEP = 8
HANDOFF_S = 0.7             # cameraRig.ts line 271


def layer_inputs_on(config: Mapping[str, Any] | None = None) -> bool:
    """True when the layer input fix of 2026-11-15 is switched on, by the config key only.

    The environment switch UFA_LAYER_INPUTS was removed on 2026-11-15 by orchestrator ruling
    (the round driver refuses UFA_* variables, so a launch setting must be the only switch).
    Absent, None, False, 0 and "off" mean off. A value that is neither on nor off raises, so a
    misspelt plan never falls back silently."""
    v = (config or {}).get(LAYER_INPUTS_KEY)
    if v is None or v is False:
        return False
    if v is True:
        return True
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("", "off", "no", "0", "false"):
            return False
        if t in ("on", "yes", "1", "true"):
            return True
    raise ValueError(f"{LAYER_INPUTS_KEY}={v!r} is not on or off")


def refuse_held_out(on: bool) -> None:
    """Refuse the layer input fix until the decision of LAYER_INPUTS_HELD_OUT_MSG is made."""
    if on and LAYER_INPUTS_HELD_OUT:
        raise ValueError(f"{LAYER_INPUTS_KEY} refused: " + LAYER_INPUTS_HELD_OUT_MSG)


class CameraFov:
    """The shipped camera rig's fov, frame by frame (cameraRig.ts), for the layer inputs fix."""

    def __init__(self, base: float = FOV_VERTICAL_DEG) -> None:
        self.base = float(base)
        self.fov = self.base            # PerspectiveCamera(this.baseFov, ...) line 80
        self.kick = 0.0
        self.blend_t = 1.0
        self.blend_from = self.base
        self.was_aboard: bool | None = None

    def step(self, aboard: bool, grounded: bool, crouched: bool, hspeed: float,
             frames: int = FRAMES_PER_STEP, dt: float = FRAME_S) -> float:
        if self.was_aboard and not aboard:          # beginGameplayBlend, line 552
            self.blend_from, self.blend_t = self.fov, 0.0
        self.was_aboard = aboard
        sprinting = bool(grounded) and not bool(crouched) and hspeed > WALK_SPEED + SPRINT_MARGIN
        for _ in range(int(frames)):
            if aboard:
                self.kick = 0.0
                self.fov += (TRANSPORT_FOV - self.fov) * min(1.0, dt * 14.0)
                continue
            self.kick += ((1.0 if sprinting else 0.0) - self.kick) * min(1.0, dt * 6.0)
            target = self.base + self.kick * self.base * SPRINT_FOV_GAIN
            if abs(self.fov - target) > 0.05:
                self.fov += (target - self.fov) * min(1.0, dt * 12.0)
            if self.blend_t < 1.0:
                self.blend_t = min(1.0, self.blend_t + dt / HANDOFF_S)
                k = self.blend_t * self.blend_t * (3.0 - 2.0 * self.blend_t)
                self.fov = self.blend_from + (self.fov - self.blend_from) * k
        return self.fov


def _fix_friendly(e: dict[str, Any]) -> dict[str, Any]:
    """Adapter fix group ``events`` (coach review 2026-11-14, I7). The bridge marks the agent's
    own hits on a non hostile actor with ``detail.friendly_fire`` and its kills with
    ``detail.hostile``, while the meter and the training reward read ``detail.friendly``. In the
    shipped solo mode every actor is hostile, so this changes nothing there. It keeps the
    contract meaning if a team mode is ever measured."""
    d = e.get("detail")
    if not isinstance(d, dict) or e.get("source") != "self":
        return e
    if (e["type"] == "kill" and d.get("hostile") is False) or \
            (e["type"] in ("hit", "damage_dealt") and d.get("friendly_fire") is True):
        return {**e, "detail": {**d, "friendly": True}}
    return e


class XoBetaAdapter(Adapter):
    name = "xo_beta"
    tier = "T1"
    engine = "three.js / Rapier (TypeScript), game Match simulation run in Node"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self._port = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()
        self._li = False                     # layer inputs 2026-11-15, False = census behaviour
        self._cam: CameraFov | None = None

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "neocity", "difficulty": "hard", "max_steps": 0,
                       "boot_timeout": 120.0, "log_path": None, "skip_drop": False, "auto_sprint": False,
                       "game_root": None, "ufa_bugs": [], "port_block": None, "bug_obs": False, **(config or {})}
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
        li = layer_inputs_on(config)
        refuse_held_out(li)          # decision guard (parked game), before anything starts
        self._li = li
        # Bug tools (ufa/bugs, rollout 2026-11-08). All four keys default to the shipped behaviour:
        # ``game_root`` runs the bridge from another copy of the game tree (the patched or sabotage
        # copy); ``ufa_bugs`` is the single guard list, delivered as the environment variable
        # UFA_BUGS (empty: no variable); ``port_block`` moves the port; ``bug_obs`` adds
        # extra.reload_active (the bridge's own ``reloading`` flag) for the shared AMM gate.
        game_root = Path(self.config["game_root"]) if self.config.get("game_root") else apply_hook.GAME
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        self._manifest = apply_hook.apply()
        node = shutil.which("node")
        if node is None:
            raise RuntimeError("node not found")
        lo, hi = tuple(self.config.get("port_block") or PORT_BLOCK)
        self._port = find_free_port(lo, hi)
        tsx = game_root / "node_modules" / "tsx" / "dist" / "cli.mjs"
        self._procs = ProcessGroup(label=self.name)
        proc = self._procs.start(
            [node, str(tsx), "tests/ufa/ufa_bridge.ts", f"--port={self._port}"],
            cwd=game_root, log_path=self.config.get("log_path"),
            env=({"UFA_BUGS": ",".join(bugs)} if bugs else None))
        self._ch = JsonLineChannel.connect(
            "127.0.0.1", self._port, timeout=float(self.config["boot_timeout"]),
            io_timeout=300.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed) & 0x7FFFFFFF,
                          "map": self.config["map"], "difficulty": self.config["difficulty"],
                          "skip_drop": bool(self.config["skip_drop"]),
                          "auto_sprint": bool(self.config["auto_sprint"]),
                          "loadout": list(self.config.get("loadout") or [])},
                         timeout=300.0)
        self._steps = 0
        if self._li:
            self._cam = CameraFov()
            self._cam_frames = 0      # the reset observation is the camera's first frame
        self._last = self._to_canonical(raw)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if action.look is not None:
            # look wins: turn and pitch are 0 then. The bridge spreads it over the 8 ticks.
            dyaw, dpitch = float(action.look[0]), float(action.look[1])
        else:
            dyaw, dpitch = TURN_DEG[action.turn], PITCH_DEG[action.pitch]
        a = {"move": action.move, "dyaw": dyaw, "dpitch": dpitch,
             "fire": action.fire, "jump": action.jump, "crouch": action.crouch,
             "reload": action.reload, "use": action.use, "next_weapon": action.next_weapon}
        raw = self._call({"cmd": "step", "action": a}, timeout=300.0)
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "time_limit"}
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
        if self._procs is not None:
            time.sleep(0.3)
            self._procs.close()
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon"],
            obs={**({"extra.reload_active": "authoritative"} if self.config.get("bug_obs") else {}), "self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived",
                 # fix group events (A6): reload_active every step, not only under bug_obs
                 **({"extra.reload_active": "authoritative"}
                    if fix_on(self._fix, "events") and not self.config.get("bug_obs") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True, eye_height=1.72,
            aspect=16 / 9, look=True, target_height=TARGET_HEIGHT,
            notes=("Game Match simulation in Node, no renderer, no browser. One life per episode. "
                   "hp is health plus shield (max 200). Aim down sights, dash, grapple, ground pound "
                   "and melee are not in the canonical action set. Sprint is not available by default "
                   "(shipped sprint is a held key with no canonical action; config auto_sprint is an opt-in diagnostic). "
                   "Starts on a transport and must jump out (config skip_drop is an opt-in diagnostic). "
                   "Semi automatic weapons fire once per press edge; fire is held while 1."))
        caps["fire_release"] = True
        if self._li:
            caps["layer_inputs"] = {"version": LAYER_INPUTS_VERSION,
                                    "fov_deg": "the shipped camera rig's fov: sprint kick, transport and handoff"}
        return mark_caps(caps, self._fix)

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=timeout)
        if "error" in reply:
            raise RuntimeError(f"bridge error: {reply['error']}")
        return reply

    def debug(self, **msg: Any) -> dict[str, Any]:
        """Test instruments for verify scripts only; not part of the contract."""
        return self._call({"cmd": "debug", **msg})

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"])
        hp_total = float(raw["health"]) + float(raw["shield"])
        actors = []
        for b in raw["actors"]:
            actors.append({"id": b["id"], "kind": "bot", "team": b["team"],
                           "pos": [float(v) for v in b["pos"]],
                           "hp": float(b["hp"]), "alive": bool(b["alive"]),
                           "hostile": bool(b["hostile"]), "los": b["los"],
                           "center": [float(v) for v in b["center"]]})
        events = []
        for e in raw["events"]:
            if e["type"] not in EVENT_TYPES:
                continue
            amt = e.get("amount")
            events.append(make_event(e["type"], int(e["tick"]), e.get("source"), e.get("target"),
                                     None if amt is None else float(amt), e.get("detail")))
        if fix_on(self._fix, "events"):
            events = [_fix_friendly(e) for e in events]
        done = bool(raw["finished"]) or not raw["alive"]
        reason = None
        if not raw["alive"]:
            reason = "death"
        elif raw["finished"]:
            reason = "round_end"
        obs = {
            "tick": tick, "game_time_s": float(raw["time"]),
            "self": {"pos": [float(v) for v in raw["pos"]],
                     "yaw_deg": wrap_deg(90.0 + math.degrees(float(raw["yaw"]))),
                     "pitch_deg": math.degrees(float(raw["pitch"])),
                     "vel": [float(v) for v in raw["vel"]],
                     "hp": hp_total, "hp_max": 200.0, "armor": float(raw["shield"]),
                     "weapon": raw["weapon"], "ammo_mag": raw["ammo"], "ammo_reserve": raw["reserve"],
                     "alive": bool(raw["alive"]), "crouched": bool(raw["crouched"]),
                     "fov_deg": FOV_VERTICAL_DEG},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"phase": raw["phase"], "map": raw["map"], "difficulty": raw["difficulty"],
                      "move_state": raw["move_state"], "deployed": raw["deployed"],
                      "grounded": raw["grounded"], "eye_height_now": float(raw["eye_h"]),
                      "reloading": raw["reloading"], "mag_size": raw["mag"],
                      **({"reload_active": bool(raw["reloading"])} if self.config.get("bug_obs") else {}),
                      "slots": raw["slots"], "alive_count": raw["alive_count"],
                      "jump_gate_open": raw["gate_open"], "stats": raw["stats"],
                      "winner": raw["winner"], "agent_won": raw["agent_won"],
                      "placement": raw["placement"], "pre_roll_steps": raw["pre_roll_steps"]},
        }
        if self._li and self._cam is not None:
            frames = getattr(self, "_cam_frames", FRAMES_PER_STEP)
            self._cam_frames = FRAMES_PER_STEP
            aboard = raw.get("phase") == "transport" and not raw.get("deployed")
            v = raw.get("vel") or [0.0, 0.0, 0.0]
            obs["self"]["fov_deg"] = round(self._cam.step(
                aboard, bool(raw.get("grounded")), bool(raw.get("crouched")),
                math.hypot(float(v[0]), float(v[1])), frames=frames), 4)
        if fix_on(self._fix, "events"):
            obs["extra"]["reload_active"] = bool(raw["reloading"])
            # the documented smoke signal: false while the body holds fists (the bridge reports the
            # melee slot as weapon 'fists' with a null magazine) or no weapon at all (aboard)
            obs["extra"]["armed"] = raw["weapon"] is not None and raw["weapon"] != "fists"
        return obs

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        return False


ADAPTER_CLASS = XoBetaAdapter
