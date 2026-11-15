"""UFA adapter for irr chung (FreeBASIC plus Irrlicht), tier T1.

The game's wrapper DLL is replaced in a working copy by a proxy that forwards
every export and overrides a few (hook/hook.c). The proxy runs a virtual clock,
so one game frame is exactly 50 ms of game time however long it takes to compute,
and it blocks at IrrRunning for the next command. See ADAPTER.md.

An episode is a process: the game keeps no reset path a body can use, and its
save file sets the start state, so reset(seed) relaunches. Canonical axes are
X = game x, Y = game z, Z = game y (the game is y-up).
"""
from __future__ import annotations

import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, make_event

from ufa.adapters.irr_chung.hook import apply as hook_apply
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate

PORTS = (40640, 40660)
#: Three control steps take 8 game frames of 50 ms, which is exactly 400 ms.
FRAMES = (3, 3, 2)
FOV_DEG = 72.0            # Irrlicht's default camera, the game never changes it
HP_MAX = 200.0            # potions cap vie at 200
K_Z, K_S, K_J, K_X, K_SPACE, K_N4, K_N6, K_N8, K_N2 = 90, 83, 74, 88, 32, 100, 102, 104, 98
SND = ["shoot", "slash", "click", "impact2", "impact", "ouch", "aah", "boom", "ping", "ouch2"]
#: Fake device units: the hook reports a 0..16 axis, so 8 units are an axis value of 1.
JOY_FULL = 8
JOY_FAST = 24
#: Pass 1 used 21 here and called the axis asymmetric. It was not: a negative position
#: wrapped as an unsigned DWORD and set a garbage view angle. The hook now offsets the
#: axis range (JMIN 100), and the axis is symmetric: change per frame = round(LOOK_C * u).
JOY_FAST_LEFT = 24
#: Measured 2026-11-04 (dev/look_cal.json): one frame at axis unit u turns yaw by
#: -round(LOOK_C * u) deg and pitch by +round(LOOK_C * u) deg, exactly, for |u| <= 70.
#: LOOK_C = 3 * kfps / 8, kfps = 22 / 19.9996 at the hook's 50 ms frame. The game rounds
#: its yaw and pitch (o1, o2) to whole degrees every frame (the Mod at line 2167).
LOOK_C = 3.0 * (22.0 / (1000.0 / 50.001)) / 8.0
PITCH_LIMIT = 89.0        # lines 2169 to 2170
#: Torso centre above an actor's pos (myy, terrain height plus monsterh). The hook's own
#: line of sight test uses the same +60 point, and pass 1's scripted aimer hit with it.
TARGET_HEIGHT = 60.0
#: Pass 3 (2026-11-04): the aim point per monster, above its pos (myy), published as
#: actors[].aim_height and used by the hook's line of sight test (hook.c AIMH, same table).
#: Read from each kind's own hit volume, irr_chung.bas lines 1033-1182 and 2359-2367:
#:   1-5 zumlin.md2 at scale 5: bounding box -121..+131 standing, top +56 in the crouch
#:       frames the game plays (monsteranim = Int(Rnd*16) includes 12..15); +20 is inside
#:       every non death frame (dev/pass3/zumlin_xy.py). The old +60 was above the crouch box.
#:   6-7 ninja.b3d at y scale 25: box 0..+240; +150 is the torso. The old +60 was the shins.
#:   8-13 fourmi(2).b3d at scale 8: box 0..+50; +25 is the centre. The old +60 was above it.
#:   14-20 spider and lion: the gun tests a sphere of radius 150*scale (>= 111) centred at
#:       +90 (lines 2841, 2844); +90 is its centre and inside the 0..315*scale sprite quad.
AIM_HEIGHT = {**{i: 20.0 for i in range(1, 6)}, 6: 150.0, 7: 150.0,
              **{i: 25.0 for i in range(8, 14)}, **{i: 90.0 for i in range(14, 21)}}
#: pos is the eye, so the human-like layer adds nothing. The game has no stances and
#: its eye offset yh is a constant 145 (irr_chung.bas line 1254, never reassigned).
EYE_ABOVE_POS = 0.0
EYE_ABOVE_FEET = 145.0
#: The game's own reach tests for a monster blow, lines 2864 to 2865 and 2883.
MONSTER_REACH, MONSTER_REACH_Y = 290.0, 400.0
#: Falling faster than this on the step before a hit means the fall can be the cause.
#: Line 2096 hurts a landing at vy below -70 with the same flag a monster sets.
FALL_RATE = 35.0
#: Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
#: Adapter fixes group scale_estimate: the estimate, its source line and its plausibility
#: check live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).
#: events. The only ranged weapon. ammo_mag is the HUD's gun2 pool and goes stale while a
#: melee weapon is held (ADAPTER.md section 3), so it is null for any other weapon.
RANGED_WEAPON = "gun2"


