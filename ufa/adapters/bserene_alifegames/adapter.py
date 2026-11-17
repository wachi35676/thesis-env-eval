"""UFA adapter for bSerene (alifegames), tier T1.

The game is rebuilt from its GPL source with a hook behind ``hook/apply.py`` (see ADAPTER.md).
The hook owns the main loop's keyboard, clock and message pump. One control step is eight
passes of the game's own RunGame loop at a virtual 60 Hz, so the game is in true lockstep.
The executable is a plain Win32 program that opens no window and uses no DirectX, so it runs
natively on Windows with no display at all.
"""
from __future__ import annotations

import math
import os
import struct
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.adapters.bserene_alifegames import c14 as _c14
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import STEP_S, Action, make_event

GAME_DIR = Path(r"D:\fps-slr\adapters\work\R63008\game")
EXE = GAME_DIR / "Game_ufa.exe"
PORT_BLOCK = (40240, 40259)
EYE_HEIGHT = 2.0              # the camera sits at y = 2 on flat ground (World::World)
FOV_V_DEG = 2.0 * math.degrees(math.atan(0.75))   # field 1.0 at 640 x 480: 90 deg wide, 73.74 high
SHOT_ENERGY = 7.0             # ENERGYNEEDFORSHOT
TURN_DEG = 0.15 * 2.0 * math.degrees(STEP_S)      # TURNRUNSPEED * runspeed (MINrs) per step
TARGET_HEIGHT = 0.62          # the game puts a monster hit at radius / 2 (HasCollidedWithMonster). Radius 0.84 to 1.76, mean 1.245, measured at step 6 of arena 1
# Adapter fixes 2026-11-14, group aim_target only (waits for SYNTHESIS question 8, item I3).
# The view never pitches and Projectile::HasCollidedWithMonster tests x and z only
# (src/Winmain.cpp line 24783), so the crosshair line at eye height is the only aim point a
# player has. With 0.62 the macro's pitch term atan(1.38 / d) exceeds its 3 degree trigger
# tolerance at every distance under 26.3 units, where it can never fire.
AIM_TARGET_HEIGHT = EYE_HEIGHT
# Handicap repair 2026-11-15 (student answer to plain question 2, option B), launch config key
# "aim_eye_level", OFF by default. The aim macro (ufa/aim.py) decides the trigger on
# hypot(yaw error, pitch error) from the eye to actor pos + target_height. This game has no
# pitch and its hit test is two dimensional (x and z only), so any height difference between
# the eye and the aim point is a pitch error the agent can never remove. A constant
# target_height cannot remove it everywhere, because the eye rises up to LEVHEIGHT 6 above
# the standing 2.0 while levitating (Player::Levitate, src/Winmain.cpp, LEVHEIGHT line 1373).
# With the key on, every enemy actor publishes the contract's optional per actor key
# aim_height = eye z minus the actor's pos z, so the aim point is level with the eye on every
# step and the trigger is decided by yaw alone, as the game's own hit test is. target_height
# in the capabilities is left alone, so the human-like layer's view test does not change.
AIM_EYE_LEVEL_KEY = "aim_eye_level"
_SWITCH_TRUE = {"1", "true", "on", "yes"}
_SWITCH_FALSE = {"0", "false", "off", "no", ""}


def parse_eye_level(config: Mapping[str, Any] | None) -> bool:
    """The aim_eye_level switch from a launch config. Absent means off (Rounds 0 and 1)."""
    v = (config or {}).get(AIM_EYE_LEVEL_KEY)
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    st = str(v).strip().lower()
    if st in _SWITCH_TRUE:
        return True
    if st in _SWITCH_FALSE:
        return False
    raise ValueError(f"{AIM_EYE_LEVEL_KEY}: expected a boolean switch, got {v!r}")


