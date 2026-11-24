"""UFA adapter for Cube (Wouter van Oortmerssen's Cube engine, release 2005_08_29).

Tier T1. A C++ hook (``hook/ufa_hook.cpp``) is compiled into a WORKING COPY of the game
(``D:\\fps-slr\\adapters\\work\\R61859``) by ``hook/apply.sh``. The hook is inert unless
``UFA_PORT`` is set; when set it replaces the shipped real-time main loop with a lockstep
loop on a virtual clock and serves one TCP connection (127.0.0.1:UFA_PORT inside WSL,
reachable from Windows through WSL localhost forwarding).

The client runs in WSL Ubuntu on Xvfb display :315 (offscreen, never on the desktop).
Opponents are the game's own single-player monsters (``monster.cpp``) in DMSP mode
(gamemode -1, a deathmatch map with monster invasion waves); Cube ships no DM bots.

Frame conversion (Cube is left-handed seen from above: facing +x, "left" is -y):
  canonical x = cube x, canonical y = -cube y, z = cube z (up);
  canonical yaw = 90 - cube yaw (wrapped); pitch has the same sign (positive up);
  ``self.pos`` is the feet (cube eye minus eyeheight 3.2), units are Cube units
  (1 cube = one world grid square; the player is 3.9 units tall, about 2.2 units per metre).
"""
from __future__ import annotations

import math
import os
import struct
import subprocess
import time
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl, win_to_wsl_path)
from ufa.contract import PITCH_DEG, TURN_DEG, Action, make_event, wrap_deg
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa import items_claim_r20261124 as _items   # erratum 2026-11-24, H417 option C
from ufa.adapters.cube import c14 as _c14

UID = "R61859"
PORT_BLOCK = (40300, 40319)
XVFB_DISPLAY = 315
WORK_WSL = "/mnt/d/fps-slr/adapters/work/R61859/cube"
BINARY = "./bin_unix/cube_client_ufa"
HOOK_DIR = Path(__file__).resolve().parent / "hook"

EYE_HEIGHT = 3.2          # dynent eyeheight for the player (clientgame.cpp newdynent)
DEAD_EYE_HEIGHT = 0.2     # rendergl.cpp transplayer: camera at eyeheight-0.2 below the eye when dead
# contract 1.1 aim point: a monster hit box spans feet to feet + 3.9*bscale/10
# (eyeheight 2.0 + aboveeye 1.9, scaled, monster.cpp basicmonster; weapon.cpp intersect).
# 1.95 is the centre for bscale 10 (ogre, goblin) and lies inside every type's box (bscale 9 to 24).
TARGET_HEIGHT = 1.95
UNITS_PER_M = 2.17       # player height 3.9 units ~ 1.8 m (approximate, no official scale)
GUNS = ["fist", "shotgun", "chaingun", "rocketlauncher", "rifle",
        "fireball", "iceball", "slimeball", "bite"]
CS_ALIVE, CS_DEAD = 0, 1


def _free_gb() -> float:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                           capture_output=True, text=True, timeout=30)
        return int(r.stdout.strip()) / 1024 / 1024
    except Exception:
        return 99.0


