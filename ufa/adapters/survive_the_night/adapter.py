"""UFA adapter for Survive The Night (webdevcody/survive-the-night-fps, three.js client + Node server).

Tier T1, in-engine hook. ``hook/stn_hook.mjs`` runs the game's OWN authoritative ``server/game.js``
``Game`` in one headless Node process, joins one survivor through the shipped binary protocol
(``C2S.JOIN`` / ``C2S.INPUT`` / ``C2S.ACTION``) and steps it in lockstep: 133.3 ms of game time is
2.667 server ticks (20 Hz), run as a 3,3,2 tick pattern, with 60 Hz player commands as the client
sends them. No game file is edited: the hook imports ``server/`` and ``shared/`` from the working
copy ``D:\\fps-slr\\adapters\\work\\R26731\\src`` (made by ``hook/apply_work.py``).

Config keys (``launch(config=...)`` / ``--config``):
  difficulty   "ember" | "nightfall" (default) | "blackout"   (the game's own difficulties)
  day_length   seconds of the first day (default: the game's own, 360)
  start_day    the day number to start on (default 1)
  god_mode     the game's own testing switch: survivors take no damage (default false)
  themes       false makes every night plain (default true)
  start_weapon "knife" (default, the game's own spawn state) or "pistol" (opt-in diagnostic: the pistol is drawn
               through the game's slot command before tick 0)
  max_steps    0 = until the survivor dies or the run ends; else an episode cap
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, validate_obs

from ufa.adapters.survive_the_night.hook import apply_work
from ufa.adapters.survive_the_night import c14 as _c14

HERE = Path(__file__).resolve().parent
HOOK = HERE / "hook" / "stn_hook.mjs"
PORT_BLOCK = (41180, 41200)           # assignment R26731: 41180..41199
MEMGUARD = Path(r"D:\fps-slr\adapters\memguard.ps1")
NODE = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"


def _memory_guard() -> None:
    """Run the shared guard (waits up to 10 min for 6 GB free memory and commit). Fail closed."""
    if not MEMGUARD.exists():
        return
    r = subprocess.run(["powershell", "-NoProfile", "-File", str(MEMGUARD)],
                       capture_output=True, text=True, timeout=700)
    if r.returncode != 0:
        raise RuntimeError("memory guard refused to start the game: " + (r.stdout + r.stderr).strip()[:200])


class SurviveTheNightAdapter(Adapter):
    name = "survive_the_night"
    tier = "T1"
    engine = "three.js+node"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"max_steps": 0, "connect_timeout": 60.0, "memory_guard": True, "work_root": None,
                       "ufa_bugs": [], "port_block": None, "bug_obs": False, **(config or {})}
        self._fix = enabled_groups(config)     # adapter fixes of 2026-11-14, empty = census behaviour
        # Bug tools (ufa/bugs, rollout 2026-11-08). All four keys default to the shipped behaviour:
        # ``work_root`` gives the hook another copy of server/ and shared/ (the patched or sabotage
        # copy); ``ufa_bugs`` is the single guard list, delivered as the environment variable
        # UFA_BUGS (empty: no variable); ``port_block`` moves the port; ``bug_obs`` adds
        # extra.reload_active (the hook's own ``reloading`` flag) for the shared AMM gate.
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        if self.config["memory_guard"]:
            _memory_guard()
        work = apply_work.apply()
        if self.config.get("work_root"):
            work = Path(self.config["work_root"])
        port = find_free_port(*tuple(self.config.get("port_block") or PORT_BLOCK))
        self._procs = ProcessGroup(label=self.name)
        proc = self._procs.start(
            [NODE, str(HOOK), "--work", str(work), "--port", str(port), "--idle-timeout", "90"],
            cwd=str(HOOK.parent), log_path=self.config.get("log_path"),
            env=({"UFA_BUGS": ",".join(bugs)} if bugs else None))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        game_cfg = {k: self.config[k] for k in ("difficulty", "day_length", "start_day", "god_mode", "themes", "start_weapon")
                    if self.config.get(k) is not None}
        self._steps = 0
        self._last = self._call({"cmd": "reset", "seed": int(seed), "config": game_cfg})
        self._bug_obs(self._last)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self._last)
        return self._last

    def _bug_obs(self, obs: dict[str, Any]) -> None:
        # adapter fix group events (A6): the same flag every step, not only under bug_obs
        if self.config.get("bug_obs") or fix_on(self._fix, "events"):
            ex = obs.setdefault("extra", {})
            ex["reload_active"] = bool(ex.get("reloading"))

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        obs = self._call({"cmd": "step", "action": action.to_dict()})
        self._bug_obs(obs)
        self._steps += 1
        cap = int(self.config.get("max_steps") or 0)
        if cap and self._steps >= cap and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(obs)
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
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={**({"extra.reload_active": "authoritative"} if self.config.get("bug_obs") else {}), "self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived",
                 **({"extra.reload_active": "authoritative"}
                    if fix_on(self._fix, "events") and not self.config.get("bug_obs") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=1.62, aspect=16 / 9, look=True, target_height=1.0,
            notes=("The game's own server Game runs in one Node process, driven through the shipped binary "
                   "protocol on a virtual clock. fov_deg is the client camera's fixed 75 deg vertical. "
                   "actors.los is the game's own zombie clearLine from the survivor's current eye, evaluated "
                   "within 120 m (null beyond). The eye height follows the stance in extra.eye_height_now "
                   "(1.62 standing, 1.05 crouched, 0.55 downed). Sprint, aim-down-sights, building, crafting "
                   "and inventory actions are outside the contract and stay off. Events are derived by "
                   "wrapping the game's damage and kill methods on the Game instance."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=120.0)
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(f"survive_the_night hook error: {reply['error']}")
        if self.config.get("debug_validate") and msg.get("cmd") in ("reset", "step"):
            probs = validate_obs(reply)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return reply

    # ------------------------------------------------------------------ screenshot
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """First-person frame of the adapter's state drawn by the game's own client (see render.py)."""
        if self._ch is None:
            return False
        try:
            from ufa.adapters.survive_the_night import render
            view = self._call({"cmd": "view"})
            return render.render(view, Path(path))
        except Exception as e:  # screenshot failure never fails the run
            self.config["screenshot_error"] = f"{type(e).__name__}: {e}"
            return False


ADAPTER_CLASS = SurviveTheNightAdapter
