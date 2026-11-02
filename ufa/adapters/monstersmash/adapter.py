"""UFA adapter for MonsterSmash (uid R62549), a custom C++ OpenGL shooter.

Tier T1. The game's GPL source is built natively for Linux in WSL with its logic unchanged. A
thin Win32 shim (hook/shim, hook/ufa_hook.cpp) stands in for the platform: the game's own
MainLoop runs and its PeekMessage call is the lockstep point. See ADAPTER.md.
"""
from __future__ import annotations

import math
import struct
import subprocess
import time
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities,
                      run_wsl, win_to_wsl_path)
from ufa.contract import STEP_S, Action, make_event

PORT_BLOCK = (40740, 40760)
WORK = Path(r"D:\fps-slr\adapters\work\R62549")
HOOK = Path(__file__).resolve().parent / "hook"
EYE_HEIGHT = 50.0       # the player box is +-50 about the camera, so the eye is 50 above the feet
FOV_DEG = 70.0          # gluPerspective(70.0f, ...) in Init.cpp
HP_MAX = 100.0


def _pt(x: float, y: float, z: float) -> list[float]:
    """Game frame (y up, right-handed) to the contract frame (z up, right-handed)."""
    return [float(x), float(-z), float(y)]


class MonsterSmashAdapter(Adapter):
    name = "monstersmash"
    tier = "T1"
    engine = "custom C++ OpenGL"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._prev_pos: list[float] | None = None
        self._ms0 = 0
        self._last: dict[str, Any] | None = None
        self._actions: list[list[int]] = []
        self._step_timeout = 30.0
        self._mirror: str | None = None

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        cfg = dict(config or {})
        self._step_timeout = float(cfg.get("step_timeout", 30.0))
        d = win_to_wsl_path(WORK)
        r = run_wsl(f"test -x {d}/build/ms_headless && echo ok", timeout=30)
        if "ok" not in r.stdout:
            run_wsl(f"bash {win_to_wsl_path(HOOK)}/apply.sh", timeout=600, check=True)
        port = int(cfg.get("port") or find_free_port(*PORT_BLOCK))
        # /mnt/d is slow under load and each episode reloads the map and models, so run from an
        # ext4 mirror. Menu art and map textures are left out: the headless binary never decodes
        # them. close() removes the mirror.
        self._mirror = f"/tmp/ms_r62549_{port}"
        m = self._mirror
        run_wsl(f"rm -rf {m} && mkdir -p {m}/data && cp {d}/build/ms_headless {m}/ && "
                f"cp -r {d}/data/maps {d}/data/models {d}/data/MonsterSmash.ini {m}/data/",
                timeout=180, check=True)
        self._procs = ProcessGroup("monstersmash")
        pop = self._procs.start([f"{m}/ms_headless"], cwd=f"{m}/data", wsl=True,
                                env={"UFA_PORT": port},
                                log_path=str(WORK / "dev" / "game.log"))
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if pop.poll() is not None:
                raise RuntimeError(f"game exited early with {pop.returncode}, see dev/game.log")
            r = run_wsl(f"ss -ltn | grep -q 127.0.0.1:{port} && echo up", timeout=15)
            if "up" in r.stdout:
                break
            time.sleep(0.1)
        else:
            raise TimeoutError("game hook never listened")
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=20.0,
                                           alive=lambda: pop.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        # The game has no random number generator, so the seed cannot change anything.
        st = self._call({"cmd": "reset", "seed": int(seed)}, timeout=120.0)
        self._ms0 = int(st["ms"])
        self._prev_pos = None
        self._actions = []
        self._last = self._to_canonical(st)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = [int(action.move), int(action.turn), int(action.pitch), int(action.fire), int(action.jump)]
        self._actions.append(a)
        st = self._call({"cmd": "step", "a": a})
        obs = self._to_canonical(st)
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
            self._procs.close()
            self._procs = None
        if self._mirror is not None:
            try:
                run_wsl(f"rm -rf {self._mirror}", timeout=30)
            except Exception:
                pass
            self._mirror = None

    def capabilities(self) -> dict[str, Any]:
        auth = "authoritative"
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump"],
            obs={"self.pos": auth, "self.yaw_deg": auth, "self.pitch_deg": auth, "self.hp": auth,
                 "self.ammo_mag": auth, "self.fov_deg": auth, "actors": auth, "actors.los": auth,
                 "events": auth},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=4.0 / 3.0,
            notes="Native Linux build of the GPL source, logic unchanged, virtual clock at 60 game "
                  "frames per second, 8 frames per step. No crouch, reload, use or second weapon "
                  "exists. The game has no RNG. Sound (proprietary FMOD) is a no-op.")

    def screenshot(self, path: str | Path) -> bool:
        """Replay this episode in the render binary (real GL through OSMesa) and save its view."""
        run = WORK / "run"
        run.mkdir(exist_ok=True)
        rep = run / "replay.txt"
        acts = self._actions or [[0, 0, 0, 0, 0]]
        rep.write_text("".join(" ".join(map(str, a)) + "\n" for a in acts), encoding="ascii")
        ppm = run / "shot.ppm"
        ppm.unlink(missing_ok=True)
        d = win_to_wsl_path(WORK)
        r = run_wsl(f"cd {d}/data && UFA_REPLAY={d}/run/replay.txt UFA_SHOT={d}/run/shot.ppm "
                    f"timeout 280 {d}/build/ms_render", timeout=300)
        if r.returncode != 0 or not ppm.exists():
            return False
        _ppm_to_png(ppm, Path(path))
        return True

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=timeout or self._step_timeout)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, st: dict[str, Any]) -> dict[str, Any]:
        tick = int(st["tick"])
        cx, cy, cz = st["cam"]
        dx, dy, dz = st["dir"]
        pos = _pt(cx, cy - EYE_HEIGHT, cz)
        yaw = math.degrees(math.atan2(-dz, dx))
        pitch = math.degrees(math.atan2(dy, math.hypot(dx, dz)))
        if self._prev_pos is None:
            vel = [0.0, 0.0, 0.0]
        else:
            vel = [(a - b) / STEP_S for a, b in zip(pos, self._prev_pos)]
        self._prev_pos = pos
        alive = not st["dead"]
        actors = []
        for i, (x, y, z, hp, live, los, deaths) in enumerate(st["actors"]):
            actors.append({"id": f"monster_{i}", "kind": "enemy_ai", "team": "monsters",
                           "pos": _pt(x, y, z), "hp": float(hp), "alive": bool(live),
                           "hostile": True, "los": bool(los)})
        events = [make_event(t, tick, source=(s or None), target=(g or None), amount=float(a), detail=d)
                  for t, s, g, a, d in st["events"]]
        done = bool(st["dead"] or st["victory"])
        return {
            "tick": tick,
            "game_time_s": (int(st["ms"]) - self._ms0) / 1000.0,
            "self": {"pos": pos, "yaw_deg": yaw, "pitch_deg": pitch, "vel": vel,
                     "hp": float(st["hp"]), "hp_max": HP_MAX, "armor": None, "weapon": "rifle",
                     "ammo_mag": int(st["ammo"]), "ammo_reserve": None, "alive": alive,
                     "crouched": None, "fov_deg": FOV_DEG},
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": "death" if st["dead"] else "victory" if st["victory"] else None},
            "extra": {"map": "SmashArena", "frags": int(st["frags"]), "frags_to_win": 36,
                      "eye_height_now": EYE_HEIGHT, "on_ground": bool(st["ground"]),
                      "engine_clock_ms": int(st["ms"]), "engine_frames": int(st["frames"]),
                      "frame_interval_s": st["fi"], "vertical_speed_per_frame": st["vy"],
                      "shot_reach_units": st["shot_reach"], "weapon_busy": bool(st["weapon_busy"]),
                      "pickups_taken": dict(zip(("health1", "health2", "health3", "ammo1", "ammo2", "ammo3"),
                                                map(bool, st["pick"]))),
                      "monster_deaths": [a[6] for a in st["actors"]]},
        }


def _ppm_to_png(src: Path, dst: Path) -> None:
    data = src.read_bytes()
    parts = data.split(b"\n", 3)
    w, h = map(int, parts[1].split())
    px = parts[3]
    raw = b"".join(b"\0" + px[y * w * 3:(y + 1) * w * 3] for y in range(h))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    dst.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


ADAPTER_CLASS = MonsterSmashAdapter
