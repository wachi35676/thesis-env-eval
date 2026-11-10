"""UFA adapter for OpenArena 0.8.8 (uid N0026), tier T1, id Tech 3 family.

The prebuilt Linux dedicated server oa_ded.x86_64 runs in WSL Ubuntu and loads a
native qagamex86_64.so built from OpenArena/gamecode with the hook in
hook/thesis_ctl.c, inert unless the cvar thesis_port is set. The hook opens a
loopback TCP port, blocks the server frame on one line per control step, drives
one client slot through trap_BotUserCommand and answers with one JSON line of
authoritative state. See ADAPTER.md.

Wire, one line each way:
    -> "ACT <fwd> <right> <up> <dyaw> <dpitch> <buttons> <nextweapon>"
    -> "CMD <console text>"   (no-op step, the text goes to the server console)
    -> "ITEMS"                (no step, the static item list)
    -> "QUIT"
    <- one JSON line

Contract 1.3 (2026-11-05, observation only): ``extra.items`` (every listed item with its
entity number as ``id``, its class as ``kind``, its position and ``available`` from the
game's own SVF_NOCLIENT flag), ``extra.score`` (``self`` is PERS_SCORE), one
``damage_dealt`` and one ``kill`` event per game call with the target client and the
means of death, and one ``pickup`` event per take by ANY client, ``source`` the taker
("self" for the agent) and ``target`` the item entity. The
injected-bug guard list ``UFA_BUGS`` is delivered from ``config["ufa_bugs"]`` as an
environment variable, and ``config["rt"]``/``config["home"]`` select a build's runtime.

An episode reset is a process relaunch. On this engine map_restart unloads the
native module, which drops the socket (VM_Restart), and the relaunch is also the
determinism safe choice because rand() is seeded once per process.
"""
from __future__ import annotations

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

PORT_LO, PORT_HI = 40860, 40880          # assignment block, 40860 to 40879
XVFB_DISPLAY = 343
WORK_WIN = r"D:\fps-slr\adapters\work\N0026"
TOP = "/root/ufa-N0026"
RT = TOP + "/rt"                         # runtime assembled by hook/build_runtime.sh
HOME = TOP + "/home"
VHOME = TOP + "/vhome"

BUTTON_ATTACK, BUTTON_USE_HOLDABLE = 1, 4
SELF = "self"                            # the agent in event source and target (contract)
# Torso centre above an actor's origin: the hit volume is the bbox, mins z -24, maxs z 32
# standing (16 crouched, bg_pmove.c PM_CheckDuck), whose centre is +4 standing.
TARGET_HEIGHT = 4.0
MAX_CLIENTS = 64
PMF_DUCKED = 1
PMF_RESPAWNED = 512                      # bg_public.h line 186, the respawn latch (correction C1, 2026-11-07)
MOVES = {0: (0, 0), 1: (127, 0), 2: (-127, 0), 3: (0, -127), 4: (0, 127)}
TEAMS = {0: "free", 1: "red", 2: "blue", 3: "spectator"}
UNITS_PER_M = 32.0                       # 56 unit tall body read as 1.75 m (approximate)
EYE_HEIGHT = 26.0                        # DEFAULT_VIEWHEIGHT, above the origin
ASPECT = 4.0 / 3.0
# cg_fov 90 is horizontal at 4:3 in the client; the vertical angle follows.
FOV_V = 2.0 * math.degrees(math.atan(1.0 / ASPECT))
BOT_NAMES = ["Angelyss", "Arachna", "Major", "Sarge", "Gargoyle", "Kyonshi", "Liz", "Merman"]

# Means of death (bg_public.h meansOfDeath_t, gamecode 5478aad), for event detail only.
MODS = {0: "unknown", 1: "shotgun", 2: "gauntlet", 3: "machinegun", 4: "grenade", 5: "grenade_splash",
        6: "rocket", 7: "rocket_splash", 8: "plasma", 9: "plasma_splash", 10: "railgun",
        11: "lightning", 12: "bfg", 13: "bfg_splash", 14: "water", 15: "slime", 16: "lava",
        17: "crush", 18: "telefrag", 19: "falling", 20: "suicide", 21: "target_laser",
        22: "trigger_hurt", 23: "nail", 24: "chaingun", 25: "proximity_mine", 26: "kamikaze",
        27: "juiced", 28: "grapple"}
