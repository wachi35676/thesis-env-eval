"""UFA adapter for Last Line (uid R49685), a three.js/Babylon.js 50-player battle royale.

Tier T1. The game's simulation (``src/game``, ``src/config``, the bots in
``src/controllers/BotController.ts``) is pure TypeScript with no DOM or Babylon
imports, and the game itself runs it authoritatively in Node on its server
(``src/server/MatchRuntime.ts``). The hook (``hook/ufa_harness.ts``) is bundled
with esbuild into a working copy and run by Node. It drives
``GameSimulation.step`` exactly as ``BattleRoyaleSession.fixedUpdate`` does at
the game's own 30 Hz tick, four ticks per control step (133.3 ms), with the 49
AI bots stepped by the game's own ``BotController``. The adapter talks to it over
a local TCP port with newline-delimited JSON.

Frame conversion (the game is Babylon left-handed, y up, yaw 0 faces +z):
  canonical (x, y, z) = (x_game, z_game, y_game)    (swaps y and z: right-handed, z up)
  canonical yaw_deg   = wrap(90 - deg(yaw_game))    (game yaw grows clockwise from above)
  canonical pitch_deg = -deg(pitch_game)            (game pitch is positive looking down)
The game's actor position is the EYE position (terrain plus 1.76 m); the canonical pos is the FEET (z = y_game - 1.76) and extra.eye_height_now is 1.76.

Deployment prelude: every match starts with a 60 s aircraft flight and a parachute
descent. ``reset`` runs that prelude with the game's own bot logic flying the player,
until all 50 actors are grounded and the combat phase begins. Episode tick 0 is the
first combat tick. Set ``skip_deployment`` false to start in the aircraft instead.
"""
from __future__ import annotations

import math
import os
import shutil
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, item_row, mark_caps
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, EVENT_TYPES, PITCH_DEG, TURN_DEG, make_event, wrap_deg

from ufa.adapters.last_line.hook import apply_hook

PORT_BLOCK = (40680, 40699)
EYE = 1.76
TORSO_ABOVE_FEET = 0.9   # capsule segment runs feet+0.42 to feet+1.38 (SimulationCombatWorld), centre feet+0.9
FPS = 30.0
HP_MAX = 100.0
NODE_CANDIDATES = [r"C:\Program Files\nodejs\node.exe"]


def _node() -> str:
    found = shutil.which("node")
    if found:
        return found
    for p in NODE_CANDIDATES:
        if Path(p).exists():
            return p
    raise RuntimeError("node.exe not found")


