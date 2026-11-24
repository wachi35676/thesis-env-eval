"""UFA adapter for Inexor (fork of Cube 2: Sauerbraten), source commit 2304251b.

Tier T1. Inexor has no in-process local server, so a game is two programs: the client and
``inexor-core-server``, talking the game's own ENet protocol over loopback. ``hook/apply.sh`` builds
both from a copy of the game's source in WSL, without CEF and without the gRPC tree (see ADAPTER.md),
and adds three hook files (``hook/ufa_hook.cpp``, ``ufa_server_hook.cpp``, ``ufa_enet_time.cpp``).
The hooks are inert unless their environment variables are set. Armed, the client owns a virtual
clock and steps the server one engine frame at a time. The adapter talks only to the client hook.

Opponents are the game's own bots (``fpsgame/ai.cpp``) added through the server's own
``aiman::addai``. They run inside the client process, as they do in the shipped game.

Frame conversion (same as Sauerbraten): canonical x = game x, canonical y = -game y, z up,
canonical yaw = -90 - game yaw (wrapped), pitch has the same sign, ``pos`` is the feet.
"""
from __future__ import annotations

import os
import struct
import subprocess
import time
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, win_to_wsl_path)
from ufa.contract import PITCH_DEG, TURN_DEG, Action, make_event, wrap_deg
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa import items_claim_r20261124 as _items   # erratum 2026-11-24, H417 option C
from ufa.base import run_wsl   # erratum 2026-11-24, H417: hashes the client binary inside WSL at launch

UID = "R01045"
PORT_BLOCK = (40600, 40619)
XVFB_DISPLAY = 330
RUN_WSL = "/root/ufa_build/R01045/run"

EYE_HEIGHT = 14.0         # fpsent eyeheight (shared/ents.hpp physent())
TARGET_HEIGHT = 7.5       # collision box feet to eye+aboveeye (14+1), centre above the feet
UNITS_PER_M = 8.33        # eye 14 + aboveeye 1 = 15 units ~ 1.8 m (approximate, no official scale)
CS_ALIVE = 0
AI_NONE = 0


def _free_gb() -> float:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                           capture_output=True, text=True, timeout=30)
        return int(r.stdout.strip()) / 1024 / 1024
    except Exception:
        return 99.0


