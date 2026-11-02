"""UFA adapter for Urban Terror 4.3.4 (uid R52793), tier T1 in the ENGINE, id Tech 3 family.

The game logic is the closed qagame.qvm. The engine is GPL, so the hook sits there:
hook/thesis_ctl.c is built into a dedicated server from ioq3-for-UrbanTerror-4 and is
inert unless the cvar thesis_port is set. The unmodified QVM runs on it. The hook opens
a loopback TCP port, runs one control step per line, gives one client slot usercmds
through the stock SV_ClientThink path, and answers with one JSON line of authoritative
state, including the game's own log text tapped at the G_FS_WRITE syscall. See ADAPTER.md.

Wire, one line each way:
    -> "ACT <fwd> <right> <up> <dyaw> <dpitch> <buttons> <weapon>"
    -> "CMD <console text>"   (no-op step, the text goes to the server console)
    -> "CC <client command>"  (no-op step, a client command from the agent)
    -> "QUIT"
    <- one JSON line

An episode reset is a process relaunch, the determinism safe choice.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import time
from typing import Any, Mapping

from ufa.base import (Adapter, IS_WINDOWS, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import (Action, EV_DAMAGE_DEALT, EV_DAMAGE_TAKEN, EV_DEATH, EV_HIT, EV_KILL,
                          EV_PICKUP, EV_RESPAWN, EV_ROUND_END, EV_ROUND_START, EV_WEAPON_FIRED,
                          PITCH_DEG, TURN_DEG, make_event, wrap_deg)

PORT_LO, PORT_HI = 41340, 41360          # assignment block, 41340 to 41359
XVFB_DISPLAY = 367
WORK_WIN = r"D:\fps-slr\adapters\work\R52793"
TOP = "/root/ufa-R52793"
RT = TOP + "/rt"                         # runtime assembled by hook/build_runtime.sh
HOME = TOP + "/home"
VHOME = TOP + "/vhome"
MEMGUARD = r"D:\fps-slr\adapters\memguard.ps1"

BUTTON_ATTACK, BUTTON_RELOAD, BUTTON_INTERACT = 1, 1 << 5, 1 << 7   # +attack, +button5, +button7
PMF_DUCKED = 1
PM_DEAD = 3
EV_FIRE_WEAPON = "31"                    # UrT event number, found by measurement
MOVES = {0: (0, 0), 1: (127, 0), 2: (-127, 0), 3: (0, -127), 4: (0, 127)}
TEAMS = {0: "free", 1: "red", 2: "blue", 3: "spectator"}
UNITS_PER_M = 32.0                       # approximate, the stock id Tech reading
FRAME_MS = 50                            # the closed QVM forces sv_fps 20 ("sv_fps must be 20")
EYE_HEIGHT = 38.0                        # measured viewheight standing, 20 crouched
ASPECT = 4.0 / 3.0
FOV_V = 2.0 * math.degrees(math.atan(1.0 / ASPECT))   # cg_fov 90 horizontal at 4:3
BOT_NAMES = ["boa", "cheetah", "cobra", "chicken", "bleach", "buzz", "adrastos", "boa"]
# ps.powerups[slot] packs id | bullets << 8 | mode << 16 | clips << 24 (measured).
WEAPONS = {1: "knife", 2: "beretta", 3: "deagle", 4: "spas12", 5: "mp5k", 6: "ump45", 7: "hk69",
           8: "lr300", 9: "g36", 10: "psg1", 11: "grenade_he", 12: "grenade_flash",
           13: "grenade_smoke", 14: "sr8", 15: "ak103", 16: "bomb", 17: "negev"}
WORLD = 1022                             # attacker number the log uses for the world

RE_HIT = re.compile(r"Hit: (\d+) (\d+) (\d+) (\d+):\s*(.*)$")
RE_KILL = re.compile(r"Kill: (\d+) (\d+) (\d+):\s*(.*)$")
RE_ITEM = re.compile(r"Item: (\d+) (\S+)")
RE_SPAWN = re.compile(r"ClientSpawn: (\d+)")

CFG = """set sv_pure 0
set vm_game 2
set sv_hostname ufa
set sv_maxclients 16
set sv_privateClients 0
set sv_fps 20
set sv_timeout 3600
set sv_floodprotect 0
set g_gametype {gametype}
set g_log games.log
set g_logsync 1
set g_loghits 1
set g_warmup 0
set fraglimit {fraglimit}
set timelimit {timelimit}
set g_inactivity 0
set g_allowVote 0
set bot_nochat 1
set bot_enable 1
set bot_minplayers 0
set com_hunkmegs 192
set thesis_kticks {kticks}
set thesis_team {team}
set thesis_gear {gear}
"""


def memory_guard() -> None:
    """The project's guard script: fails closed when it never reaches 6 GB free."""
    if not IS_WINDOWS:
        return
    r = subprocess.run(["powershell.exe", "-NoProfile", "-File", MEMGUARD],
                       capture_output=True, text=True, timeout=660)
    if r.returncode != 0:
        raise RuntimeError("memory guard refused the launch: " + r.stdout.strip())