DMG_KINDS = {0: "enemy", 1: "team", 2: "corpse", 3: "object"}


def _attach_obs_2026_11_07(evs: list[dict[str, Any]], ag: Mapping[str, Any]) -> None:
    """2026-11-07 (rulings E1 to E3), additive. Only a runtime built with
    ``hook/apply_obs_2026_11_07.py`` sends ``dmg_perp`` (one value per ``dmg_recs`` entry,
    the target's speed across the agent's view at the damage tap, floor, u/s, -1 when not a
    client), and only the separate measurement build sends ``meas_perp`` (pairs: the
    helper's value at the Bullet_Fire site, -1 when not set, and its exact value at the
    damage tap). A runtime without those keys, such as the live training runtime, gets
    exactly the old events."""
    perp = ag.get("dmg_perp")
    if isinstance(perp, list) and len(perp) == len(evs):
        for e, v in zip(evs, perp):
            e["detail"]["perp_v"] = None if v < 0 else float(v)
    meas = ag.get("meas_perp")
    if isinstance(meas, list) and len(meas) == len(evs):
        for e, (bf, gd) in zip(evs, meas):
            e["detail"]["perp_bf"] = None if bf < 0 else float(bf)
            e["detail"]["perp_gd"] = None if gd < 0 else float(gd)

WEAPONS = {0: "none", 1: "gauntlet", 2: "machinegun", 3: "shotgun", 4: "grenade_launcher",
           5: "rocket_launcher", 6: "lightning", 7: "railgun", 8: "plasmagun", 9: "bfg",
           10: "grappling_hook", 11: "nailgun", 12: "prox_launcher", 13: "chaingun"}

CFG = """set sv_pure 0
set vm_game 0
set sv_cheats 1
set sv_hostname ufa
set sv_master1 ""
set sv_master2 ""
set sv_master3 ""
set sv_master4 ""
set sv_master5 ""
set sv_maxclients 16
set sv_fps {sv_fps}
set timedemo 1
set fixedtime {fixedtime}
set g_gametype {gametype}
set g_log ""
set g_doWarmup 0
set fraglimit {fraglimit}
set timelimit {timelimit}
set bot_nochat 1
set bot_enable 1
set com_hunkmegs 128
set thesis_kticks {kticks}
"""


def _free_gb() -> float | None:
    """Free physical memory on the Windows host in GB, or None if it cannot be read."""
    if not IS_WINDOWS:
        return None
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                           capture_output=True, text=True, timeout=60)
        return int(r.stdout.strip()) / (1024.0 * 1024.0)
    except Exception:
        return None


def memory_guard(max_wait_s: float = 3600.0) -> float | None:
    """The brief's guard: wait below 6 GB free, in 60 s steps. Fails closed at the deadline."""
    t0 = time.monotonic()
    while True:
        g = _free_gb()
        if g is not None and g >= 6.0:
            return g
        if time.monotonic() - t0 > max_wait_s:
            raise RuntimeError(f"memory guard: {g} GB free after {max_wait_s:.0f} s, not starting")
        time.sleep(60.0)


