"""UFA adapter for skruzd 1.0 (Crystal Space + CEL, native Win32), tier T1.

A hook DLL inside a patched working copy of the game gives lockstep at
MainApp::PreProcessFrame, a virtual clock, key input through the game's own
iKeyboardDriver and state read through the game's own CEL calls. See ADAPTER.md.

The game has no reset of its own that clears its statics, so every episode is a new
process (about 1.3 s). The hook drives the menu itself, no click is ever posted.
"""
from __future__ import annotations

import math
import os
import struct
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, empty_obs, make_event

from ufa.adapters.skruzd.hook import apply as hook_apply

PORT_BLOCK = (41160, 41179)
WORK = Path(r"D:\fps-slr\adapters\work\R63117")

FRAMES_PER_STEP = 4          # 33, 33, 34 ms frames: 4 frames are 133 or 134 ms of game time
FRAME_MS = 100.0 / 3.0

# Crystal Space key codes: arrows from csKeyCode, letters are their own code
KEY_UP, KEY_DOWN, KEY_LEFT, KEY_RIGHT = 0x108000, 0x108001, 0x108002, 0x108003
KEY_SHOOT, KEY_JUMP = ord("s"), ord("d")

# The game turns at a fixed 1.75 rad/s. Holding the key for 3 of the 4 frames is the
# closest to the contract's slow turn. The contract's fast turn is out of reach.
TURN_FRAMES = {1: 3, 2: 3, 3: 4, 4: 4}
TURN_DEG = {"slow": 10.03, "fast": 13.37}

# pcdefaultcamera first person mode. The engine's focal length equals the frame height,
# so the vertical field of view is 2 atan(0.5). A projection check on a shipped frame
# agrees (ADAPTER.md section 3). Nothing in the game changes it.
FOV_V_DEG = 2.0 * math.degrees(math.atan(0.5))
ASPECT = 4.0 / 3.0
EYE_HEIGHT = 1.0
# An ant's collision box is 0.5 m tall from its position (bspawner.cpp InitCD, 0.25 + 0.25),
# and the hook's line of sight test already aims 0.25 m above the ant's feet.
TARGET_HEIGHT = 0.25
SETTLE_MAX_STEPS = 60


