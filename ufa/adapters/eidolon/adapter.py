"""UFA adapter for Eidolon (R62309): T1 hook in the GPL qagame QVM, engine closed (RV 2.00, Q3 derived).

The engine runs under wine in WSL. A hooked qagame.qvm (see hook/) lives in a separate fs_game
folder, so the shipped base/content.rv2 is untouched. The QVM blocks inside G_RunFrame at every
decision point, which together with the engine's fixedtime cvar gives exact lockstep. The adapter
runs eidolon_ufa.exe, a working copy with one syscall patched so the QVM can seed the closed
botlib's random stream (hook/apply_hook.py). The QVM cannot open sockets, so it exchanges small files on the WSL filesystem with hook/relay.py, and
this class talks to the relay over TCP on 127.0.0.1.

config keys: map ("cmp1-dm1"), bots (3), skill (2), render (False: dedicated server, True: listen
server rendering into the virtual display), max_steps (0: no limit), reset ("restart": map_restart,
about 5 s; "map": reload the map and bots, about 25 s, no better for repeatability), log_path.
"""
from __future__ import annotations

import math
import os
import shlex
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, make_capabilities, run_wsl,
                      win_to_wsl_path)
from ufa.contract import Action, make_event, wrap_deg

UID = "R62309"
PORTS = (40420, 40439)
RELAY_PORT = 40421
DISPLAY = 321
WORK_WSL = "/mnt/d/fps-slr/adapters/work/R62309"
PREFIX = WORK_WSL + "/wineprefix"
RUN = f"/var/tmp/ufa_{UID}/game"          # ext4 copy of the working game, faster start than drvfs
HOME = f"/tmp/ufa_{UID}"                  # fs_homepath, on ext4 so the file exchange is fast
HOME_WIN = "Z:\\tmp\\ufa_" + UID
UNITS_PER_M = 32.0                        # approximate: a 56 unit body taken as 1.75 m
EYE = 26.0                                # DEFAULT_VIEWHEIGHT standing, game units
VFOV = 2.0 * math.degrees(math.atan(math.tan(math.radians(45.0)) * 3.0 / 4.0))  # cg_fov 90 at 4:3
WEAPONS = {0: None, 1: "gauntlet", 2: "machinegun", 3: "shotgun", 4: "grenade_launcher",
           5: "rocket_launcher", 6: "lightning", 7: "railgun", 8: "plasmagun", 9: "bfg",
           10: "grappling_hook"}
EV = {"damage_dealt", "damage_taken", "kill", "death", "respawn", "pickup", "weapon_fired", "hit",
      "round_start"}


