"""UFA adapter for seashore3D_chung (FreeBASIC plus OpenGL), tier T1.

A proxy of loadobj_chung.dll in a working copy patches the exe's import table
(hook/hook.c). A virtual clock makes one game frame exactly 1/30 s, whatever it
takes to compute, and the hook blocks at SwapBuffers for the next command. Four
frames are one control step, 133.33 ms on the game's own Timer. See ADAPTER.md.

The game's world is drawn around a camera fixed at the origin, so the hook reports
sandx and sandz (the camera's place on the sand, in the game's scroll units) and
the T-rex relative to the camera. Canonical X and Y are render X and minus render
Z, and render units are 0.32 scroll units.
"""
from __future__ import annotations

import math
import os
import struct
import tempfile
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, make_event, wrap_deg

from ufa.adapters.seashore3d_chung.hook import apply as hook_apply

PORTS = (41140, 41160)
FRAMES_PER_STEP = 4
FRAME_S = 1.0 / 30.0
FOV_DEG = 45.0            # gluPerspective in initgl, never changed
ASPECT = 960.0 / 540.0    # the render size the hook gives the game
K = 0.32                  # 0.4*0.8, scroll units to render units
WRAP_X = 2000.0           # drawgl3 wraps sandx at +/- 1000 scroll units
HP_SELF = 100.0           # the game has no player health, see ADAPTER.md
EYE_ABOVE_GROUND = 6.9    # -ladyy - 1.1 on flat sand, render units
VK_SPACE, VK_RETURN, VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 32, 13, 37, 38, 39, 40
WEAPONS = ("axe", "mace", "sword", "sword")
SND = ("slash", "impact", "dinosaur", "foot", "thunder", "subwater", "seagull", "rain")