class LastLineAdapter(Adapter):
    name = "last_line"
    tier = "T1"
    engine = "three.js/Babylon.js TypeScript sim, run headless in Node (game's own GameSimulation)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._chan: JsonLineChannel | None = None
        self._proc: Any = None
        self._last: dict[str, Any] | None = None
        self._raw: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map_id": "island", "skip_deployment": True, "disable_ai_snipers": True,
                       "max_steps": 0, "boot_timeout": 60.0, "log_path": None, "bundle": None,
                       "ufa_bugs": [], "port_block": None, "bug_obs": False, **(config or {})}
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
        # Bug tools (ufa/bugs, rollout 2026-11-08). All four keys default to the shipped behaviour:
        # ``bundle`` runs another harness bundle (the patched or sabotage copy's harness.mjs);
        # ``ufa_bugs`` is the single guard list, delivered as the environment variable UFA_BUGS
        # that the GUARD support block reads once at start (empty: no variable is set);
        # ``port_block`` moves the port; ``bug_obs`` adds extra.reload_active (the harness's own
        # ``reloading`` flag, already in the raw state) for the shared AMM and FIR rules.
        self._manifest = apply_hook.apply()
        bundle = Path(self.config["bundle"]) if self.config.get("bundle") else apply_hook.BUNDLE
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        env = {"UFA_BUGS": ",".join(bugs)} if bugs else None
        port = find_free_port(*tuple(self.config.get("port_block") or PORT_BLOCK))
        self._procs = ProcessGroup(label=self.name)
        self._proc = self._procs.start([_node(), str(bundle), str(port)], env=env,
                                       cwd=str(apply_hook.WORK), log_path=self.config.get("log_path"))
        self._chan = JsonLineChannel.connect("127.0.0.1", port, timeout=float(self.config["boot_timeout"]),
                                             io_timeout=120.0, alive=lambda: self._proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        cfg = {k: self.config[k] for k in ("map_id", "skip_deployment", "disable_ai_snipers", "max_steps")}
        raw = self._call({"cmd": "reset", "seed": int(seed) & 0xFFFFFFFF, "config": cfg}, timeout=180.0)
        self._steps = 0
        self._raw = raw
        self._t0 = float(raw["sim_t"])   # engine clock (state.elapsedSeconds) at episode tick 0
        obs = self._to_canonical(raw)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = {"move": action.move, "dyaw_deg": TURN_DEG[action.turn], "dpitch_deg": PITCH_DEG[action.pitch],
             "look": None if action.look is None else [float(action.look[0]), float(action.look[1])],
             "fire": action.fire, "jump": action.jump, "reload": action.reload,
             "use": action.use, "next_weapon": action.next_weapon}
        raw = self._call({"cmd": "step", "action": a})
        self._steps += 1
        self._raw = raw
        obs = self._to_canonical(raw)
        self._last = obs
        return obs, obs["events"]

    def close(self) -> None:
        if self._chan is not None:
            try:
                self._chan.send({"cmd": "quit"})
            except Exception:
                pass
            try:
                self._chan.close()
            except Exception:
                pass
            self._chan = None
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "reload", "use", "next_weapon"],
            obs={**({"extra.reload_active": "authoritative"} if self.config.get("bug_obs") else {}), "self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative", "events": "derived",
                 # adapter fixes 2026-11-14: items (A1) from the harness's own ground loot list,
                 # reload_active (A6) every step and not only under bug_obs
                 **({"extra.items": "authoritative"} if fix_on(self._fix, "items") else {}),
                 **({"extra.reload_active": "authoritative"}
                    if fix_on(self._fix, "events") and not self.config.get("bug_obs") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=EYE, aspect=16.0 / 9.0, look=True, target_height=TORSO_ABOVE_FEET,
            notes=("Game simulation run headless in Node. 30 Hz sim tick, 4 ticks per control step. "
                   "Free-for-all battle royale, 49 AI bots from the game's own BotController. "
                   "No crouch (the game has none), no sprint, scope, grenade or healing action in the "
                   "contract. 'use' maps to interact (pick up nearest loot). 'next_weapon' toggles the two "
                   "weapon slots. Events are derived from the game's own GameEvent stream. Actor list "
                   "holds all 49 other actors; 'los' is the game's hasLineOfSight within 300 m, else null."))
        return mark_caps(caps, self._fix)

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        if self._chan is None:
            raise RuntimeError("adapter not launched")
        r = self._chan.request(msg, timeout=timeout)
        if not r.get("ok"):
            raise RuntimeError(f"harness error: {str(r.get('error'))[:1500]}")
        return r["obs"]

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"])
        me = raw["me"]
        px, py, pz = me["p"]
        vx, vy, vz = me["v"]
        actors = []
        for a in raw["actors"]:
            ax, ay, az = a["p"]
            actors.append({"id": a["id"], "kind": "bot", "team": a["id"],
                           "pos": [float(ax), float(az), float(ay) - EYE], "hp": float(a["hp"]),
                           "alive": bool(a["alive"]), "hostile": True, "los": a["los"],
                           "armor": float(a["ar"]), "deployment": a["dep"],
                           "yaw_deg": wrap_deg(90.0 - math.degrees(a["yaw"]))})
        events = []
        for e in raw["events"]:
            if e["type"] not in EVENT_TYPES:
                continue
            events.append(make_event(e["type"], int(e["tick"]), e.get("source"), e.get("target"),
                                     None if e.get("amount") is None else float(e["amount"]),
                                     e.get("detail")))
        ep = raw["extra"]
        sz = ep["safe_zone"]
        obs = {
            "tick": tick, "game_time_s": round(float(raw["sim_t"]) - getattr(self, "_t0", 0.0), 6),
            "self": {"pos": [float(px), float(pz), float(py) - EYE],
                     "yaw_deg": wrap_deg(90.0 - math.degrees(me["yaw"])),
                     "pitch_deg": max(-90.0, min(90.0, -math.degrees(me["pitch"]))),
                     "vel": [float(vx), float(vz), float(vy)],
                     "hp": float(max(0.0, me["hp"])), "hp_max": float(me["hpmax"]),
                     "armor": float(me["armor"]), "weapon": me["weapon"],
                     "ammo_mag": None if me["mag"] is None else int(me["mag"]),
                     "ammo_reserve": None if me["reserve"] is None else int(me["reserve"]),
                     "alive": bool(me["alive"]), "crouched": None,
                     "fov_deg": math.degrees(me["fov"])},
            "actors": actors, "events": events,
            "episode": {"done": bool(raw["done"]), "reason": raw["reason"]},
            "extra": {"eye_height_now": EYE, "phase": raw["phase"], "deployment": me["dep"], "reloading": me["reloading"],
                      **({"reload_active": bool(me["reloading"])} if self.config.get("bug_obs") else {}),
                      "kills": me["kills"], "weapon_slot": me["slot"], "map_id": ep["map_id"],
                      "map_seed": ep["map_seed"], "alive_count": ep["alive_count"], "stats": ep["stats"],
                      "safe_zone": {"center": [sz["cx"], sz["cz"]], "radius": sz["r"], "status": sz["status"],
                                    "damage_per_s": sz["dps"], "stage": sz["stage"]},
                      "prelude": ep["prelude"],
                      "loot_nearby": [{"id": l["id"], "item": l["item"],
                                       "pos": [l["p"][0], l["p"][2], l["p"][1]]} for l in ep["loot"]]},
        }
        if fix_on(self._fix, "items"):
            # The harness lists the game's own ground loot that is available and within 40 m of
            # the player (at most 20, ufa_harness.ts observe), so every listed row is available.
            obs["extra"]["items"] = [item_row(l["id"], str(l["item"]), [l["p"][0], l["p"][2], l["p"][1]], True)
                                     for l in ep["loot"]]
        if fix_on(self._fix, "events"):
            obs["extra"]["reload_active"] = bool(me["reloading"])
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        from ufa.adapters.last_line import render
        if self._raw is None:
            return False
        try:
            return render.screenshot_of_state(self._raw, self.config, path)
        except Exception:
            return False


ADAPTER_CLASS = LastLineAdapter
