"""UFA adapter for Arena (Hazzad123/fully-ai-arena-fps, three.js client + Node server).

Tier T1, in-engine hook. ``hook/arena_hook.mjs`` runs the game's OWN authoritative
``server/room.js`` Room and the game's OWN client body simulation
``client/src/localPlayer.js`` together in one headless Node process, steps them in
lockstep (8 shipped 60 Hz physics steps and the 20 Hz room tick on a virtual clock
per 133.3 ms control step) and speaks newline-delimited JSON over TCP. No game file
is edited: the hook imports modules from the working copy
``D:\\fps-slr\\adapters\\work\\R38791\\src`` (made by ``hook/apply_work.py``) and a
Node resolve hook (``hook/loader.mjs``) supplies the Vite ``@shared`` alias and a
programmable stand-in for the browser keyboard module.

Config keys (``launch(config=...)`` / ``--config``):
  mode        "ffa" (default), "tdm", "gungame"   (game modes shipped by the server)
  bots        number of the game's own AI opponents (default 5)
  difficulty  "easy" | "normal" (default) | "hard"   (shipped BOT_DIFFICULTIES)
  map         None (seeded pick from the shipped rotation) or a map id, e.g. "warehouse"
  primary     the agent's class, default "rifle"
  max_steps   0 = until the shipped 3 minute round ends; else an episode cap
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, validate_obs

from ufa.adapters.arena.hook import apply_work
from ufa.adapters.arena import c14 as _c14

HERE = Path(__file__).resolve().parent
HOOK = HERE / "hook" / "arena_hook.mjs"
RENDER = HERE / "hook" / "render_view.mjs"
PORT_BLOCK = (40040, 40060)           # assignment R38791: 40040..40059
NODE = shutil.which("node") or r"C:\Program Files\nodejs\node.exe"


def _free_gb() -> float | None:
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
            capture_output=True, text=True, timeout=30).stdout.strip()
        return int(out) / (1024 * 1024)
    except Exception:
        return None


class ArenaAdapter(Adapter):
    name = "arena"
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
        self.config = {"mode": "ffa", "bots": 5, "difficulty": "normal", "map": None,
                       "primary": "rifle", "max_steps": 0, "connect_timeout": 30.0,
                       "memory_guard": True, **(config or {})}
        # Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
        self._fix = enabled_groups(config)
        if self.config["memory_guard"]:
            # Brief rule: never start below 4 GB free; wait while under 6 GB.
            for _ in range(30):
                gb = _free_gb()
                if gb is None or gb >= 6.0:
                    break
                time.sleep(60)
            gb = _free_gb()
            if gb is not None and gb < 4.0:
                raise RuntimeError(f"memory guard: only {gb:.1f} GB free, refusing to start")
        # Rollout 2026-11-08 (bug injection): ``src_root`` names a private game tree used in
        # place of the adapter's working copy, ``ufa_bugs`` is the armed cause list delivered
        # as the environment variable UFA_BUGS (read once at module load by the guard), and
        # ``bugs_obs`` turns on the hook's observation-only additions for the bug oracles.
        # With none of these keys the launch is exactly as before.
        work = Path(self.config["src_root"]) if self.config.get("src_root") else apply_work.apply()
        port = find_free_port(*PORT_BLOCK)
        self._procs = ProcessGroup(label=self.name)
        argv = [NODE, str(HOOK), "--work", str(work), "--port", str(port), "--idle-timeout", "60"]
        if self.config.get("bugs_obs"):
            argv += ["--bugs-obs", "1"]
        elif fix_on(self._fix, "items"):
            # items fix: the health pack list exists only on the hook's own observation only
            # bugs-obs path (extra.ufa_x.items). No hook edit; _fix_items strips the other
            # bugs-obs additions again, so only extra.items is new.
            argv += ["--bugs-obs", "1"]
        env = None
        if self.config.get("ufa_bugs") is not None:
            env = {"UFA_BUGS": ",".join(str(x) for x in self.config["ufa_bugs"])}
        proc = self._procs.start(argv, cwd=str(HOOK.parent), log_path=self.config.get("log_path"),
                                 **({"env": env} if env is not None else {}))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=30.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        game_cfg = {k: self.config[k] for k in ("mode", "bots", "difficulty", "map", "primary")
                    if self.config.get(k) is not None}
        self._steps = 0
        self._last = self._call({"cmd": "reset", "seed": int(seed), "config": game_cfg})
        if self.config.get("bugs_obs"):
            self._last = self._bugs_obs(self._last)
        elif self._fix:
            self._last = self._apply_fixes(self._last)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.reset(self)
            _c14.post_obs(self, self._last)
        return self._last

    @staticmethod
    def _bugs_obs(obs: dict[str, Any]) -> dict[str, Any]:
        """Rollout 2026-11-08, only with config ``bugs_obs``: the contract 1.3 keys the bug
        oracles read. The bare score number becomes the 1.3 shape (old value kept as
        ``extra.score_points``), ``reload_active`` is the shipped isReloading, and
        ``items`` lists the health packs from the room's own pickup state."""
        ex = obs["extra"]
        ex["score_points"] = ex.get("score")
        ex["score"] = {"self": ex.get("score"), "kills": ex.get("kills"), "teams": None}
        ex["reload_active"] = bool(ex.get("reloading"))
        ex["items"] = list((ex.get("ufa_x") or {}).get("items") or [])
        return obs

    def _apply_fixes(self, obs: dict[str, Any]) -> dict[str, Any]:
        """Adapter fixes of 2026-11-14 when ``bugs_obs`` is off (with ``bugs_obs`` on the
        old path already publishes both keys). ``items``: the health packs from the room's own
        pickup state (``extra.ufa_x.items``, sent because the items fix starts the hook with
        ``--bugs-obs 1``), every other bugs-obs addition removed again. ``events``:
        ``extra.reload_active`` from the shipped isReloading the hook always sends
        (``extra.reloading``), and ``source`` "self" on the agent's own pickup event, which the
        hook leaves null on its default path (the coach's pickup rule needs it)."""
        ex = obs["extra"]
        if fix_on(self._fix, "items"):
            ux = ex.pop("ufa_x", None) or {}
            ex["items"] = list(ux.get("items") or [])
            for e in obs.get("events") or []:
                d = e.get("detail")
                if e.get("type") == "hit" and isinstance(d, dict):
                    d.pop("hp_before", None)
                    d.pop("hp_after", None)
                elif e.get("type") == "pickup":
                    e["source"] = None
                    if isinstance(d, dict):
                        d.pop("item_id", None)
        if fix_on(self._fix, "events"):
            ex["reload_active"] = bool(ex.get("reloading"))
            for e in obs.get("events") or []:
                if e.get("type") == "pickup" and e.get("target") == "self" and e.get("source") is None:
                    e["source"] = "self"
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        obs = self._call({"cmd": "step", "action": action.to_dict()})
        if self.config.get("bugs_obs"):
            obs = self._bugs_obs(obs)
        elif self._fix:
            obs = self._apply_fixes(obs)
        self._steps += 1
        cap = int(self.config.get("max_steps") or 0)
        if cap and self._steps >= cap and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self, obs)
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
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        fixed = {} if self.config.get("bugs_obs") else {
            **({"extra.items": "authoritative"} if fix_on(self._fix, "items") else {}),
            **({"extra.reload_active": "authoritative"} if fix_on(self._fix, "events") else {})}
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative",
                 **({"extra.score": "authoritative", "extra.reload_active": "authoritative",
                     "extra.items": "authoritative"} if self.config.get("bugs_obs") else {}),
                 **fixed},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=1.65, aspect=16 / 9, look=True, target_height=0.99,
            notes=("Game's own server Room + client localPlayer.js in one Node process, "
                   "virtual clock and seeded Math.random. `use` is unsupported: it only acts "
                   "in battle royale (loot, vehicles), which this adapter does not run. "
                   "Sprint and aim-down-sights are game inputs outside the contract and stay off. "
                   "Reserve ammo is infinite by design (ammo_reserve null). fov_deg is the "
                   "shipped default vertical FOV 80 (settings.fov)."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=30.0)
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(f"arena hook error: {reply['error']}")
        if self.config.get("debug_validate") and msg.get("cmd") in ("reset", "step"):
            probs = validate_obs(reply)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return reply

    # ------------------------------------------------------------------ screenshot
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """First-person frame rendered by the game's own three.js map and player
        models in headless Edge (see hook/render_view.mjs)."""
        if self._ch is None or not RENDER.exists():
            return False
        try:
            view = self._call({"cmd": "view"})
        except Exception:
            return False
        import json
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix="ufa-arena-"))
        vf = tmp / "view.json"
        vf.write_text(json.dumps(view), encoding="utf-8")
        port = find_free_port(PORT_BLOCK[0] + 10, PORT_BLOCK[1])
        group = ProcessGroup(label="arena-shot")
        try:
            log = tmp / "render.log"
            p = group.start([NODE, str(RENDER), "--work", str(apply_work.WORK), "--view", str(vf),
                             "--out", str(Path(path).resolve()), "--port", str(port)],
                            cwd=str(RENDER.parent), log_path=str(log))
            p.wait(timeout=180)
            return Path(path).exists() and p.returncode == 0
        except Exception:
            return False
        finally:
            group.close()


ADAPTER_CLASS = ArenaAdapter