class InexorAdapter(Adapter):
    name = "inexor"
    tier = "T1"
    engine = "cube2"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._game: ProcessGroup | None = None
        self._steps = 0
        self._warm = False
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "star", "mode": 1, "bots": 3, "skill": 60,
                       "autorespawn": 1, "render_every": 0,
                       "width": 640, "height": 480, "connect_timeout": 120.0,
                       "max_steps": 0, "memory_guard": True, "no_aslr": True,
                       # rollout 2026-11-08 bug keys. Defaults are the adapter's own runtime and an
                       # empty cause list, so a launch without them is unchanged.
                       "bin_dir": ".", "ufa_bugs": [], "claim_items": False,
                       **(config or {})}
        self._fix = enabled_groups(config)
        # erratum 2026-11-24 (H417 option C): the items group claims extra.items only on a build that
        # sends it. Decided once here from the binary the config names (ufa/items_claim_r20261124.py)
        # (the client writes the state reply, so its binary names the build)
        self._items_build = _items.decide(self.name, self.config, self._fix,
                                          f"{self.config.get('bin_dir') or '.'}/inexor-core-client", RUN_WSL, run_wsl)
        if self.config["memory_guard"]:
            for _ in range(10):
                if _free_gb() >= 6.0:
                    break
                time.sleep(60)
            if _free_gb() < 4.0:
                raise RuntimeError("memory guard: less than 4 GB free, not starting the game")
        self._procs = ProcessGroup(label=self.name)
        w, h = int(self.config["width"]), int(self.config["height"])
        self._xvfb = Xvfb(XVFB_DISPLAY, self._procs, width=w, height=h)
        _wait_display_free(XVFB_DISPLAY)    # rollout 2026-11-08: the last launch's Xvfb may still be exiting
        self._xvfb.start()
        self._start_game()

    def _start_game(self) -> None:
        """Start the server and the client. Separate from the display, which outlives them."""
        assert self._xvfb is not None
        self._game = ProcessGroup(label=self.name + "-game")
        self._warm = False
        port = find_free_port(*PORT_BLOCK)
        srv_port = find_free_port(port + 1, PORT_BLOCK[1])
        enet_port = find_free_port(srv_port + 1, PORT_BLOCK[1] - 3)  # ENet: +1 info, +2 LAN info
        log = self.config.get("log_path")
        slog = str(log) + ".server" if log else None
        ports = {"UFA_SERVER_PORT": str(srv_port), "UFA_ENET_PORT": str(enet_port)}
        bugs = _bugs_str(self.config.get("ufa_bugs"))
        if bugs:
            ports["UFA_BUGS"] = bugs      # read once by the guarded code of both programs; absent when nothing is armed
        bd = str(self.config.get("bin_dir") or ".")
        pre = ["setarch", "x86_64", "-R"] if self.config["no_aslr"] else []
        self._game.start([*pre, f"{bd}/inexor-core-server"], cwd=RUN_WSL, env=ports, wsl=True, log_path=slog)
        env = {**self._xvfb.env(), **ports, "UFA_PORT": str(port), "LIBGL_ALWAYS_SOFTWARE": "1",
               "SDL_AUDIODRIVER": "dummy"}
        proc = self._game.start([*pre, f"{bd}/inexor-core-client"], cwd=RUN_WSL, env=env, wsl=True, log_path=log)
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=180.0, alive=lambda: proc.poll() is None)

    def _stop_game(self) -> None:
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
        if self._game is not None:
            try:
                self._game.close()
            except Exception:
                pass
            self._game = None

    def reset(self, seed: int) -> dict[str, Any]:
        c = self.config
        line = f"reset {int(seed)} {int(c['mode'])} {int(c['bots'])} {int(c['skill'])} {c['map']}"
        if not self._warm:      # the first load of a process differs from every later one (ADAPTER.md 4)
            self._call(line, 240.0)
            self._warm = True
        raw = self._call(line, 240.0)
        self._steps = 0
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0,
                                           detail={"map": c["map"], "mode": c["mode"], "bots": c["bots"]}))
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        mv = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 3: (0, 1), 4: (0, -1)}[action.move]
        # Both the continuous look and the discrete turn and pitch verbs go through the hook's
        # spread path, one eighth before each of the step's 8 engine frames (R10, pass 3). The
        # hook's one-frame dyaw/dpitch arguments are always sent as 0.
        dyaw = dpitch = 0.0
        if action.look is not None:
            lyaw, lpitch = -float(action.look[0]), float(action.look[1])
        else:
            lyaw = -float(TURN_DEG[action.turn])     # canonical left (+) is game yaw decreasing
            lpitch = float(PITCH_DEG[action.pitch])
        c = self.config
        raw = self._call(f"step {mv[0]} {mv[1]} {dyaw:.4f} {dpitch:.4f} {int(action.fire)} "
                         f"{int(action.jump)} {int(action.next_weapon)} {int(c['autorespawn'])} "
                         f"{int(c['render_every'])} {lyaw:.6f} {lpitch:.6f}")
        self._steps += 1
        obs = self._to_canonical(raw)
        ms = int(c.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        return obs, obs["events"]

    def close(self) -> None:
        self._stop_game()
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
            notes=("Inexor source commit 2304251b rebuilt in WSL without CEF and gRPC, with the game's "
                   "own media-essential data. Client and dedicated server run in lockstep on a virtual "
                   "clock, ENet included. Opponents are the game's own bots in free for all. The game "
                   "has no crouch, reload or use. Damage, kill and death events come from record-only "
                   "observers on the server's N_DAMAGE and N_DIED messages; pickup from pickupeffects; "
                   "weapon_fired and respawn are derived per engine frame. Same seed and actions reproduce "
                   "exactly with render_every 0, also across a relaunch. See ADAPTER.md section 4."))
        caps = _items.drop(caps, getattr(self, "_items_build", None))   # erratum 2026-11-24, H417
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
                      "server_game_ms": raw["server_gamemillis"], "rng_probe": raw.get("rng"), "sync_misses": raw.get("sync_misses"), "eye_height_now": eh,
                      **({"items": [{"id": int(it["id"]), "kind": str(it["kind"]),
                                     "pos": [float(it["o"][0]), -float(it["o"][1]), float(it["o"][2])],
                                     "available": bool(it["sp"]), "respawn_s": None}
                                    for it in raw["items"]]} if "items" in raw else {}),
                      "frags": p["frags"], "deaths": p["deaths"], "cn": p["cn"],
                      "ammo_all": p["ammo_all"], "armourtype": p["armourtype"],
                      "quad_ms": p["quad"], "totaldamage": p["totaldamage"],
                      "totalshots": p["totalshots"], "physstate": p["physstate"],
                      "eye_pos_game": p["o"], "yaw_game": p["yaw"], "fovx": raw["fovx"],
                      "units": "cube world units (pos = feet)"},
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


ADAPTER_CLASS = InexorAdapter


# ------------------------------------------------------------------ adapter fixes 2026-11-14
# Off by default (ufa/adapter_fixes.py). Observation only, read from what the hook already sends.
#: The game's own item names (src/inexor/fpsgame/guns.hpp itemstats[], the ``name`` column) as plain
#: words. The hook passes the short names through, and the coach's health words never match ``H``.
ITEM_PLAIN_KINDS = {"SG": "ammo_shotgun", "CG": "ammo_chaingun", "RL": "ammo_rocketlauncher",
                    "RI": "ammo_rifle", "GL": "ammo_grenadelauncher", "PI": "ammo_pistol",
                    "H": "health", "MH": "health_boost", "GA": "armour_green",
                    "YA": "armour_yellow", "Q": "quad_damage",
                    "BO": "ammo_bomb", "BR": "bomb_radius", "BD": "bomb_delay"}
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


def _bugs_str(v: Any) -> str:
    """The armed cause list as UFA_BUGS (comma separated ids). Empty means nothing armed."""
    if not v:
        return ""
    if isinstance(v, str):
        return v
    return ",".join(str(x) for x in v)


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
