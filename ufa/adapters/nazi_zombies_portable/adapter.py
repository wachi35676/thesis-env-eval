"""UFA adapter for Nazi Zombies: Portable, tier T1 (guarded in-engine lockstep bridge).

The engine side is the project's existing NZ:P bridge: an FTEQW f937b9d dedicated server compiled
with -DNZP_BRIDGE and armed by NZP_BRIDGE=1 (patch copy in ``hook/``, contract in
``bridges/nzp/HARNESS.md``). This adapter only speaks that bridge's text protocol over loopback TCP
and translates to the canonical contract. Nothing under ``bridges/`` is imported or edited.

* one control step = 8 fixed physics ticks of 1/60 s = 133.3 ms of game time, on a virtual clock;
* the agent is a client slot of the game itself, driven through SV_RunCmd with every button bit;
* the observation is read from edict fields and QuakeC globals (authoritative);
* events are derived per control step from those authoritative counters.

The server has no renderer. ``screenshot`` starts a stock FTE client under Xvfb, joins the running
server as a spectator that tracks the agent, and grabs the virtual display.
"""
from __future__ import annotations

import math
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, item_row, mark_caps
from ufa.adapters.nazi_zombies_portable import c14 as _c14
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, win_to_wsl_path)
from ufa.contract import Action, make_event, wrap_deg

WORK = Path(r"D:\fps-slr\adapters\work\N0305")
BINARY = WORK / "bin" / "fteqw-sv64.bridge"
CLIENT = WORK / "bin" / "fteqw64"
GAME = WORK / "game"
PORT_BLOCK = (40760, 40778)            # TCP = port, UDP sv_port = port + 1, all inside the block
XVFB_DISPLAY = 338
VID_W, VID_H = 800, 600
TICKS_PER_STEP = 8
HZ = 60
TICK_S = 1.0 / HZ
CONTROL_HZ = HZ / TICKS_PER_STEP

MOVE_SPEED = 400.0                     # requested; the engine's pmove clamps to the body's maxspeed
TURN_DPS = {0: 0.0, 1: 9.2 * CONTROL_HZ, 2: -9.2 * CONTROL_HZ,
            3: 27.5 * CONTROL_HZ, 4: -27.5 * CONTROL_HZ}   # left increases yaw
PITCH_DPS = {0: 0.0, 1: -9.2 * CONTROL_HZ, 2: 9.2 * CONTROL_HZ}   # Quake pitch: up is negative
BTN_FIRE, BTN_JUMP, BTN_GRENADE, BTN_SWITCH, BTN_RELOAD, BTN_MELEE, BTN_USE, BTN_ADS = (
    1, 2, 4, 8, 16, 32, 64, 128)
IMPULSE_STANCE_TOGGLE = 31             # weapon_core.qc Impulse_Functions, Change_StanceToggle
STANCE_STAND, STANCE_CROUCH, STANCE_PRONE = 2, 1, 0
FOV_CVAR = 90.0                        # FTEQW default `fov`; no shipped cfg sets it
STEP_S = TICKS_PER_STEP * TICK_S       # 0.1333 s of game time per control step
#: torso point above a zombie's origin: weapon_core.qc scores a body hit at or above origin_z as
#: UPPER_TORSO; the zombie box is z -32..30 (zombie_core.qc) and the dog box -32..16 (dog_core.qc),
#: so +8 is inside the upper torso of a zombie and inside a dog's body
TARGET_HEIGHT = 8.0
#: Weapon_IsSemiAutomatic (weapon_utilities.qc): firetype SEMIAUTO, GRENADE or TESLA in
#: GetFiretype (weapon_stats.qc). These fire once per press of button0.
SEMI_AUTO = {1, 2, 4, 8, 10, 11, 12, 13, 21, 23, 28, 29, 30, 31, 36, 42, 43, 47, 56, 57, 58, 59}

