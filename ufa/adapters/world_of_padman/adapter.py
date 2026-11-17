"""UFA adapter for World of Padman 1.7.0 (uid R61940), tier T1, ioquake3 family.

The prebuilt Linux dedicated server wopded.x86_64 runs in WSL Ubuntu and loads a
native qagame_x86_64.so built from the 1.7.0 source commit with the hook in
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

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.adapters.world_of_padman import c14 as _c14
from ufa.base import (Adapter, IS_WINDOWS, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import (Action, EV_DAMAGE_DEALT, EV_DAMAGE_TAKEN, EV_DEATH, EV_HIT, EV_KILL,
                          EV_PICKUP, EV_RESPAWN, EV_ROUND_END, EV_ROUND_START, EV_WEAPON_FIRED,
                          PITCH_DEG, TURN_DEG, make_event, wrap_deg)

PORT_LO, PORT_HI = 41420, 41440          # assignment block, 41420 to 41439
XVFB_DISPLAY = 371
WORK_WIN = r"D:\fps-slr\adapters\work\R61940"
TOP = "/root/ufa-R61940"
RT = TOP + "/rt"                         # runtime assembled by hook/build_runtime.sh
HOME = TOP + "/home"
VHOME = TOP + "/vhome"

BUTTON_ATTACK, BUTTON_USE_HOLDABLE = 1, 4
PMF_DUCKED = 1
PMF_RESPAWNED = 512                      # bg_public.h line 206, the respawn latch
DMG_KINDS = {0: "enemy", 1: "team", 2: "corpse"}   # rollout 2026-11-08 hook record kinds
MOVES = {0: (0, 0), 1: (127, 0), 2: (-127, 0), 3: (0, -127), 4: (0, 127)}
TEAMS = {0: "free", 1: "red", 2: "blue", 3: "spectator"}
UNITS_PER_M = 32.0                       # 56 unit tall body read as 1.75 m (approximate)
SELF = "self"                            # the agent in event source and target (contract)
# Torso centre above an actor's origin: the hit volume is the bbox, MINS_Z -24, maxs z 32
# standing (16 crouched, bg_pmove.c PM_CheckDuck), whose centre is +4 standing.
TARGET_HEIGHT = 4.0
MAX_CLIENTS = 64
EYE_HEIGHT = 26.0                        # DEFAULT_VIEWHEIGHT in bg_public.h, above the origin
ASPECT = 4.0 / 3.0
# cg_fov 90 is horizontal at 4:3 in the client; the vertical angle follows.
FOV_V = 2.0 * math.degrees(math.atan(1.0 / ASPECT))
# Layer inputs of 2026-11-15 (instrument review C, P0-2). OFF by default, so the census and
# Rounds 0 and 1 are untouched. Switched on by the launch config key "layer_inputs" (True or
# "on") only; the environment switch UFA_LAYER_INPUTS was removed by orchestrator ruling the
# same night. This is a HELD OUT game, so launch refuses the key while LAYER_INPUTS_HELD_OUT
# is True, until the student decides (see LAYER_INPUTS_HELD_OUT_MSG). When on, fov_deg
# follows the game's own Speedy powerup widening, cgame/cg_view.c lines 592 to 606 of the
# shipped 1.7.0 source: while ps.powerups[PW_SPEEDY] is set, cg.speedyeffect climbs at 1.0 per
# second toward 1 + 0.5 / aspect whenever the horizontal speed is over 500 units per second
# and falls back at the same rate toward 1 otherwise, and fov_x and fov_y are both multiplied
# by it. With cg_fovAspectAdjust 1 (cg_main.c line 238) speedy_dyn is 0.5 / aspect (line 573).
LAYER_INPUTS_KEY = "layer_inputs"
#: Held out game guard, orchestrator ruling 2026-11-15. The built code stays, off by default,
#: and launch refuses layer_inputs until the student decides whether a held out game may be
#: changed. Lowered only by tests that exercise the built code.
LAYER_INPUTS_HELD_OUT = True
LAYER_INPUTS_HELD_OUT_MSG = ("World of Padman is a held out game. Switching on the layer input fix would "
                             "make it a changed exam game, which needs the student's decision "
                             "(asked in docs/fps-expansion/MORNING-BRIEF-2026-11-15.md). Until he "
                             "decides, the fix stays off. See "
                             "docs/fps-expansion/coach-v3/ROUND2-INSTRUMENT-DECISIONS-2026-11-15.md")
LAYER_INPUTS_VERSION = "layer-inputs-2026-11-15"
PW_SPEEDY = 1                            # bg_public.h line 345, bit 1 of the hook's powerups mask
SPEEDY_SPEED = 500.0                     # cg_view.c line 592, cg.xyspeed > 500
SPEEDY_RATE = 1.0                        # cg_view.c lines 595 and 598, frametime * 0.001 per ms
BOT_NAMES = ["PADMAN", "PadGirl", "BeachPad", "PadKing", "PadRock", "PadSoldier", "StonePad", "SuperPad"]

WEAPONS = {0: "none", 1: "punchy", 2: "nipper", 3: "pumper", 4: "balloony", 5: "betty",
           6: "boaster", 7: "splasher", 8: "bubbleg", 9: "imperius", 10: "kma97",
           11: "grappling_hook", 12: "spraypistol"}

CFG = """set sv_pure 0
set vm_game 0
set sv_cheats 1
set sv_hostname ufa
set sv_maxclients 16
set sv_fps {sv_fps}
set timedemo 1
set fixedtime {fixedtime}
set g_gametype {gametype}
set g_log ""
set g_doWarmup 0
set g_warmup 0
set pointlimit {pointlimit}
set timelimit {timelimit}
set bot_nochat 1
set bot_enable 1
set com_hunkmegs 128
set thesis_kticks {kticks}
set thesis_autorespawn {autorespawn}
"""


def layer_inputs_on(config: Mapping[str, Any] | None = None) -> bool:
    """True when the layer input fix of 2026-11-15 is switched on, by the config key only.

    The environment switch UFA_LAYER_INPUTS was removed on 2026-11-15 by orchestrator ruling
    (the round driver refuses UFA_* variables, so a launch setting must be the only switch).
    Absent, None, False, 0 and "off" mean off. A value that is neither on nor off raises, so a
    misspelt plan never falls back silently."""
    v = (config or {}).get(LAYER_INPUTS_KEY)
    if v is None or v is False:
        return False
    if v is True:
        return True
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("", "off", "no", "0", "false"):
            return False
        if t in ("on", "yes", "1", "true"):
            return True
    raise ValueError(f"{LAYER_INPUTS_KEY}={v!r} is not on or off")


def refuse_held_out(on: bool) -> None:
    """Refuse the layer input fix while this game is held out and the student has not decided."""
    if on and LAYER_INPUTS_HELD_OUT:
        raise ValueError(f"{LAYER_INPUTS_KEY} refused: " + LAYER_INPUTS_HELD_OUT_MSG)


def speedy_effect_next(effect: float, dt_s: float, speedy: bool, xyspeed: float,
                       aspect: float = ASPECT) -> float:
    """cg.speedyeffect after dt_s seconds, cg_view.c lines 592 to 606, one rate over the step.

    The client integrates per render frame, so it can overshoot the cap or undershoot 1 by
    one frame (under 0.02 at 60 fps). This function clamps exactly, which is the bound the
    client settles to."""
    if not speedy:
        return 1.0
    dt = max(0.0, float(dt_s))
    cap = 1.0 + 0.5 / float(aspect)
    if xyspeed > SPEEDY_SPEED:
        if effect < cap:
            effect = min(cap, effect + SPEEDY_RATE * dt)
    else:
        effect = max(1.0, effect - SPEEDY_RATE * dt)
    return effect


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


class WorldOfPadmanAdapter(Adapter):
    name = "world_of_padman"
    tier = "T1"
    engine = "ioquake3 (World of Padman 1.7.0 wopded, native qagame hook)"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self._procs = ProcessGroup("wop-aux")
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
        self._v13 = False
        self._item_rows: list[dict[str, Any]] = []
        self._item_kind: dict[Any, Any] = {}
        self._last: dict[str, Any] = {}
        self.ctl_port = 0
        self.net_port = 0
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour
        self._li = False                             # layer inputs 2026-11-15, False = census behaviour
        self._speedy_effect = 1.0
        self._speedy_time: int | None = None

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"map": "wop_backyard", "gametype": 0, "bots": 3, "bot_skill": 3, "sv_fps": 52,
                    "kticks": 7, "fixedtime": 57, "pointlimit": 0, "timelimit": 0,
                    "connect_timeout": 60.0, "io_timeout": 60.0, "max_steps": 0,
                    "spawn_steps": 60, "bot_settle_steps": 8,
                    # Pass 3: shipped respawn (own fire/use press, or g_forcerespawn 20 s) is the
                    # default; auto_respawn=True is an opt-in diagnostic (hook presses attack while dead).
                    "auto_respawn": False,
                    "argv_prefix": ["setarch", "x86_64", "-R"],
                    # rollout 2026-11-08: a bug build's runtime (default: the adapter's own),
                    # and the injected-bug guard list, delivered as UFA_BUGS (empty = none)
                    "rt": RT, "home": HOME, "ufa_bugs": []}
        self.cfg.update(config or {})
        self._fix = enabled_groups(config)
        li = layer_inputs_on(config)
        refuse_held_out(li)          # held out game guard, before anything starts
        self._li = li
        self._closed = False
        c = self.cfg
        os.makedirs(os.path.join(WORK_WIN, "logs"), exist_ok=True)
        cfg = CFG.format(autorespawn=1 if c.get("auto_respawn") else 0,
                         **{k: c[k] for k in ("sv_fps", "fixedtime", "gametype", "pointlimit",
                                              "timelimit", "kticks")})
        home = str(c["home"])
        run_wsl(f"mkdir -p {home}/wop; cat > {home}/wop/ufa_env.cfg <<'UFAEOF'\n{cfg}UFAEOF\n",
                timeout=30, check=True)
        if not c.get("skip_memory_guard"):
            memory_guard()
        self._boot(seed)

    def _boot(self, seed: int) -> None:
        c = self.cfg
        self._stop_server()
        # config "port_lo" starts the search higher inside the block (rollout 2026-11-08)
        lo = max(PORT_LO, min(int(c.get("port_lo") or PORT_LO), PORT_HI - 4))
        self.ctl_port = find_free_port(lo, PORT_HI, kind="tcp")
        self.net_port = find_free_port(self.ctl_port + 1, PORT_HI, kind="udp")
        self._log = os.path.join(WORK_WIN, "logs", "server.log")
        with open(self._log, "w", encoding="ascii"):
            pass                                  # the log of the last boot only
        rt, home = str(c["rt"]), str(c["home"])
        argv = list(c.get("argv_prefix") or []) + [f"{rt}/wopded.x86_64",
                "+set", "fs_basepath", rt, "+set", "fs_homepath", home, "+set", "dedicated", "1",
                "+set", "net_ip", "127.0.0.1", "+set", "net_port", str(self.net_port),
                "+set", "thesis_port", str(self.ctl_port),
                "+set", "thesis_seed", str(max(1, int(seed))),
                "+exec", "ufa_env.cfg", "+devmap", str(c["map"])]
        self._server = ProcessGroup("wop")
        # The single guard list of the injected-bug builds (ufa/bugs/API.md 4), read once by
        # the game module at G_InitGame. Empty on every run that arms nothing, and the
        # default runtime has no reader for it.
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
        # rollout 2026-11-08: a runtime whose hook carries the observation additions of
        # bugs/apply_obs_rollout.py lists each item's entity number. Only then are the
        # contract 1.3 shapes and the per call records used, so the default runtime gives
        # exactly the old observation.
        self._v13 = bool(self._items) and all("ent" in it for it in self._items)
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
        self._speedy_effect, self._speedy_time = 1.0, None
        self._was_alive = True
        self._inter = bool(st.get("intermission"))
        self._last = st
        evs = [make_event(EV_ROUND_START, 0, detail={"seed": int(seed), "map": self.cfg["map"]})]
        obs = self._to_canonical(st, evs)
        if not self._v13 and not fix_on(self._fix, "items"):
            obs["extra"]["items"] = self._items
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(st, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        self._fresh = False
        st = self._line("ACT " + self._encode(action))
        self._tick += int(self.cfg["kticks"])
        self._last = st
        obs = self._to_canonical(st, self._events(st))
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(st, obs)
        return obs, obs["events"]

    # ---------------------------------------------------------------- conversion
    def _events(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        t = self._tick
        ag = st.get("agent") or {}
        cn = ag.get("cn")
        ev: list[dict[str, Any]] = []
        # adapter fix "events" (synthesis I7): the meter and the training reward read
        # detail.friendly, so team damage also carries that key beside friendly_fire
        ev_fix = fix_on(self._fix, "events")
        if ag.get("shots"):
            ev.append(make_event(EV_WEAPON_FIRED, t, source=SELF, amount=float(ag["shots"]),
                                 detail=WEAPONS.get(ag.get("weapon"))))
        if ag.get("hits"):
            ev.append(make_event(EV_HIT, t, source=SELF, target=ag.get("hit_target"),
                                 amount=float(ag["hits"]), detail={"mod": ag.get("hit_mod")}))
        if "dmg_recs" in ag:
            # rollout 2026-11-08 hook: one event per G_Damage call by the agent on another
            # client, amount = health plus armour taken, kind enemy, team or corpse.
            for tgt, amt, mod, kind in ag["dmg_recs"]:
                ev.append(make_event(EV_DAMAGE_DEALT, t, source=SELF, target=tgt, amount=float(amt),
                                     detail={"kind": DMG_KINDS.get(kind, str(kind)), "mod": mod,
                                             **({"friendly_fire": True} if kind == 1 else {}),
                                             **({"friendly": True} if kind == 1 and ev_fix else {})}))
        elif ag.get("dmg_out"):
            ev.append(make_event(EV_DAMAGE_DEALT, t, source=SELF, target=ag.get("hit_target"),
                                 amount=float(ag["dmg_out"]), detail={"mod": ag.get("hit_mod")}))
        if ag.get("dmg_team") and "dmg_recs" not in ag:
            ev.append(make_event(EV_DAMAGE_DEALT, t, source=SELF, amount=float(ag["dmg_team"]),
                                 detail={"friendly_fire": True, **({"friendly": True} if ev_fix else {})}))
        if ag.get("dmg_in"):
            frm = int(ag.get("dmg_from", -1))
            sd, actor = frm == cn, 0 <= frm < MAX_CLIENTS
            ev.append(make_event(EV_DAMAGE_TAKEN, t, source=(SELF if sd else frm if actor else None), target=SELF,
                                 amount=float(ag["dmg_in"]),
                                 detail={"mod": ag.get("dmg_mod"), "self_damage": sd,
                                         "hazard": not actor, "self_amount": ag.get("dmg_self")}))
        if "kill_recs" in ag:          # rollout 2026-11-08 hook: one event per enemy killed
            for victim, mod in ag["kill_recs"]:
                ev.append(make_event(EV_KILL, t, source=SELF, target=victim, amount=1.0,
                                     detail={"kind": "enemy", "mod": mod}))
        elif ag.get("d_kills"):
            ev.append(make_event(EV_KILL, t, source=SELF, target=ag.get("last_victim"),
                                 amount=float(ag["d_kills"]), detail={"mod": ag.get("last_mod")}))
        if ag.get("d_deaths"):
            kb = int(ag.get("killed_by", -1))
            actor = 0 <= kb < MAX_CLIENTS
            ev.append(make_event(EV_DEATH, t, source=(SELF if kb == cn else kb if actor else None), target=SELF,
                                 amount=float(ag["d_deaths"]),
                                 detail={"mod": ag.get("last_mod"), "suicide": bool(ag.get("d_suicides")),
                                         "hazard": not actor}))
        if "pick_recs" in ag:
            # rollout 2026-11-08 hook: every client's pickup, [client, item entity]. The taker
            # is the source ("self" for the agent, else the client number), the item the target.
            for taker, ent in ag["pick_recs"]:
                kind = self._item_kind.get(ent)
                ev.append(make_event(EV_PICKUP, t, source=SELF if taker == cn else taker, target=ent,
                                     amount=1.0, detail={"kind": kind, "item_id": ent,
                                                         "listed": kind is not None}))
        elif ag.get("d_pickups"):
            ev.append(make_event(EV_PICKUP, t, target=SELF, amount=float(ag["d_pickups"])))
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
        if self._li:
            me["fov_deg"] = self._live_fov(st, src)
        my_team = src.get("team")
        actors = []
        for p in st.get("players") or []:
            t = p.get("team")
            actors.append({"id": p["cn"], "kind": "bot" if p.get("bot") else "player",
                           "team": TEAMS.get(t, str(t)), "pos": [float(v) for v in p["pos"]],
                           "hp": float(p["hp"]), "alive": bool(p["alive"]),
                           "hostile": t != my_team if t in (1, 2) and my_team in (1, 2) else True, "los": bool(p.get("los")),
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
                      "score": ({"self": src.get("score"), "kills": None, "teams": None}
                                if self._v13 else src.get("score")),
                      "kills": src.get("kills"),
                      "deaths": src.get("deaths"), "rays": src.get("rays"),
                      "onground": bool(src.get("ground")), "weapons_mask": src.get("weapons"),
                      "weapon_state": src.get("wstate"), "powerups_mask": src.get("powerups"),
                      "holdable": src.get("holdable"), "acc_hits": src.get("acc_hits"),
                      "acc_shots": src.get("acc_shots"), "items_up": st.get("items_up"),
                      # rollout 2026-11-08, only on a runtime with the observation additions
                      **({"items": self._items_now(st),
                          "respawn_latch": bool(int(src["pmf"]) & PMF_RESPAWNED) if "pmf" in src else None,
                          "awards": {"excellent": int(src["exc"]) if "exc" in src else None}}
                         if self._v13 else {}),
                      # adapter fix "items" (coach review world_of_padman, A1): on the default runtime
                      # the static ITEMS list reached only the reset observation, as raw rows. The
                      # hook's items_up mask is sent every step on both runtimes, so the contract 1.3
                      # rows with the game's own availability are published every step.
                      **({"items": self._items_now(st)} if fix_on(self._fix, "items") and not self._v13 else {}),
                      # adapter fix "events" (coach review world_of_padman item 4): the Nipper fires
                      # faster when clicked (bg_pmove.c clears the refire timer on release), so the
                      # aim macro is told to click while it is held
                      **({"fire_needs_release": WEAPONS.get(src.get("weapon")) == "nipper"}
                         if fix_on(self._fix, "events") else {})},
        }

    def _live_fov(self, st: dict[str, Any], src: dict[str, Any]) -> float:
        """Vertical fov with the Speedy widening, integrated over server time (layer inputs on).

        Calling it twice on the same state does not advance the effect (dt is 0)."""
        t = st.get("time")
        dt = 0.0
        if isinstance(t, (int, float)):
            if self._speedy_time is not None:
                dt = max(0.0, (int(t) - self._speedy_time) / 1000.0)
            self._speedy_time = int(t)
        speedy = bool(int(src.get("powerups") or 0) & (1 << PW_SPEEDY))
        v = src.get("vel") or [0.0, 0.0, 0.0]
        xyspeed = math.hypot(float(v[0]), float(v[1]))
        self._speedy_effect = speedy_effect_next(self._speedy_effect, dt, speedy, xyspeed)
        return FOV_V * self._speedy_effect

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
            if a["alive"] and a.get("los"):
                d = math.dist(a["pos"], me["pos"])
                if d < bd:
                    best, bd = a, d
        if best is None:
            lvl = 0 if abs(me["pitch_deg"]) < 5.0 else (2 if me["pitch_deg"] > 0 else 1)
            return Action(move=1 if move else 0, turn=2, pitch=lvl)
        dx, dy = best["pos"][0] - me["pos"][0], best["pos"][1] - me["pos"][1]
        dz = best["pos"][2] + 6.0 - (me["pos"][2] + eye)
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

        The dedicated server renders nothing, so the shipped WoP client joins it on
        Xvfb :371 with software GL and follows the agent's slot. The server only runs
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
        run_wsl(f"mkdir -p {VHOME}/wop; cat > {VHOME}/wop/ufa_view.cfg <<'UFAEOF'\n"
                f"{view}UFAEOF\n", timeout=30, check=True)
        xv = Xvfb(XVFB_DISPLAY, self._procs, width=800, height=600)
        xv.start()
        argv = [f"{RT}/wop.x86_64", "+set", "fs_basepath", RT, "+set", "fs_homepath", VHOME,
                "+set", "net_port", str(vport), "+set", "r_fullscreen", "0",
                "+set", "r_mode", "-1", "+set", "r_customwidth", "800",
                "+set", "r_customheight", "600", "+set", "s_initsound", "0",
                "+set", "cl_renderer", "opengl1", "+set", "in_mouse", "0",
                "+set", "com_hunkmegs", "128", "+set", "vm_cgame", "0", "+set", "vm_ui", "0",
                "+set", "cl_allowDownload", "0", "+set", "name", "ufa_view",
                "+connect", f"127.0.0.1:{self.net_port}", "+exec", "ufa_view.cfg"]
        clog = os.path.join(logs, "client.log")
        env = dict(xv.env(), LIBGL_ALWAYS_SOFTWARE="1", HOME=VHOME)
        pop = self._procs.start(argv, wsl=True, cwd=RT, env=env, log_path=clog)
        t0 = time.monotonic()
        wait_s = float(self.cfg.get("shot_wait_s", 90.0))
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
        caps = mark_caps(self._capabilities(), self._fix)
        if self._li:
            caps["layer_inputs"] = {"version": LAYER_INPUTS_VERSION,
                                    "fov_deg": "follows the Speedy powerup widening (cg_view.c 592 to 606)"}
        return _c14.caps(caps) if _c14.on(self) else caps

    def _capabilities(self) -> dict[str, Any]:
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
                 **({"extra.items": "authoritative"} if fix_on(self._fix, "items") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=ASPECT, look=True, target_height=TARGET_HEIGHT,
            notes="Lockstep inside qagame; sv_fps 52, 19 ms frames, 7 frames per control step, "
                  "133 ms. Reset relaunches the server process with a seeded rand(). fov_deg is "
                  "the client default cg_fov 90 at 4:3, constant, because the contract has no zoom key. "
                  "extra.eye_height_now follows crouch. Screenshot uses a spectator client on Xvfb.")


ADAPTER_CLASS = WorldOfPadmanAdapter
