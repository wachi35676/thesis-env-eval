"""UFA adapter for ET: Legacy (uid R48712), tier T1, id Tech 3 family.

The game runs as a Linux dedicated server (etlded plus a rebuilt qagame) in WSL
Ubuntu. The qagame carries the hook in hook/thesis_ctl.c, inert unless the cvar
thesis_port is set. The hook opens a loopback TCP port, blocks the server frame
on one action line per control step, drives one server-side client slot through
trap_BotUserCommand (the seam Omni-bot uses), and answers with one JSON line of
authoritative state. See ADAPTER.md.

Wire protocol, always one line each way:
    -> "ACT <fwd> <right> <up> <dyaw> <dpitch> <buttons> <wbuttons> <weapon> <flags>"
    -> "CMD <console text>"   (no-op step, the text goes to the server console)
    -> "RESTART"              (stock map_restart)
    -> "QUIT"
    <- one JSON state line
"""
from __future__ import annotations

import math
import os
import time
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, item_row, mark_caps
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import (Action, EV_DAMAGE_DEALT, EV_DAMAGE_TAKEN, EV_DEATH,
                          EV_HIT, EV_KILL, EV_LEVEL_CHANGE, EV_OBJECTIVE, EV_PICKUP,
                          EV_RESPAWN, EV_ROUND_END, EV_ROUND_START, EV_WEAPON_FIRED,
                          PITCH_DEG, TURN_DEG, make_event, wrap_deg)

PORT_LO, PORT_HI = 40460, 40480          # assignment block (20 ports)
XVFB_DISPLAY = 323
WORK_WIN = r"D:\fps-slr\adapters\work\R48712"
RT = "/root/ufa-R48712/rt"               # runtime assembled by hook/build_runtime.sh

BUTTON_ATTACK, BUTTON_ACTIVATE = 1, 64
WEAPON_RELOADING = 9                     # weaponstate_t, src/game/bg_public.h (rollout 2026-11-08)
WBUTTON_RELOAD = 8
F_NEXTWEP, F_CROUCHHOLD, F_LOOKRATE = 0x04, 0x08, 0x10   # hook TB_F_* flag bits
PMF_DUCKED = 1
GS_INTERMISSION = 3                      # gamestate_t, bg_public.h

DEATH_KIND = {1: "enemy", 2: "team", 3: "self", 4: "hazard"}
NOOP = "0 0 0 0 0 0 0 0 0"
MOVES = {0: (0, 0), 1: (127, 0), 2: (-127, 0), 3: (0, -127), 4: (0, 127)}
TEAMS = {1: "axis", 2: "allies"}
UNITS_PER_M = 40.0                       # 72 unit tall body read as 1.8 m (approximate)
EYE_HEIGHT = 40.0                        # DEFAULT_VIEWHEIGHT, above the origin
ASPECT = 4.0 / 3.0
# cg_fov 90 is horizontal at 4:3 in the client; the vertical angle follows.
FOV_V = 2.0 * math.degrees(math.atan(1.0 / ASPECT))
# Torso centre above an actor's origin (contract 1.1 target_height). The standing
# body hitbox runs from playerMins z -24 to 36 (DEFAULT_BODYHEIGHT 48 plus
# DEFAULT_BODYHEIGHT_DELTA -4 ... ClientHitboxMaxZ), with the head a separate box
# above it; 20 is the upper chest, 16 units under the body box top.
TARGET_HEIGHT = 20.0
# Pass 3: per actor aim point (contract key aim_height) for the stances whose body
# box does not contain TARGET_HEIGHT. ClientHitboxMaxZ (g_client.c:3747-3798) with
# playerMins z -24 (g_client.c:53): prone body box -24 to PRONE_BODYHEIGHT -8
# (bg_public.h:81), centre -16; crouched -24 to CROUCH_IDLE_BODYHEIGHT 21 idle or
# CROUCH_BODYHEIGHT 24 moving (bg_public.h:78-79), centre of the smaller box -1.5.
EF_CROUCHING, EF_PRONE, EF_PRONE_MOVING = 0x10, 0x80000, 0x100000   # bg_public.h:730,752,754
AIM_HEIGHT_PRONE = -16.0
AIM_HEIGHT_CROUCH = -1.5

WEAPONS = {
    0: "none", 1: "knife", 2: "luger", 3: "mp40", 4: "grenade", 5: "panzerfaust",
    6: "flamethrower", 7: "colt", 8: "thompson", 9: "grenade_pineapple", 10: "sten",
    11: "syringe", 12: "ammo_pack", 13: "arty", 14: "silenced_luger", 15: "dynamite",
    19: "medkit", 20: "binoculars", 21: "pliers", 22: "smoke_marker", 23: "kar98",
    24: "carbine", 25: "garand", 26: "landmine", 27: "satchel", 28: "satchel_det",
    29: "smoke_bomb", 30: "mobile_mg42", 31: "k43", 32: "fg42", 34: "mortar",
    35: "akimbo_colt", 36: "akimbo_luger", 37: "gpg40", 38: "m7", 39: "silenced_colt",
    40: "garand_scope", 41: "k43_scope", 42: "fg42_scope", 43: "mortar_set",
    44: "adrenaline", 45: "akimbo_silenced_colt", 46: "akimbo_silenced_luger",
    47: "mobile_mg42_set", 48: "kabar", 49: "mobile_browning", 50: "mobile_browning_set",
    51: "mortar2", 52: "mortar2_set", 53: "bazooka", 54: "mp34", 55: "airstrike",
}