class UrbanTerrorAdapter(Adapter):
    name = "urban_terror_4_ioq3_engine"
    tier = "T1"
    engine = "id Tech 3 (ioq3-for-UrbanTerror-4 dae9981, engine hook, closed UrT 4.3.4 QVM)"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self._procs = ProcessGroup("urt-aux")
        self._server: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._pop: Any = None
        self._closed = False
        self._self_last: dict[str, Any] = {}
        self._t0 = 0
        self._tick = 0
        self._steps = 0
        self._was_alive: bool | None = None
        self._ended = False
        self._log = ""
        self._boot_seed: int | None = None
        self._fresh = False
        self._last: dict[str, Any] = {}
        self._hp: dict[int, float] = {}
        self._my_hp: float | None = None
        self._weapon_hold = 0
        self._kills = 0
        self._deaths = 0
        self._hits = 0
        self._shots = 0
        self.ctl_port = 0
        self.net_port = 0

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"map": "ut4_abbey", "gametype": 0, "bots": 3, "bot_skill": 3,
                    "kticks": 0, "fraglimit": 0, "timelimit": 0, "team": "free", "gear": "GLAARWV",
                    "connect_timeout": 90.0, "io_timeout": 60.0, "max_steps": 0,
                    "spawn_steps": 60, "bot_settle_steps": 8,
                    "argv_prefix": ["setarch", "x86_64", "-R"]}
        self.cfg.update(config or {})
        self._closed = False
        c = self.cfg
        os.makedirs(os.path.join(WORK_WIN, "logs"), exist_ok=True)
        cfg = CFG.format(**{k: c[k] for k in ("gametype", "fraglimit", "timelimit",
                                              "kticks", "team", "gear")})
        run_wsl(f"mkdir -p {HOME}/q3ut4; cat > {HOME}/q3ut4/ufa_env.cfg <<'UFAEOF'\n{cfg}UFAEOF\n",
                timeout=30, check=True)
        if not c.get("skip_memory_guard"):
            memory_guard()
        self._boot(seed)

    def _wait_listen(self, port: int, timeout: float) -> None:
        """Poll ss inside WSL, because the Windows relay accepts early and then drops."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if self._pop.poll() is not None:
                raise ConnectionError("server died at boot; see " + self._log)
            r = run_wsl(f"ss -ltn 'sport = :{port}' | grep -c LISTEN", timeout=20)
            if r.stdout.strip() not in ("", "0"):
                return
            time.sleep(0.3)
        raise TimeoutError(f"nothing listening on {port}")

    def _boot(self, seed: int) -> None:
        c = self.cfg
        self._stop_server()
        self.ctl_port = find_free_port(PORT_LO, PORT_HI, kind="tcp")
        self.net_port = find_free_port(self.ctl_port + 1, PORT_HI, kind="udp")
        self._log = os.path.join(WORK_WIN, "logs", "server.log")
        with open(self._log, "w", encoding="ascii"):
            pass
        argv = list(c.get("argv_prefix") or []) + [f"{RT}/Quake3-UrT-Ded.x86_64",
                "+set", "fs_basepath", RT, "+set", "fs_homepath", HOME, "+set", "dedicated", "1",
                "+set", "net_ip", "127.0.0.1", "+set", "net_port", str(self.net_port),
                "+set", "thesis_port", str(self.ctl_port),
                "+set", "thesis_seed", str(max(1, int(seed))),
                "+exec", "ufa_env.cfg", "+map", str(c["map"])]
        self._server = ProcessGroup("urt")
        self._pop = self._server.start(argv, wsl=True, cwd=RT, log_path=self._log)
        self._wait_listen(self.ctl_port, float(c["connect_timeout"]))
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

    def _next_weapon_id(self) -> int:
        """The id of the next carried weapon slot, the UrT cmd.weapon value."""
        src = self._self_last
        pw = src.get("pw") or []
        ids = [p & 0xFF for p in pw if p & 0xFF]
        if not ids:
            return 0
        cur = int(src.get("weapon", 0))
        return ids[(cur + 1) % len(ids)]

    def _encode(self, a: Action) -> str:
        fwd, rgt = MOVES[a.move]
        up = 127 if a.jump else (-127 if a.crouch else 0)
        buttons = (BUTTON_ATTACK if a.fire else 0) | (BUTTON_INTERACT if a.use else 0) \
            | (BUTTON_RELOAD if a.reload else 0)
        if a.next_weapon:
            self._weapon_hold = self._next_weapon_id()
        # id Tech: viewangles yaw grows to the left (as the contract), pitch grows DOWN.
        return (f"{fwd} {rgt} {up} {TURN_DEG[a.turn]:.2f} {-PITCH_DEG[a.pitch]:.2f} "
                f"{buttons} {self._weapon_hold}")

    # ---------------------------------------------------------------- episode
    def reset(self, seed: int) -> dict[str, Any]:
        if not (self._fresh and self._boot_seed == int(seed)):
            self._boot(seed)
        self._fresh = False
        st = self._last
        for _ in range(int(self.cfg["spawn_steps"])):
            if self._alive(st.get("agent") or {}):
                break
            st = self._line("ACT 0 0 0 0 0 0 0")
        else:
            raise RuntimeError("agent never alive after boot; see " + self._log)
        self._t0 = int(st["time"])
        self._tick = 0
        self._steps = 0
        self._was_alive = True
        self._ended = False
        self._last = st
        self._hp = {}
        self._my_hp = None
        self._weapon_hold = 0
        self._kills = self._deaths = self._hits = self._shots = 0
        evs = [make_event(EV_ROUND_START, 0, detail={"seed": int(seed), "map": self.cfg["map"]})]
        obs = self._to_canonical(st, evs)
        self._seen_hp(st)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        self._fresh = False
        st = self._line("ACT " + self._encode(action))
        self._steps += 1
        self._tick = (int(st["time"]) - self._t0) // FRAME_MS   # 2, 3 or 3 frames per step
        self._last = st
        obs = self._to_canonical(st, self._events(st))
        return obs, obs["events"]

    # ---------------------------------------------------------------- conversion
    @staticmethod
    def _alive(ag: Mapping[str, Any]) -> bool:
        return bool(ag.get("spawned")) and ag.get("pmtype") != PM_DEAD and (ag.get("st") or [0] * 7)[6] > 0

    def _seen_hp(self, st: Mapping[str, Any]) -> None:
        self._hp = {int(p["cn"]): float(p["hp"]) for p in st.get("players") or []}

    def _events(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        t = self._tick
        ag = st.get("agent") or {}
        cn = ag.get("cn")
        ev: list[dict[str, Any]] = []
        now_hp = {int(p["cn"]): float(p["hp"]) for p in st.get("players") or []}
        fired = int((ag.get("ev") or {}).get(EV_FIRE_WEAPON, 0))
        if fired:
            self._shots += fired
            ev.append(make_event(EV_WEAPON_FIRED, t, source=cn, amount=float(fired),
                                 detail=self._weapon_name(ag)))
        team_game = int(self.cfg.get("gametype", 0)) not in (0, 1, 2)
        my_team = (ag.get("pe") or [None] * 4)[3]
        teams = {int(p["cn"]): p.get("team") for p in st.get("players") or []}
        hit_victims: set[int] = set()
        attackers: list[Any] = []
        for line in st.get("log") or []:
            m = RE_HIT.search(line)
            if m:
                vic, att, part, wid = (int(x) for x in m.groups()[:4])
                if att == cn and vic != cn:
                    friendly = team_game and teams.get(vic) == my_team
                    self._hits += 1
                    hit_victims.add(vic)
                    ev.append(make_event(EV_HIT, t, source=cn, target=vic, amount=1.0,
                                         detail={"part": part, "weapon": wid, "friendly": friendly}))
                if vic == cn:
                    attackers.append(att)
                continue
            m = RE_KILL.search(line)
            if m:
                att, vic, mod = (int(x) for x in m.groups()[:3])
                text = m.group(4).rsplit(" by ", 1)[-1].strip()
                if vic == cn:
                    self._deaths += 1
                    hazard = att in (WORLD, cn)
                    ev.append(make_event(EV_DEATH, t, source=None if hazard else att, target=cn, amount=1.0,
                                         detail={"mod": text, "hazard": hazard}))
                elif att == cn:
                    friendly = team_game and teams.get(vic) == my_team
                    if friendly:
                        ev.append(make_event(EV_HIT, t, source=cn, target=vic, amount=0.0,
                                             detail={"team_kill": True, "mod": text}))
                    else:
                        self._kills += 1
                        ev.append(make_event(EV_KILL, t, source=cn, target=vic, amount=1.0,
                                             detail={"mod": text}))
                continue
            m = RE_ITEM.search(line)
            if m:
                if int(m.group(1)) == cn:
                    ev.append(make_event(EV_PICKUP, t, target=cn, amount=1.0, detail=m.group(2)))
                continue
            if "Exit:" in line and not self._ended:
                self._ended = True
                ev.append(make_event(EV_ROUND_END, t, detail={"log": line.strip()}))
        # The log gives no damage amount, so it is the victim's health step, in percent.
        for vic in sorted(hit_victims):
            drop = self._hp.get(vic, 0.0) - now_hp.get(vic, 0.0)
            ev.append(make_event(EV_DAMAGE_DEALT, t, source=cn, target=vic, amount=max(drop, 0.0),
                                 detail="derived from the victim's health percent"))
        self._hp = now_hp
        if "st" in ag:
            hp = float(ag["st"][6])
            if self._my_hp is not None and hp < self._my_hp:
                src = attackers[0] if attackers else None
                ev.append(make_event(EV_DAMAGE_TAKEN, t, source=src, target=cn, amount=self._my_hp - hp,
                                     detail="hit" if attackers else "hazard, bleeding or fall"))
            self._my_hp = hp
            alive = self._alive(ag)
            if alive and self._was_alive is False:
                ev.append(make_event(EV_RESPAWN, t, target=cn))
            self._was_alive = alive
        return ev

    @staticmethod
    def _slot(ag: Mapping[str, Any]) -> int:
        pw = ag.get("pw") or []
        w = int(ag.get("weapon", 0))
        return pw[w] if 0 <= w < len(pw) else 0

    def _weapon_name(self, ag: Mapping[str, Any]) -> str | None:
        wid = self._slot(ag) & 0xFF
        return WEAPONS.get(wid, f"id{wid}") if wid else None

    def _to_canonical(self, st: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        ag = st.get("agent") or {}
        if "pos" in ag:
            self._self_last = ag
        src = self._self_last
        yaw, pitch = (src.get("ang") or [0.0, 0.0])[:2]
        stats = src.get("st") or [0] * 16
        slot = self._slot(src)
        me = {
            "pos": [float(v) for v in (src.get("pos") or [0.0, 0.0, 0.0])],
            "yaw_deg": wrap_deg(float(yaw)),
            "pitch_deg": max(-90.0, min(90.0, -wrap_deg(float(pitch)))),
            "vel": [float(v) for v in src["vel"]] if src.get("vel") else None,
            "hp": float(stats[6]),
            "hp_max": 100.0,
            "armor": None,
            "weapon": self._weapon_name(src),
            "ammo_mag": (slot >> 8) & 0xFF,
            "ammo_reserve": (slot >> 24) & 0xFF,
            "alive": self._alive(ag),
            "crouched": bool(int(src["pmf"]) & PMF_DUCKED) if "pmf" in src else None,
            "fov_deg": FOV_V,
        }
        gt = int(self.cfg.get("gametype", 0))
        my_team = (src.get("pe") or [None] * 4)[3]
        actors = []
        for p in st.get("players") or []:
            t = p.get("team")
            if t == 3:           # a spectator is no combatant (the screenshot viewer)
                continue
            alive = p.get("pmtype") != PM_DEAD and float(p["hp"]) > 0
            actors.append({"id": p["cn"], "kind": "bot" if p.get("bot") else "player",
                           "team": TEAMS.get(t, str(t)), "pos": [float(v) for v in p["pos"]],
                           "hp": float(p["hp"]), "alive": alive,
                           "hostile": True if gt in (0, 1, 2) else t != my_team, "los": bool(p.get("los")),
                           "name": p.get("name")})
        done, reason = False, None
        if self._ended:
            done, reason = True, "game_exit"
        ms = int(self.cfg.get("max_steps") or 0)
        if ms and self._steps >= ms:
            done, reason = True, "max_steps"
        return {
            "tick": self._tick,
            "game_time_s": round((int(st["time"]) - self._t0) / 1000.0, 4),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": st.get("map"), "team": TEAMS.get(my_team), "server_time_ms": st.get("time"),
                      "eye_height_now": float(src["vh"]) if "vh" in src else EYE_HEIGHT,
                      "stamina": stats[0], "kills": self._kills, "deaths": self._deaths,
                      "hits": self._hits, "shots": self._shots, "rays": src.get("rays"),
                      "onground": bool(src.get("ground")), "weapon_mode": (slot >> 16) & 0xFF,
                      "weapon_slots": [p & 0xFF for p in (src.get("pw") or []) if p & 0xFF],
                      "weapon_state": src.get("wstate"), "weapon_time": src.get("wtime")},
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
        reload = 1 if me["ammo_mag"] == 0 and (me["ammo_reserve"] or 0) > 0 else 0
        if best is None:
            rays = (obs.get("extra") or {}).get("rays") or [512] * 9
            turn = 4 if rays[4] < 100 else 0
            return Action(move=1 if move and rays[4] >= 60 else 0, turn=turn, reload=reload)
        dx, dy = best["pos"][0] - me["pos"][0], best["pos"][1] - me["pos"][1]
        dz = best["pos"][2] + 14.0 - (me["pos"][2] + eye)
        want = math.degrees(math.atan2(dy, dx))
        dyaw = wrap_deg(want - me["yaw_deg"])
        dp = math.degrees(math.atan2(dz, math.hypot(dx, dy))) - me["pitch_deg"]
        turn = 0
        if abs(dyaw) > 14.0:
            turn = 3 if dyaw > 0 else 4
        elif abs(dyaw) > 4.6:
            turn = 1 if dyaw > 0 else 2
        pitch = 0 if abs(dp) < 4.6 else (1 if dp > 0 else 2)
        return Action(turn=turn, pitch=pitch, fire=1 if abs(dyaw) < 12.0 else 0, reload=reload)

    # ---------------------------------------------------------------- screenshot
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """First person view of the agent, from a spectator client on the virtual display.

        The dedicated server renders nothing, so the shipped Urban Terror client joins it
        on Xvfb :367 with software GL and follows the agent's slot. The server only runs
        while we step, so the scripted aimer keeps stepping during the capture.
        """
        if self._ch is None:
            return False
        cn = self._self_last.get("cn", 0)
        logs = os.path.join(WORK_WIN, "logs")
        vport = find_free_port(self.net_port + 1, PORT_HI, kind="udp")
        view = ('set ufa_f "follow %d; wait 200; vstr ufa_f"\nvstr ufa_f\n' % cn)
        run_wsl(f"mkdir -p {VHOME}/q3ut4; cat > {VHOME}/q3ut4/ufa_view.cfg <<'UFAEOF'\n"
                f"{view}UFAEOF\n", timeout=30, check=True)
        xv = Xvfb(XVFB_DISPLAY, self._procs, width=800, height=600)
        xv.start()
        argv = [f"{RT}/Quake3-UrT.x86_64", "+set", "fs_basepath", RT, "+set", "fs_homepath", VHOME,
                "+set", "net_port", str(vport), "+set", "r_fullscreen", "0",
                "+set", "r_mode", "-1", "+set", "r_customwidth", "800",
                "+set", "r_customheight", "600", "+set", "s_initsound", "0",
                "+set", "in_mouse", "0", "+set", "com_hunkmegs", "256",
                "+set", "cl_allowDownload", "0", "+set", "name", "ufa_view",
                "+set", "cl_autodownload", "0",
                "+connect", f"127.0.0.1:{self.net_port}", "+exec", "ufa_view.cfg"]
        clog = os.path.join(logs, "client.log")
        env = dict(xv.env(), LIBGL_ALWAYS_SOFTWARE="1", HOME=VHOME)
        pop = self._procs.start(argv, wsl=True, cwd=RT, env=env, log_path=clog)
        t0 = time.monotonic()
        wait_s = float(self.cfg.get("shot_wait_s", 90.0))
        obs = self._to_canonical(self._last, [])
        ok = False
        forced = False
        while time.monotonic() - t0 < wait_s and pop.poll() is None:
            if not forced:
                # follow is refused while on a team, so the server moves the viewer.
                for p in self._last.get("players") or []:
                    if p.get("name") == "ufa_view" and p.get("team") != 3:
                        self._last = self._line(f"CMD forceteam {p['cn']} spectator")
                        forced = True
                        t0 = time.monotonic()
                        wait_s = float(self.cfg.get("shot_settle_s", 30.0))
            obs, _ = self.step(self.aim_action(obs))
            time.sleep(0.06)
            if time.monotonic() - t0 > wait_s * 0.6 and obs["self"]["alive"] and any(
                    a.get("los") and a["alive"] for a in obs["actors"]):
                break
        if pop.poll() is None:
            ok = xv.screenshot(path)
        return ok

    # ---------------------------------------------------------------- report
    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier="T1", engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "derived",
                 "self.armor": "absent", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.alive": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=ASPECT,
            notes="Lockstep in the engine under the unmodified closed QVM. The QVM forces sv_fps 20, so "
                  "frames are 50 ms and control steps run 2, 3, 3 frames, 133.3 ms on average over any "
                  "3 steps but 100 or 150 ms each. Reset relaunches the server. State layout of the "
                  "closed module was found by measurement. fov_deg is cg_fov 90 at 4:3, constant, "
                  "because scopes are client side. extra.eye_height_now follows crouch.")


ADAPTER_CLASS = UrbanTerrorAdapter
