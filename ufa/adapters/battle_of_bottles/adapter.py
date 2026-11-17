"""UFA adapter for Battle of Bottles (R63380), Godot 3.4.4, tier T1.

The game runs as the official Linux X11 Godot 3.4.4 binary inside WSL Ubuntu on the
private virtual display :308 (Xvfb), from a WORKING COPY of the project at
``D:\\fps-slr\\adapters\\work\\R63380\\game`` made by ``hook/apply.py``. The only
change to that copy is one extra autoload, ``ufa_hook.gd``, which is inert unless
``UFA_PORT`` is set. The hook speaks newline-delimited JSON over TCP and steps the
game in lockstep (``--fixed-fps 60``, 8 physics ticks = 133.3 ms per control step).

Episode = the shipped zombie map (``Map3.tscn``) entered through the host path of
``Multiplayer.host_game`` (an ENet server on a port from this adapter's block instead
of the hardcoded 25575, no LAN broadcast). The opponents are the shipped PvE zombies,
spawned in waves by ``Map3.gd`` and pathfinding to the player.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, mark_caps
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl, win_to_wsl_path)
from ufa.contract import Action, make_event, validate_obs, wrap_deg

from ufa.adapters.battle_of_bottles import c14 as _c14

UID = "R63380"
PORT_BLOCK = (40160, 40180)          # TCP hook 40160..40169, UDP ENet 40170..40179
XVFB_DISPLAY = 308
WORK = Path(r"D:\fps-slr\adapters\work\R63380")
MIRROR = "/root/ufa-work/R63380"     # ext4 mirror of WORK/game and the Godot binary
GAME_DIR = f"{MIRROR}/game"
GODOT = f"{MIRROR}/Godot_v3.4.4-stable_x11.64"
HOOK_SRC = Path(__file__).resolve().parent / "hook" / "ufa_hook.gd"
TICK_HZ = 60
TICKS_PER_STEP = 8
TARGET_HEIGHT = -0.107242            # zombie body capsule centre relative to the node origin
EYE_HEIGHT = 1.06402                 # Rotation_Helper offset in Player.tscn
# Opt-in adapter fix switch (ufa/adapter_fixes.py). This game has no 2026-11-14 fix, so the
# census groups (items, scale, events, scale_estimate, aim_target) must leave it exactly as
# before: no stamp and no change. Only the group this adapter honours is kept, contract_1_4,
# which stamps the capabilities and turns on the contract 1.4 fields of c14.py (2026-11-17).
# An unknown group still raises.
_FIX_GROUPS = frozenset({"contract_1_4"})


def _free_gb() -> float:
    """Free physical memory on the Windows host, in GB."""
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                       capture_output=True, text=True, timeout=60)
    return float(r.stdout.strip()) / (1024 * 1024)


def _tree_manifest(tree: Path) -> dict[str, str]:
    """sha256 of every GDScript file and project.godot in a game copy (relative path -> hash)."""
    out = {}
    for f in sorted(tree.rglob("*.gd")) + [tree / "project.godot"]:
        if f.is_file() and ".import" not in f.parts:
            out[f.relative_to(tree).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()
    return out


def sync_build(tree: str | os.PathLike[str], mirror: str) -> dict[str, Any]:
    """Make the ext4 mirror ``mirror`` (a WSL directory) run the game copy ``tree`` (a Windows
    directory with the same layout as WORK/game, for example a patched or sabotage copy of the
    bug tools). The mirror starts as a copy of the hook-only mirror (assets and the import
    cache are identical), then every GDScript file and project.godot is copied from ``tree``.
    Returns the manifest; refuses when any mirrored file differs from ``tree`` afterwards."""
    tree = Path(tree)
    man = _tree_manifest(tree)
    digest = hashlib.sha256(json.dumps(man, sort_keys=True).encode()).hexdigest()
    tw = win_to_wsl_path(tree)
    r = run_wsl(f"cat {mirror}/.ufa_tree_sha 2>/dev/null", timeout=30)
    if r.stdout.strip() != digest:
        files = " ".join(f"'{k}'" for k in man)
        script = (f"set -e; mkdir -p {mirror}/xdg; "
                  f"[ -d {mirror}/game ] || cp -a {GAME_DIR} {mirror}/game; "
                  f"[ -x {mirror}/Godot_v3.4.4-stable_x11.64 ] || cp {GODOT} {mirror}/; "
                  f"cd {tw} && cp --parents {files} {mirror}/game/ && echo {digest} > {mirror}/.ufa_tree_sha")
        r = run_wsl(script, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"sync_build failed: {r.stderr[-800:]}")
    files = " ".join(f"'{k}'" for k in man)
    r = run_wsl(f"cd {mirror}/game && sha256sum {files}", timeout=120)
    got = {ln.split(None, 1)[1].strip().lstrip("*"): ln.split(None, 1)[0] for ln in r.stdout.splitlines() if ln.strip()}
    bad = sorted(k for k, v in man.items() if got.get(k) != v)
    if bad:
        raise RuntimeError(f"mirror {mirror} differs from {tree} in {bad[:5]}")
    return {"tree": str(tree), "mirror": mirror, "files": len(man), "digest": digest}


def _g2c(v: list[float]) -> list[float]:
    """Godot (x, y-up, z) -> canonical z-up right-handed (x, -z, y)."""
    return [float(v[0]), float(-v[2]), float(v[1])]


class BattleOfBottlesAdapter(Adapter):
    name = "battle_of_bottles"
    tier = "T1"
    engine = "godot3.4.4"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self.armed: list[str] = []
        self.build_info: dict[str, Any] | None = None
        self._fix: frozenset[str] = frozenset()   # adapter fixes, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config) & _FIX_GROUPS   # see _FIX_GROUPS, first so a bad name stops here
        self.config = {"max_steps": 0, "connect_timeout": 120.0, "render": False, "ufa_bugs": [],
                       "resolution": "960x540", "display": XVFB_DISPLAY,
                       "log_path": str(WORK / "game.log"), **(config or {})}
        # memory guard: wait (up to 10 min) for the 4 GB available that the pilot brief and
        # ufa.bugs.runner require; the adapter phase used 6 GB, which on the shared machine
        # made most bug-tool launches wait 5 to 10 minutes (changed 2026-11-05, bug tools pass)
        for _ in range(10):
            if _free_gb() >= 4.0:
                break
            time.sleep(60)
        if _free_gb() < 4.0:
            raise RuntimeError("memory guard: less than 4 GB free, not starting the game")
        if _c14.on(self):          # fix group contract_1_4 (off by default): private copy, own mirror, c14 hook
            _c14.prepare(self, WORK / "game")
        # Build selection for the bug tools (ufa/bugs): config "tree" names a game copy on D:
        # (hook-only, patched or sabotage) and "mirror" its own ext4 mirror; without them the
        # adapter runs the hook-only working copy WORK/game from MIRROR, as before.
        mirror = str(self.config.get("mirror") or MIRROR)
        game_dir, godot = f"{mirror}/game", f"{mirror}/Godot_v3.4.4-stable_x11.64"
        self.build_info = None
        if self.config.get("tree"):
            if mirror == MIRROR:
                raise RuntimeError("a build tree needs its own mirror (config 'mirror')")
            self.build_info = sync_build(self.config["tree"], mirror)
        hook_wsl = win_to_wsl_path(HOOK_SRC)
        r = run_wsl(f"test -x {godot} && cmp -s {hook_wsl} {game_dir}/ufa_hook.gd && echo ok",
                    timeout=30)
        if "ok" not in r.stdout:
            raise RuntimeError("mirror missing or hook out of date: run hook/apply.py apply")
        # The single guard of the bug tools: the armed cause ids reach the game as the
        # environment variable UFA_BUGS (read once at start by the guarded copy's Global
        # autoload). An empty list leaves every guarded branch on the shipped path.
        bugs = self.config.get("ufa_bugs") or []
        if isinstance(bugs, str):
            bugs = [b for b in bugs.split(",") if b]
        self.armed = [str(b) for b in bugs]
        # The block is split in two disjoint halves so that two processes of this adapter
        # (for example pilot training and the bug tools) can never pick the same port, even
        # in the window between the free-port probe and Godot's own bind: the default half
        # is TCP 40160..40164 and UDP 40170..40174; config port_half "high" (the bug tools)
        # uses TCP 40165..40169 and UDP 40175..40179.
        off = 5 if str(self.config.get("port_half", "low")) == "high" else 0
        tcp_port = find_free_port(PORT_BLOCK[0] + off, PORT_BLOCK[0] + off + 5)
        udp_port = find_free_port(PORT_BLOCK[0] + 10 + off, PORT_BLOCK[0] + 15 + off, kind="udp")
        self._procs = ProcessGroup(label=self.name)
        w, h = (int(v) for v in str(self.config["resolution"]).split("x"))
        xvfb = Xvfb(int(self.config["display"]), self._procs, width=w, height=h)
        xvfb.start()
        env = {**xvfb.env(), "UFA_PORT": str(tcp_port), "UFA_ENET_PORT": str(udp_port),
               "UFA_RENDER": "1" if self.config["render"] else "0", "UFA_NOSHARD": "0" if self.config.get("shards_collide", True) else "1",
               "XDG_DATA_HOME": f"{mirror}/xdg", "GODOT_SILENCE_ROOT_WARNING": "1",
               "LIBGL_ALWAYS_SOFTWARE": "1", "UFA_BUGS": ",".join(self.armed)}
        argv = [godot, "--path", game_dir,
                "--fixed-fps", str(TICK_HZ), "--disable-vsync", "--audio-driver", "Dummy",
                "--resolution", str(self.config["resolution"])]
        lp = self.config.get("log_path")
        if lp:
            Path(lp).write_bytes(b"")
        proc = self._procs.start(argv, wsl=True, env=env, log_path=lp)
        self._ch = JsonLineChannel.connect("127.0.0.1", tcp_port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed)}, timeout=120.0)
        self._steps = 0
        self._last = self._to_canonical(raw)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = self._call({"cmd": "step", "action": action.to_dict()})
        self._steps += 1
        self._last = self._to_canonical(raw)
        return self._last, self._last["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "close"})
            except Exception:
                pass
            time.sleep(0.5)
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "reload", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.alive": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived",
                 "extra.reload_active": "authoritative", "extra.phase": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=16 / 9,
            look=True, target_height=TARGET_HEIGHT,
            notes=("Godot 3.4.4 Linux build under Xvfb :308, lockstep --fixed-fps 60, "
                   "8 ticks per step, rendering disabled except for screenshots. Zombie "
                   "map (shipped PvE waves). No crouch or use in the game; ammo reserve is "
                   "unlimited (null). Events derived per physics tick from authoritative "
                   "counters (ammo, health, dead flag, zombie health)."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps, self) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=timeout)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw["tick"])
        fx, fy, fz = raw["fwd"]
        yaw = wrap_deg(math.degrees(math.atan2(-fz, fx)))
        pitch = math.degrees(math.asin(max(-1.0, min(1.0, fy))))
        alive = not bool(raw["dead"])
        actors = [{"id": f"z{z['id']}", "kind": "enemy_ai", "team": "zombies",
                   "pos": _g2c(z["pos"]), "hp": float(z["hp"]), "alive": float(z["hp"]) > 0,
                   "hostile": True, "los": bool(z["los"])} for z in raw["zombies"]]
        events = [make_event(e["type"], int(e["tick"]), e.get("source"), e.get("target"),
                             e.get("amount"), e.get("detail")) for e in raw["events"]]
        max_steps = int(self.config.get("max_steps") or 0)
        done = bool(max_steps and self._steps >= max_steps)
        obs = {
            "tick": tick, "game_time_s": float(raw.get("gt", tick / TICK_HZ)),
            "self": {"pos": _g2c(raw["pos"]), "yaw_deg": yaw, "pitch_deg": pitch,
                     "vel": _g2c(raw["vel"]), "hp": float(raw["hp"]),
                     "hp_max": float(raw["hp_max"]), "armor": None,
                     "weapon": str(raw["weapon"]), "ammo_mag": int(raw["ammo"]),
                     "ammo_reserve": None, "alive": alive, "crouched": None,
                     "fov_deg": float(raw["fov"])},
            "actors": actors, "events": events,
            "episode": {"done": done, "reason": "max_steps" if done else None},
            "extra": {"map": "zombie_map", "wave": raw.get("wave"),
                      "zombies_queued": raw.get("queued"), "kills": raw.get("kills"),
                      "deaths": raw.get("deaths"), "shots": raw.get("shots"),
                      "reloading": raw.get("reloading"), "zooming": raw.get("zooming"),
                      "spectating": raw.get("spectating"), "on_floor": raw.get("on_floor"),
                      "mag_max": raw.get("mag_max"), "eye": _g2c(raw["eye"]),
                      "phys_frame": raw.get("phys_frame"),
                      "eye_height_now": raw.get("eye_h"),
                      "fire_needs_release": bool(raw.get("fire_needs_release")),
                      # contract 1.3: Player.reloading, and Map3.current_wave as the game keeps it
                      # (the number of the NEXT wave to start; the game names no phase)
                      "reload_active": bool(raw.get("reloading")),
                      "phase": {"name": None, "index": (int(raw["wave"]) if raw.get("wave") is not None else None)},
                      # bug tools pass: whether each listed zombie's Zombie.target is this
                      # player (the hook has always sent it; observation only)
                      "zombie_target_self": {f"z{z['id']}": bool(z.get("target_self")) for z in raw["zombies"]}},
        }
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own viewport (the agent's first-person camera), saved by the hook."""
        if self._ch is None:
            return False
        out = Path(path).resolve()
        reply = self._call({"cmd": "shot", "path": win_to_wsl_path(out)}, timeout=60.0)
        return bool(reply.get("shot")) and out.exists()


ADAPTER_CLASS = BattleOfBottlesAdapter