#: adapter fix "events" (coach review et_legacy F3): melee weapons and tools that have no
#: magazine. The hook passes ps->ammoclip and ps->ammo for whatever is held, so the knife reads
#: magazine 0 and reserve 1 and looks like an empty gun with spare ammunition (the reload stall
#: of the review). With the fix their ammo_mag and ammo_reserve are null, as for any weapon
#: without a magazine. Thrown weapons (grenades, dynamite, mines) keep their counts.
NO_MAGAZINE = frozenset({"knife", "kabar", "syringe", "medkit", "pliers", "ammo_pack",
                         "binoculars", "adrenaline"})

#: handicap fix 2026-11-15 (student decision, ET Legacy row of question 3): the agent may
#: choose its soldier class through the game's own class selection, the same SetTeam join a
#: human reaches through the limbo menu or the "team r <class>" console command
#: (src/game/g_cmds.c Cmd_Team_f line 2226, Cmd_Class_f line 2383; the hook calls SetTeam
#: in hook/thesis_ctl.c TB_JoinTeam). Names are the game's player classes, in the order of
#: bg_classes.c (PC_SOLDIER 0 ... PC_COVERTOPS 4). The census medic (class 1) carries one
#: MP40 magazine and no reserve (bg_classes.c line 75); the soldier carries the MP40 with 30
#: in the magazine and 60 in reserve (line 49, Thompson for the Allies at line 176).
CLASS_CHOICE_KEY = "class_choice"
PLAYER_CLASSES = {"soldier": 0, "medic": 1, "engineer": 2, "fieldops": 3, "covertops": 4}
CLASS_CHOICE_DEFAULT = "soldier"       # what class_choice: true selects
CENSUS_CLASS = 1                       # the launch default of agent_class, unchanged

#: layer input fix 2026-11-15 (instrument review C, P0-2, the Stage 3H leak 2 pattern), launch
#: config key "layer_inputs" (renamed from "layer_live_fov" the same night by orchestrator
#: ruling, so one key serves every adapter; the old name is refused), OFF by default so Rounds 0 and 1 are untouched. The shipped
#: client changes the field of view, so a constant FOV_V lets the human-like layer see more
#: than the camera shows. Source, src/cgame/cg_view.c CG_Zoom (896-978) and CG_CalcFov
#: (986-1200): a held scoped weapon sets cg.zoomval = Com_Clamp(zoomIn 4, zoomOut 32,
#: cg_zoomDefaultSniper 20) = 20 (weapon table, src/game/bg_misc.c from line 158, and the
#: cvar default at src/cgame/cg_cvars.c 351), binoculars with EF_ZOOMING set the same 20, a
#: manned MG42 or AA gun (PERS_HWEAPON_USE, which the server sets together with
#: EF_MG42_ACTIVE or EF_AAGUN_ACTIVE, g_cmds.c 4176-4182, g_misc.c 1218 and 1535) and a set
#: mobile MG (type MG and SET) force 55, a mounted tank (EF_MOUNTEDTANK) forces 75, and a dead
#: body gets the plain cg_fov 90 (CG_Zoom clears the zoom at health 0, and the overrides need
#: a first person view, cg_view.c 2641). With the key on the adapter reports that value from
#: the hook's own "weapon" (ps.weapon) and "eflags" (ps.eFlags) fields, which it already
#: sends. Two client only quantities are not modelled: the 150 ms binocular zoom transition
#: (ZOOM_TIME, cgame/cg_local.h 60) and the client side weapon selection lead
#: (cg.weaponSelect against ps.weapon during a switch). See
#: docs/fps-expansion/coach-v3/layer-inputs/et_legacy.md.
LIVE_FOV_KEY = "layer_inputs"          # the one layer input switch shared by every adapter
LAYER_INPUTS_KEY = LIVE_FOV_KEY
OLD_LIVE_FOV_KEY = "layer_live_fov"     # first name of the switch, 2026-11-15, now refused
CG_FOV_DEFAULT = 90.0                    # cg_fov default, src/cgame/cg_cvars.c 353
ZOOM_SCOPED_DEG = 20.0                   # Com_Clamp(4, 32, cg_zoomDefaultSniper 20)
HWEAPON_FOV_DEG = 55.0                   # cg_view.c CG_CalcFov, PERS_HWEAPON_USE and MG|SET
TANK_FOV_DEG = 75.0                      # cg_view.c CG_CalcFov, EF_MOUNTEDTANK
EF_MG42_ACTIVE, EF_AAGUN_ACTIVE = 0x20, 0x400000     # bg_public.h 731, 758
EF_MOUNTEDTANK = 0x8000                  # EF_TAGCONNECT, bg_public.h 746-747
EF_ZOOMING = 0x40000                     # bg_public.h 751
#: weapon ids of type WEAPON_TYPE_SCOPED (bg_misc.c weaponTable, bg_public.h 893-895)
SCOPED_WEAPONS = frozenset({40, 41, 42})              # garand_scope, k43_scope, fg42_scope
#: weapon ids of type WEAPON_TYPE_MG | WEAPON_TYPE_SET (bg_public.h 900 and 905)
SET_MG_WEAPONS = frozenset({47, 50})                  # mobile_mg42_set, mobile_browning_set
#: Student decision of 2026-11-15 ("Stay as medic, drop this fix"): the class choice is NOT
#: used and ET Legacy returns to the parked list. The built code above is kept, off by
#: default, as evidence; launch refuses any ON value of class_choice while this flag is True.
#: It is a module constant, not a config key, so no launch config can switch the fix back on.
#: Only an offline test may lower it.
CLASS_CHOICE_NOT_USED = True
CLASS_CHOICE_NOT_USED_MSG = ("the ET Legacy class choice is not used, by student decision of "
                             "2026-11-15 (\"Stay as medic, drop this fix\"): the agent stays the "
                             "census medic and ET Legacy is parked again. See "
                             "docs/fps-expansion/coach-v3/handicap-fixes/et_legacy.md")