class EidolonAdapter(Adapter):
    name = "eidolon"
    tier = "T1"
    engine = "RV 2.00 (closed, Quake III derived) with GPL qagame QVM, wine in WSL"

    def __init__(self) -> None:
        self._g: ProcessGroup | None = None
        self._x: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._seq = 0
        self._steps = 0
        self._relay_restarts = 0
        self.config: dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "cmp1-dm1", "bots": 3, "skill": 2, "render": False, "max_steps": 0,
                       "reset": "restart",
                       "log_path": None, **(config or {})}
        c = self.config
        self._seq = 0
        prep = (f"set -e; rm -rf {HOME}; mkdir -p {HOME}/ufamod/ufa; "
                f"if [ ! -f {RUN}/base/content.rv2 ]; then mkdir -p {RUN}; "
                f"cp -r {WORK_WSL}/game/. {RUN}/; fi; "
                f"mkdir -p {RUN}/ufamod/vm; cp {WORK_WSL}/game/ufamod/vm/qagame.qvm {RUN}/ufamod/vm/; "
                f"cp {WORK_WSL}/game/eidolon_ufa.exe {RUN}/; "
                f"echo ok")
        r = run_wsl(prep, timeout=180)
        if "ok" not in r.stdout:
            raise RuntimeError("prepare failed: " + r.stderr[-300:])
        self._g = ProcessGroup(label=self.name)
        self._x = Xvfb(DISPLAY, self._g, width=800, height=600)
        try:
            self._launch_rest(seed, c)
        except BaseException:
            self.close()
            raise

    def _launch_rest(self, seed: int, c: dict[str, Any]) -> None:
        assert self._g is not None and self._x is not None
        self._x.start()
        env = {"WINEPREFIX": PREFIX, "WINEDEBUG": "-all", **self._x.env()}
        sets = {"dedicated": "0" if c["render"] else "1", "fs_homepath": HOME_WIN,
                "fs_game": "ufamod", "sv_pure": "0", "vm_game": "2", "logfile": "2",
                "com_hunkmegs": "128", "bot_enable": "1", "net_port": str(PORTS[0]),
                "ufa_enable": "1", "ufa_seed": str(int(seed)), "ufa_nbots": str(int(c["bots"])),
                "ufa_skill": str(int(c["skill"])), "ufa_frames": "2", "ufa_timeout": "120000",
                "sv_fps": "15", "com_maxfps": "1000", "g_gametype": "0", "fraglimit": "0",
                "ufa_fullreset": str(int(c["reset"] == "map" and not c["render"])),
                "timelimit": "0", "sv_maxclients": "12", "s_initsound": "0", "r_fullscreen": "0",
                "r_mode": "4", "cg_drawFPS": "0"}
        sets.update({k: str(v) for k, v in (c.get("sets") or {}).items()})
        args = ["setarch", "x86_64", "-R", "wine", "eidolon_ufa.exe"]
        for k, v in sets.items():
            args += ["+set", k, v]
        args += ["+devmap", str(c["map"]), "+set", "fixedtime", "66"]
        self._g.start(args, wsl=True, cwd=RUN, env=env, log_path=c.get("log_path"))
        self._start_relay()
        self._call({"op": "first", "timeout": 240}, 250)
        # let the queued bots finish joining, so the first reset finds them all
        for _ in range(60):
            st = self._act(0, [0] * 8, 0, 60)
            if len(st.get("actors", [])) >= int(c["bots"]):
                break

    def _start_relay(self) -> None:
        assert self._g is not None
        relay = win_to_wsl_path(Path(__file__).resolve().parent / "hook" / "relay.py")
        self._g.start(["python3", "-u", relay, f"{HOME}/ufamod/ufa", str(RELAY_PORT)], wsl=True)
        deadline = time.monotonic() + 30.0      # the Windows side relay accepts early, so ask ss
        while True:
            r = run_wsl(f"ss -ltn 'sport = :{RELAY_PORT}' | grep -c LISTEN; true", timeout=20)
            if r.stdout.strip() not in ("", "0"):
                break
            if time.monotonic() > deadline:
                raise TimeoutError("relay did not listen")
            time.sleep(0.2)
        self._connect()

    def _connect(self) -> None:
        self._ch = JsonLineChannel.connect("127.0.0.1", RELAY_PORT, timeout=20.0)

    def _call(self, msg: dict[str, Any], timeout: float) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        try:
            self._ch.send(msg)
            rep = self._ch.recv(timeout)
        except (ConnectionError, OSError):
            # an action is idempotent by seq, so one lost connection is reopened and the call
            # repeated. A timeout is not retried: the game is stalled, and the caller must know
            self._relay_restarts += 1
            self._connect()
            assert self._ch is not None
            self._ch.send(msg)
            rep = self._ch.recv(timeout)
        if not rep.get("ok"):
            raise RuntimeError("hook error: " + str(rep.get("error")))
        return rep["state"]

    def _act(self, cmd: int, a: list[int], seed: int, timeout: float) -> dict[str, Any]:
        self._seq += 1
        return self._call({"op": "act", "seq": self._seq, "cmd": cmd, "a": a, "seed": int(seed),
                           "timeout": timeout}, timeout + 10)

    def reset(self, seed: int) -> dict[str, Any]:
        st = self._act(1, [0] * 8, int(seed) & 0x7fffffff, 90)
        self._steps = 0
        return self._to_canonical(st)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = [action.move, action.turn, action.pitch, action.fire, action.jump, action.crouch,
             action.use, action.next_weapon]
        st = self._act(0, [int(x) for x in a], 0, 60)
        self._steps += 1
        obs = self._to_canonical(st)
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"op": "quit"})
                self._ch.close()
            except Exception:
                pass
        self._ch = None
        if self._g is not None:
            self._g.close()
            self._g = None
            try:  # wineserver of OUR prefix only, other agents' prefixes are not touched
                run_wsl(f"WINEPREFIX={shlex.quote(PREFIX)} wineserver -k 2>/dev/null; true", timeout=20)
            except Exception:
                pass
        self._x = None

    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.hp": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative"},
            speed="lockstep", determinism="none", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE, aspect=4 / 3,
            notes="Lockstep through fixedtime 66 and a blocking QVM hook: 2 server frames, 132 ms "
                  "per step against the nominal 133.3. reload does not exist in the game. The "
                  "module and botlib random streams are seeded, but bots still diverge: within "
                  "about 25 steps across relaunches and at once across resets, see ADAPTER.md.")

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """A dedicated server draws nothing, so relaunch as a listen server for the shot. Its
        local client is moved to spectator and follows the agent, which gives the agent's first
        person view. The adapter stays usable after this, in render mode."""
        if not self.config.get("render"):
            cfg = {**self.config, "render": True}
            self.close()
            self.launch(1, cfg)
            self.reset(1)
        for i in range(45):     # let the client settle and walk into the map
            self.step(Action(move=1, turn=2 if i % 9 == 0 else 0, fire=i % 2))
        return bool(self._x and self._x.screenshot(path))

    # ------------------------------------------------------------------ conversion
    def _to_canonical(self, st: dict[str, Any]) -> dict[str, Any]:
        s = st["self"]
        tick = int(st["k"])
        pitch = wrap_deg(-float(s["ang"][0]))
        me = {"pos": s["pos"], "yaw_deg": wrap_deg(float(s["ang"][1])),
              "pitch_deg": max(-90.0, min(90.0, pitch)), "vel": s["vel"], "hp": float(s["hp"]),
              "hp_max": float(s["hpmax"]), "armor": float(s["armor"]),
              "weapon": WEAPONS.get(int(s["weapon"]), str(s["weapon"])), "ammo_mag": int(s["ammo"]),
              "ammo_reserve": None, "alive": bool(s["alive"]), "crouched": bool(s["duck"]),
              "fov_deg": VFOV}
        actors = [{"id": a["id"], "kind": "bot" if a["bot"] else "player", "team": str(a["team"]),
                   "pos": a["pos"], "hp": float(a["hp"]), "alive": bool(a["alive"]),
                   "hostile": True, "los": bool(a["los"])} for a in st.get("actors", [])]
        events = [make_event(e["t"], tick, e["s"], None if e["g"] < 0 else e["g"], e["a"], e["d"])
                  for e in st.get("ev", []) if e["t"] in EV]
        done, reason = False, None
        if st.get("inter"):
            done, reason = True, "intermission"
        elif self.config.get("max_steps") and self._steps >= int(self.config["max_steps"]):
            done, reason = True, "max_steps"
        return {"tick": tick, "game_time_s": st["lt"] / 1000.0, "self": me, "actors": actors,
                "events": events, "episode": {"done": done, "reason": reason},
                "extra": {"map": st["map"], "score": s["score"], "weapons_mask": s["weapons"],
                          "viewheight": s["vh"], "eye_height_now": float(s["vh"]),
                          "pm_type": s["pmtype"], "hook_frame_ms": st.get("tf"),
                          "hook_wait_ms": st.get("tw"),
                          "on_ground": bool(s["ground"])}}


ADAPTER_CLASS = EidolonAdapter
