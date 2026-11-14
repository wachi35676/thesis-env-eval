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

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "neocity", "difficulty": "hard", "max_steps": 0,
                       "boot_timeout": 120.0, "log_path": None, "skip_drop": False, "auto_sprint": False,
                       "game_root": None, "ufa_bugs": [], "port_block": None, "bug_obs": False, **(config or {})}
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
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
        if fix_on(self._fix, "events"):
            obs["extra"]["reload_active"] = bool(raw["reloading"])
            # the documented smoke signal: false while the body holds fists (the bridge reports the
            # melee slot as weapon 'fists' with a null magazine) or no weapon at all (aboard)
            obs["extra"]["armed"] = raw["weapon"] is not None and raw["weapon"] != "fists"
        return obs

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        return False


ADAPTER_CLASS = XoBetaAdapter