CFG = """set g_customConfig ""
set sv_advert 0
set sv_pure 0
set g_protect 1
set omnibot_enable {omni}
set omnibot_path "{rt}/legacy/omni-bot"
set g_gametype {gametype}
set g_doWarmup 0
set sv_maxclients 24
set g_forcerespawn -1
set g_redlimbotime 3000
set g_bluelimbotime 3000
set sv_cheats 1
set timelimit 0
set g_log ""
set sv_master1 ""
set sv_master2 ""
set sv_master3 ""
set sv_master4 ""
set sv_master5 ""
"""


class EtLegacyAdapter(Adapter):
    name = "et_legacy"
    tier = "T1"
    engine = "id Tech 3 (ET: Legacy 2.86.2, dedicated server, qagame hook)"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self._procs = ProcessGroup("et_legacy")
        self._ch: JsonLineChannel | None = None
        self._pop: Any = None
        self._closed = False
        self._last: dict[str, Any] | None = None
        self._self_last: dict[str, Any] = {}
        self._t0 = 0
        self._tick = 0
        self._was_alive: bool | None = None
        self._gamestate: int | None = None
        self._obj_cs: str | None = None
        self._log = ""
        self.ctl_port = 0
        self.net_port = 0
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"map": "oasis", "gametype": 2, "bots": 6, "agent_class": 1, "team": "r",
                    "sv_fps": 30, "kticks": 4, "connect_timeout": 60.0, "io_timeout": 60.0,
                    "max_steps": 0, "spawn_steps": 120, "bot_settle_steps": 60,
                    "det_shim": True, "wrap": None, "exact_rate": 1,
                    # pass 3: opt-in diagnostic only. Off = shipped input, the policy's own
                    # jump takes a dead body to limbo; on = the hook presses it every dead step.
                    "respawn_jump": False,
                    # rollout 2026-11-08: a bug build's runtime and home (default: the
                    # adapter's own runtime for both, as before), and the injected-bug guard
                    # list, delivered as UFA_BUGS (empty = none, the default runtime has no
                    # reader for it)
                    "rt": RT, "home": None, "ufa_bugs": []}
        self.cfg.update(config or {})
        # handicap fix 2026-11-15, opt in key class_choice (absent = the census medic, and
        # self.cfg is then exactly as before). See resolve_agent_class and
        # docs/fps-expansion/coach-v3/handicap-fixes/et_legacy.md
        if class_choice_name(config) is not None:
            if CLASS_CHOICE_NOT_USED:
                raise ValueError(f"{CLASS_CHOICE_KEY} refused: " + CLASS_CHOICE_NOT_USED_MSG)
            self.cfg["agent_class"] = resolve_agent_class(config)
        # 2026-11-15, orchestrator ruling on the auditor's note: the student's "Stay as medic"
        # decision also covers the older launch key agent_class, so any class other than the
        # census medic (1) is refused here, before anything starts. Lowered together with
        # CLASS_CHOICE_NOT_USED only, so the built class choice code stays testable.
        if CLASS_CHOICE_NOT_USED:
            ac = self.cfg.get("agent_class", CENSUS_CLASS)
            # only values whose argv text is exactly the census "1" pass (1.0 would send "1.0")
            if not ((type(ac) is int and ac == CENSUS_CLASS) or ac == str(CENSUS_CLASS)):
                raise ValueError(f"agent_class={ac!r} refused: only the census medic "
                                 f"({CENSUS_CLASS}) is allowed. " + CLASS_CHOICE_NOT_USED_MSG)
        self._fix = enabled_groups(config)
        self._closed = False       # a relaunch must be closable again
        c = self.cfg
        self.ctl_port = find_free_port(PORT_LO, PORT_HI, kind="tcp")
        self.net_port = find_free_port(self.ctl_port + 1, PORT_HI, kind="udp")
        logs = os.path.join(WORK_WIN, "logs")
        os.makedirs(logs, exist_ok=True)
        self._log = os.path.join(logs, f"server-{int(time.time())}.log")
        rt = str(c["rt"])
        home = str(c["home"] or rt)
        cfg = CFG.format(omni=1 if c["bots"] else 0, rt=rt, gametype=int(c["gametype"]))
        run_wsl(f"mkdir -p {home}/legacy; cat > {home}/legacy/ufa_env.cfg <<'UFAEOF'\n{cfg}UFAEOF\n",
                timeout=30, check=True)
        fixedtime = int(1000 / int(c["sv_fps"]))
        wrap = c["wrap"]
        if wrap is None:      # same seed, same world across launches, see ADAPTER.md section 4
            wrap = ["setarch", "x86_64", "-R"]
            if c["det_shim"]:
                wrap = ["env", f"LD_PRELOAD={rt}/det_shim.so", f"UFA_SEED={int(seed)}", *wrap]
        argv = [*wrap, f"{rt}/etlded.x86_64",
                "+set", "fs_basepath", rt, "+set", "fs_homepath", home,
                "+set", "dedicated", "1", "+set", "net_ip", "127.0.0.1",
                "+set", "net_port", str(self.net_port), "+set", "fs_game", "legacy",
                "+set", "com_hunkMegs", "256", "+set", "sv_fps", str(c["sv_fps"]),
                "+set", "timedemo", "1", "+set", "fixedtime", str(fixedtime),
                "+set", "thesis_exact_rate", str(int(c["exact_rate"])),
                "+set", "thesis_port", str(self.ctl_port), "+set", "thesis_agents", "1",
                "+set", "thesis_class", str(c["agent_class"]), "+set", "thesis_team", str(c["team"]),
                "+set", "thesis_kticks", str(c["kticks"]),
                "+set", "thesis_respawn_jump", "1" if c["respawn_jump"] else "0",
                "+set", "thesis_seed", str(max(1, int(seed))),
                "+exec", "ufa_env.cfg", "+map", str(c["map"])]
        bugs = c.get("ufa_bugs") or []
        if isinstance(bugs, str):
            bugs = [b for b in bugs.replace(";", ",").replace(" ", ",").split(",") if b]
        kw = {"env": {"UFA_BUGS": ",".join(str(b) for b in bugs)}} if rt != RT else {}
        self._pop = self._procs.start(argv, wsl=True, cwd=rt, log_path=self._log, **kw)
        self._ch = JsonLineChannel.connect(
            "127.0.0.1", self.ctl_port, timeout=float(c["connect_timeout"]),
            io_timeout=float(c["io_timeout"]), alive=lambda: self._pop.poll() is None)
        st = self._act(NOOP)
        if c["bots"]:
            for _ in range(int(c["bot_settle_steps"])):   # Omni-bot loads after G_InitGame
                st = self._act(NOOP)
            st = self._cmd(f"bot maxbots {int(c['bots'])}")
            for _ in range(int(c["bot_settle_steps"])):
                st = self._act(NOOP)
        self._last = st

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._ch is not None:
                try:
                    self._ch.sock.settimeout(2.0)
                    self._ch.sock.sendall(b"QUIT\n")
                    time.sleep(0.3)
                except OSError:
                    pass
                self._ch.close()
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

    def _act(self, payload: str) -> dict[str, Any]:
        return self._line("ACT " + payload)

    def _cmd(self, text: str) -> dict[str, Any]:
        return self._line("CMD " + text)

    @staticmethod
    def _encode(a: Action) -> str:
        fwd, rgt = MOVES[a.move]
        up = 127 if a.jump else 0
        buttons = (BUTTON_ATTACK if a.fire else 0) | (BUTTON_ACTIVATE if a.use else 0)
        wb = WBUTTON_RELOAD if a.reload else 0
        flags = (F_NEXTWEP if a.next_weapon else 0) | (F_CROUCHHOLD if a.crouch else 0)
        # id Tech: viewangles yaw grows to the left (as the contract), pitch grows DOWN.
        if a.look is not None:    # contract 1.1: a RATE over the step's frames (hook TB_F_LOOKRATE)
            dyaw, dpitch = float(a.look[0]), -float(a.look[1])
            flags |= F_LOOKRATE
        else:
            dyaw, dpitch = TURN_DEG[a.turn], -PITCH_DEG[a.pitch]
        return f"{fwd} {rgt} {up} {dyaw:.4f} {dpitch:.4f} {buttons} {wb} 0 {flags}"

    # ---------------------------------------------------------------- episode
    def reset(self, seed: int) -> dict[str, Any]:
        self._cmd(f"set thesis_seed {max(1, int(seed))}")
        st = self._line("RESTART")
        for _ in range(int(self.cfg["spawn_steps"])):
            ag = (st.get("agents") or [{}])[0]
            if ag.get("alive") and "pos" in ag:
                break
            st = self._act(NOOP)
        else:
            raise RuntimeError("agent never spawned after RESTART; see " + self._log)
        self._t0 = int(st["time"])
        self._tick = 0
        self._was_alive = True
        self._gamestate = st.get("gamestate")
        self._obj_cs = st.get("obj_cs")
        self._last = st
        evs = [make_event(EV_ROUND_START, 0, detail={"seed": int(seed), "map": self.cfg["map"]})]
        return self._to_canonical(st, evs)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        st = self._act(self._encode(action))
        self._tick += int(self.cfg["kticks"])
        self._last = st
        obs = self._to_canonical(st, self._events(st))
        return obs, obs["events"]

    # ---------------------------------------------------------------- conversion
    def _events(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        t = self._tick
        ag = (st.get("agents") or [{}])[0]
        cn = ag.get("cn")
        ev: list[dict[str, Any]] = []
        if ag.get("shots"):
            ev.append(make_event(EV_WEAPON_FIRED, t, source="self", amount=float(ag["shots"]),
                                 detail=WEAPONS.get(ag.get("weapon"))))
        # hits and dmg_out are live enemy clients only; the hook keeps every other
        # target in its own bucket, so nothing below credits the agent by mistake.
        vic = ag.get("vic") if (ag.get("vic") or 0) >= 0 else None
        if ag.get("hits"):
            ev.append(make_event(EV_HIT, t, source="self", target=vic, amount=float(ag["hits"]),
                                 detail={"kind": "enemy"}))
        if ag.get("dmg_out"):
            ev.append(make_event(EV_DAMAGE_DEALT, t, source="self", target=vic,
                                 amount=float(ag["dmg_out"]), detail={"kind": "enemy"}))
        if ag.get("h_team"):
            ev.append(make_event(EV_HIT, t, source="self", amount=float(ag["h_team"]),
                                 detail={"kind": "team"}))
        for key, kind in (("d_team", "team"), ("d_corpse", "corpse"), ("d_world", "world")):
            if ag.get(key):
                ev.append(make_event(EV_DAMAGE_DEALT, t, source="self", amount=float(ag[key]),
                                     detail={"kind": kind}))
        for key, kind in (("in_enemy", "enemy"), ("in_team", "team"), ("in_self", "self"),
                          ("in_world", "hazard")):
            if ag.get(key):
                ev.append(make_event(EV_DAMAGE_TAKEN, t, target="self", amount=float(ag[key]),
                                     source="self" if kind == "self" else None, detail={"kind": kind}))
        # A kill or death needs the player_die tap as well as the counter delta. The
        # counters alone jump across a round restart, when ClientSpawn restores them
        # (measured: a false death of amount 2 with no player_die behind it).
        if ag.get("d_kills") and (ag.get("k_vic") or -1) >= 0:   # never team or self
            ev.append(make_event(EV_KILL, t, source="self", target=ag["k_vic"],
                                 amount=float(ag["d_kills"]),
                                 detail={"kind": "enemy", "mod": ag.get("k_mod")}))
        if ag.get("dth"):
            kind = DEATH_KIND.get(ag["dth"], "unknown")
            by = "self" if kind == "self" else (ag.get("dth_by") if (ag.get("dth_by") or 0) >= 0 else None)
            ev.append(make_event(EV_DEATH, t, source=by, target="self", amount=1.0,
                                 detail={"kind": kind, "mod": ag.get("dth_mod")}))
        if ag.get("d_pickups"):
            ev.append(make_event(EV_PICKUP, t, target="self", amount=float(ag["d_pickups"])))
        for key, what in (("d_plants", "plant"), ("d_defuse", "defuse"),
                          ("d_constr", "construct"), ("d_revdone", "revive")):
            if ag.get(key):
                ev.append(make_event(EV_OBJECTIVE, t, source="self", amount=float(ag[key]), detail=what))
        if "pos" in ag:
            alive = bool(ag.get("alive"))
            if alive and self._was_alive is False:
                ev.append(make_event(EV_RESPAWN, t, target="self"))
            self._was_alive = alive
        cs = st.get("obj_cs")
        if cs != self._obj_cs:
            if self._obj_cs is not None:
                ev.append(make_event(EV_OBJECTIVE, t, detail={"obj_cs": cs}))
            self._obj_cs = cs
        gs = st.get("gamestate")
        if gs != self._gamestate:
            ev.append(make_event(EV_ROUND_END if gs == GS_INTERMISSION else EV_LEVEL_CHANGE,
                                 t, detail={"gamestate": gs}))
            self._gamestate = gs
        return ev

    def _to_canonical(self, st: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        ag = (st.get("agents") or [{}])[0]
        if "pos" in ag:
            self._self_last = ag
        src = self._self_last
        team = src.get("team")
        yaw, pitch = (src.get("ang") or [0.0, 0.0])[:2]
        me = {
            "pos": [float(v) for v in (src.get("pos") or [0.0, 0.0, 0.0])],
            "yaw_deg": wrap_deg(float(yaw)),
            "pitch_deg": max(-90.0, min(90.0, -wrap_deg(float(pitch)))),
            "vel": [float(v) for v in src["vel"]] if src.get("vel") else None,
            "hp": float(src.get("hp", 0)),
            "hp_max": float(src["hpmax"]) if "hpmax" in src else None,
            "armor": None,
            "weapon": WEAPONS.get(src.get("weapon")) if "weapon" in src else None,
            "ammo_mag": int(src["clip"]) if "clip" in src else None,
            "ammo_reserve": int(src["ammo"]) if "ammo" in src else None,
            "alive": bool(ag.get("alive")),
            "crouched": bool(int(src["pmf"]) & PMF_DUCKED) if "pmf" in src else None,
            "fov_deg": FOV_V,
        }
        if live_fov_on(self.cfg):         # layer input fix 2026-11-15, off by default
            me["fov_deg"] = fov_v_from_h(live_fov_h(src.get("weapon"), src.get("eflags"),
                                                    bool(ag.get("alive"))))
        if fix_on(self._fix, "events") and me["weapon"] in NO_MAGAZINE:
            me["ammo_mag"] = me["ammo_reserve"] = None
        actors = []
        for p in st.get("players") or []:
            t = p.get("team")
            act = {"id": p["cn"], "kind": "bot", "team": TEAMS.get(t, str(t)),
                   "pos": [float(v) for v in p["pos"]], "hp": float(p["hp"]),
                   "alive": bool(p["alive"]), "hostile": (t != team) if team else None,
                   "los": bool(p.get("visible"))}
            ef = int(p.get("ef") or 0)
            if ef & (EF_PRONE | EF_PRONE_MOVING):
                act["aim_height"], act["stance"] = AIM_HEIGHT_PRONE, "prone"
            elif ef & EF_CROUCHING:
                act["aim_height"], act["stance"] = AIM_HEIGHT_CROUCH, "crouched"
            actors.append(act)
        gs = st.get("gamestate")
        done, reason = False, None
        if gs == GS_INTERMISSION:
            done, reason = True, "intermission"
        ms = int(self.cfg.get("max_steps") or 0)
        if ms and self._tick >= ms * int(self.cfg["kticks"]):
            done, reason = True, "max_steps"
        return {
            "tick": self._tick,
            "game_time_s": round((int(st["time"]) - self._t0) / 1000.0, 4),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": self.cfg.get("map"), "gamestate": gs,
                      "server_time_ms": st.get("time"), "class": src.get("class"),
                      "team": TEAMS.get(team), "limbo": bool(ag.get("limbo")),
                      "score": src.get("score"), "xp": src.get("xp"), "kills": src.get("kills"),
                      "deaths": src.get("deaths"), "rays": src.get("rays"),
                      "viewheight": src.get("vh"), "eye_height_now": src.get("vh", EYE_HEIGHT),
                      "team_hits": ag.get("h_team", 0), "team_kills_step": ag.get("d_tk", 0),
                      "self_kills_step": ag.get("d_sk", 0), "onground": bool(src.get("onground")),
                      "objectives": st.get("objectives"), "obj_cs": st.get("obj_cs"),
                      **self._rollout_extra(src),
                      **({"items": self.cabinet_rows(st)} if fix_on(self._fix, "items") else {})},
        }

    @staticmethod
    def cabinet_rows(st: Mapping[str, Any]) -> list[dict[str, Any]]:
        """adapter fix "items" (coach review et_legacy F6): the map's health and ammunition
        cabinets as contract 1.3 ``extra.items`` rows. The hook already sends them in its
        objective list (one ``{"n", "pos", "team", "spawnflags", "count", "name"}`` per
        ET_OID_TRIGGER, the map's own info display), for example entity 328 "Health and Ammo
        Cabinets" on oasis. A row is listed when the map's name for it says cabinet. id is the
        entity number, kind the map's name as a plain word ("health_and_ammo_cabinets").
        available is null: the hook does not send the cabinets' charge."""
        rows = []
        for o in st.get("objectives") or []:
            name = str(o.get("name") or "") if isinstance(o, dict) else ""
            if "cabinet" not in name.lower() or o.get("pos") is None:
                continue
            kind = "_".join(w for w in "".join(ch if ch.isalnum() else " " for ch in name.lower()).split())
            rows.append(item_row(int(o["n"]), kind, o["pos"], None, name=name))
        return rows

    @staticmethod
    def _rollout_extra(src: Mapping[str, Any]) -> dict[str, Any]:
        """rollout 2026-11-08: fields of a runtime whose hook carries the observation
        additions of bugs/apply_obs_rollout.py. Nothing is added on any other runtime."""
        if "wstate" not in src:
            return {}
        cap = {}
        if "cpn" in src:   # rollout 2026-11-09: bugs/apply_obs_capture.py (spawn flag captures)
            cap = {"capture_n": int(src["cpn"]),
                   "capture": {"own_on": src.get("cpown"), "own_n": src.get("cpownn"),
                               "opp_on": src.get("cpopp"), "opp_n": src.get("cpoppn")}}
        if "dc" in src:    # rollout 2026-11-09: bugs/apply_obs_dmgcall.py (ET-DMG-01 damage calls)
            cap["dmg_calls"] = [{"dmg_in": r[0], "take": r[1], "target": r[2], "mod": r[3], "perp_v": r[4],
                                 "alive_before": bool(r[5]), "perp_gd": r[6], "perp_bf": r[7]}
                                for r in src["dc"] if isinstance(r, list) and len(r) >= 8]
        return {**cap, "reload_active": int(src["wstate"]) == WEAPON_RELOADING,
                "weaponstate": int(src["wstate"]),
                "revive_n": int(src.get("rvn", 0)),
                "revive": {"target": src.get("rvtgt"), "hp": src.get("rvhp"),
                           "hp_max_before": src.get("rvmax0"), "full_skill": bool(src.get("rvfull"))},
                "spawn_n": int(src.get("spn", 0)),
                "spawn": {"yaw": src.get("spyaw"), "revived": bool(src.get("sprev"))},
                "heal_in": int(src.get("heal", 0))}

    # ---------------------------------------------------------------- screenshot
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """First person view of the agent, from a spectator client on the virtual display.

        The dedicated server renders nothing, so a real ET: Legacy client joins it on
        Xvfb :323 with software GL and follows the agent's slot. The server only runs
        while we step, so the agent keeps stepping (walking) during the capture.
        """
        if self._ch is None:
            return False
        cn = self._self_last.get("cn", 0)
        logs = os.path.join(WORK_WIN, "logs")
        vport = find_free_port(self.net_port + 1, PORT_HI, kind="udp")
        view = (f'set ufa_f "follow {cn}; wait 60; vstr ufa_f"\n'
                'set cg_drawGun 1\nvstr ufa_f\n')
        run_wsl(f"mkdir -p {RT}/vhome/legacy; cat > {RT}/vhome/legacy/ufa_view.cfg <<'UFAEOF'\n"
                f"{view}UFAEOF\n", timeout=30, check=True)
        xv = Xvfb(XVFB_DISPLAY, self._procs, width=800, height=600)
        xv.start()
        argv = [*self.cfg.get("client_wrap", []), f"{RT}/etl.x86_64", "+set", "fs_basepath", RT, "+set", "fs_homepath", f"{RT}/vhome",
                "+set", "fs_game", "legacy", "+set", "net_port", str(vport),
                "+set", "r_fullscreen", "0", "+set", "r_mode", "-1",
                "+set", "r_customwidth", "800", "+set", "r_customheight", "600",
                "+set", "com_introplayed", "1", "+set", "s_initsound", "0",
                "+set", "cl_allowDownload", "0", "+set", "com_motd", "0",   # no motd.etlegacy.com packet
                "+set", "com_hunkMegs", "256",
                "+set", "name", "ufa_view", "+connect", f"127.0.0.1:{self.net_port}",
                "+exec", "ufa_view.cfg"]
        clog = os.path.join(logs, f"client-{int(time.time())}.log")
        env = dict(xv.env(), LIBGL_ALWAYS_SOFTWARE="1")
        pop = self._procs.start(argv, wsl=True, cwd=RT, env=env, log_path=clog)
        t0 = time.monotonic()
        wait_s = float(self.cfg.get("shot_wait_s", 60.0))
        esc_at = [wait_s - 18.0, wait_s - 12.0]     # close the limbo panel once the map is up
        ok = False
        while time.monotonic() - t0 < wait_s and pop.poll() is None:
            rays = self._self_last.get("rays") or [0] * 9       # 9 clearance probes, 4 is ahead
            st = self._act(self._encode(Action(turn=0 if rays[4] >= 500 else 2)))
            if "pos" in (st.get("agents") or [{}])[0]:
                self._self_last = st["agents"][0]
            time.sleep(0.08)
            if esc_at and time.monotonic() - t0 > esc_at[0]:
                esc_at.pop(0)
                run_wsl(f"DISPLAY={xv.display} xdotool mousemove 400 300 key Escape", timeout=15)
        if pop.poll() is None:
            ok = xv.screenshot(path)
        return ok

    # ---------------------------------------------------------------- report
    def capabilities(self) -> dict[str, Any]:
        caps = mark_caps(self._capabilities(), self._fix)
        choice = class_choice_name(self.cfg)
        if choice is not None:    # handicap fix 2026-11-15, only stamped when switched on
            caps[CLASS_CHOICE_KEY] = {"class": choice, "agent_class": PLAYER_CLASSES[choice],
                                      "path": "stock SetTeam join (g_cmds.c Cmd_Team_f)"}
        if live_fov_on(self.cfg):  # layer input fix 2026-11-15, only stamped when switched on
            caps[LIVE_FOV_KEY] = {"source": "cg_view.c CG_Zoom and CG_CalcFov from the hook's "
                                            "weapon and eflags", "base_fov_h_deg": CG_FOV_DEFAULT}
        return caps

    def _capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier="T1", engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "absent", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.alive": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived",
                 **({"extra.items": "authoritative"} if fix_on(self._fix, "items") else {})},
            speed="lockstep", determinism="expected" if self.cfg.get("det_shim", True) else "none",
            headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=ASPECT, look=True, target_height=TARGET_HEIGHT,
            notes="Lockstep inside qagame; server frames 30 Hz, 4 frames per control step, "
                  "133, 133 or 134 ms on level.time. Determinism holds for a replay from a fresh "
                  "launch (same seed, same actions, resets included) under det_shim and ASLR off. "
                  "Two episodes inside one process differ, because Omni-bot keeps state over "
                  "map_restart. fov_deg is the client default cg_fov 90 at 4:3, constant; the hook "
                  "does not see zoom. Screenshot uses a spectator client on Xvfb.")