class CubeAdapter(Adapter):
    name = "cube"
    tier = "T1"
    engine = "cube-2005"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._raw: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "metl3", "mode": -1, "skill": 3, "render_every": 8,
                       "width": 640, "height": 480, "connect_timeout": 60.0,
                       "max_steps": 0, "memory_guard": True,
                       # rollout 2026-11-08 bug keys. Defaults are the adapter's own runtime and an
                       # empty cause list, so a launch without them is unchanged.
                       "binary": BINARY, "ufa_bugs": [], "claim_items": False,
                       **(config or {})}
        self._fix = enabled_groups(config)
        # erratum 2026-11-24 (H417 option C): the items group claims extra.items only on a build that
        # sends it. Decided once here from the binary the config names (ufa/items_claim_r20261124.py)
        self._items_build = _items.decide(self.name, self.config, self._fix, self.config["binary"], WORK_WSL)
        if self.config["memory_guard"]:
            for _ in range(10):
                gb = _free_gb()
                if gb >= 6.0:
                    break
                time.sleep(60)
            if _free_gb() < 4.0:
                raise RuntimeError("memory guard: less than 4 GB free, not starting the game")
        self._procs = ProcessGroup(label=self.name)
        w, h = int(self.config["width"]), int(self.config["height"])
        self._xvfb = Xvfb(XVFB_DISPLAY, self._procs, width=w, height=h)
        _wait_display_free(XVFB_DISPLAY)
        self._xvfb.start()
        port = find_free_port(*PORT_BLOCK)
        env = {**self._xvfb.env(), "UFA_PORT": str(port), "LIBGL_ALWAYS_SOFTWARE": "1"}
        bugs = _bugs_str(self.config.get("ufa_bugs"))
        if bugs:
            env["UFA_BUGS"] = bugs        # read once by the guarded game code; absent when nothing is armed
        log = self.config.get("log_path")
        proc = self._procs.start([str(self.config["binary"]), "-t", f"-w{w}", f"-h{h}"], cwd=WORK_WSL, env=env,
                                 wsl=True, log_path=log)
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=120.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        c = self.config
        raw = self._call(f"reset {int(seed)} {int(c['mode'])} {int(c['skill'])} {c['map']}", 120.0)
        self._steps = 0
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, detail={"map": c["map"], "mode": c["mode"]}))
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        mv = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, 1), 4: (0, -1)}[action.move]
        if action.look is not None:
            # contract 1.1: continuous look, applied by the hook as a rate over the 8 frames
            dyaw_cube, dpitch, look = -float(action.look[0]), float(action.look[1]), 1
        else:
            dyaw_cube = -TURN_DEG[action.turn]      # canonical left (+) is cube yaw decreasing
            dpitch, look = PITCH_DEG[action.pitch], 0
        raw = self._call(f"step {mv[0]} {mv[1]} {dyaw_cube:.4f} {dpitch:.4f} {int(action.fire)} "
                         f"{int(action.jump)} {int(action.next_weapon)} {int(self.config['render_every'])} "
                         f"{look}")
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        self._last = obs
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch_send_raw("quit")
                self._ch.recv(timeout=5.0)
            except Exception:
                pass
            try:
                self._ch.close()
            except Exception:
                pass
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        w, h = int(self.config.get("width", 640)), int(self.config.get("height", 480))
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "absent", "self.crouched": "absent",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived",
                 **({"extra.items": "authoritative"} if (self.config.get("claim_items")
                                                           or fix_on(self._fix, "items")) else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=w / h, look=True, target_height=TARGET_HEIGHT,
            notes=("Cube 2005_08_29 rebuilt 64-bit in WSL with a lockstep C++ hook (UFA_PORT). "
                   "Opponents are single-player monsters in DMSP mode. No crouch, reload or use "
                   "in the game; next_weapon calls the game's own weapon cycle. Damage events come "
                   "from a record of the attacker and victim in the game's own hit(); other events "
                   "are diffed per engine frame from authoritative state. fov_deg is Cube's own "
                   "vertical fov = fov*h/w (no aim down sights, so it never narrows). Eye height is 3.2 while alive, "
                   "0.2 when dead; no stances. look, and the discrete turn and pitch verbs, are applied "
                   "as a rate over the step's 8 engine frames (delta/8 per frame, no snap); "
                   "target_height 1.95 is the hit box centre of a bscale 10 monster above its feet."))
        caps = _items.drop(caps, getattr(self, "_items_build", None))   # erratum 2026-11-24, H417
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, line: str, timeout: float = 60.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch_send_raw(line)
        reply = self._ch.recv(timeout=timeout)
        if not isinstance(reply, dict) or "error" in reply:
            raise RuntimeError(f"game error: {reply!r}")
        self._raw = reply
        return reply

    def _ch_send_raw(self, line: str) -> None:
        """The hook speaks text commands; JsonLineChannel.send would JSON-quote them."""
        self._ch.sock.settimeout(30.0)
        self._ch.sock.sendall((line + "\n").encode())

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        obs = self._to_canonical_census(raw)
        return apply_fixes(obs, self._fix) if self._fix else obs

    def _to_canonical_census(self, raw: dict[str, Any]) -> dict[str, Any]:
        p = raw["p"]
        ox, oy, oz = p["o"]
        alive = p["state"] == CS_ALIVE
        gun = int(p["gun"])
        selfd = {
            "pos": [ox, -oy, oz - EYE_HEIGHT],
            "yaw_deg": wrap_deg(90.0 - p["yaw"]),
            "pitch_deg": max(-90.0, min(90.0, p["pitch"])),
            "vel": [p["vel"][0], -p["vel"][1], p["vel"][2]],
            "hp": float(p["health"]), "hp_max": 100.0, "armor": float(p["armour"]),
            "weapon": GUNS[gun] if 0 <= gun < len(GUNS) else str(gun),
            "ammo_mag": int(p["ammo"]), "ammo_reserve": None,
            "alive": alive, "crouched": None, "fov_deg": float(raw["fovy"]),
        }
        actors = []
        for m in raw["mon"]:
            mx, my, mz = m["o"]
            actors.append({"id": f"m{m['i']}", "kind": "enemy_ai", "team": "monsters",
                           "pos": [mx, -my, mz - float(m.get("eh", 0.0))], "hp": float(m["health"]),
                           "alive": m["state"] != CS_DEAD, "hostile": True,
                           "los": bool(m["los"]) if m["state"] != CS_DEAD else False,
                           "name": m["name"], "type": m["t"], "ai_state": m["ms"]})
        events = []
        for e in raw.get("events", []):
            # the hook names the agent "player"; the contract's agent id is "self"
            src = "self" if e.get("source") == "player" else e.get("source")
            tgt = "self" if e.get("target") == "player" else e.get("target")
            events.append(make_event(e["type"], int(e["tick"]), src, tgt,
                                     e.get("amount"), e.get("detail")))
        done = bool(raw.get("intermission"))
        return {
            "tick": int(raw["tick"]), "game_time_s": raw["millis"] / 1000.0,
            "self": selfd, "actors": actors, "events": events,
            "episode": {"done": done, "reason": "map_cleared" if done else None},
            "extra": {"map": raw["map"], "mode": raw["mode"], "numkilled": raw["numkilled"],
                      "monstertotal": raw["monstertotal"], "spawnremain": raw["spawnremain"],
                      "ammo_all": dict(zip(GUNS, p["ammo_all"])), "armourtype": p["armourtype"],
                      **({"items": [{"id": int(it["id"]), "kind": str(it["kind"]),
                                     "pos": [float(it["o"][0]), -float(it["o"][1]), float(it["o"][2])],
                                     "available": bool(it["sp"]), "respawn_s": None}
                                    for it in raw["items"]]} if "items" in raw else {}),
                      "frags": p["frags"], "onfloor": bool(p["onfloor"]),
                      "inwater": bool(p["inwater"]), "eye_pos_cube": p["o"],
                      # no stances in Cube: the engine's eyeheight while alive; a dead body's
                      # camera drops to 0.2 above the feet (rendergl.cpp transplayer)
                      "eye_height_now": float(p["eyeheight"]) if alive else DEAD_EYE_HEIGHT,
                      "yaw_cube": p["yaw"], "units": "cube_units (pos = feet; actors pos = feet)"},
        }

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Render the agent's own first-person view in the game and write it as PNG."""
        if self._ch is None:
            return False
        out = Path(path).resolve()
        ppm = out.with_suffix(".ppm")
        r = self._call(f"shot {win_to_wsl_path(ppm)}", 60.0)
        if not r.get("ok") or not ppm.exists():
            return False
        _ppm_to_png(ppm, out)
        ppm.unlink(missing_ok=True)
        return out.exists()