class BsereneAdapter(Adapter):
    name = "bserene_alifegames"
    tier = "T1"
    engine = "custom C++ (Direct3D Retained Mode replaced by a null layer)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._prev_pos: list[float] | None = None
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census
        self._eye_level = False                    # handicap repair 2026-11-15, off = Rounds 0 and 1

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self._eye_level = parse_eye_level(config)
        self.config = {"arena": 1, "difficulty": 100, "max_steps": 0, "port_block": PORT_BLOCK,
                       "connect_timeout": 20.0, **(config or {})}
        if not EXE.exists():
            raise FileNotFoundError(f"{EXE} is missing, run ufa/adapters/{self.name}/hook/apply.py")
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        # Bug injection (rollout 2026-11-08), both keys absent by default so the default run is
        # unchanged. ufa_bugs is the armed cause list, delivered as UFA_BUGS (comma separated) and
        # read once by the guarded build. exe_path runs a private bug build's Game_ufa.exe
        # (ufa/adapters/bserene_alifegames/bugs/build_tree.sh) from the same game folder.
        env = {"UFA_PORT": str(port)}
        bugs = self.config.get("ufa_bugs")
        if isinstance(bugs, (list, tuple)):
            bugs = ",".join(str(b) for b in bugs)
        if bugs:
            env["UFA_BUGS"] = str(bugs)
        exe = Path(self.config["exe_path"]) if self.config.get("exe_path") else EXE
        if not exe.exists():
            raise FileNotFoundError(f"{exe} is missing")
        proc = self._procs.start([str(exe)], cwd=GAME_DIR, env=env,
                                 log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=30.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed) & 0x7FFFFFFF,
                          "arena": int(self.config["arena"]),
                          "difficulty": int(self.config["difficulty"]),
                          "max_steps": int(self.config["max_steps"])})
        self._prev_pos = None
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        msg: dict[str, Any] = {"cmd": "step"}
        d = action.to_dict()
        look = d.pop("look", None)
        d.pop("aim", None)
        msg.update(d)
        if look is not None:
            # contract 1.1: the hook turns this into a yaw rate over the step's eight ticks.
            # The view never pitches, so dpitch is dropped. turn and pitch are 0 with a look.
            msg["turn"] = 0
            msg["pitch"] = 0
            msg["look_dyaw"] = float(look[0])
        raw = self._call(msg)
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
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

    def capabilities(self) -> dict[str, Any]:
        th = AIM_TARGET_HEIGHT if fix_on(self._fix, "aim_target") else TARGET_HEIGHT
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "fire", "jump", "use"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.hp": "authoritative",
                 "self.armor": "authoritative", "self.fov_deg": "authoritative",
                 "self.ammo_mag": "derived", "self.vel": "derived",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=640 / 480,
            turn_deg={"slow": round(TURN_DEG, 3), "fast": round(TURN_DEG, 3)},
            look=True, target_height=th,
            notes="Rebuilt from source with a null retained-mode layer. The view never pitches. "
                  "jump is F7 levitation. use drops a bomb crystal (F6) when one is carried, otherwise converts energy to health (F4). The weapon reloads by itself in 1 s. "
                  "Turn is capped at the shipped 0.3 rad/s. look is applied as a yaw rate over the step's "
                  "eight ticks under the same cap, so a look above 2.292 deg per step is realised as 2.292. "
                  "dpitch is ignored. game_time_s is the game's own g_playTime.")
        if self._eye_level:
            caps[AIM_EYE_LEVEL_KEY] = {
                "on": True, "version": "bserene-aim-eye-level-2026-11-15",
                "basis": "no pitch and a two dimensional hit test (Projectile::HasCollidedWithMonster, "
                         "x and z only), so enemy actors publish aim_height = eye z - pos z"}
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=60.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, r: dict[str, Any]) -> dict[str, Any]:
        """Game axes are x and z on the ground, y up, angle from +x towards +z, radians.
        Seen from above that is counter-clockwise, so canonical (x, y, z) = (x, z, y)."""
        pos = [float(r["x"]), float(r["z"]), float(r["y"]) - EYE_HEIGHT]
        vel = None
        if self._prev_pos is not None:
            vel = [round((a - b) / STEP_S, 4) for a, b in zip(pos, self._prev_pos)]
        self._prev_pos = pos
        yaw = float(r["yaw"])
        if yaw <= -180.0:
            yaw += 360.0
        actors = []
        for a in r["actors"]:
            selene = a["n"] == 0
            actors.append({"id": "selene" if selene else f"monster{a['n']}",
                           "kind": "npc" if selene else "enemy_ai",
                           "team": "player" if selene else "monsters",
                           "pos": [float(a["x"]), float(a["z"]), float(a["y"]) - (EYE_HEIGHT if selene else 0.0)],
                           "hp": float(a["hp"]), "alive": bool(a["a"]),
                           "hostile": not selene, "los": bool(a["los"])})
        events = []
        for e in r["events"]:
            events.append(make_event(e["type"], int(e["tick"]), e["source"] or None,
                                     e["target"] or None, e["amount"], e["detail"] or None))
        if self._eye_level:
            eye_z = pos[2] + EYE_HEIGHT          # what ufa/aim.py AimMacro.eye() computes here
            for a in actors:
                if a["hostile"]:
                    a["aim_height"] = eye_z - a["pos"][2]
        reason = r["reason"] or None
        return {
            "tick": int(r["tick"]), "game_time_s": float(r["game_time_s"]),
            "self": {"pos": pos, "yaw_deg": yaw, "pitch_deg": 0.0, "vel": vel,
                     "hp": float(r["hp"]), "hp_max": None, "armor": float(r["armor"]),
                     "weapon": "projectile", "ammo_mag": int(float(r["energy"]) // SHOT_ENERGY),
                     "ammo_reserve": None, "alive": not r["dead"], "crouched": None,
                     "fov_deg": FOV_V_DEG},
            "actors": actors, "events": events,
            "episode": {"done": bool(r["done"]), "reason": reason},
            "extra": {"energy": float(r["energy"]), "reload_s": float(r["reload"]),
                      "crystals": int(r["crystals"]), "credits": int(r["credits"]),
                      "invis_time_s": float(r["invis_s"]), "invisible": bool(r["invisible"]),
                      "levitating": bool(r["levitating"]), "falling": bool(r["falling"]),
                      "score": int(r["score"]), "monsters_live": int(r["live"]),
                      "monsters_dead": int(r["deadm"]), "monsters_at_start": int(r["mstart"]),
                      "arena_half_extent": float(r["extent"]), "render_radius": float(r["rr"]),
                      "arena": int(r["arena"]), "difficulty": int(r["difficulty"]),
                      "eye_height_now": EYE_HEIGHT},
        }

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The agent's first-person view, drawn from the live scene graph by the hook."""
        if self._ch is None:
            return False
        ppm = GAME_DIR / "ufa_shot.ppm"
        self._call({"cmd": "shot", "path": str(ppm)})
        data = ppm.read_bytes()
        parts = data.split(b"\n", 3)
        w, h = (int(x) for x in parts[1].split())
        px = parts[3]
        raw = b"".join(b"\x00" + px[y * w * 3:(y + 1) * w * 3] for y in range(h))

        def chunk(t: bytes, d: bytes) -> bytes:
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

        Path(path).write_bytes(b"\x89PNG\r\n\x1a\n"
                               + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                               + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
        ppm.unlink(missing_ok=True)
        return True


ADAPTER_CLASS = BsereneAdapter