#: shared/shared_defs.qc W_* ids of the base weapons (Pack-a-Punch forms fall back to weapon_<id>)
WEAPONS = {1: "colt", 2: "kar98k", 3: "thompson", 4: "357", 5: "bar", 6: "ballistic_knife",
           7: "browning", 8: "double_barrel", 9: "fg42", 10: "gewehr", 11: "scoped_kar",
           12: "m1", 13: "m1a1", 14: "m2", 15: "mp40", 16: "mg42", 17: "panzer", 18: "ppsh",
           19: "ptrs", 20: "ray_gun", 21: "sawn_off", 22: "stg44", 23: "trench", 24: "type100",
           25: "bowie", 26: "grenade", 27: "betty", 28: "biatch", 54: "mp5k", 56: "tesla",
           57: "dg3", 58: "springfield", 60: "ray_gun_mk2"}


def _mem_free_gb() -> float:
    try:
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MS()
        m.dwLength = ctypes.sizeof(MS)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))  # type: ignore[attr-defined]
        return min(m.ullAvailPhys, m.ullAvailPageFile) / 2 ** 30   # physical and commit, as memguard.ps1
    except Exception:
        return 99.0


def _wait_memory() -> None:
    """Brief's guard: start only at 6 GB free, wait 60 s between checks, never below 4 GB."""
    for _ in range(30):
        if _mem_free_gb() >= 6.0:
            return
        time.sleep(60)
    raise RuntimeError(f"memory guard: {_mem_free_gb():.1f} GB free after 30 minutes, game not started")


def fov_vertical(viewzoom: float | None) -> float:
    """Vertical field of view the engine renders: afov = fov x viewzoom, mode 4, 4:3."""
    vz = viewzoom if viewzoom and viewzoom > 0 else 1.0
    afov = max(0.001, min(170.0, FOV_CVAR * vz))
    return math.degrees(2.0 * math.atan(math.tan(math.radians(afov) / 2.0) * 0.75))