def _ppm_to_png(src: Path, dst: Path) -> None:
    data = src.read_bytes()
    parts = data.split(b"\n", 3)
    w, h = (int(x) for x in parts[1].split())
    px = parts[3]
    raw = b"".join(b"\x00" + px[y * w * 3:(y + 1) * w * 3] for y in range(h))

    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    dst.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


ADAPTER_CLASS = CubeAdapter


# ------------------------------------------------------------------ adapter fixes 2026-11-14
# Off by default (ufa/adapter_fixes.py). Observation only, read from what the hook already sends.
#: Cube's own item types (cube.h enum, I_SHELLS = 3 .. I_QUAD = 11), as plain words. The census
#: build names I_BOOST "boost", a health item (entities.cpp itemstats row S_ITEMHEALTH, +50 to
#: 200), which the coach's health words never match, so the items group calls it health_boost.
CUBE_ITEM_TYPES = {3: "shells", 4: "bullets", 5: "rockets", 6: "rounds", 7: "health",
                   8: "boost", 9: "greenarmour", 10: "yellowarmour", 11: "quad"}
CUBE_PLAIN_KINDS = {"boost": "health_boost"}
MELEE_WEAPONS = ("fist",)     # Cube's fist uses no ammunition but the game keeps ammo[GUN_FIST] = 1


