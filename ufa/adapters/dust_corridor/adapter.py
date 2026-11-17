"""UFA adapter for Dust Corridor (three.js, browser), tier T1.

The game ships an automation seam (``window.__game`` and ``window.__harness``)
for its own Playwright suite. This adapter goes one level below it: a Node
driver (``hook/driver.mjs``) serves the built game from the adapter's working
copy, opens it in a HEADLESS Edge (or the Playwright Chromium) and injects
``hook/ufa_hook.js``, which

  * stops the game's requestAnimationFrame loop and calls the game's own fixed
    120 Hz update ``game._fixedUpdate`` exactly 16 times per control step
    (133.3 ms of game time), so the game runs in LOCKSTEP and faster than real
    time with no rendering cost;
  * pushes inputs through the game's own input layer (``Input.inject``, the seam
    its tests use) and applies turn and pitch to ``player.yaw``/``player.pitch``
    spread evenly over the 16 ticks;
  * reads every observation field from the live game objects and taps the
    game's own callbacks (weapon.onFire, combat.onHitConfirm, combat.onKill,
    playerTarget.onDamaged, player.onDeath, match.onEnd) for events.

``reset(seed)`` reseeds every gameplay RNG, restores a snapshot of the player,
controller, weapon and grenade state taken at init, puts the player at a fixed
point before the opposition spawns, and init runs one warm-up match (to fill the
game's soldier geometry cache, which otherwise consumes RNG draws on first use).
With that, runs are deterministic within a process and across relaunches.

Nothing in the pristine download is edited: ``hook/apply.py`` copies the built
``dist/`` into ``D:\\fps-slr\\adapters\\work\\R26664\\dist`` and the driver serves
that copy.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, validate_obs

from ufa.adapters.dust_corridor import c14 as _c14

HERE = Path(__file__).resolve().parent
UID = "R26664"
PRISTINE = Path(r"D:\fps-slr\games\R26664-dust-corridor\src")
WORK = Path(r"D:\fps-slr\adapters\work\R26664")
PORT_BLOCK = (40400, 40420)          # assignment: 40400..40419


def ensure_work_copy() -> Path:
    """Copy the pristine build into the working copy (idempotent). Returns the dist dir."""
    src, dst = PRISTINE / "dist", WORK / "dist"
    if not (dst / "index.html").exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, dirs_exist_ok=True)
    return dst


class DustCorridorAdapter(Adapter):
    name = "dust_corridor"
    tier = "T1"
    engine = "three.js"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._info: dict[str, Any] = {}
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"channel": "msedge", "width": 1280, "height": 720,
                       "boot_timeout": 240.0, "node": "node",
                       "log_path": str(WORK / "driver.log"), **(config or {})}
        # Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
        self._fix = enabled_groups(config)
        # Rollout 2026-11-08 bug injection keys. Absent, the launch is exactly the default one.
        #   src_root  a private source tree whose built dist/ is served instead of the work copy
        #   ufa_bugs  the armed cause ids, delivered as window.UFA_BUGS before any game script
        #   bug_obs   adds the observation-only fields the armed set needs (extra.score,
        #             extra.reload_active, damage target, att_dist, gtime, kill head, respawn timer)
        dist = Path(self.config["src_root"]) / "dist" if self.config.get("src_root") else ensure_work_copy()
        lo, hi = PORT_BLOCK
        port = find_free_port(lo, hi)
        http_port = find_free_port(port + 1, hi)
        self._procs = ProcessGroup(label=self.name)
        argv = [self.config["node"], str(HERE / "hook" / "driver.mjs"),
                "--port", str(port), "--http-port", str(http_port), "--dist", str(dist),
                "--playwright", str(PRISTINE / "node_modules" / "playwright-core"),
                "--channel", str(self.config["channel"]),
                "--width", str(self.config["width"]), "--height", str(self.config["height"])]
        if self.config.get("ufa_bugs"):
            argv += ["--ufa-bugs", ",".join(str(b) for b in self.config["ufa_bugs"])]
        if self.config.get("bug_obs"):
            argv += ["--bug-obs", "1"]
        proc = self._procs.start(argv, cwd=WORK, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["boot_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)
        self._info = self._call({"cmd": "info"})

    def reset(self, seed: int) -> dict[str, Any]:
        obs = self._check(self._apply_fixes(self._call({"cmd": "reset", "seed": int(seed)})))
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.reset(self)
            _c14.post_obs(self, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        obs = self._check(self._apply_fixes(self._call({"cmd": "step", "action": action.to_dict()})))
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self, obs)
        return obs, obs["events"]

    def _apply_fixes(self, obs: dict[str, Any]) -> dict[str, Any]:
        """Adapter fixes of 2026-11-14 (``events`` only; nothing changes with no group on).
        extra.reload_active from the weapon's own ``reloading`` flag the hook always sends
        (``extra.reloading``, the value ``bug_obs`` copies), and the contract's ``friendly``
        key beside the hook's ``friendly_fire`` on damage_taken events."""
        if not fix_on(self._fix, "events"):
            return obs
        ex = obs.get("extra")
        if isinstance(ex, dict) and "reload_active" not in ex and "reloading" in ex:
            ex["reload_active"] = bool(ex["reloading"])
        for e in obs.get("events") or []:
            d = e.get("detail")
            if isinstance(d, dict) and "friendly_fire" in d and "friendly" not in d:
                d["friendly"] = bool(d["friendly_fire"])
        return obs

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.request({"cmd": "close"}, timeout=10.0)
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        aspect = float(self._info.get("aspect") or 16 / 9)
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.crouched": "authoritative", "self.fov_deg": "authoritative",
                 "self.armor": "absent",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative",
                 **({"extra.score": "authoritative", "extra.reload_active": "authoritative"}
                    if self.config.get("bug_obs") else {}),
                 **({"extra.reload_active": "authoritative"}
                    if fix_on(self._fix, "events") and not self.config.get("bug_obs") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=float(self._info.get("eyeHeight") or 1.62), aspect=aspect,
            look=True, target_height=1.30,  # measured: chest joint y - actor pos.y after 30 steps (1.2999)
            notes=("Headless browser, lockstep on the game's own 120 Hz fixed update (16 ticks per "
                   "step). `use` has no equivalent (unsupported); `next_weapon` toggles the "
                   "grenade in hand (the game's only weapon switch, key B). Actors are every AI "
                   "combatant (6 hostiles, team B), visible or not; los is the game's own BVH "
                   "occlusion ray from the eye to the chest joint. Map is fixed (WORLD_SEED)."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        try:
            r = self._call({"cmd": "screenshot", "path": str(Path(path).resolve())})
            return bool(r.get("ok")) and Path(path).exists()
        except Exception:
            return False

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=60.0)
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _check(self, obs: dict[str, Any]) -> dict[str, Any]:
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs


ADAPTER_CLASS = DustCorridorAdapter