class Seashore3dChungAdapter(Adapter):
    name = "seashore3d_chung"
    tier = "T1"
    engine = "custom-freebasic-opengl"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self.config: dict[str, Any] = {}
        self._game: Path | None = None
        self._last: dict[str, Any] | None = None
        self._tick = 0

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"connect_timeout": 240.0, "log_path": None, **(config or {})}
        self._game = hook_apply.apply()
        (self._game / "seashore3D_chung.ini").write_bytes(hook_apply.canonical_ini())
        port = find_free_port(*PORTS)
        self._procs = ProcessGroup(label=self.name)
        env = {"UFA_HOOK_PORT": str(port), "UFA_HOOK_LOG": str(self._game.parent / "hook.log")}
        proc = self._procs.start([str(self._game / "seashore3D_chung.exe")], cwd=self._game, env=env,
                                 log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=240.0, alive=lambda: proc.poll() is None)
        # The first reply comes when the game has loaded, about 30 s after start.
        self._ch.request({"cmd": "state"}, timeout=float(self.config["connect_timeout"]))

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._ch.request({"cmd": "reset", "seed": int(seed) & 0x7FFFFFFF}, timeout=60.0)
        self._tick = 0
        self._f0 = raw["frame"]
        self._t0 = raw["timer"]  # the game's own Timer
        self._wx = 0.0           # unwrapped scroll x offset
        self._prev = raw
        self._ppos = None
        self._last = self._canon(raw, [make_event("round_start", tick=0)])
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        held: list[int] = []
        press: list[int] = []
        if action.move == 1:
            held.append(VK_UP)
        elif action.move == 2:
            held.append(VK_DOWN)
        if action.turn in (1, 3):
            held.append(VK_LEFT)
        elif action.turn in (2, 4):
            held.append(VK_RIGHT)
        if action.fire:
            held.append(VK_SPACE)
        if action.next_weapon:
            press.append(VK_RETURN)
        self._ch.send({"cmd": "step", "held": held, "press": press, "frames": FRAMES_PER_STEP})
        raw = self._ch.request({"cmd": "state"}, timeout=60.0)
        self._tick += 1
        events = self._events(raw)
        self._last = self._canon(raw, events)
        self._prev = raw
        return self._last, events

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

    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "fire", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "absent", "self.hp": "absent",
                 "self.weapon": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "derived",
                 "events": "derived"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=0.0, aspect=ASPECT, turn_deg={"slow": 9.2, "fast": 9.2},
            notes="Hidden window, virtual clock, in-process reset. The fast turn is the game's "
                  "one turn rate. The player has no health and nothing attacks it. See ADAPTER.md.")

    # ------------------------------------------------------------------ conversion
    def _canon(self, r: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        q = self._prev
        if r["sx"] - q["sx"] < -WRAP_X / 2:
            self._wx += WRAP_X
        elif r["sx"] - q["sx"] > WRAP_X / 2:
            self._wx -= WRAP_X
        cam_x = (r["sx"] + self._wx) * K
        cam_z = (r["sz"] - 600.0) * K
        pos = [cam_x, -cam_z, r["mzh"]]
        vel = None
        if self._ppos is not None and r is not q:
            dt = max(1, r["frame"] - q["frame"]) * FRAME_S
            vel = [(pos[i] - self._ppos[i]) / dt for i in range(3)]
        self._ppos = pos
        alive = r["vie"] >= 0.0
        actor = {"id": 1, "kind": "enemy_ai", "team": None,
                 "pos": [cam_x + r["rx"], -(cam_z + r["rz"]), r["foot"]],
                 "hp": max(0.0, r["vie"]), "alive": alive, "hostile": True, "los": bool(r["los"])}
        return {
            "tick": self._tick,
            "game_time_s": round(r["timer"] - self._t0, 4),
            "self": {"pos": pos, "yaw_deg": wrap_deg(90.0 + r["o1"]), "pitch_deg": 0.0, "vel": vel,
                     "hp": HP_SELF, "hp_max": None, "armor": None,
                     "weapon": WEAPONS[r["weap"] & 3], "ammo_mag": None, "ammo_reserve": None,
                     "alive": True, "crouched": None, "fov_deg": FOV_DEG},
            "actors": [actor], "events": events,
            "episode": {"done": False, "reason": None},
            "extra": {"frame": r["frame"], "los_source": "depth" if r["vis"] >= 0 else "terrain",
                      "los_points": r["vpts"], "los_terrain": bool(r["tlos"]), "scroll": [r["sx"], r["sz"]], "dino_dist": r["dist"],
                      "dino_bearing_deg": r["do1"], "hits_on_corpse": r["corpse"],
                      "dialogs": r["dlg"]},
        }

    def _events(self, r: dict[str, Any]) -> list[dict[str, Any]]:
        q, t, ev = self._prev, self._tick, []
        for _ in range(r["swings"] - q["swings"]):
            ev.append(make_event("weapon_fired", tick=t, source="self",
                                 detail=WEAPONS[r["weap"] & 3]))
        dh = r["hits"] - q["hits"]
        if dh > 0:
            amount = (r["dmg"] - q["dmg"]) / dh
            for _ in range(dh):
                ev.append(make_event("hit", tick=t, source="self", target=1))
                ev.append(make_event("damage_dealt", tick=t, source="self", target=1, amount=amount))
        for _ in range(r["kills"] - q["kills"]):
            ev.append(make_event("kill", tick=t, source="self", target=1))
        for _ in range(r["resp"] - q["resp"]):
            ev.append(make_event("respawn", tick=t, source="world", target=1,
                                 detail="the T-rex back at full health after the body moved far from it"))
        return ev

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None:
            return False
        fd, tmp = tempfile.mkstemp(suffix=".ppm")
        os.close(fd)
        self._ch.send({"cmd": "shot", "path": tmp.replace("\\", "/")})
        self._ch.request({"cmd": "state"}, timeout=60.0)
        data = Path(tmp).read_bytes()
        os.unlink(tmp)
        hdr, _, px = data.partition(b"255\n")
        if not px:
            return False
        w, h = map(int, hdr.split()[1:3])
        raw = b"".join(b"\x00" + px[y * w * 3:(y + 1) * w * 3] for y in range(h))

        def chunk(t: bytes, d: bytes) -> bytes:
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

        Path(path).write_bytes(b"\x89PNG\r\n\x1a\n"
                               + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                               + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
        return True


ADAPTER_CLASS = Seashore3dChungAdapter