class OpenArenaAdapter(Adapter):
    name = "openarena"
    tier = "T1"
    engine = "id Tech 3 (ioquake3 fork, OpenArena 0.8.8 oa_ded, native qagame hook)"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self._procs = ProcessGroup("openarena-aux")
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
        self._item_rows: list[dict[str, Any]] = []
        self._item_kind: dict[int, Any] = {}
        self._last: dict[str, Any] = {}
        self.ctl_port = 0
        self.net_port = 0

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"map": "oa_dm1", "gametype": 0, "bots": 3, "bot_skill": 3, "sv_fps": 52,
                    "kticks": 7, "fixedtime": 57, "fraglimit": 0, "timelimit": 0,
                    "connect_timeout": 60.0, "io_timeout": 60.0, "max_steps": 0,
                    "spawn_steps": 60, "bot_settle_steps": 8,
                    "argv_prefix": ["setarch", "x86_64", "-R"], "rt": RT, "home": HOME,
                    "ufa_bugs": []}
        self.cfg.update(config or {})
        self._closed = False
        c = self.cfg
        os.makedirs(os.path.join(WORK_WIN, "logs"), exist_ok=True)
        cfg = CFG.format(**{k: c[k] for k in ("sv_fps", "fixedtime", "gametype", "fraglimit",
                                              "timelimit", "kticks")})
        cfg += "".join(f"{x}\n" for x in c.get("cfg_extra") or [])
        home = str(c["home"])
        run_wsl(f"mkdir -p {home}/baseoa; cat > {home}/baseoa/ufa_env.cfg <<'UFAEOF'\n{cfg}UFAEOF\n",
                timeout=30, check=True)
        if not c.get("skip_memory_guard"):
            memory_guard()
        self._boot(seed)

    def _boot(self, seed: int) -> None:
        c = self.cfg
        self._stop_server()
        # config "port_lo" starts the search higher inside the block, so two jobs of this
        # adapter (for example a trainer and the bug legs) do not race for the same ports
        lo = max(PORT_LO, min(int(c.get("port_lo") or PORT_LO), PORT_HI - 4))
        self.ctl_port = find_free_port(lo, PORT_HI, kind="tcp")
        self.net_port = find_free_port(self.ctl_port + 1, PORT_HI, kind="udp")
        self._log = os.path.join(WORK_WIN, "logs", "server.log")
        with open(self._log, "w", encoding="ascii"):
            pass                                  # the log of the last boot only
        rt, home = str(c["rt"]), str(c["home"])
        argv = list(c.get("argv_prefix") or []) + [f"{rt}/oa_ded.x86_64",
                "+set", "fs_basepath", rt, "+set", "fs_homepath", home, "+set", "dedicated", "1",
                "+set", "net_enabled", "1", "+set", "net_ip", "127.0.0.1",
                "+set", "net_port", str(self.net_port),
                "+set", "thesis_port", str(self.ctl_port),
                "+set", "thesis_seed", str(max(1, int(seed))),
                "+exec", "ufa_env.cfg", "+devmap", str(c["map"])]
        self._server = ProcessGroup("openarena")
        # The single guard list of the injected-bug builds, read once by the game module
        # at start (ufa/bugs/API.md 4). Empty on every run that arms nothing.
        bugs = c.get("ufa_bugs") or []
        if isinstance(bugs, str):
            bugs = [b for b in bugs.replace(";", ",").replace(" ", ",").split(",") if b]
        env = {"UFA_BUGS": ",".join(str(b) for b in bugs)}
        self._pop = self._server.start(argv, wsl=True, cwd=rt, log_path=self._log, env=env)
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
        # extra.items rows (contract 1.3): the entity number is the id when the hook gives
        # it (1.3 hook), else the list index; the order is the hook's, which items_up uses.
        self._item_rows = [{"id": int(it["ent"]) if "ent" in it else n, "kind": it.get("class"),
                            "pos": [float(v) for v in it.get("pos") or (0.0, 0.0, 0.0)],
                            "respawn_s": None} for n, it in enumerate(self._items)]
        self._item_kind = {r["id"]: r["kind"] for r in self._item_rows}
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
        # A look (contract 1.1) uses the same wire fields; the hook spreads either over the
        # step's kticks frames as a rate (TB_PushCmd), never one snap (Stage 3H R10).
        if a.look is not None:
            dyaw, dpitch = float(a.look[0]), -float(a.look[1])
        else:
            dyaw, dpitch = float(TURN_DEG[a.turn]), -float(PITCH_DEG[a.pitch])
        return (f"{fwd} {rgt} {up} {dyaw:.4f} {dpitch:.4f} "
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
        obs["extra"]["items_static"] = self._items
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
            ev.append(make_event(EV_WEAPON_FIRED, t, source=SELF, amount=float(ag["shots"]),
                                 detail=WEAPONS.get(ag.get("weapon"))))
        # hits (LogAccuracyHit) and dmg_out are live enemy clients only. Every other target
        # has its own bucket in the hook, so nothing below credits the agent by mistake.
        if ag.get("hits"):
            ev.append(make_event(EV_HIT, t, source=SELF, amount=float(ag["hits"]),
                                 detail={"kind": "enemy"}))
        if "dmg_recs" in ag:
            # Contract 1.3 hook: one event per G_Damage call by the agent, with the target
            # client (null when not a client), the amount (health plus armour taken), the
            # means of death and the target kind. Only kind "enemy" is agent combat credit.
            n0 = len(ev)
            for tgt, amt, mod, kind in ag["dmg_recs"]:
                ev.append(make_event(EV_DAMAGE_DEALT, t, source=SELF, target=(tgt if tgt >= 0 else None),
                                     amount=float(amt),
                                     detail={"kind": DMG_KINDS.get(kind, str(kind)), "mod": MODS.get(mod, mod)}))
            _attach_obs_2026_11_07(ev[n0:], ag)
        else:
            if ag.get("dmg_out"):
                ev.append(make_event(EV_DAMAGE_DEALT, t, source=SELF, amount=float(ag["dmg_out"]),
                                     detail={"kind": "enemy"}))
            for key, kind in (("d_team", "team"), ("d_corpse", "corpse"), ("d_other", "object")):
                if ag.get(key):
                    ev.append(make_event(EV_DAMAGE_DEALT, t, source=SELF, amount=float(ag[key]),
                                         detail={"kind": kind}))
        for key, kind in (("in_enemy", "enemy"), ("in_team", "team"), ("in_self", "self"),
                          ("in_hazard", "hazard")):
            if ag.get(key):
                ev.append(make_event(EV_DAMAGE_TAKEN, t, target=SELF, amount=float(ag[key]),
                                     source=SELF if kind == "self" else None, detail={"kind": kind}))
        if "kill_recs" in ag:          # 1.3 hook: one event per enemy killed, with its mod
            for victim, mod in ag["kill_recs"]:
                ev.append(make_event(EV_KILL, t, source=SELF, target=victim, amount=1.0,
                                     detail={"kind": "enemy", "mod": MODS.get(mod, mod)}))
        elif ag.get("d_kills"):        # enemy kills only, a team kill is counted in d_tk
            ev.append(make_event(EV_KILL, t, source=SELF, target=ag.get("last_victim"),
                                 amount=float(ag["d_kills"]),
                                 detail={"kind": "enemy", "mod": ag.get("last_mod")}))
        if ag.get("d_deaths"):
            by = ag.get("killed_by")
            kind = ("self" if by == cn else "hazard" if not 0 <= (by if by is not None else -1) < MAX_CLIENTS
                    else "team" if self._same_team(st, by) else "enemy")
            ev.append(make_event(EV_DEATH, t, source=(None if kind == "hazard" else SELF if kind == "self" else by),
                                 target=SELF,
                                 amount=float(ag["d_deaths"]),
                                 detail={"kind": kind, "mod": ag.get("last_mod")}))
        if "pick_recs" in ag:
            # 1.3 hook: every client's pickup, [client, item entity]. The taker is the source
            # ("self" for the agent, else the client number), the item entity the target.
            for rec in ag["pick_recs"]:
                taker, ent = (rec if isinstance(rec, list) else (cn, rec))
                kind = self._item_kind.get(ent)
                ev.append(make_event(EV_PICKUP, t, source=SELF if taker == cn else taker, target=ent,
                                     amount=1.0, detail={"kind": kind, "item_id": ent, "listed": kind is not None}))
        elif ag.get("d_pickups"):
            ev.append(make_event(EV_PICKUP, t, source=SELF, amount=float(ag["d_pickups"])))
        if "pos" in ag:
            alive = bool(ag.get("alive"))
            if alive and self._was_alive is False:
                ev.append(make_event(EV_RESPAWN, t, target=SELF))
            self._was_alive = alive
        inter = bool(st.get("intermission"))
        if inter and not self._inter:
            ev.append(make_event(EV_ROUND_END, t, detail={"intermission": True}))
        self._inter = inter
        return ev

    def _same_team(self, st: dict[str, Any], cn: int) -> bool:
        if int(self.cfg.get("gametype", 0)) in (0, 1, 2):
            return False
        team = (st.get("agent") or {}).get("team")
        return any(p.get("cn") == cn and p.get("team") == team for p in st.get("players") or [])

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
                      "score": {"self": src.get("score"), "kills": None, "teams": None},
                      "items": self._items_now(st),
                      "pw_quad_ms": src.get("pwq"), "pw_invis_ms": src.get("pwi"),
                      "rec_overflow": src.get("rec_over"), "kills": src.get("kills"),
                      "deaths": src.get("deaths"), "rays": src.get("rays"),
                      "onground": bool(src.get("ground")), "weapons_mask": src.get("weapons"),
                      "weapon_state": src.get("wstate"), "powerups_mask": src.get("powerups"),
                      "team_kills_step": ag.get("d_tk", 0),
                      "holdable": src.get("holdable"), "acc_hits": src.get("acc_hits"),
                      "acc_shots": src.get("acc_shots"), "items_up": st.get("items_up"),
                      # C1 (2026-11-07, DECISION-LOG ruling C1): the game's own respawn latch,
                      # ps.pm_flags & PMF_RESPAWNED at the step end, as the hook reports it ("pmf")
                      "respawn_latch": bool(int(src["pmf"]) & PMF_RESPAWNED) if "pmf" in src else None,
                      # 2026-11-07 (ruling E2): only when the runtime sends "exc", so a runtime
                      # without it (the live training runtime) gives exactly the old keys
                      **({"awards": {"excellent": int(src["exc"])}} if "exc" in src else {})},
        }

    def _items_now(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        """extra.items (contract 1.3): every listed item, available from the game's own
        SVF_NOCLIENT flag as the hook reads it each step (items_up, same order as ITEMS)."""
        up = st.get("items_up") or ""
        rows = []
        for n, r in enumerate(self._item_rows):
            row = dict(r)
            row["available"] = (up[n] == "1") if n < len(up) else None
            rows.append(row)
        return rows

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
            if a["alive"] and a.get("los") and a.get("hostile") is not False:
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
        """First person view of the agent, from a spectator client on the virtual display.

        The dedicated server renders nothing, so a real OpenArena client joins it on
        Xvfb :343 with software GL and follows the agent's slot. The server only runs
        while we step, so the scripted aimer keeps stepping during the capture.
        """
        if self._ch is None:
            return False
        cn = self._self_last.get("cn", 0)
        logs = os.path.join(WORK_WIN, "logs")
        vport = find_free_port(self.net_port + 1, PORT_HI, kind="udp")
        # The server moves the client to the spectators once it appears, and "follow"
        # repeats here because a repeated "team spectator" would drop back to free flight.
        view = ('set ufa_f "follow %d; wait 200; vstr ufa_f"\n'
                'seta cg_drawGun 1\nvstr ufa_f\n' % cn)
        run_wsl(f"mkdir -p {VHOME}/baseoa; cat > {VHOME}/baseoa/ufa_view.cfg <<'UFAEOF'\n"
                f"{view}UFAEOF\n", timeout=30, check=True)
        xv = Xvfb(XVFB_DISPLAY, self._procs, width=800, height=600)
        xv.start()
        argv = list(self.cfg.get("client_argv_prefix") or []) + [
                f"{RT}/openarena.x86_64", "+set", "fs_basepath", RT, "+set", "fs_homepath", VHOME,
                "+set", "net_enabled", "1", "+set", "cl_motd", "0",
                "+set", "net_port", str(vport), "+set", "r_fullscreen", "0",
                "+set", "r_mode", "-1", "+set", "r_customwidth", "800",
                "+set", "r_customheight", "600", "+set", "s_initsound", "0",
                "+set", "in_mouse", "0", "+set", "com_hunkmegs", "128", "+set", "vm_cgame", "0",
                "+set", "cl_allowDownload", "0", "+set", "name", "ufa_view",
                "+connect", f"127.0.0.1:{self.net_port}", "+exec", "ufa_view.cfg"]
        clog = os.path.join(logs, "client.log")
        env = dict(xv.env(), LIBGL_ALWAYS_SOFTWARE="1", HOME=VHOME)
        pop = self._procs.start(argv, wsl=True, cwd=RT, env=env, log_path=clog)
        t0 = time.monotonic()
        wait_s = float(self.cfg.get("shot_wait_s", 60.0))
        obs = self._to_canonical(self._last, [])
        ok = False
        while time.monotonic() - t0 < wait_s and pop.poll() is None:
            obs, _ = self.step(self.aim_action(obs))
            time.sleep(0.06)
            if any(p.get("name") == "ufa_view" for p in self._last.get("players") or []):
                self._last = self._line("CMD forceteam ufa_view spectator")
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
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "absent", "self.ammo_reserve": "authoritative",
                 "self.alive": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative",
                 "extra.items": "authoritative", "extra.score": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=ASPECT, look=True, target_height=TARGET_HEIGHT,
            notes="Lockstep inside qagame; sv_fps 52, 19 ms frames, 7 frames per control step, "
                  "133 ms. Reset relaunches the server process with a seeded rand(). fov_deg is "
                  "the client default cg_fov 90 at 4:3, constant, because the contract has no zoom. "
                  "extra.eye_height_now follows crouch. Screenshot uses a spectator client on Xvfb.")


ADAPTER_CLASS = OpenArenaAdapter
