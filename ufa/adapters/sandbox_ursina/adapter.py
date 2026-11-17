"""UFA adapter for Sandbox (Ursina), mandaw2014/Sandbox, MIT.  Tier T1, in-process Python hook.

The game is pure Python on Ursina 6.1.2 and Panda3D. ``hook/driver.py`` runs the game's own
``main.py`` from memory inside the game's venv (offscreen window, fixed 1/60 s clock, no real
time) and speaks newline-delimited JSON over local TCP. This adapter starts it through a
``ProcessGroup`` (killed by PID), converts nothing beyond schema checks (the driver already
produces the canonical frame) and exposes the contract.

``hook/apply.py`` builds the working copy at ``D:/fps-slr/adapters/work/R26578/game`` from the
pristine download; no game file is edited.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, validate_obs
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.adapters.sandbox_ursina import c14 as _c14

HERE = Path(__file__).resolve().parent
WORK_ROOT = Path(r"D:\fps-slr\adapters\work\R26578")
WORK_GAME = WORK_ROOT / "game"
GAME_PY = WORK_ROOT / "venv" / "Scripts" / "python.exe"
MEMGUARD = Path(r"D:\fps-slr\adapters\memguard.ps1")

#: assigned block (assign/R26578.json); the driver listens on one port inside it
PORT_BLOCK = (41100, 41119)

#: Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
#: events. The hook labels every loss of player health an enemy bullet, because the caller
#: frame it inspects is always ursina's Entity.__setattr__ (ADAPTER.md section 9). The game
#: takes exactly 5 health for a fall off the map (player.py line 274, maps.py line 55) and an
#: enemy bullet takes Enemy.damage, 1 or 2 (enemy.py lines 18 and 78, guns.py line 262), one
#: setter call each. So a damage_taken of exactly 5 is the fall, read from the amount the hook
#: already sends, and a death in the same step as that fall is the fall's death.
FALL_DAMAGE = 5.0


class SandboxUrsinaAdapter(Adapter):
    name = "sandbox_ursina"
    tier = "T1"
    engine = "Ursina 6.1.2 (Python, Panda3D 1.10.16)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"port_block": PORT_BLOCK, "connect_timeout": 120.0, "size": "1280x720",
                       "memguard": True, "log_path": None, **(config or {})}
        self._fix = enabled_groups(config)
        if self.config["memguard"] and MEMGUARD.exists():
            rc = subprocess.run(["powershell", "-NoProfile", "-File", str(MEMGUARD)],
                                capture_output=True, text=True).returncode
            if rc != 0:
                raise RuntimeError("memory guard: not enough free memory to start the game")
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        env = None
        game_dir = WORK_GAME
        if self.config.get("game_dir"):
            # armed-set copy of the game tree (bugs/make_trees.py), rollout 2026-11-08. The default
            # working copy below is used, and left untouched, whenever no game_dir is given.
            game_dir = Path(str(self.config["game_dir"]))
            if not (game_dir / "main.py").exists():
                raise RuntimeError(f"game_dir {game_dir} has no main.py (run bugs/make_trees.py)")
            env = {"UFA_BUGS": ",".join(bugs)}
        elif bugs:
            raise RuntimeError("ufa_bugs needs an armed-set game tree (config key 'game_dir')")
        if game_dir == WORK_GAME and not (WORK_GAME / "main.py").exists():
            sys.path.insert(0, str(HERE / "hook"))
            import apply as _apply  # type: ignore
            _apply.apply()
        shutil.copy2(HERE / "hook" / "driver.py", game_dir / "ufa_driver.py")
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        argv = [str(GAME_PY), "-u", "ufa_driver.py", "--port", str(port), "--seed", str(int(seed)),
                "--size", str(self.config["size"])]
        if self.config.get("render"):
            argv.append("--render")
        proc = self._procs.start(argv, cwd=game_dir, env=env, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed)})
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = self._call({"cmd": "step", "action": action.to_dict()})
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self._last)
        return self._last, self._last["events"]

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
            actions=["move", "turn", "pitch", "fire", "jump", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative", "self.pitch_deg": "authoritative",
                 "self.vel": "derived", "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.fov_deg": "authoritative", "self.ammo_mag": "absent", "self.armor": "absent",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events.weapon_fired": "authoritative", "events.hit": "derived",
                 "events.damage_dealt": "derived", "events.kill": "derived",
                 "events.damage_taken": "derived", "events.death": "derived",
                 "events.round_start": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=2.0, aspect=16 / 9, look=True, target_height=-0.55,
            notes="Fixed 1/60 s clock, 8 ticks per control step, no wall-clock game logic. Game units "
                  "(about metres for the 1x1.3 player cube, scale unconfirmed). No ammo, armour, crouch, "
                  "reload or use in this game. Player bullets are hit-scan-like projectiles aimed by the "
                  "game's own mouse-hover logic, so hits land a few steps after the shot.")
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=120.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}\n{reply.get('trace', '')}")
        return reply

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        if self.config.get("debug_validate"):
            probs = validate_obs(raw)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        if fix_on(self._fix, "events"):
            relabel_fall_damage(raw.get("events") or [])
        return raw

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None:
            return False
        try:
            reply = self._call({"cmd": "screenshot", "path": str(Path(path).resolve())})
            return bool(reply.get("ok"))
        except Exception:
            return False


def relabel_fall_damage(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give a fall its own label, in place: source world, self_damage true, cause fall.

    Only events of this step are read. A damage_taken of exactly FALL_DAMAGE is the fall
    penalty (no enemy deals 5). A death in a step that holds such a fall is labelled the same.
    Every other event is left exactly as the hook sent it."""
    fell = False
    for e in events:
        if e.get("type") == "damage_taken" and e.get("amount") == FALL_DAMAGE:
            fell = True
            e["source"] = "world"
            d = e.get("detail")
            d = dict(d) if isinstance(d, dict) else {}
            d.update({"self_damage": True, "cause": "fall", "relabelled": "adapter_fixes"})
            e["detail"] = d
    if fell:
        for e in events:
            if e.get("type") == "death":
                e["source"] = "world"
                d = e.get("detail")
                d = dict(d) if isinstance(d, dict) else {}
                d.update({"self_damage": True, "relabelled": "adapter_fixes"})
                e["detail"] = d
    return events


ADAPTER_CLASS = SandboxUrsinaAdapter
