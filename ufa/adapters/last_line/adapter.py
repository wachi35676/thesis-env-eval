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
from ufa.adapters.last_line import c14 as _c14

# Handicap fix of 2026-11-15 (student answer to plain question 3, option B). Off by default.
# Config key ``prelude_full_loot`` (bool, default False): after landing, the game's own bot logic
# keeps looting for the player during the rest of the flight phase and after combat begins until
# the active weapon has reserve ammunition, with the trigger and grenades masked. It runs a
# generated harness built into its own dated tree (hook/apply_hook_fullloot.py), never the
# census tree. See docs/fps-expansion/coach-v3/handicap-fixes/last_line.md.
FULL_LOOT_KEY = "prelude_full_loot"
FULL_LOOT_VERSION = "2026-11-15.1"   # must equal FULL_LOOT_VERSION in hook/prelude_loot.ts
# The harness's record of the full loot prelude (extra.prelude.full_loot in the raw reply) is NOT
# published in the observation by default, because that would be new observation content
# (PROTOCOL A9). It is kept on the adapter as ``last_full_loot``. The second key
# ``prelude_full_loot_in_obs`` (bool, default False) publishes it, only after a ruling.
FULL_LOOT_OBS_KEY = "prelude_full_loot_in_obs"
# Student decision of 2026-11-15 ("Drop this fix"): the full loot prelude is NOT used. Last Line
# stays an untouched held out game. The built code above is kept, off by default, as evidence;
# launch refuses either key while this flag is True. It is a module constant, not a config key,
# so no launch config can switch the fix back on. Only an offline test may lower it.
FULL_LOOT_NOT_USED = True
FULL_LOOT_NOT_USED_MSG = ("the Last Line full loot prelude is not used, by student decision of "
                          "2026-11-15 (\"Drop this fix\"): Last Line stays an untouched held out game. "
                          "See docs/fps-expansion/coach-v3/handicap-fixes/last_line.md")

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
        self.last_full_loot: dict[str, Any] | None = None

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map_id": "island", "skip_deployment": True, "disable_ai_snipers": True,
                       "max_steps": 0, "boot_timeout": 60.0, "log_path": None, "bundle": None,
                       "ufa_bugs": [], "port_block": None, "bug_obs": False, **(config or {})}
        # The opt in key is read with .get, so with the key absent self.config is the census dict.
        for k in (FULL_LOOT_KEY, FULL_LOOT_OBS_KEY):
            if not isinstance(self.config.get(k, False), bool):
                raise ValueError(f"{k} must be true or false, got {self.config.get(k)!r}")
        if FULL_LOOT_NOT_USED and (self.config.get(FULL_LOOT_KEY, False)
                                   or self.config.get(FULL_LOOT_OBS_KEY, False)):
            raise ValueError(f"{FULL_LOOT_KEY} refused: " + FULL_LOOT_NOT_USED_MSG)
        if self.config.get(FULL_LOOT_OBS_KEY, False) and not self.config.get(FULL_LOOT_KEY, False):
            raise ValueError(f"{FULL_LOOT_OBS_KEY} needs {FULL_LOOT_KEY}")
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
        # Bug tools (ufa/bugs, rollout 2026-11-08). All four keys default to the shipped behaviour:
        # ``bundle`` runs another harness bundle (the patched or sabotage copy's harness.mjs);
        # ``ufa_bugs`` is the single guard list, delivered as the environment variable UFA_BUGS
        # that the GUARD support block reads once at start (empty: no variable is set);
        # ``port_block`` moves the port; ``bug_obs`` adds extra.reload_active (the harness's own
        # ``reloading`` flag, already in the raw state) for the shared AMM and FIR rules.
        if self.config.get(FULL_LOOT_KEY, False):
            # The full loot harness lives in its own tree. A ``bundle`` override (a patched bug
            # build of the census harness) would silently drop it, so the two are refused together.
            if self.config.get("bundle"):
                raise ValueError(f"{FULL_LOOT_KEY} cannot be combined with a bundle override")
            # Its tree has no guarded patches, so a guard list would be ignored without a word.
            if self.config.get("ufa_bugs"):
                raise ValueError(f"{FULL_LOOT_KEY} cannot be combined with ufa_bugs")
            from ufa.adapters.last_line.hook import apply_hook_fullloot
            self._manifest = apply_hook_fullloot.apply()
            bundle = apply_hook_fullloot.bundle_path()
            work_dir = apply_hook_fullloot.WORK
        else:
            self._manifest = apply_hook.apply()
            bundle = Path(self.config["bundle"]) if self.config.get("bundle") else apply_hook.BUNDLE
            work_dir = apply_hook.WORK
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        env = {"UFA_BUGS": ",".join(bugs)} if bugs else None
        port = find_free_port(*tuple(self.config.get("port_block") or PORT_BLOCK))
        self._procs = ProcessGroup(label=self.name)
        self._proc = self._procs.start([_node(), str(bundle), str(port)], env=env,
                                       cwd=str(work_dir), log_path=self.config.get("log_path"))
        self._chan = JsonLineChannel.connect("127.0.0.1", port, timeout=float(self.config["boot_timeout"]),
                                             io_timeout=120.0, alive=lambda: self._proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        cfg = {k: self.config[k] for k in ("map_id", "skip_deployment", "disable_ai_snipers", "max_steps")}
        if self.config.get(FULL_LOOT_KEY) is True:
            cfg[FULL_LOOT_KEY] = True   # absent when off, so the census reset message is unchanged
        raw = self._call({"cmd": "reset", "seed": int(seed) & 0xFFFFFFFF, "config": cfg}, timeout=180.0)
        self._steps = 0
        self._raw = raw
        self._t0 = float(raw["sim_t"])   # engine clock (state.elapsedSeconds) at episode tick 0
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.reset_state(self)
            _c14.post_obs(self, raw, obs)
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
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self, raw, obs)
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
        if self.config.get(FULL_LOOT_KEY) is True:
            caps["handicap_fixes"] = {FULL_LOOT_KEY: FULL_LOOT_VERSION}
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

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
        prelude = ep["prelude"]
        if isinstance(prelude, dict) and "full_loot" in prelude:
            self.last_full_loot = prelude["full_loot"]
            if not self.config.get(FULL_LOOT_OBS_KEY, False):
                prelude = {k: v for k, v in prelude.items() if k != "full_loot"}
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
                      "prelude": prelude,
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
