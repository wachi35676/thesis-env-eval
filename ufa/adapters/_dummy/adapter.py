"""Reference adapter: the dummy FPS. COPY THIS FILE when you start a new game.

It shows the full pattern every T1 adapter follows:
  1. ``launch``  pick a port inside the game's own block, start the game process
                 through a ``ProcessGroup`` (so it is killed by PID), connect a
                 ``JsonLineChannel`` with a timeout, and wait for a playable state;
  2. ``reset``   ask the game for a new seeded episode, convert to canonical obs;
  3. ``step``    send one canonical action, receive the state after 133.3 ms of
                 GAME time, convert, return (obs, events);
  4. ``close``   polite "close" message, then ``ProcessGroup.close()``;
  5. ``capabilities`` built with ``make_capabilities``.

The dummy game already speaks the canonical contract, so ``_to_canonical`` is
nearly the identity here. In a real game it is where all the conversion lives
(units, axes, yaw convention, event mapping). ``config={"transport": "inproc"}``
runs the simulation inside this process instead (used by fast unit tests), and
``config={"target": True}`` adds a stationary hostile in view of the spawn.

Look support (contract 1.1): the dummy declares ``look=True`` and its game applies
``Action.look`` as a rate over the step's 8 ticks. A real adapter does the same in
its hook (see "Adding look support" in ufa/README.md).
"""
from __future__ import annotations

import math
import os
import struct
import sys
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, validate_obs

from ufa.adapters._dummy.game import ARENA, PILLARS, DummyGame

REPO_ROOT = Path(__file__).resolve().parents[3]

#: Each game owns a port block and a display number (see ufa/README.md). The dummy
#: uses the block reserved for tests.
PORT_BLOCK = (47000, 47100)


class DummyAdapter(Adapter):
    name = "_dummy"
    tier = "T1"
    engine = "python-dummy"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._game: DummyGame | None = None       # inproc transport only
        self._last: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"transport": "tcp", "bots": 3, "max_steps": 0, "target": False,
                       "port_block": PORT_BLOCK, "connect_timeout": 20.0, **(config or {})}
        bots, max_steps = int(self.config["bots"]), int(self.config["max_steps"])
        if self.config["transport"] == "inproc":
            self._game = DummyGame(n_bots=bots, max_steps=max_steps, target=bool(self.config["target"]))
            return
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        env = {"PYTHONPATH": str(REPO_ROOT) + os.pathsep + os.environ.get("PYTHONPATH", "")}
        proc = self._procs.start(
            [sys.executable, "-m", "ufa.adapters._dummy.game", "--port", str(port),
             "--bots", str(bots), "--max-steps", str(max_steps), "--idle-timeout", "60"]
            + (["--target"] if self.config["target"] else []),
            cwd=REPO_ROOT, env=env, log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=30.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed)})
        self._last = self._to_canonical(raw)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = self._call({"cmd": "step", "action": action.to_dict()})
        self._last = self._to_canonical(raw)
        return self._last, self._last["events"]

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
        self._game = None

    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.hp": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=1.6, aspect=16 / 9, look=True, target_height=1.2,
            notes="Pure-Python fake FPS; `use` is accepted but nothing in the world reacts to it. "
                  "look is applied as a rate over the step's 8 ticks.")

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._game is not None:
            if msg["cmd"] == "reset":
                return self._game.reset(msg["seed"])
            return self._game.step(Action.from_dict(msg["action"]))
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=30.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Convert the game's native state into the canonical obs.

        Real adapters do the work here: axis swap to z-up, yaw to counter-clockwise
        degrees from +x, units to metres, native events to the closed event list.
        The dummy already uses the canonical frame, so this only checks the schema
        in debug mode.
        """
        if self.config.get("debug_validate"):
            probs = validate_obs(raw)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return raw

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Top-down render of the last observation as a PNG (no display needed)."""
        if self._last is None:
            return False
        write_topdown_png(path, self._last)
        return True


# ---------------------------------------------------------------------- PNG

def _png(path: str | os.PathLike[str], w: int, h: int, px: bytearray) -> None:
    raw = b"".join(b"\x00" + bytes(px[y * w * 3:(y + 1) * w * 3]) for y in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def write_topdown_png(path: str | os.PathLike[str], obs: Mapping[str, Any], size: int = 320) -> None:
    """Draw pillars (grey), the player (green, with heading), bots (red), NPCs (blue)."""
    px = bytearray([24, 26, 30] * size * size)
    k = size / ARENA

    def dot(x: float, y: float, r: float, c: tuple[int, int, int]) -> None:
        cx, cy = x * k, (ARENA - y) * k
        for yy in range(max(0, int(cy - r)), min(size, int(cy + r) + 1)):
            for xx in range(max(0, int(cx - r)), min(size, int(cx + r) + 1)):
                if (xx - cx) ** 2 + (yy - cy) ** 2 <= r * r:
                    i = (yy * size + xx) * 3
                    px[i:i + 3] = bytes(c)

    for cx, cy, r in PILLARS:
        dot(cx, cy, r * k, (110, 110, 118))
    for a in obs.get("actors", []):
        if a["alive"]:
            dot(a["pos"][0], a["pos"][1], 5, (220, 60, 60) if a["hostile"] else (70, 130, 230))
    s = obs["self"]
    x, y = s["pos"][0], s["pos"][1]
    for t in range(1, 12):
        yr = math.radians(s["yaw_deg"])
        dot(x + math.cos(yr) * t * 0.2, y + math.sin(yr) * t * 0.2, 1.5, (240, 240, 120))
    dot(x, y, 6, (70, 210, 110) if s["alive"] else (90, 90, 90))
    _png(path, size, size, px)


#: The smoke harness picks this class (a module may also define helpers).
ADAPTER_CLASS = DummyAdapter