def _memory_guard() -> None:
    """The study's guard script: 6 GB of physical memory and of commit, or no start."""
    r = subprocess.run(["powershell", "-NoProfile", "-File", r"D:\fps-slr\adapters\memguard.ps1"],
                       capture_output=True, text=True, timeout=700)
    if r.returncode != 0:
        raise RuntimeError(f"memory guard: {r.stdout.strip()}")


class IrrChungAdapter(Adapter):
    name = "irr_chung"
    tier = "T1"
    engine = "irrlicht-freebasic"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self.config: dict[str, Any] = {}
        self._game: Path | None = None
        self._last: dict[str, Any] | None = None
        self._carry = [0.0, 0.0]
        self._bugs: list[str] = []
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"connect_timeout": 240.0, "log_path": None, **(config or {})}
        self._fix = enabled_groups(config)
        # ufa/bugs rollout (2026-11-09): "game_dir" points the adapter at a private build
        # (a copy of the hook working copy whose irr_chung.exe was rebuilt with fbc), and
        # "ufa_bugs" (private ids) is delivered as the environment variable UFA_BUGS. With
        # neither key the adapter is unchanged: it applies and uses its own working copy.
        bugs = self.config.get("ufa_bugs") or []
        if isinstance(bugs, str):
            bugs = [b for b in bugs.split(",") if b]
        self._bugs = [str(b) for b in bugs]
        if self.config.get("game_dir"):
            self._game = Path(self.config["game_dir"])
            if not (self._game / "my_irr_wrapper_orig.dll").exists():
                raise RuntimeError(f"game_dir {self._game} carries no hook proxy")
        else:
            if self._bugs:
                raise RuntimeError("ufa_bugs needs a private game_dir build")
            self._game = hook_apply.apply()

    def _start(self, seed: int) -> None:
        self._stop()
        _memory_guard()
        (self._game / "irr_chung.ini").write_bytes(hook_apply.canonical_ini())
        port = find_free_port(*PORTS)
        self._procs = ProcessGroup(label=self.name)
        env = {"UFA_HOOK_PORT": str(port), "UFA_HOOK_SEED": str(int(seed) & 0x7FFFFFFF),
               "UFA_HOOK_LOG": str(self._game.parent / "hook.log")}
        if self.config.get("game_dir"):
            env["UFA_BUGS"] = ",".join(self._bugs)     # empty arms nothing
        proc = self._proc = self._procs.start([str(self._game / "irr_chung.exe")], cwd=self._game, env=env,
                                              log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)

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

    def reset(self, seed: int) -> dict[str, Any]:
        self._start(seed)
        raw = self._ch.request({"cmd": "state"}, timeout=60.0)
        self._prev = raw
        self._f0, self._et0, self._phase, self._tick = raw["frame"], raw["et"], 0, 0
        self._fall_rate = 0.0
        self._alive_vie = raw["vie"]
        self._last_weap = 9
        self._weapon_idx = 0
        self._carry = [0.0, 0.0]
        self._last = self._canon(raw, [make_event("round_start", tick=0)])
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        held: list[int] = []
        press: list[int] = []
        jx = jr = 0
        if action.move == 1:
            held.append(K_Z)
        elif action.move == 2:
            held.append(K_S)
        elif action.move == 3:
            jr = -JOY_FULL
        elif action.move == 4:
            jr = JOY_FULL
        look = action.look
        if look is not None:
            pass                    # turn and pitch are 0 while look is set (contract 1.1)
        elif action.turn == 1:
            held.append(K_N4)
        elif action.turn == 2:
            held.append(K_N6)
        elif action.turn == 3:
            jx = -JOY_FAST_LEFT
        elif action.turn == 4:
            jx = JOY_FAST
        if look is None and action.pitch == 1:
            held.append(K_N8)
        elif look is None and action.pitch == 2:
            held.append(K_N2)
        if action.fire:
            # held, not pressed: the game fires once per key down (line 3649), so a held
            # trigger fires once. Clicks come from the macro (caps fire_release).
            held.append(K_SPACE)
        if action.jump:
            press.append(K_J)
        if action.next_weapon:
            press.append(K_X)
            self._weapon_idx += 1
        frames = FRAMES[self._phase % len(FRAMES)]
        self._phase += 1
        cmd = {"cmd": "step", "held": held, "press": press, "jx": jx, "jr": jr, "frames": frames}
        if look is not None:
            cmd["jxs"], cmd["jzs"] = self._look_axes(float(look[0]), float(look[1]), frames)
        else:
            self._carry = [0.0, 0.0]
        try:
            self._ch.send(cmd)
            raw = self._ch.request({"cmd": "state"}, timeout=60.0)
        except OSError:
            return self._crashed()
        self._tick += 1
        events = self._events(raw, action)
        self._last = self._canon(raw, events)
        self._prev = raw
        return self._last, events

    def _look_axes(self, dyaw: float, dpitch: float, frames: int) -> tuple[list[int], list[int]]:
        """A look as a rate: per frame axis units for yaw and pitch.

        The game keeps whole degrees, so the step's total is rounded, the rounding error is
        carried to the next look step, and the whole degrees are spread over the frames as
        evenly as integers allow (cumulative rounding, never front loaded)."""
        pitch_now = self._last["self"]["pitch_deg"] if self._last else 0.0
        ty = dyaw + self._carry[0]
        ny = int(round(ty))
        want_p = max(-PITCH_LIMIT, min(PITCH_LIMIT, pitch_now + dpitch + self._carry[1]))
        np_ = int(round(want_p - pitch_now))
        self._carry = [ty - ny, (want_p - pitch_now) - np_]
        if abs(want_p) >= PITCH_LIMIT:
            self._carry[1] = 0.0

        def spread(n: int) -> list[int]:
            return [int(round(n * (i + 1) / frames)) - int(round(n * i / frames)) for i in range(frames)]

        jxs = [-int(round(k / LOOK_C)) for k in spread(ny)]
        jzs = [int(round(k / LOOK_C)) for k in spread(np_)]
        return jxs, jzs

    def _crashed(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """The game died inside a step. A crash is a game outcome, so the episode ends with
        an error event and the exit code. A channel failure with the game alive still raises."""
        time.sleep(0.5)
        code = self._proc.poll()
        if code in (None, 0):
            raise
        self._tick += 1
        ev = [make_event("error", tick=self._tick, source="game", detail=f"process exit 0x{code & 0xFFFFFFFF:08X}")]
        self._last = {**self._last, "tick": self._tick, "events": ev,
                      "episode": {"done": True, "reason": "game_crash"}}
        return self._last, ev

    def close(self) -> None:
        self._stop()

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.hp": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units",
            units_per_m=None,
            fov_deg=True, los=True,
            eye_height=0.0, aspect=4 / 3, turn_deg={"slow": 7.8, "fast": 26.7},
            look=True, target_height=TARGET_HEIGHT,
            notes="Hidden window, virtual clock. reset relaunches the process. look is a "
                  "per frame joystick rate in whole degrees. See ADAPTER.md.")
        caps["fire_release"] = True     # one shot per key down
        return apply_scale_estimate(mark_caps(caps, self._fix), "irr_chung", self._fix)

    # ------------------------------------------------------------------ conversion
    def _canon(self, r: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        p, d = r["p"], r["d"]
        yaw = math.degrees(math.atan2(d[2], d[0]))
        pitch = math.degrees(math.asin(max(-1.0, min(1.0, d[1]))))
        q = self._prev
        dt = max(0.001, (r["et"] - q["et"]) / 1000.0)
        vel = None if q is r else [(p[0] - q["p"][0]) / dt, (p[2] - q["p"][2]) / dt, (p[1] - q["p"][1]) / dt]
        actors = []
        for i, m in enumerate(r["m"], 1):
            actors.append({"id": i, "kind": "enemy_ai", "team": None,
                           "pos": [m[0], m[2], m[1]], "hp": max(0.0, m[3]), "alive": m[3] >= 0.0,
                           "hostile": True, "los": None if m[4] < 0 else bool(m[4]),
                           "aim_height": AIM_HEIGHT.get(i, TARGET_HEIGHT)})
        return {
            "tick": self._tick,
            "game_time_s": round((r["et"] - self._et0) / 1000.0, 3),
            "self": {"pos": [p[0], p[2], p[1]], "yaw_deg": 180.0 if yaw <= -180.0 else yaw,
                     "pitch_deg": pitch, "vel": vel, "hp": float(r["vie"]), "hp_max": HP_MAX,
                     "armor": None, "weapon": r["weap"] or None,
                     "ammo_mag": self._ammo_mag(r), "ammo_reserve": None,
                     "alive": r["vie"] > 0, "crouched": False, "fov_deg": FOV_DEG},
            "actors": actors, "events": events,
            "episode": {"done": False, "reason": None},
            "extra": {"frame": r["frame"], "modal_frames": r["modal"], "dialogs": r["dlg"],
                      "message_boxes": r["msgs"], "engine_ms": r["et"],
                      "eye_height_now": EYE_ABOVE_POS, "eye_above_feet": EYE_ABOVE_FEET},
        }

    def _ammo_mag(self, r: dict[str, Any]) -> int | None:
        mag = r["mun"] if r["mun"] >= 0 else None
        if fix_on(self._fix, "events") and r.get("weap") != RANGED_WEAPON:
            return None             # the HUD pool is stale while a melee weapon is held
        return mag

    def _events(self, r: dict[str, Any], action: Action) -> list[dict[str, Any]]:
        q, t, ev = self._prev, self._tick, []
        ds = {n: b - a for n, a, b in zip(SND, q["snd"], r["snd"])}
        for _ in range(ds["shoot"]):
            ev.append(make_event("weapon_fired", tick=t, source="self", detail="gun2"))
        for _ in range(ds["slash"] - ds["shoot"]):
            ev.append(make_event("weapon_fired", tick=t, source="self", detail="melee"))
        for i, (a, b) in enumerate(zip(q["m"], r["m"]), 1):
            if b[3] < a[3] and a[3] >= 0.0 and ds["impact"] + ds["impact2"] > 0:
                ev.append(make_event("hit", tick=t, source="self", target=i))
                ev.append(make_event("damage_dealt", tick=t, source="self", target=i, amount=a[3] - b[3]))
                if b[3] < 0.0:
                    ev.append(make_event("kill", tick=t, source="self", target=i))
        hurt = q["vie"] - r["vie"]
        src, why = None, None
        if ds["ouch"] + ds["ouch2"] > 0 or (hurt > 0 and r["dlg"] == q["dlg"]) or r["dlg"] > q["dlg"]:
            src, why = self._hurt_cause(r)
        if ds["ouch"] + ds["ouch2"] > 0 or (hurt > 0 and r["dlg"] == q["dlg"]):
            ev.append(make_event("damage_taken", tick=t, source=src, target="self",
                                 amount=max(0, hurt), detail=why))
        if r["dlg"] > q["dlg"]:
            ev.append(make_event("death", tick=t, source=src, target="self", detail=why))
            ev.append(make_event("respawn", tick=t, target="self", detail="in place, hp 100"))
        elif hurt < 0 or (r["mun"] > q["mun"] >= 0):
            if fix_on(self._fix, "events"):
                # pickup kind from the counter that rose: vie is the potion, mun the gun2 pool
                kind = "health" if hurt < 0 else "ammo"
                ev.append(make_event("pickup", tick=t, target="self", amount=max(-hurt, 0),
                                     detail={"kind": kind}))
            else:
                ev.append(make_event("pickup", tick=t, target="self", amount=max(-hurt, 0)))
        if r["modal"] > q["modal"]:
            ev.append(make_event("objective", tick=t, target="self", detail="chest of sight found"))
        dt = max(0.001, (r["et"] - q["et"]) / 50.0)        # in game frames
        self._fall_rate = (q["p"][1] - r["p"][1]) / dt
        return ev

    def _hurt_cause(self, r: dict[str, Any]) -> tuple[Any, str]:
        """Who hurt the agent. The game sets one flag for a monster blow and a hard landing,
        so this is inferred: the nearest live monster inside the game's reach, or the fall."""
        p, best = r["p"], None
        for i, m in enumerate(r["m"], 1):
            d = max(abs(m[0] - p[0]), abs(m[2] - p[2]))
            if m[3] >= 0.0 and d < MONSTER_REACH and abs(m[1] - p[1]) < MONSTER_REACH_Y                     and (best is None or d < best[0]):
                best = (d, i)
        falling = self._fall_rate > FALL_RATE
        if best and not falling:
            return best[1], "monster"
        if falling and not best:
            return "world", "hazard_fall"
        return None, "unattributed, monster in reach while falling" if best else "unattributed"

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


ADAPTER_CLASS = IrrChungAdapter
