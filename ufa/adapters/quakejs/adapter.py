"""UFA adapter for QuakeJS (uid R63970), tier T1, id Tech 3 family, ioquake3 under Emscripten.

The prebuilt QuakeJS dedicated server build/ioq3ded.js runs under Node in WSL Ubuntu. A working
copy of that file carries a small host (hook/patch_engine.py, hook/host_prefix.js,
hook/host_suffix.js): a virtual clock, frames on request, a seeded RNG and a loopback TCP port.
The QVM game module is built from OpenArena/gamecode with hook/thesis_ctl.c, the QVM variant of
the OpenArena adapter's hook, and takes each action from a cvar and prints its state as filtered
console lines.

GAME DATA. QuakeJS ships no data. Its only data source is its content server, which served the
Quake III demo paks behind an EULA and was down on 2026-10-31. This adapter does not use that data.
It runs the QuakeJS ENGINE on the free OpenArena 0.8.8 paks already on this machine. So this
is the QuakeJS engine playing OpenArena, not QuakeJS as its public site served it. See ADAPTER.md.

Wire, one line each way, the same as the OpenArena adapter:
    -> "ACT <fwd> <right> <up> <dyaw> <dpitch> <buttons> <nextweapon>"
    -> "CMD <console text>"   (no-op step, the text goes to the server console)
    -> "ITEMS"                (no step, the static item list)
    -> "QUIT"
    <- one JSON line

An episode reset is a process relaunch, which keeps every RNG and the virtual clock identical.
"""
from __future__ import annotations

import base64
import math
import os
import subprocess
import time
from typing import Any, Mapping