def class_choice_name(config: Mapping[str, Any] | None) -> str | None:
    """The class named by the opt in key ``class_choice``, or None when it is off.

    Off: key absent, None, False, or one of "", "off", "no", "0", "false". On: a class name
    of PLAYER_CLASSES (case and spaces ignored, "field ops" and "covert ops" accepted), or
    True / "on" / "yes" / "1" / "true", which select CLASS_CHOICE_DEFAULT (the soldier).
    Anything else raises ValueError, so a misspelt class never falls back silently.
    """
    v = (config or {}).get(CLASS_CHOICE_KEY)
    if v is None or v is False:
        return None
    if v is True:
        return CLASS_CHOICE_DEFAULT
    if isinstance(v, str):
        t = v.strip().lower().replace(" ", "").replace("_", "").replace("-", "")
        if t in ("", "off", "no", "0", "false"):
            return None
        if t in ("on", "yes", "1", "true"):
            return CLASS_CHOICE_DEFAULT
        if t in PLAYER_CLASSES:
            return t
    raise ValueError(f"{CLASS_CHOICE_KEY}={v!r} is not one of {sorted(PLAYER_CLASSES)} or on/off")


def resolve_agent_class(config: Mapping[str, Any] | None) -> int:
    """The ``thesis_class`` value for this launch.

    With ``class_choice`` off this is exactly the old behaviour: ``agent_class`` from the
    config, or the census medic (1). With it on it is the chosen class. Giving both keys with
    different classes raises, so two settings never disagree silently.
    """
    cfg = config or {}
    choice = class_choice_name(cfg)
    if choice is None:
        return int(cfg.get("agent_class", CENSUS_CLASS))
    pc = PLAYER_CLASSES[choice]
    if "agent_class" in cfg and int(cfg["agent_class"]) != pc:
        raise ValueError(f"agent_class={cfg['agent_class']!r} disagrees with "
                         f"{CLASS_CHOICE_KEY}={cfg[CLASS_CHOICE_KEY]!r} (class {pc})")
    return pc


