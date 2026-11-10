"""UFA adapter for Warsow 2.1.2 (uid N0036), tier T1, Qfusion (id Tech 2 derived).

The shipped Linux dedicated server wsw_server.x86_64 runs in WSL Ubuntu with its game module
replaced by one rebuilt from tag warsow_2_1_0 plus the guarded hook in hook/ufa_hook.cpp. The
hook is inert unless UFA_PORT is set. Armed, it owns the game frame loop, runs 8 game frames
per control step and drives the first bot slot from the wire. See ADAPTER.md.

Wire, one line each way:
    -> [0]                                  lead in to live play
    -> [1,mv,turn,pitch,fire,jump,crouch,nextw,dyaw_centi,dpitch_centi]   one control step
    -> [3]                                  hand the frame loop back to the engine (viewer)
    -> [4]                                  exit
    <- one JSON line of authoritative state

An episode reset is a process relaunch, because rand() is seeded once at G_Init.
"""
from __future__ import annotations

import math
import os
import shlex
import time
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import (Action, EV_ROUND_START, PITCH_DEG, TURN_DEG, make_event, wrap_deg)

PORT_LO, PORT_HI = 41400, 41420          # assignment block, 41400 to 41419
XVFB_DISPLAY = 370
TOP = "/root/ufa-N0036"
RT = TOP + "/rt"                         # copy of the release with only the game module changed
PRELOAD = TOP + "/ufa_preload.so"        # hook/ufa_preload.c: no internet, per-thread rand()
WORK_WIN = r"D:\fps-slr\adapters\work\N0036"
EYE_HEIGHT = 30.0                        # playerbox_stand_viewheight in gs_pmove.c
# Centre of playerbox_stand (mins z -24, maxs z 40) above the origin that pos reports.
TARGET_HEIGHT = 8.0
CG_FOV = 100.0                           # the shipped "fov" cvar, horizontal at 4:3
ASPECT = 16.0 / 9.0                      # the 1280x720 viewer
# CalcFov(100, 640, 480), which AdjustFov keeps as the vertical angle on any wider screen.
FOV_V = 2.0 * math.degrees(math.atan(0.75 * math.tan(math.radians(CG_FOV) / 2.0)))
MATCH_PLAYTIME = 3

# The engine refuses more than a few dozen argv words, so the settings live in a cfg in the
# runtime copy. Every outbound path this engine has is switched off here.
CFG = """set sv_ip "127.0.0.1"
set sv_port "{net_port}"
set sv_ip6 "::1"
set sv_port6 "0"
set sv_public "0"
set sv_autoUpdate "0"
set masterservers ""
set masterservers_steam ""
set sv_uploads_baseurl ""
set sv_http "0"
set logconsole ""
set g_autorecord "0"
set sv_skilllevel "{skill}"
set g_gametype "dm"
set g_numbots "{numbots}"
"""
# Pass 3: g_timelimit, g_scorelimit, g_maplist and g_maprotation were set here (0, 0, map, 0),
# but the gametype init runs the shipped configs/server/gametypes/dm.cfg with EXEC_NOW after this
# cfg (g_gametypes.cpp:1987-1988), so they never took effect. The shipped dm.cfg values govern:
# g_timelimit 15, g_scorelimit 0, g_warmup_timelimit 1. The lines are removed so the cfg states
# only what is in force.

# The shipped client as a viewer: no update check, no master servers, no login, no sound.
VIEW_CFG = """set cl_checkForUpdate "0"
set masterservers ""
set masterservers_steam ""
set cl_mm_autologin "0"
set cl_downloads "0"
set cl_download_allow_modules "0"
set irc_autoConnect "0"
set vid_fullscreen "0"
set vid_width "1280"
set vid_height "720"
set vid_xpos "0"
set vid_ypos "0"
set s_module "0"
set name "ufa_view"
"""