class NazizombiesPortableAdapter(Adapter):
    name = "nazi_zombies_portable"
    tier = "T1"
    engine = "fteqw"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._port = 0
        self._log = WORK / "logs" / "server.log"
        self._prev: dict[str, Any] | None = None
        self._last_self: dict[str, Any] | None = None
        self._held: set[int] = set()
        self._tick0 = 0
        self._svtime0: float | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "nzp_warehouse", "max_steps": 0, "connect_timeout": 60.0, **(config or {})}
        self._fix = enabled_groups(config)
        if not BINARY.exists():
            raise RuntimeError(f"run python ufa/adapters/{self.name}/hook/apply.py apply ({BINARY})")
        _wait_memory()
        lo, hi = self.config.get("port_block", PORT_BLOCK)
        self._port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        game = win_to_wsl_path(GAME)
        env = {"NZP_BRIDGE": "1", "NZP_BRIDGE_PORT": self._port, "NZP_BRIDGE_SEED": int(seed) & 0x7fffffff,
               "NZP_BRIDGE_HZ": HZ, "NZP_BRIDGE_TICKS_PER_STEP": TICKS_PER_STEP, "NZP_BRIDGE_HL": "1"}
        self._log = Path(self.config.get("log_path") or WORK / "logs" / f"server-{self._port}.log")
        self._log.parent.mkdir(parents=True, exist_ok=True)
        self._log.write_bytes(b"")
        self._log_pos = 0
        self._log_rest = b""
        # Injected-bug builds (ufa/adapters/nazi_zombies_portable/bugs, rollout 2026-11-08), every key
        # optional, absent the launch is exactly as before:
        #   game_root   a WSL basedir holding the build's own game directory and manifest
        #   manifest    the manifest file name inside game_root (BASEGAME nzp, only qwprogs.dat differs)
        #   bugs_masks  {cause id: [guard cvar, bit]}: the UFA_BUGS list (config ufa_bugs) is delivered
        #               as the frozen Stage 3 guard masks, every listed cvar set on the command line
        #   nzpi        true: the server's stdout is line buffered (coreutils stdbuf) and each
        #               observation carries the instrument's NZPI console lines that arrived since
        #               the previous one in extra.nzpi
        game = str(self.config.get("game_root") or game)
        manifest = str(self.config.get("manifest") or "nzp.fmf")
        cvars: list[str] = []
        masks = self.config.get("bugs_masks")
        if masks is not None:
            vals = {cv: 0 for cv, _ in masks.values()}
            for cid in self.config.get("ufa_bugs") or []:
                if cid not in masks:
                    raise RuntimeError(f"no guard bit for armed id {cid!r}")
                cv, bit = masks[cid]
                vals[cv] |= 1 << int(bit)
            for cv in sorted(vals):
                cvars += ["+set", cv, str(vals[cv])]
        for cv, val in self.config.get("extra_cvars") or []:
            # selftest only: the frozen sabotage masks (nzp_sabotage*) on the sabotage build
            cvars += ["+set", str(cv), str(val)]
        prefix = ["stdbuf", "-oL"] if self.config.get("nzpi") else []
        proc = self._procs.start(
            [*prefix, win_to_wsl_path(BINARY), "-basedir", game, "-manifest", game + "/" + manifest, "-nohome",
             "-nostdin", "+set", "sv_public", "-1", "+set", "sv_port", str(self._port + 1), *cvars],
            wsl=True, env=env, cwd=win_to_wsl_path(BINARY.parent), log_path=self._log)
        self._ch = JsonLineChannel.connect("127.0.0.1", self._port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)
        hello = self._raw("HELLO")
        if hello.get("hz") != HZ or hello.get("ticks_per_step") != TICKS_PER_STEP:
            raise RuntimeError(f"unexpected bridge hello: {hello}")

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._raw(f"RESET {int(seed) & 0x7fffffff} {self.config['map']}", timeout=120.0)
        if not raw.get("active") or raw.get("me") is None:
            raise RuntimeError(f"reset did not produce an agent body: {str(raw)[:200]}")
        # the spawn angles reach the slot on the first frame after RESET (the reset row reads yaw 0, a
        # false 90 degree snap at step 1), so a no-op step is absorbed and the clock starts after it
        raw = self._raw("STEP 0 0 0 0 0 0 0")
        self._tick0 = int(raw.get("tick", 0))
        st = raw.get("sv_time")
        self._svtime0 = float(st) if st is not None else None
        self._steps = 0
        self._prev = None
        self._last_self = None
        self._held = set()
        obs = self._to_canonical(raw)
        obs["events"].insert(0, make_event("round_start", 0, None, "self", None,
                                           {"map": raw.get("map"), "seed": int(seed),
                                            "round": (raw.get("g") or {}).get("rounds")}))
        if self.config.get("nzpi"):
            obs["extra"]["nzpi"] = self._tail_nzpi()
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def _tail_nzpi(self) -> list[str]:
        """The complete NZPI lines appended to the server log since the last call. A line the
        relay has not delivered yet arrives with a later observation (lag disclosed in the
        rollout record); the gates and oracles order lines by the instrument's own tick."""
        try:
            with open(self._log, "rb") as f:
                f.seek(self._log_pos)
                data = f.read()
        except OSError:
            return []
        self._log_pos += len(data)
        data = self._log_rest + data
        lines = data.split(b"\n")
        self._log_rest = lines.pop()
        return [ln.decode("latin1").rstrip("\r") for ln in lines if ln.startswith(b"NZPI ")]

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = self._raw("STEP " + self._encode(action))
        self._steps += 1
        obs = self._to_canonical(raw)
        if self.config.get("nzpi"):
            obs["extra"]["nzpi"] = self._tail_nzpi()
        ms = int(self.config.get("max_steps") or 0)
        if ms and self._steps >= ms and not obs["episode"]["done"]:
            obs["episode"] = {"done": True, "reason": "max_steps"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._raw("CLOSE", timeout=5.0)
            except Exception:
                pass
            self._ch.close()
            self._ch = None
            time.sleep(0.3)
        if self._procs is not None:
            self._procs.close()
            self._procs = None

    def capabilities(self) -> dict[str, Any]:
        caps = mark_caps(self._capabilities(), self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def _capabilities(self) -> dict[str, Any]:
        A = "authoritative"
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={"self.pos": A, "self.yaw_deg": A, "self.pitch_deg": A, "self.vel": A, "self.hp": A,
                 "self.weapon": A, "self.ammo_mag": A, "self.ammo_reserve": A, "self.alive": A,
                 "self.crouched": A, "self.fov_deg": A, "actors": A, "actors.los": A, "events": "derived",
                 **({"extra.items": A} if fix_on(self._fix, "items") else {})},
            speed="lockstep", determinism="expected", headless=True, look=True,
            target_height=TARGET_HEIGHT,
            units="game_units", units_per_m=32.0, fov_deg=True, los=True,
            eye_height=32.0, aspect=4.0 / 3.0,
            notes=("FTEQW f937b9d dedicated server with the project's guarded NZ:P bridge, NZ:P QuakeC "
                   "6ed6305: lockstep 8 x 1/60 s ticks per step on a virtual clock. armor is null (the "
                   "game has none). alive is false while downed. eye_height is standing: the live "
                   "eye height above self.pos is extra.eye_height_now (32, 7 crouched, -16 prone or downed). "
                   "units_per_m=32 is an approximation. look is a per tick rate in the bridge "
                   "(dyaw / 0.1333 s over 8 ticks). game_time_s is the server's sv.time since reset. "
                   "target_height=8 is the upper torso above a zombie origin. Semi automatic weapons "
                   "set extra.fire_needs_release."))
        return caps

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """Grab the agent's first person view from a stock FTE client under Xvfb.

        The dedicated server cannot draw, so a client joins as a spectator that tracks the agent. A
        fresh episode starts first, because a map change loses the spectator. Frames are pumped
        slowly until the server log shows it in. The tracking camera follows the body's position but
        keeps the spawn yaw (ADAPTER.md section 6), so a small script keeps the body at that yaw and
        walks it until a zombie stands in front of the camera. This ends the current episode, and the
        spectator holds a client slot until it times out, so call it last.
        """
        if self._ch is None:
            return False
        group = ProcessGroup(label=self.name + "-view")
        ok = False
        try:
            _wait_memory()
            xvfb = Xvfb(int(self.config.get("display", XVFB_DISPLAY)), group, width=VID_W, height=VID_H)
            for attempt in range(3):                         # wsl.exe can stall on a loaded machine
                try:
                    xvfb.start(timeout=60.0)
                    break
                except (subprocess.TimeoutExpired, TimeoutError):
                    group.close()
                    if attempt == 2:
                        raise
                    time.sleep(5.0)
            obs = self.reset(int(self.config.get("view_seed", 2)))
            game = win_to_wsl_path(GAME)
            group.start([win_to_wsl_path(CLIENT), "-basedir", game, "-manifest", game + "/nzp.fmf",
                         "-nohome", "-nosound", "-window", "-width", str(VID_W), "-height", str(VID_H),
                         "+set", "vid_fullscreen", "0", *self.config.get("view_args", []),
                         "+set", "spectator", "1", "+set", "name", "ufa_view",
                         "+set", "cl_chasecam", "1", "+set", "cl_autotrack", "high",
                         "+connect", f"127.0.0.1:{self._port + 1}"],
                        wsl=True, env={**xvfb.env(), "LIBGL_ALWAYS_SOFTWARE": "1", "WAYLAND_DISPLAY": "",
                                       "XDG_SESSION_TYPE": "x11"},   # never the WSLg desktop compositor
                        cwd=win_to_wsl_path(CLIENT.parent), log_path=self.config.get("view_log"))
            if not self._pump_until_joined(float(self.config.get("view_join_s", 150.0))):
                return False
            obs, _ev = self.step(Action.noop())
            cam_yaw = obs["self"]["yaw_deg"]                 # the spectator camera keeps the spawn yaw
            close = 0
            for _ in range(int(self.config.get("view_steps", 500))):
                action, target = self._view_policy(obs, cam_yaw)
                obs, _ev = self.step(action)
                time.sleep(TICKS_PER_STEP * TICK_S)
                close = close + 1 if target else 0
                s = obs["self"]
                if close >= 3 or not s["alive"] or s["hp"] < 60:
                    break
            ok = xvfb.screenshot(path, timeout=120.0)
            self.view_pose = dict(obs["self"], actors=len(obs["actors"]))
        except Exception as e:
            self.view_error = repr(e)
            ok = False
        finally:
            group.close()
        return ok

    def _pump_until_joined(self, limit_s: float) -> bool:
        """Run server frames slowly until the server log shows the spectator in.

        The client only needs frames to answer its handshake, so about 1 game second per 8 wall
        seconds keeps the episode young while the client loads the map.
        """
        t0 = time.monotonic()
        while time.monotonic() - t0 < limit_s:
            if b"has joined the spectators" in self._log.read_bytes():
                return True
            self._raw("STEP 0 0 0 0 0 0 0")
            time.sleep(1.0)
        return False

    @staticmethod
    def _view_policy(obs: dict[str, Any], cam_yaw: float) -> tuple[Action, bool]:
        """Keep the body facing cam_yaw and manoeuvre so a zombie stands in front of the camera."""
        s = obs["self"]
        seen = [a for a in obs["actors"] if a["los"] and abs(a["pos"][2] - s["pos"][2]) < 60]
        if not seen:
            return Action(), False
        z = min(seen, key=lambda a: math.dist(a["pos"], s["pos"]))
        dx, dy = z["pos"][0] - s["pos"][0], z["pos"][1] - s["pos"][1]
        c, n = math.cos(math.radians(cam_yaw)), math.sin(math.radians(cam_yaw))
        ahead, left = dx * c + dy * n, -dx * n + dy * c
        if math.hypot(dx, dy) > 320:
            move = 0
        elif ahead < 100:
            move = 2
        elif left > 40:
            move = 3
        elif left < -40:
            move = 4
        else:
            move = 0
        return Action(move=move), 50 < ahead < 170 and abs(left) < ahead * 0.6

    # ------------------------------------------------------------------ internals
    def _raw(self, line: str, timeout: float = 60.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.settimeout(timeout)
        self._ch.sock.sendall((line + "\n").encode("ascii", "replace"))
        reply = self._ch.recv(timeout)
        if reply.get("kind") == "error":
            raise RuntimeError(f"bridge error: {reply.get('error')}")
        return reply

    def _encode(self, a: Action) -> str:
        fwd = {1: MOVE_SPEED, 2: -MOVE_SPEED}.get(a.move, 0.0)
        side = {3: -MOVE_SPEED, 4: MOVE_SPEED}.get(a.move, 0.0)
        buttons = ((BTN_FIRE if a.fire else 0) | (BTN_JUMP if a.jump else 0) | (BTN_RELOAD if a.reload else 0)
                   | (BTN_USE if a.use else 0) | (BTN_SWITCH if a.next_weapon else 0))
        # crouch is held in the contract and a stance toggle in the game: issue the toggle until the
        # authoritative stance matches what the action holds
        impulse = 0
        me = (self._prev or {}).get("me") or {}
        stance = me.get("stance")
        if stance is not None and not me.get("downed"):
            if (a.crouch and stance == STANCE_STAND) or (not a.crouch and stance != STANCE_STAND):
                impulse = IMPULSE_STANCE_TOGGLE
        look = getattr(a, "look", None)
        if look is not None:
            # contract 1.1: a RATE over the step's 8 ticks (the bridge integrates it per tick, and
            # clamps pitch to sv_minpitch/sv_maxpitch); positive dyaw is left = Quake yaw up,
            # positive dpitch is up = Quake pitch down. turn and pitch are 0 while look is set.
            yaw_dps = float(look[0]) / STEP_S
            pitch_dps = -float(look[1]) / STEP_S
        else:
            yaw_dps = TURN_DPS.get(a.turn, 0.0)
            pitch_dps = PITCH_DPS.get(a.pitch, 0.0)
        return f"{fwd:.6f} {side:.6f} 0 {yaw_dps:.6f} {pitch_dps:.6f} {buttons} {impulse}"

    def _events(self, raw: dict[str, Any], prev: dict[str, Any] | None) -> list[dict[str, Any]]:
        tick = int(raw.get("tick", 0)) - self._tick0
        out: list[dict[str, Any]] = []

        def ev(t: str, src: Any = None, tgt: Any = None, amt: float | None = None, det: Any = None) -> None:
            out.append(make_event(t, tick, src, tgt, amt, det))

        if prev is None:
            return out
        me, pm = raw.get("me") or {}, prev.get("me") or {}
        g, pg = raw.get("g") or {}, prev.get("g") or {}
        if raw.get("map_restarted") and not prev.get("map_restarted"):
            ev("level_change", det={"map": raw.get("map")})
        if me and pm:
            dhp = (pm.get("health") or 0) - (me.get("health") or 0)
            if dhp > 0:
                ev("damage_taken", None, "self", float(dhp))
            shots = 0
            if me.get("weapon") == pm.get("weapon") and (pm.get("currentmag") or 0) > (me.get("currentmag") or 0):
                shots = int(pm["currentmag"] - me["currentmag"])
                if not me["buttons"][0]:
                    shots = 0                        # a magazine change is not a shot
            if shots:
                ev("weapon_fired", "self", None, float(shots), {"weapon": me.get("weapon")})
            scored = (me.get("score") or 0) > (pm.get("score") or 0)
            kills = int((me.get("kills") or 0) - (pm.get("kills") or 0))
            now = {int(z[0]): z for z in raw.get("z") or []}
            for z in prev.get("z") or []:
                ent, hp0 = int(z[0]), float(z[5])
                if ent in now:
                    drop = hp0 - float(now[ent][5])
                    if drop > 0 and scored:
                        ev("hit", "self", ent, None)
                        ev("damage_dealt", "self", ent, drop)
                elif kills > 0:
                    kills -= 1
                    ev("hit", "self", ent, None)
                    ev("damage_dealt", "self", ent, hp0)
                    ev("kill", "self", ent, None, {"victim": "dog" if z[1] else "zombie"})
            for _ in range(max(0, kills)):           # counted by the game, victim not matched
                ev("kill", "self", None, None, {"victim": None})
            if me.get("downed") and not pm.get("downed"):
                ev("death", None, "self", None, {"downed": True})
            if pm.get("downed") and not me.get("downed") and not raw.get("gameover"):
                ev("respawn", None, "self", None, {"revived": True})
            wid = me.get("weapon")                   # weapon_count did not rise on a wall buy (probes_use.json)
            if wid and wid not in self._held:
                if self._held:
                    ev("pickup", None, "self", None, {"weapon": wid})
                self._held.add(wid)
            if ((me.get("currentammo") or 0) > (pm.get("currentammo") or 0) and me.get("weapon") == pm.get("weapon")
                    and self._steps > 1):            # the first step only delivers the spawn loadout
                ev("pickup", None, "self", float(me["currentammo"] - pm["currentammo"]), {"ammo": True})
            if int(me.get("perks") or 0) & ~int(pm.get("perks") or 0):
                ev("pickup", None, "self", None, {"perks": int(me.get("perks") or 0)})
            if (me.get("points") or 0) < (pm.get("points") or 0) and not raw.get("gameover"):
                ev("objective", "self", None, float(pm["points"] - me["points"]), {"spent_points": True})
        if raw.get("gameover") and not prev.get("gameover") and not pm.get("downed") and not me.get("downed"):
            ev("death", None, "self", None, {"gameover": True})
        if g and pg:
            if (g.get("isPowerOn") or 0) > (pg.get("isPowerOn") or 0):
                ev("objective", None, None, None, {"power_on": True})
            if (g.get("rounds") or 0) > (pg.get("rounds") or 0):
                if (pg.get("rounds") or 0) >= 1:
                    ev("round_end", None, None, None, {"round": pg.get("rounds")})
                ev("round_start", None, None, None, {"round": g.get("rounds")})
        return out

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        tick = int(raw.get("tick", 0)) - self._tick0
        prev = self._prev
        me = raw.get("me")
        hl = raw.get("hl") or {}
        fov = fov_vertical(hl.get("viewzoom"))
        if me:
            ang = me["v_angle"]
            wid = int(me.get("weapon") or 0)
            over = bool(raw.get("gameover"))
            s = {"pos": [float(v) for v in me["origin"]],
                 "yaw_deg": wrap_deg(float(ang[1])),
                 "pitch_deg": max(-90.0, min(90.0, -float(ang[0]))),
                 "vel": [float(v) for v in me["velocity"]],
                 "hp": float(me["health"]), "hp_max": float(me.get("max_health") or 100.0) or 100.0,
                 "armor": None,
                 "weapon": WEAPONS.get(wid, f"weapon_{wid}") if wid else None,
                 "ammo_mag": int(me.get("currentmag") or 0), "ammo_reserve": int(me.get("currentammo") or 0),
                 "alive": not over and not me.get("downed") and float(me["health"]) > 0,
                 "crouched": me.get("stance") != STANCE_STAND, "fov_deg": fov}
            self._last_self = s
        elif self._last_self is not None:
            s = {**self._last_self, "alive": False}
        else:
            s = {"pos": [0.0, 0.0, 0.0], "yaw_deg": 0.0, "pitch_deg": 0.0, "vel": None, "hp": 0.0, "hp_max": None,
                 "armor": None, "weapon": None, "ammo_mag": None, "ammo_reserve": None, "alive": False,
                 "crouched": None, "fov_deg": fov}
        clear = {int(t[0]): bool(t[7]) for t in hl.get("tz") or []}
        actors = []
        for z in raw.get("z") or []:
            ent = int(z[0])
            los = clear.get(ent, None if int(z[6]) < 0 else bool(z[6]))
            actors.append({"id": ent, "kind": "enemy_ai", "team": None, "pos": [float(z[2]), float(z[3]), float(z[4])],
                           "hp": float(z[5]), "alive": float(z[5]) > 0, "hostile": True, "los": los,
                           "name": "dog" if z[1] else "zombie"})
        events = self._events(raw, prev)
        done = bool(raw.get("gameover")) or bool(raw.get("map_restarted")) or not raw.get("active")
        reason = None
        if done:
            reason = "gameover" if raw.get("gameover") else "map_restarted"
        g = raw.get("g") or {}
        self._prev = raw
        st = raw.get("sv_time")
        if st is not None and self._svtime0 is not None:
            gts = round(float(st) - self._svtime0, 6)   # the server's own clock (sv.time)
        else:
            gts = round(tick * TICK_S, 6)
        wid_now = int(me.get("weapon") or 0) if me else 0
        return {
            "tick": tick, "game_time_s": gts,
            "self": s, "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": raw.get("map"), "sv_time": raw.get("sv_time"), "round": g.get("rounds"),
                      "total_zombies": g.get("Total_Zombies"), "current_zombies": g.get("Current_Zombies"),
                      "remaining_zombies": g.get("Remaining_Zombies"), "power_on": g.get("isPowerOn"),
                      "dog_round": g.get("dogRound"),
                      "points": None if not me else me.get("points"), "score": None if not me else me.get("score"),
                      "kills": None if not me else me.get("kills"), "downed": None if not me else me.get("downed"),
                      "perks": None if not me else me.get("perks"), "stance": None if not me else me.get("stance"),
                      "zoom": None if not me else me.get("zoom"), "viewzoom": hl.get("viewzoom"),
                      "eye_z_offset": None if not me else me["view_ofs"][2],
                      "eye_height_now": None if not me else float(me["view_ofs"][2]),   # above self.pos, as the layer adds it
                      "interactables": raw.get("it"), "units": "quake", "control_step": self._steps,
                      "frames_per_step": TICKS_PER_STEP,
                      "fire_needs_release": wid_now in SEMI_AUTO,
                      **({"items": self.buy_rows(raw)} if fix_on(self._fix, "items") else {})},
        }

    @staticmethod
    def buy_rows(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
        """adapter fix "items" (coach review nazi_zombies_portable F3): the wall weapon buys as
        contract 1.3 ``extra.items`` rows, read from the bridge's interactables list ``it`` (one
        ``[ent, class, x, y, z, solid, state, cost, health]`` per entity, already sent every step).
        Only class ``buy_weapon`` is listed, the trigger that WallWeapon_TouchTrigger serves
        (wall_weapon.qc); its ``weapon_wall`` chalk shares the trigger's position and is left out.
        id is the entity number, kind the classname, cost the entity's own cost field. available
        is the game's own test, the player's points not below the cost (the buy is refused below
        it, wall_weapon.qc ``other.points < wcost``), and null when the bridge sends no cost or no
        body. The QuakeC scales the cost by game_modifier_cost_multiplier and asks a different
        price for ammunition of a weapon already held; neither reaches the bridge, so available
        uses the entity cost as sent."""
        me = raw.get("me") or {}
        pts = me.get("points") if me else None
        rows = []
        for t in raw.get("it") or []:
            if not isinstance(t, (list, tuple)) or len(t) < 8 or t[1] != "buy_weapon":
                continue
            cost = float(t[7])
            avail = None if cost < 0 or not isinstance(pts, (int, float)) else float(pts) >= cost
            rows.append(item_row(int(t[0]), "buy_weapon", (t[2], t[3], t[4]), avail,
                                 cost=None if cost < 0 else cost))
        return rows


ADAPTER_CLASS = NazizombiesPortableAdapter