def _wrap(d: float) -> float:
    d = (d + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


def _pos(x: float, y: float, z: float) -> list[float]:
    """Crystal Space is y up and left handed. Seen from above x is east and z is north."""
    return [x, z, y]


def _who(raw: dict[str, Any]) -> int | None:
    """The ant that touched the body. An acid blob does not record who threw it."""
    return int(raw["hitid"]) if int(raw["hitid"]) > 0 else None


class SkruzdAdapter(Adapter):
    name = "skruzd"
    tier = "T1"
    engine = "Crystal Space / CEL"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._proc: Any = None
        self._fresh: int | None = None       # seed of a just launched, unused process
        self._raw: dict[str, Any] | None = None
        self._seed = 0
        self._tick = 0
        self._t0 = 0
        self._last: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"port_block": PORT_BLOCK, "connect_timeout": 90.0, **(config or {})}
        hook_apply.apply()
        self._start(seed)

    def _start(self, seed: int) -> None:
        self._stop()
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        (WORK / "hook.log").unlink(missing_ok=True)
        env = {"UFA_HOOK_PORT": str(port), "UFA_HOOK_SEED": str(int(seed)),
               "UFA_HOOK_LOG": str(WORK / "hook.log")}
        self._proc = self._procs.start([str(hook_apply.GAME / "skruzd.exe")], cwd=hook_apply.GAME,
                                       env=env, log_path=self.config.get("log_path"))
        proc = self._proc
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)
        self._fresh = int(seed)

    def _stop(self) -> None:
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
        self._proc = None

    def reset(self, seed: int) -> dict[str, Any]:
        if self._fresh != int(seed):
            self._start(seed)
        self._fresh = None
        self._seed = int(seed)
        raw = self._settle()
        self._tick, self._t0, self._raw = 0, int(raw["vc"]), None
        self._last = self._to_canonical(raw, prev=None)
        self._raw = raw
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        if self._raw is None or self._raw["over"]:      # the run ended, the body stays frozen
            if self._last is None:
                raise RuntimeError("reset first")
            self._tick += 1
            obs = dict(self._last, tick=self._tick, events=[])
            self._last = obs
            return obs, []
        held: list[int] = []
        if action.move == 1:
            held.append(KEY_UP)
        elif action.move == 2:
            held.append(KEY_DOWN)
        if action.fire:
            held.append(KEY_SHOOT)
        msg: dict[str, Any] = {"cmd": "step", "held": held,
                               "press": [KEY_JUMP] if action.jump else [],
                               "frames": FRAMES_PER_STEP, "turn": 0, "tf": 0}
        if action.look is not None:
            # contract 1.1: a rate spread over the step's 4 frames by the hook, each frame capped
            # at the game's own rotation speed. Positive dyaw turns left, which lowers the
            # engine's yrot. No pitch exists, so dpitch is dropped, as are turn and pitch.
            dyaw = float(action.look[0])
            if math.isfinite(dyaw) and dyaw != 0.0:
                msg["look"] = round(-math.radians(dyaw), 7)
        elif action.turn:
            msg["turn"] = KEY_LEFT if action.turn in (1, 3) else KEY_RIGHT
            msg["tf"] = TURN_FRAMES[action.turn]
        self._ch.send(msg)
        raw = self._state()
        self._tick += 1
        self._last = self._to_canonical(raw, prev=self._raw)
        self._raw = raw
        return self._last, self._last["events"]

    def close(self) -> None:
        self._stop()
        self._fresh = None

    def capabilities(self) -> dict[str, Any]:
        src = "authoritative"
        caps = make_capabilities(
            tier=self.tier, engine=self.engine, actions=["move", "turn", "fire", "jump"],
            obs={"self.pos": src, "self.yaw_deg": src, "self.pitch_deg": src, "self.vel": "derived",
                 "self.hp": src, "self.fov_deg": src, "actors": src, "actors.los": src,
                 "events": "derived"},
            speed="lockstep", determinism="expected", headless=False,
            units="m", units_per_m=1.0, fov_deg=True, los=True, eye_height=EYE_HEIGHT,
            aspect=ASPECT, turn_deg=TURN_DEG, look=True, target_height=TARGET_HEIGHT,
            notes="Native Win32 OpenGL game in a never shown window: needs a desktop session and a "
                  "GPU, takes no focus. Forward and back only, the game binds no strafe. Yaw only, "
                  "no pitch: the camera is level and the flame is a short range sphere. One shot per "
                  "key press, so a held fire action fires once. Each episode is a new process.")
        caps["fire_release"] = True     # the flame fires on key down only
        return caps

    # ------------------------------------------------------------------ internals
    def _settle(self) -> dict[str, Any]:
        """The body spawns in the air and falls about 54 m. The episode starts when it lands."""
        assert self._ch is not None
        raw = self._state()
        calm = 0
        for _ in range(SETTLE_MAX_STEPS):
            self._ch.send({"cmd": "step", "held": [], "press": [], "frames": FRAMES_PER_STEP,
                           "turn": 0, "tf": 0})
            nxt = self._state()
            calm = calm + 1 if abs(nxt["p"][1] - raw["p"][1]) < 1e-3 else 0
            raw = nxt
            if calm >= 2:
                break
        return raw

    def _state(self) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        return self._ch.request({"cmd": "state"}, timeout=60.0)

    def _to_canonical(self, raw: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, Any]:
        obs = empty_obs()
        tick = self._tick
        lives = int(raw["lives"])
        alive = lives >= 0
        x, y, z = raw["p"]
        yaw = _wrap(-90.0 - math.degrees(raw["yr"]))
        vel: list[float] | None = None
        if prev is not None:
            dt = max(1, int(raw["vc"]) - int(prev["vc"])) / 1000.0
            px, py, pz = prev["p"]
            vel = _pos((x - px) / dt, (y - py) / dt, (z - pz) / dt)
        obs["tick"] = tick
        # the engine's own iVirtualClock::GetCurrentTicks, the clock CEL timers and movement use
        obs["game_time_s"] = (int(raw["vc"]) - self._t0) / 1000.0
        obs["self"] = {"pos": _pos(x, y, z), "yaw_deg": yaw, "pitch_deg": 0.0, "vel": vel,
                       "hp": float(max(0, lives + 1)), "hp_max": 3.0, "armor": None,
                       "weapon": "flame", "ammo_mag": None, "ammo_reserve": None,
                       "alive": alive, "crouched": False, "fov_deg": FOV_V_DEG}
        actors = []
        for aid, ax, ay, az, vis, los in raw["a"]:
            actors.append({"id": int(aid), "kind": "enemy_ai", "team": "ants", "pos": _pos(ax, ay, az),
                           "hp": 1.0 if vis else 0.0, "alive": bool(vis), "hostile": True,
                           "los": bool(los) if vis else False})
        obs["actors"] = actors

        events: list[dict[str, Any]] = []
        cleared: list[int] = []
        if prev is None:
            events.append(make_event("round_start", tick, detail={"seed": self._seed, "map": "world"}))
        else:
            for _ in range(int(raw["shots"]) - int(prev["shots"])):
                events.append(make_event("weapon_fired", tick, source="self", detail="flame"))
            was = {a[0] for a in prev["a"] if a[4]}
            gone = [a[0] for a in raw["a"] if not a[4] and a[0] in was]
            kills = int(raw["score"]) - int(prev["score"])
            for i in range(kills):
                # the game counts a kill only in the flame's own branch
                tgt = gone[i] if i < len(gone) else None
                events.append(make_event("hit", tick, source="self", target=tgt, amount=1.0,
                                         detail="flame"))
                events.append(make_event("damage_dealt", tick, source="self", target=tgt, amount=1.0,
                                         detail="flame"))
                events.append(make_event("kill", tick, source="self", target=tgt, detail="flame"))
            # a lost life blasts everything within 10 m: the game's own effect, no kill credit
            cleared = gone[kills:]
            lost = int(prev["lives"]) - lives
            for _ in range(max(0, lost)):
                by = "acid" if raw["hitname"] == "shoot" else "contact"
                events.append(make_event("damage_taken", tick, source=_who(raw), target="self",
                                         amount=1.0, detail=by))
            if not alive and prev["lives"] >= 0:
                events.append(make_event("death", tick, source=_who(raw), target="self",
                                         detail="out of lives"))
                events.append(make_event("round_end", tick, detail={"kills": int(raw["score"])}))
        obs["events"] = events
        obs["episode"] = {"done": bool(raw["over"]), "reason": "death" if raw["over"] else None}
        obs["extra"] = {"map": "world", "kills": int(raw["score"]), "lives": lives,
                        "frame": int(raw["frame"]), "eye_height_now": EYE_HEIGHT,
                        "rotation_speed_rad_s": float(raw["rs"]),
                        "projectiles": sorted(_pos(s[1], s[2], s[3]) for s in raw["s"]),
                        "blast_cleared": cleared}
        return obs

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The game's own frame, read with glReadPixels just before the buffer swap."""
        if self._ch is None or self._raw is None:
            return False
        if self._raw["over"]:                  # a finished run has left the level
            self.reset(self._seed)
            for _ in range(45):
                self.step(Action.noop())
        ppm = WORK / "dev" / "last_shot.ppm"
        ppm.parent.mkdir(parents=True, exist_ok=True)
        ppm.unlink(missing_ok=True)
        self._ch.send({"cmd": "shot", "path": str(ppm).replace("\\", "/")})
        self._state()                          # returns after the swap of that frame
        if not ppm.exists():
            return False
        return ppm_to_png(ppm, path)


def ppm_to_png(ppm: str | os.PathLike[str], png: str | os.PathLike[str]) -> bool:
    d = Path(ppm).read_bytes()
    head = d.split(b"\n", 1)[0].split()
    w, h = int(head[1]), int(head[2])
    px = d[len(b" ".join(head)) + 1:]
    if len(px) < w * h * 3:
        return False
    raw = b"".join(b"\x00" + px[y * w * 3:(y + 1) * w * 3] for y in range(h))

    def chunk(t: bytes, c: bytes) -> bytes:
        return struct.pack(">I", len(c)) + t + c + struct.pack(">I", zlib.crc32(t + c) & 0xFFFFFFFF)

    Path(png).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                          + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    return True


ADAPTER_CLASS = SkruzdAdapter