class WarsowAdapter(Adapter):
    name = "warsow"
    tier = "T1"
    engine = "Qfusion (id Tech 2 derived), Warsow 2.1.2 server, game module rebuilt with a C++ hook"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self._procs = ProcessGroup("warsow-aux")
        self._server: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._pop: Any = None
        self._closed = False
        self._src: dict[str, Any] = {}
        self._f0 = 0
        self._t0 = 0.0
        self._last: dict[str, Any] = {}
        self._boot_seed: int | None = None
        self._fresh = False
        self._port_i = 0
        self.ctl_port = 0
        self.net_port = 0

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"map": "wdm2", "bots": 3, "skill": 1, "connect_timeout": 90.0, "io_timeout": 60.0,
                    "max_steps": 0, "argv_prefix": ["setarch", "x86_64", "-R"],
                    # rollout 2026-11-08: a bug build's runtime, home and log folder (default:
                    # the adapter's own, as before) and the injected-bug guard list, delivered
                    # as UFA_BUGS (empty = none, the default module has no reader for it)
                    "rt": RT, "home": TOP + "/home", "logs": TOP + "/logs", "ufa_bugs": []}
        self.cfg.update(config or {})
        self._closed = False
        os.makedirs(os.path.join(WORK_WIN, "logs"), exist_ok=True)
        run_wsl(f"mkdir -p {self.cfg['home']} {self.cfg['logs']}", timeout=30, check=True)
        self._boot(seed)

    def _boot(self, seed: int) -> None:
        c = self.cfg
        self._stop_server()
        # Sockets of the last server may linger, so walk the block.
        self._port_i = (self._port_i + 2) % 18
        self.net_port = find_free_port(PORT_LO + self._port_i, PORT_HI, kind="udp")
        self.ctl_port = find_free_port(self.net_port + 1, PORT_HI, kind="tcp")
        cfg = CFG.format(net_port=self.net_port, skill=c["skill"], numbots=int(c["bots"]) + 1, map=c["map"])
        rt, logs = str(c["rt"]), str(c["logs"])
        run_wsl(f"cat > {rt}/basewsw/ufa_env.cfg <<'UFAEOF'\n{cfg}UFAEOF\n", timeout=30, check=True)
        args = list(c.get("argv_prefix") or []) + [
            "./wsw_server.x86_64", "+set", "fs_usehomedir", "0", "+set", "fs_usedownloadsdir", "0",
            "+exec", "ufa_env.cfg", "+map", str(c["map"])]
        # Output goes to ext4 rather than down the wsl.exe pipe.
        cmd = f"exec {' '.join(shlex.quote(a) for a in args)} > {logs}/server.log 2>&1"
        env = {"UFA_PORT": self.ctl_port, "UFA_SEED": max(1, int(seed)), "HOME": str(c["home"]),
               "LD_LIBRARY_PATH": rt + "/libs", "LD_PRELOAD": PRELOAD}
        if rt != RT:
            bugs = c.get("ufa_bugs") or []
            if isinstance(bugs, str):
                bugs = [b for b in bugs.replace(";", ",").replace(" ", ",").split(",") if b]
            env["UFA_BUGS"] = ",".join(str(b) for b in bugs)
        self._server = ProcessGroup("warsow")
        self._pop = self._server.start(["bash", "-c", cmd], wsl=True, cwd=rt, env=env)
        deadline = time.monotonic() + float(c["connect_timeout"])
        while time.monotonic() < deadline:          # the relay accepts early, so poll inside WSL
            if self._pop.poll() is not None:
                raise RuntimeError(f"server exited during boot; see {logs}/server.log")
            r = run_wsl(f"ss -ltn 'sport = :{self.ctl_port}' | grep -c LISTEN", timeout=20)
            if r.stdout.strip().startswith("1"):
                break
            time.sleep(0.1)
        else:
            raise TimeoutError(f"hook never listened; see {logs}/server.log")
        self._ch = JsonLineChannel.connect(
            "127.0.0.1", self.ctl_port, timeout=20.0, io_timeout=float(c["io_timeout"]),
            alive=lambda: self._pop.poll() is None)
        st = self._req([0])
        if st.get("match") != MATCH_PLAYTIME or not (st.get("self") or {}).get("alive"):
            raise RuntimeError(f"no live play after the lead in: match={st.get('match')}")
        self._last = st
        self._boot_seed = int(seed)
        self._fresh = True

    def _stop_server(self) -> None:
        ch, srv = self._ch, self._server
        self._ch, self._server = None, None
        if ch is not None:
            try:
                ch.sock.settimeout(2.0)
                ch.sock.sendall(b"[4]\n")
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
    def _req(self, msg: list[int]) -> dict[str, Any]:
        assert self._ch is not None
        return self._ch.request(msg)

    @staticmethod
    def _encode(a: Action) -> list[int]:
        # The hook spreads (dyaw, dpitch) evenly over the step's 8 game frames (a rate, ruling
        # R10). A continuous look replaces the discrete turn and pitch, which are then 0.
        if a.look is not None:
            dy, dp = float(a.look[0]), float(a.look[1])
        else:
            dy, dp = TURN_DEG[a.turn], PITCH_DEG[a.pitch]
        return [1, a.move, 0, 0, a.fire, a.jump, a.crouch, a.next_weapon,
                int(round(dy * 100)), int(round(dp * 100))]

    @staticmethod
    def _who(x: Any) -> Any:
        # The hook names the agent body "agent"; the contract names it "self".
        return "self" if x == "agent" else x

    # ---------------------------------------------------------------- episode
    def reset(self, seed: int) -> dict[str, Any]:
        if not (self._fresh and self._boot_seed == int(seed)):
            self._boot(seed)
        self._fresh = False
        st = self._last
        self._f0 = int(st["frame"])
        self._t0 = float(st["time_ms"])
        evs = [make_event(EV_ROUND_START, 0, detail={"seed": int(seed), "map": self.cfg["map"]})]
        return self._to_canonical(st, evs)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        self._fresh = False
        st = self._req(self._encode(action))
        self._last = st
        evs = [make_event(e["type"], int(e["tick"]) - self._f0, source=self._who(e["source"]),
                          target=self._who(e["target"]) or None, amount=float(e["amount"]) or None,
                          detail=e["detail"] or None) for e in st.get("events") or []]
        obs = self._to_canonical(st, evs)
        return obs, obs["events"]

    # ---------------------------------------------------------------- conversion
    def _to_canonical(self, st: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        if "self" in st:
            self._src = st["self"]
        s = self._src
        ammo = int(s.get("ammo", -1))
        me = {
            "pos": [float(v) for v in s.get("p", (0.0, 0.0, 0.0))],
            "yaw_deg": wrap_deg(float(s.get("yaw", 0.0))),
            "pitch_deg": max(-90.0, min(90.0, -wrap_deg(float(s.get("pitch", 0.0))))),
            "vel": [float(v) for v in s.get("v", (0.0, 0.0, 0.0))],
            "hp": float(s.get("hp", 0.0)),
            "hp_max": float(s["maxhp"]) if "maxhp" in s else None,
            "armor": float(s["armor"]) if "armor" in s else None,
            "weapon": s.get("weapon") or None,
            "ammo_mag": ammo if ammo >= 0 else None,
            "ammo_reserve": None,
            "alive": bool(s.get("alive")),
            "crouched": bool(s.get("duck")),
            "fov_deg": FOV_V,
        }
        actors = [{"id": a["id"], "kind": "bot", "team": str(a["team"]),
                   "pos": [float(v) for v in a["p"]], "hp": float(a["hp"]), "alive": bool(a["alive"]),
                   "hostile": True, "los": bool(a["los"]), "name": a.get("name")}
                  for a in st.get("actors") or []]
        tick = int(st["frame"]) - self._f0
        done, reason = bool(st.get("done")), st.get("why") or None
        ms = int(self.cfg.get("max_steps") or 0)
        if ms and tick >= ms * 8:
            done, reason = True, "max_steps"
        return {
            "tick": tick,
            "game_time_s": round((float(st["time_ms"]) - self._t0) / 1000.0, 4),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": self.cfg.get("map"), "level_frame": st.get("frame"),
                      "level_time_ms": st.get("time_ms"), "match_state": st.get("match"),
                      "eye_height_now": float(s.get("vh", EYE_HEIGHT)), "score": s.get("score"),
                      # rollout 2026-11-08, only on a runtime with bugs/apply_obs_rollout.py
                      **({"spawn_n": int(s["spn"]), "spawn": {"yaw": s.get("spyaw")},
                          "multifrag_count": s.get("mfc")} if "spn" in s else {}),
                      # rollout 2026-11-09, only on a runtime with the second group of
                      # bugs/apply_obs_rollout.py: armour item entities placed by the map
                      **({"items": [{"id": str(i["id"]), "kind": i.get("cls"),
                                     "pos": [float(v) for v in i["p"]], "available": bool(i.get("av"))}
                                    for i in st["items"]]} if "items" in st else {})},
        }

    # ---------------------------------------------------------------- scripted aimer
    @staticmethod
    def aim_action(obs: dict[str, Any], *, move: bool = True) -> Action:
        """Contract actions only: turn and pitch toward the nearest live enemy with los, and fire."""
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
        elif abs(dyaw) > 4.6:
            turn = 1 if dyaw > 0 else 2
        pitch = 0 if abs(dp) < 4.6 else (1 if dp > 0 else 2)
        return Action(move=1 if move and bd > 200 else 0, turn=turn, pitch=pitch,
                      fire=1 if abs(dyaw) < 12.0 else 0)

    @staticmethod
    def _enemy_ahead(obs: dict[str, Any]) -> bool:
        me = obs["self"]
        for a in obs["actors"]:
            if a["alive"] and a.get("los"):
                want = math.degrees(math.atan2(a["pos"][1] - me["pos"][1], a["pos"][0] - me["pos"][0]))
                if abs(wrap_deg(want - me["yaw_deg"])) < 20.0:
                    return True
        return False

    # ---------------------------------------------------------------- screenshot
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """The agent's first person view, rendered by the shipped client on the virtual display.

        The hook hands the frame loop back to the engine, which then runs in real time, a
        spectator client joins, and the hook points it at the agent. The run is over after
        this: a later reset relaunches the server.
        """
        if self._ch is None:
            return False
        xv = Xvfb(XVFB_DISPLAY, self._procs, width=1280, height=720)
        xv.start()
        self._req([3])
        self._fresh = False
        vhome = TOP + "/vhome"
        port = find_free_port(self.ctl_port + 1, PORT_HI, kind="udp")
        run_wsl(f"cat > {RT}/basewsw/ufa_view.cfg <<'UFAEOF'\n{VIEW_CFG}UFAEOF\n", timeout=30, check=True)
        args = list(self.cfg.get("client_prefix") or []) + [
            "./warsow.x86_64", "+set", "fs_usehomedir", "0", "+set", "fs_usedownloadsdir", "0",
            "+set", "cl_checkForUpdate", "0", "+set", "cl_mm_autologin", "0",
            "+set", "cl_port", str(port), "+exec", "ufa_view.cfg",
            "+connect", f"127.0.0.1:{self.net_port}"]
        env = dict(xv.env(), LIBGL_ALWAYS_SOFTWARE="1", HOME=vhome, LD_LIBRARY_PATH=RT + "/libs",
                   LD_PRELOAD=PRELOAD)
        cmd = f"mkdir -p {vhome}; exec {' '.join(shlex.quote(a) for a in args)} > {TOP}/logs/client.log 2>&1"
        pop = self._procs.start(["bash", "-c", cmd], wsl=True, cwd=RT, env=env)
        t0 = time.monotonic()
        wait_s = float(self.cfg.get("shot_wait_s", 150.0))
        min_s = float(self.cfg.get("shot_min_s", 60.0))
        ok, best = False, 0
        obs = self._to_canonical(self._last, [])
        while time.monotonic() - t0 < wait_s and pop.poll() is None:
            self._ch.send(self._encode(self.aim_action(obs)))
            st = self._ch.recv()
            obs = self._to_canonical(st, [])
            time.sleep(0.133)
            if time.monotonic() - t0 > min_s and obs["self"]["alive"] and self._enemy_ahead(obs):
                ok = xv.screenshot(path)
                best += 1
                if best >= 2:
                    break
        if not ok and pop.poll() is None:
            ok = xv.screenshot(path)
        return ok

    # ---------------------------------------------------------------- report
    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier="T1", engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "absent",
                 "self.alive": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=32.0, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=ASPECT, look=True, target_height=TARGET_HEIGHT,
            notes="Lockstep inside the game module: 8 game frames per step, 133 or 134 ms in turn, "
                  "133.33 ms on average on level.time. Reset relaunches the server with a seeded "
                  "rand(). fov_deg is the vertical angle derived from the shipped fov 100; the "
                  "contract has no zoom action, so it stays constant. extra.eye_height_now follows "
                  "crouch. reload and use do not exist in this game. Warsow has no magazines: "
                  "ammo_mag is the weapon's ammo count, null for the gunblade's free attack. "
                  "look is applied as a rate, dyaw/8 and dpitch/8 per game frame. "
                  "game_time_s is level.time, the game module's own clock.")


ADAPTER_CLASS = WarsowAdapter