def live_fov_on(config: Mapping[str, Any] | None) -> bool:
    """The layer_inputs switch. Absent, None, False, 0 or "off" means off (Rounds 0 and 1).

    The switch was first named "layer_live_fov"; a config still carrying that name is refused,
    so a stale plan can never run with the fix silently off."""
    if OLD_LIVE_FOV_KEY in (config or {}):
        raise ValueError(f"{OLD_LIVE_FOV_KEY!r} was renamed to {LIVE_FOV_KEY!r} on 2026-11-15 "
                         f"(one layer input switch for every adapter); use {LIVE_FOV_KEY!r}")
    v = (config or {}).get(LIVE_FOV_KEY)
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
    raise ValueError(f"{LIVE_FOV_KEY}={v!r} is not on or off")


def live_fov_h(weapon: Any, eflags: Any, alive: bool) -> float:
    """The horizontal field of view a stock client (cg_fov 90) would render for this state,
    following CG_Zoom and CG_CalcFov in src/cgame/cg_view.c. Steady state values, without the
    150 ms binocular transition."""
    if not alive:
        return CG_FOV_DEFAULT
    w = int(weapon or 0)
    ef = int(eflags or 0)
    fov = CG_FOV_DEFAULT
    if ef & EF_ZOOMING or w in SCOPED_WEAPONS:
        fov = ZOOM_SCOPED_DEG
    if ef & (EF_MG42_ACTIVE | EF_AAGUN_ACTIVE) or w in SET_MG_WEAPONS:
        fov = HWEAPON_FOV_DEG
    elif ef & EF_MOUNTEDTANK:
        fov = TANK_FOV_DEG
    return fov


def fov_v_from_h(fov_h: float) -> float:
    """Vertical angle at the adapter's 4:3 aspect, as FOV_V is derived from cg_fov 90."""
    return 2.0 * math.degrees(math.atan(math.tan(math.radians(fov_h) / 2.0) / ASPECT))


ADAPTER_CLASS = EtLegacyAdapter