from ufa.base import (Adapter, IS_WINDOWS, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import (Action, EV_DAMAGE_DEALT, EV_DAMAGE_TAKEN, EV_DEATH, EV_HIT, EV_KILL,
                          EV_PICKUP, EV_RESPAWN, EV_ROUND_END, EV_ROUND_START, EV_WEAPON_FIRED,
                          PITCH_DEG, TURN_DEG, make_event, wrap_deg)

PORT_LO, PORT_HI = 40980, 41000          # assignment block, 40980 to 40999
XVFB_DISPLAY = 349                       # assigned, unused: the screenshot client is headless
CHROME = "/root/.cache/ms-playwright/chromium-1217/chrome-linux64/chrome"
WORK_WIN = r"D:\fps-slr\adapters\work\R63970"
TOP = "/root/ufa-R63970"
RT = TOP + "/rt"                         # runtime assembled by hook/build_runtime.sh

BUTTON_ATTACK, BUTTON_USE_HOLDABLE = 1, 4
PMF_DUCKED = 1
MOVES = {0: (0, 0), 1: (127, 0), 2: (-127, 0), 3: (0, -127), 4: (0, 127)}
TEAMS = {0: "free", 1: "red", 2: "blue", 3: "spectator"}
UNITS_PER_M = 32.0                       # 56 unit tall body read as 1.75 m (approximate)
EYE_HEIGHT = 26.0                        # DEFAULT_VIEWHEIGHT, above the origin
ASPECT = 4.0 / 3.0
# cg_fov 90 is horizontal at 4:3 in the client; the vertical angle follows.
FOV_V = 2.0 * math.degrees(math.atan(1.0 / ASPECT))
BOT_NAMES = ["Angelyss", "Arachna", "Major", "Sarge", "Gargoyle", "Kyonshi", "Liz", "Merman"]

WEAPONS = {0: "none", 1: "gauntlet", 2: "machinegun", 3: "shotgun", 4: "grenade_launcher",
           5: "rocket_launcher", 6: "lightning", 7: "railgun", 8: "plasmagun", 9: "bfg",
           10: "grappling_hook", 11: "nailgun", 12: "prox_launcher", 13: "chaingun"}

CFG = """set sv_pure 0
set sv_cheats 0
set sv_hostname ufa
set sv_maxclients 16
set g_gametype {gametype}
set g_log ""
set g_doWarmup 0
set fraglimit {fraglimit}
set timelimit {timelimit}
set bot_nochat 1
set bot_enable 1
set thesis_kticks {kticks}
"""


def memory_guard() -> None:
    """The brief's guard script. Exit 1 means start nothing."""
    if not IS_WINDOWS:
        return
    r = subprocess.run(["powershell", "-NoProfile", "-File", r"D:\fps-slr\adapters\memguard.ps1"],
                       capture_output=True, text=True, timeout=700)
    if r.returncode != 0:
        raise RuntimeError("memory guard refused: " + r.stdout.strip())


class QuakeJSAdapter(Adapter):
    name = "quakejs"
    tier = "T1"
    engine = "id Tech 3 (ioquake3 under Emscripten, QuakeJS ioq3ded.js on Node, QVM hook)"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self._procs = ProcessGroup("quakejs-aux")
        self._server: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._pop: Any = None
        self._closed = False
        self._self_last: dict[str, Any] = {}
        self._t0 = 0
        self._tick = 0
        self._was_alive: bool | None = None
        self._inter = False
        self._log = ""
        self._boot_seed: int | None = None
        self._fresh = False
        self._items: list[dict[str, Any]] = []
        self._last: dict[str, Any] = {}
        self.ctl_port = 0
        self.net_port = 0

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"map": "oa_dm1", "gametype": 0, "bots": 3, "bot_skill": 3, "sv_fps": 52,
                    "kticks": 7, "fraglimit": 0, "timelimit": 0,
                    "connect_timeout": 60.0, "io_timeout": 60.0, "max_steps": 0,
                    "spawn_steps": 60, "bot_settle_steps": 8}
        self.cfg.update(config or {})
        self._closed = False
        c = self.cfg
        os.makedirs(os.path.join(WORK_WIN, "logs"), exist_ok=True)
        cfg = CFG.format(**{k: c[k] for k in ("gametype", "fraglimit", "timelimit", "kticks")})
        run_wsl(f"cat > {RT}/home/baseoa/ufa_env.cfg <<'UFAEOF'\n{cfg}UFAEOF\n",
                timeout=30, check=True)
        if not c.get("skip_memory_guard"):
            memory_guard()
        self._boot(seed)

    def _boot(self, seed: int) -> None:
        c = self.cfg
        self._stop_server()
        self.ctl_port = find_free_port(PORT_LO, PORT_HI, kind="tcp")
        self.net_port = find_free_port(self.ctl_port + 1, PORT_HI, kind="tcp")
        self._log = os.path.join(WORK_WIN, "logs", "server.log")
        with open(self._log, "w", encoding="ascii"):
            pass                                  # the log of the last boot only
        argv = ["node", "--no-deprecation", "ioq3ded_ufa.js", "+set", "fs_homepath", "home",
                "+set", "fs_basepath", "home", "+set", "com_basegame", "baseoa",
                "+set", "dedicated", "1", "+set", "net_ip", "127.0.0.1",
                "+set", "net_port", str(self.net_port),
                "+set", "com_hunkMegs", "128", "+set", "sv_fps", str(c["sv_fps"]),
                "+set", "thesis_port", str(self.ctl_port),
                "+set", "thesis_seed", str(max(1, int(seed))),
                "+exec", "ufa_env.cfg", "+map", str(c["map"])]
        self._server = ProcessGroup("quakejs")
        self._pop = self._server.start(argv, wsl=True, cwd=RT, log_path=self._log,
                                       env={"UFA_PORT": str(self.ctl_port), "UFA_SEED": str(max(1, int(seed))),
                                            "UFA_QUIET": "1"})
        # The relay accepts early and then drops, so wait for the host's own line first.
        t0 = time.monotonic()
        while True:
            with open(self._log, "r", encoding="latin1") as fh:
                if "UFA host listening" in fh.read():
                    break
            if self._pop.poll() is not None or time.monotonic() - t0 > float(c["connect_timeout"]):
                raise RuntimeError("server did not reach the hook; see " + self._log)
            time.sleep(0.05)
        self._ch = JsonLineChannel.connect(
            "127.0.0.1", self.ctl_port, timeout=float(c["connect_timeout"]),
            io_timeout=float(c["io_timeout"]), alive=lambda: self._pop.poll() is None)
        noop = "0 0 0 0 0 0 0"
        st = self._line("ACT " + noop)
        for _ in range(int(c["spawn_steps"])):
            if (st.get("agent") or {}).get("spawned"):
                break
            st = self._line("ACT " + noop)
        else:
            raise RuntimeError("agent never spawned; see " + self._log)
        self._items = self._line("ITEMS").get("items", [])
        for i in range(int(c["bots"])):
            st = self._line(f"CMD addbot {BOT_NAMES[i % len(BOT_NAMES)]} {int(c['bot_skill'])}")
        for _ in range(int(c["bot_settle_steps"])):
            st = self._line("ACT " + noop)
        self._last = st
        self._boot_seed = int(seed)
        self._fresh = True

    def _stop_server(self) -> None:
        ch, srv = self._ch, self._server
        self._ch, self._server = None, None
        if ch is not None:
            try:
                ch.sock.settimeout(2.0)
                ch.sock.sendall(b"QUIT\n")
                if self._pop is not None:
                    self._pop.wait(timeout=2.0)
            except Exception:
                pass
            ch.close()
        if srv is not None:
            srv.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._stop_server()
        except Exception:
            pass
        try:
            self._procs.close()
        except Exception:
            pass

    # ---------------------------------------------------------------- wire
    def _line(self, text: str) -> dict[str, Any]:
        assert self._ch is not None
        self._ch.sock.settimeout(self._ch.io_timeout)
        self._ch.sock.sendall((text + "\n").encode("ascii"))
        return self._ch.recv()

    @staticmethod
    def _encode(a: Action) -> str:
        fwd, rgt = MOVES[a.move]
        up = 127 if a.jump else (-127 if a.crouch else 0)
        buttons = (BUTTON_ATTACK if a.fire else 0) | (BUTTON_USE_HOLDABLE if a.use else 0)
        # id Tech: viewangles yaw grows to the left (as the contract), pitch grows DOWN.
        return (f"{fwd} {rgt} {up} {TURN_DEG[a.turn]:.2f} {-PITCH_DEG[a.pitch]:.2f} "
                f"{buttons} {1 if a.next_weapon else 0}")

    # ---------------------------------------------------------------- episode
    def reset(self, seed: int) -> dict[str, Any]:
        if not (self._fresh and self._boot_seed == int(seed)):
            self._boot(seed)
        self._fresh = False
        st = self._last
        for _ in range(int(self.cfg["spawn_steps"])):
            if (st.get("agent") or {}).get("alive"):
                break
            st = self._line("ACT 0 0 0 0 0 0 0")
        else:
            raise RuntimeError("agent never alive after boot; see " + self._log)
        self._t0 = int(st["time"])
        self._tick = 0
        self._was_alive = True
        self._inter = bool(st.get("intermission"))
        self._last = st
        evs = [make_event(EV_ROUND_START, 0, detail={"seed": int(seed), "map": self.cfg["map"]})]
        obs = self._to_canonical(st, evs)
        obs["extra"]["items"] = self._items
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        self._fresh = False
        st = self._line("ACT " + self._encode(action))
        self._tick += int(self.cfg["kticks"])
        self._last = st
        obs = self._to_canonical(st, self._events(st))
        return obs, obs["events"]

    # ---------------------------------------------------------------- conversion
    def _events(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        t = self._tick
        ag = st.get("agent") or {}
        cn = ag.get("cn")
        ev: list[dict[str, Any]] = []
        if ag.get("shots"):
            ev.append(make_event(EV_WEAPON_FIRED, t, source=cn, amount=float(ag["shots"]),
                                 detail=WEAPONS.get(ag.get("weapon"))))
        if ag.get("hits"):
            ev.append(make_event(EV_HIT, t, source=cn, amount=float(ag["hits"])))
        if ag.get("dmg_out"):
            ev.append(make_event(EV_DAMAGE_DEALT, t, source=cn, amount=float(ag["dmg_out"])))
        if ag.get("dmg_in"):
            ev.append(make_event(EV_DAMAGE_TAKEN, t, target=cn, amount=float(ag["dmg_in"])))
        if ag.get("d_kills"):
            ev.append(make_event(EV_KILL, t, source=cn, target=ag.get("last_victim"),
                                 amount=float(ag["d_kills"]), detail={"mod": ag.get("last_mod")}))
        if ag.get("d_deaths"):
            ev.append(make_event(EV_DEATH, t, source=ag.get("killed_by"), target=cn,
                                 amount=float(ag["d_deaths"]), detail={"mod": ag.get("last_mod")}))
        if ag.get("d_pickups"):
            ev.append(make_event(EV_PICKUP, t, target=cn, amount=float(ag["d_pickups"])))
        if "pos" in ag:
            alive = bool(ag.get("alive"))
            if alive and self._was_alive is False:
                ev.append(make_event(EV_RESPAWN, t, target=cn))
            self._was_alive = alive
        inter = bool(st.get("intermission"))
        if inter and not self._inter:
            ev.append(make_event(EV_ROUND_END, t, detail={"intermission": True}))
        self._inter = inter
        return ev

    def _to_canonical(self, st: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        ag = st.get("agent") or {}
        if "pos" in ag:
            self._self_last = ag
        src = self._self_last
        yaw, pitch = (src.get("ang") or [0.0, 0.0])[:2]
        me = {
            "pos": [float(v) for v in (src.get("pos") or [0.0, 0.0, 0.0])],
            "yaw_deg": wrap_deg(float(yaw)),
            "pitch_deg": max(-90.0, min(90.0, -wrap_deg(float(pitch)))),
            "vel": [float(v) for v in src["vel"]] if src.get("vel") else None,
            "hp": float(src.get("hp", 0)),
            "hp_max": float(src["hpmax"]) if "hpmax" in src else None,
            "armor": float(src["armor"]) if "armor" in src else None,
            "weapon": WEAPONS.get(src.get("weapon")) if "weapon" in src else None,
            "ammo_mag": None,
            "ammo_reserve": int(src["ammo"]) if "ammo" in src else None,
            "alive": bool(ag.get("alive")),
            "crouched": bool(int(src["pmf"]) & PMF_DUCKED) if "pmf" in src else None,
            "fov_deg": FOV_V,
        }
        gt = int(self.cfg.get("gametype", 0))
        my_team = src.get("team")
        actors = []
        for p in st.get("players") or []:
            t = p.get("team")
            actors.append({"id": p["cn"], "kind": "bot" if p.get("bot") else "player",
                           "team": TEAMS.get(t, str(t)), "pos": [float(v) for v in p["pos"]],
                           "hp": float(p["hp"]), "alive": bool(p["alive"]),
                           "hostile": True if gt in (0, 1, 2) else t != my_team, "los": bool(p.get("los")),
                           "name": p.get("name")})
        done, reason = False, None
        if st.get("intermission"):
            done, reason = True, "intermission"
        ms = int(self.cfg.get("max_steps") or 0)
        if ms and self._tick >= ms * int(self.cfg["kticks"]):
            done, reason = True, "max_steps"
        return {
            "tick": self._tick,
            "game_time_s": round((int(st["time"]) - self._t0) / 1000.0, 4),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": self.cfg.get("map"), "team": TEAMS.get(my_team), "server_time_ms": st.get("time"),
                      "eye_height_now": float(src["vh"]) if "vh" in src else EYE_HEIGHT,
                      "score": src.get("score"), "kills": src.get("kills"),
                      "deaths": src.get("deaths"), "rays": src.get("rays"),
                      "onground": bool(src.get("ground")), "weapons_mask": src.get("weapons"),
                      "weapon_state": src.get("wstate"), "powerups_mask": src.get("powerups"),
                      "holdable": src.get("holdable"), "acc_hits": src.get("acc_hits"),
                      "acc_shots": src.get("acc_shots"), "items_up": st.get("items_up")},
        }

    # ---------------------------------------------------------------- scripted aimer
    @staticmethod
    def aim_action(obs: dict[str, Any], *, move: bool = True) -> Action:
        """Turn and pitch toward the nearest live hostile with los, firing when close to it.

        Uses contract actions only, so it proves that shots land through the same
        action surface the policy has. Also used for the screenshot.
        """
        me = obs["self"]
        eye = float((obs.get("extra") or {}).get("eye_height_now") or EYE_HEIGHT)
        best, bd = None, 1e18
        for a in obs["actors"]:
            if a["alive"] and a.get("los"):
                d = math.dist(a["pos"], me["pos"])
                if d < bd:
                    best, bd = a, d
        if best is None:
            return Action(move=1 if move else 0, turn=2)
        dx, dy = best["pos"][0] - me["pos"][0], best["pos"][1] - me["pos"][1]
        dz = best["pos"][2] + 10.0 - (me["pos"][2] + eye)
        want = math.degrees(math.atan2(dy, dx))
        dyaw = wrap_deg(want - me["yaw_deg"])
        dp = math.degrees(math.atan2(dz, math.hypot(dx, dy))) - me["pitch_deg"]
        turn = 0
        if abs(dyaw) > 14.0:
            turn = 3 if dyaw > 0 else 4
        elif abs(dyaw) > 4.0:
            turn = 1 if dyaw > 0 else 2
        pitch = 0 if abs(dp) < 4.6 else (1 if dp > 0 else 2)
        return Action(turn=turn, pitch=pitch, fire=1 if abs(dyaw) < 12.0 else 0)

    # ---------------------------------------------------------------- screenshot
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """First person view of the agent, from the QuakeJS browser client.

        The server renders nothing, so the engine's own client runs in headless Chromium with
        software WebGL, joins over the engine's WebSocket transport and follows the agent's
        slot. The server only runs while we step, so the scripted aimer steps at real time here.
        """
        if self._ch is None:
            return False
        cn = self._self_last.get("cn", 0)
        http_port = find_free_port(self.net_port + 1, PORT_HI, kind="tcp")
        view = 'set ufa_f "follow %d; wait 200; vstr ufa_f"\nvstr ufa_f\n' % cn
        out, trig = f"{TOP}/shot.png", f"{TOP}/shot.now"
        run_wsl(f"rm -f {out} {trig}; cat > {RT}/home/baseoa/ufa_view.cfg <<'UFAEOF'\n{view}UFAEOF\n",
                timeout=30, check=True)
        logs = os.path.join(WORK_WIN, "logs")
        argv = ["node", "view_client.js", str(http_port), str(self.net_port), str(cn), out, trig,
                f"{TOP}/client.log"]
        pop = self._procs.start(argv, wsl=True, cwd=RT, log_path=os.path.join(logs, "view.log"),
                                env={"UFA_CHROME": CHROME})
        t0 = time.monotonic()
        wait_s = float(self.cfg.get("shot_wait_s", 240.0))
        obs = self._to_canonical(self._last, [])
        follow_t = None
        ok = False
        while time.monotonic() - t0 < wait_s and pop.poll() is None:
            ts = time.monotonic()
            obs, _ = self.step(self.aim_action(obs))
            if any(p.get("name") == "ufa_view" for p in self._last.get("players") or []):
                self._last = self._line("CMD forceteam ufa_view spectator")
                follow_t = follow_t or time.monotonic()
            if (follow_t and time.monotonic() - follow_t > float(self.cfg.get("shot_settle_s", 25.0))
                    and obs["self"]["alive"] and any(a.get("los") and a["alive"] for a in obs["actors"])):
                run_wsl(f"touch {trig}", timeout=30, check=True)
                t1 = time.monotonic()
                while pop.poll() is None and time.monotonic() - t1 < 30.0:
                    time.sleep(0.2)
                break
            time.sleep(max(0.0, 0.133 - (time.monotonic() - ts)))
        r = run_wsl(f"test -s {out} && base64 -w0 {out}", timeout=60)
        data = getattr(r, "stdout", "") or ""
        if data:
            with open(path, "wb") as fh:
                fh.write(base64.b64decode(data))
            ok = True
        return ok

    # ---------------------------------------------------------------- report
    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier="T1", engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "absent", "self.ammo_reserve": "authoritative",
                 "self.alive": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=ASPECT,
            notes="QuakeJS engine on OpenArena 0.8.8 data, not on Quake III demo data. Lockstep from the "
                  "JS host on a virtual clock: 7 frames of 19 ms, 133 ms a control step. Reset "
                  "relaunches the process with seeded RNGs. fov_deg is the client default cg_fov 90 "
                  "at 4:3, constant, because the contract has no zoom. extra.eye_height_now follows crouch.")


ADAPTER_CLASS = QuakeJSAdapter
