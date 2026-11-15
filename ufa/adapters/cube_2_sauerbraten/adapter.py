"""UFA adapter for Cube 2: Sauerbraten (official release 2020_11_29 "Justice edition").

Tier T1. A C++ hook (``hook/ufa_hook.cpp``) is compiled into a WORKING COPY of the game
(``D:\\fps-slr\\adapters\\work\\N0306-S\\sauerbraten``) by ``hook/apply.sh``. The hook is
inert unless ``UFA_PORT`` is set; when set it replaces the shipped real-time main loop with
a lockstep loop on a virtual clock and serves one TCP connection (127.0.0.1:UFA_PORT inside
WSL, reachable from Windows through WSL localhost forwarding). Three record-only observer
lines in fpsgame (``damaged``, ``killed``, ``pickupeffects``) feed the event stream.

The client runs in WSL Ubuntu on Xvfb display :316 (offscreen, never on the desktop).
Opponents are the game's own bots (``fpsgame/ai.cpp``), added through the game's own bot
manager (``server::aiman::addai``) into a local free-for-all (mode 0) on ``complex``.

Frame conversion (Sauerbraten is left-handed seen from above, "Z-up LH quake style" in
rendergl.cpp: yaw 0 faces +y, yaw grows to the RIGHT, ``left`` strafes towards +x):
  canonical x = sauer x, canonical y = -sauer y, z = sauer z (up);
  canonical yaw = -90 - sauer yaw (wrapped); pitch has the same sign (positive up);
  ``self.pos`` and actor ``pos`` are the feet (sauer ``o`` is the eye, minus eyeheight 14).
  Units are Sauerbraten world units (player eye 14 units above the feet, about 8.3 per metre).
"""
from __future__ import annotations

import os
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, win_to_wsl_path)
from ufa.contract import PITCH_DEG, TURN_DEG, Action, make_event, wrap_deg
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps

UID = "N0306-S"
PORT_BLOCK = (40320, 40339)
XVFB_DISPLAY = 316
WORK_WSL = "/mnt/d/fps-slr/adapters/work/N0306-S/sauerbraten"
HOME_WSL = "/mnt/d/fps-slr/adapters/work/N0306-S/home"
BINARY = "./bin_unix/linux_64_client_ufa"

EYE_HEIGHT = 14.0         # fpsent eyeheight (shared/ents.h physent())
TARGET_HEIGHT = 7.5       # centre of the collision box feet..eye+aboveeye(1): (14+1)/2 above the feet
UNITS_PER_M = 8.33        # eye 14 + aboveeye 1 = 15 units ~ 1.8 m (approximate, no official scale)
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"
CS_ALIVE, CS_DEAD = 0, 1
AI_NONE = 0


def _memguard() -> None:
    r = subprocess.run(["powershell", "-NoProfile", "-File", MEMGUARD], timeout=660)
    if r.returncode != 0:
        raise RuntimeError("memory guard: memguard.ps1 refused, not starting the game")