def apply_fixes(obs: dict[str, Any], groups: frozenset[str] | set[str]) -> dict[str, Any]:
    """The census observation with the switched on fix groups applied (a new dict).

    items  : an item kind the coach cannot read gets a plain word, the hook's word kept as ``code``.
    events : a pickup without a kind gets one (item list row of the same entity, else the item
             type), ``self_damage`` also sets the contract word ``self``, and the fist reports a
             null magazine instead of the game's constant 1.
    """
    out = dict(obs)
    ex = dict(out.get("extra") or {})
    out["extra"] = ex
    if fix_on(groups, "items") and isinstance(ex.get("items"), list):
        ex["items"] = [({**r, "kind": CUBE_PLAIN_KINDS[r["kind"]], "code": r["kind"]}
                       if r.get("kind") in CUBE_PLAIN_KINDS else r) for r in ex["items"]]
    if fix_on(groups, "events"):
        kinds = {r.get("id"): r.get("kind") for r in (ex.get("items") or []) if isinstance(r, dict)}
        evs = []
        for e in out.get("events") or []:
            d = e.get("detail")
            if isinstance(d, dict):
                nd = dict(d)
                if e.get("type") == "pickup" and not nd.get("kind"):
                    k = kinds.get(nd.get("ent"))
                    if k is None and nd.get("item_type") in CUBE_ITEM_TYPES:
                        k = CUBE_ITEM_TYPES[nd["item_type"]]
                    if k is not None:
                        nd["kind"] = k
                if nd.get("self_damage") is True and "self" not in nd:
                    nd["self"] = True
                if nd != d:
                    e = {**e, "detail": nd}
            evs.append(e)
        out["events"] = evs
        s = dict(out.get("self") or {})
        if s.get("weapon") in MELEE_WEAPONS:
            s["ammo_mag"] = None
        out["self"] = s
    return out


def _bugs_str(v: Any) -> str:
    """The armed cause list as UFA_BUGS (comma separated ids). Empty means nothing armed."""
    if not v:
        return ""
    if isinstance(v, str):
        return v
    return ",".join(str(x) for x in v)


def _wait_display_free(display: int, timeout_s: float = 30.0) -> None:
    """Wait while this adapter's own display lock is held by an Xvfb that is still exiting
    (rollout 2026-11-08). A harness wait only. It never kills a process. A stale lock of this
    adapter's own display, whose process is dead, is removed."""
    import time
    from ufa.base import run_wsl
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        r = run_wsl(f"f=/tmp/.X{display}-lock; if [ -e $f ]; then p=$(tr -d ' ' < $f); "
                    f"if kill -0 $p 2>/dev/null; then echo busy; else rm -f $f /tmp/.X11-unix/X{display}; echo stale; fi; "
                    f"else echo free; fi", timeout=20)
        if "busy" not in str(r.stdout):
            return
        time.sleep(1.0)