class SauerbratenAdapter(Adapter):
    name = "cube_2_sauerbraten"
    tier = "T1"
    engine = "cube2"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "complex", "mode": 0, "bots": 3, "skill": 60,
                       "autorespawn": 0, "render_every": 0,
                       "width": 640, "height": 480, "connect_timeout": 90.0,
                       "max_steps": 0, "memory_guard": True,
                       # rollout 2026-11-08 private keys. Defaults are the adapter's own runtime and an
                       # empty private list, so a launch without them is unchanged.
                       "binary": BINARY, "home_dir": HOME_WSL, "ufa_bugs": [], "claim_items": False,
                       **(config or {})}
        self._fix = enabled_groups(config)
        if self.config["memory_guard"]:
            _memguard()
        self._procs = ProcessGroup(label=self.name)
        w, h = int(self.config["width"]), int(self.config["height"])
        self._xvfb = Xvfb(XVFB_DISPLAY, self._procs, width=w, height=h)
        _wait_display_free(XVFB_DISPLAY)    # rollout 2026-11-08: the last launch's Xvfb may still be exiting
        self._xvfb.start()
        port = find_free_port(*PORT_BLOCK)
        env = {**self._xvfb.env(), "UFA_PORT": str(port), "LIBGL_ALWAYS_SOFTWARE": "1",
               "SDL_AUDIODRIVER": "dummy"}
        bugs = _bugs_str(self.config.get("ufa_bugs"))
        if bugs:
            env["UFA_BUGS"] = bugs        # read once by the guarded game code; absent when nothing is set
        log = self.config.get("log_path")
        home = str(self.config["home_dir"])
        argv = [str(self.config["binary"]), f"-q{home}", "-glog.txt", f"-w{w}", f"-h{h}", "-t0"]
        proc = self._procs.start(["bash", "-c", f"mkdir -p {home} && exec \"$@\"", "x", *argv],
                                 cwd=WORK_WSL, env=env, wsl=True, log_path=log)
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=180.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        c = self.config
        raw = self._call(f"reset {int(seed)} {int(c['mode'])} {int(c['bots'])} {int(c['skill'])} {c['map']}",
                         180.0)
        self._steps = 0
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0,
                                           detail={"map": c["map"], "mode": c["mode"], "bots": c["bots"]}))
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        mv = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, 1), 4: (0, -1)}[action.move]
        if action.look is not None:
            # contract 1.1 look: turn and pitch are 0; the hook spreads it over the 8 frames
            dyaw = dpitch = 0.0
            lyaw, lpitch = -float(action.look[0]), float(action.look[1])
        else:
            dyaw = -TURN_DEG[action.turn]       # canonical left (+) is sauer yaw decreasing
            dpitch = PITCH_DEG[action.pitch]
            lyaw = lpitch = 0.0
        c = self.config
        raw = self._call(f"step {mv[0]} {mv[1]} {dyaw:.4f} {dpitch:.4f} {int(action.fire)} "
                         f"{int(action.jump)} {int(action.next_weapon)} {int(c['autorespawn'])} "
                         f"{int(c['render_every'])} {lyaw:.6f} {lpitch:.6f}")
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(c.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        self._last = obs
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._send_raw("quit")
                self._ch.recv(timeout=5.0)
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
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        w, h = int(self.config.get("width", 640)), int(self.config.get("height", 480))
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "absent",
                 "self.crouched": "absent", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative",
                 **({"extra.items": "authoritative"} if (self.config.get("claim_items")
                                                           or fix_on(self._fix, "items")) else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=w / h, look=True, target_height=TARGET_HEIGHT,
            notes=("Sauerbraten 2020_11_29 rebuilt from its own src/ in WSL with a lockstep C++ "
                   "hook (UFA_PORT). Opponents are the game's own bots in a local FFA. The game "
                   "has no crouch, reload or use; next_weapon calls the game's own nextweapon. "
                   "Damage, kill, death and pickup events come from record-only observers in "
                   "the game's own damaged()/killed()/pickupeffects() (server-attributed actor); "
                   "weapon_fired and respawn are derived per engine frame from lastaction and "
                   "state. fov_deg is the vertical fov derived from the horizontal fov (100) "
                   "and the aspect. ammo_mag is the selected gun's ammo (no magazines). "
                   "Sound is off in the hook (SDL_mixer channels run on the wall clock). Particles, "
                   "decals and lightning draw from a private random stream when armed, which took "
                   "the game from a divergence within about 10 to 100 steps to 2,500 identical "
                   "steps across processes. "
                   "Respawn is shipped: a fresh fire or jump press calls the game's own respawn() "
                   "(attackspawn, jumpspawn). autorespawn=1 is an opt-in diagnostic only (pass 3) "
                   "that calls respawn() every dead step without a press."))
        return mark_caps(caps, self._fix)

    # ------------------------------------------------------------------ internals
    def _call(self, line: str, timeout: float = 60.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._send_raw(line)
        reply = self._ch.recv(timeout=timeout)
        if not isinstance(reply, dict) or "error" in reply:
            raise RuntimeError(f"game error: {reply!r}")
        return reply

    def _send_raw(self, line: str) -> None:
        """The hook speaks text commands; JsonLineChannel.send would JSON-quote them."""
        assert self._ch is not None
        self._ch.sock.settimeout(30.0)
        self._ch.sock.sendall((line + "\n").encode())

    @staticmethod
    def _feet(o: list[float], eh: float) -> list[float]:
        return [float(o[0]), -float(o[1]), float(o[2]) - eh]

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        obs = self._to_canonical_census(raw)
        return apply_fixes(obs, self._fix) if self._fix else obs

    def _to_canonical_census(self, raw: dict[str, Any]) -> dict[str, Any]:
        p = raw["p"]
        alive = p["state"] == CS_ALIVE
        eh = float(p.get("eyeheight", EYE_HEIGHT))
        selfd = {
            "pos": self._feet(p["o"], eh),
            "yaw_deg": wrap_deg(-90.0 - p["yaw"]),
            "pitch_deg": max(-90.0, min(90.0, p["pitch"])),
            "vel": [p["vel"][0], -p["vel"][1], p["vel"][2]],
            "hp": float(p["health"]), "hp_max": float(p["maxhealth"]), "armor": float(p["armour"]),
            "weapon": str(p["gunname"]),
            "ammo_mag": int(p["ammo"]), "ammo_reserve": None,
            "alive": alive, "crouched": None, "fov_deg": float(raw["fovy"]),
        }
        actors = []
        for d in raw["others"]:
            dalive = d["state"] == CS_ALIVE
            actors.append({"id": int(d["cn"]), "kind": "bot" if d["ai"] != AI_NONE else "player",
                           "team": d["team"] or None,
                           "pos": self._feet(d["o"], float(d.get("eyeheight", EYE_HEIGHT))),
                           "hp": float(d["health"]), "alive": dalive,
                           "hostile": not bool(d["teammate"]),
                           "los": bool(d["los"]) if dalive else False,
                           "name": d["name"], "skill": d["skill"], "frags": d["frags"],
                           "armor": d["armour"], "state": d["state"],
                           "yaw_deg": wrap_deg(-90.0 - d["yaw"])})
        me = p["cn"]   # the agent is "self" in source and target (contract 1.1 replay counting)
        sid = lambda v: "self" if v is not None and v == me else v
        events = [make_event(e["type"], int(e["tick"]), sid(e.get("source")), sid(e.get("target")),
                             e.get("amount"), e.get("detail")) for e in raw.get("events", [])]
        done = bool(raw.get("intermission"))
        return {
            "tick": int(raw["tick"]), "game_time_s": raw["millis"] / 1000.0,
            "self": selfd, "actors": actors, "events": events,
            "episode": {"done": done, "reason": "intermission" if done else None},
            "extra": {"map": raw["map"], "mode": raw["mode"], "timeleft_ms": raw["timeleft_ms"],
                      "frags": p["frags"], "deaths": p["deaths"], "cn": p["cn"],
                      "ammo_all": p["ammo_all"], "armourtype": p["armourtype"],
                      "quad_ms": p["quad"], "totaldamage": p["totaldamage"],
                      "totalshots": p["totalshots"], "physstate": p["physstate"],
                      "eye_pos_sauer": p["o"], "yaw_sauer": p["yaw"], "fovx": raw["fovx"],
                      "eye_height_now": eh,
                      **({"items": [{"id": int(it["id"]), "kind": str(it["kind"]),
                                     "pos": [float(it["o"][0]), -float(it["o"][1]), float(it["o"][2])],
                                     "available": bool(it["sp"]), "respawn_s": None}
                                    for it in raw["items"]]} if "items" in raw else {}),
                      "units": "sauerbraten world units (pos = feet)"},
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


def _bugs_str(v: Any) -> str:
    """The set private list as UFA_BUGS (comma separated ids). Empty means nothing set."""
    if not v:
        return ""
    if isinstance(v, str):
        return v
    return ",".join(str(x) for x in v)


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


ADAPTER_CLASS = SauerbratenAdapter


# ------------------------------------------------------------------ adapter fixes 2026-11-14
# Off by default (ufa/adapter_fixes.py). Observation only, read from what the hook already sends.
#: The game's own item names (src/fpsgame/game.h itemstats[], the ``name`` column) as plain
#: words. The hook passes the short names through, and the coach's health words never match ``H``.
ITEM_PLAIN_KINDS = {"SG": "ammo_shotgun", "CG": "ammo_chaingun", "RL": "ammo_rocketlauncher",
                    "RI": "ammo_rifle", "GL": "ammo_grenadelauncher", "PI": "ammo_pistol",
                    "H": "health", "MH": "health_boost", "GA": "armour_green",
                    "YA": "armour_yellow", "Q": "quad_damage"}
MELEE_WEAPONS = ("fist",)   # the fist uses no ammunition but the game keeps ammo[GUN_FIST] = 1


def apply_fixes(obs: dict[str, Any], groups: frozenset[str] | set[str]) -> dict[str, Any]:
    """The census observation with the switched on fix groups applied (a new dict).

    items  : ``extra.items`` kinds become plain words, the game's short name kept as ``code``.
    events : a pickup's kind becomes the same plain word (short name kept as ``code``), and the
             fist reports a null magazine instead of the game's constant 1.
    """
    out = dict(obs)
    ex = dict(out.get("extra") or {})
    out["extra"] = ex
    if fix_on(groups, "items") and isinstance(ex.get("items"), list):
        ex["items"] = [({**r, "kind": ITEM_PLAIN_KINDS[r["kind"]], "code": r["kind"]}
                       if r.get("kind") in ITEM_PLAIN_KINDS else r) for r in ex["items"]]
    if fix_on(groups, "events"):
        evs = []
        for e in out.get("events") or []:
            d = e.get("detail")
            if e.get("type") == "pickup" and isinstance(d, dict) and d.get("kind") in ITEM_PLAIN_KINDS:
                e = {**e, "detail": {**d, "kind": ITEM_PLAIN_KINDS[d["kind"]], "code": d["kind"]}}
            evs.append(e)
        out["events"] = evs
        s = dict(out.get("self") or {})
        if s.get("weapon") in MELEE_WEAPONS:
            s["ammo_mag"] = None
        out["self"] = s
    return out


def _wait_display_free(display: int, timeout_s: float = 30.0) -> None:
    """Wait while this adapter's own display lock is held by an Xvfb that is still exiting
    (rollout 2026-11-08: back to back launches in one leg raced the previous close). A harness
    wait only. It never removes a lock and never kills a process; Xvfb.start still refuses a
    display that stays busy."""
    import time
    from ufa.base import run_wsl
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        # a lock whose Xvfb is gone (killed without cleanup) is stale: only this adapter uses this
        # display number, so its stale lock and socket are removed; a live Xvfb is never touched
        r = run_wsl(f"f=/tmp/.X{display}-lock; if [ -e $f ]; then p=$(tr -d ' ' < $f); "
                    f"if kill -0 $p 2>/dev/null; then echo busy; else rm -f $f /tmp/.X11-unix/X{display}; echo stale; fi; "
                    f"else echo free; fi", timeout=20)
        if "busy" not in str(r.stdout):
            return
        time.sleep(1.0)
