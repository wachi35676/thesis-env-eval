"""UFA adapter for Unvanquished (uid N0035), tier T1, Daemon engine (id Tech 3 derived).

The game runs as the official 0.56.2 dedicated server (daemonded) in WSL Ubuntu, with
the sandboxed NaCl sgame replaced by a NATIVE sgame built from the v0.56.2 source plus
hook/thesis_ctl.cpp (inert unless the cvar thesis_port is set). The hook listens on
loopback, blocks the server frame on one action line per control step, drives one
ordinary bot slot with its behaviour tree bypassed, and answers with one JSON line of
authoritative state. See ADAPTER.md.

Wire protocol, always one line each way:
    -> "ACT <fwd> <right> <up> <dyaw> <dpitch> <buttons> <nextweapon> <reload>"
    -> "CMD <console text>"   (no-op step, the text goes to the server console)
    -> "QUIT"
    <- one JSON state line
"""
from __future__ import annotations

import math
import os
import shlex
import time
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.adapters.unvanquished import c14 as _c14
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import (Action, EV_DAMAGE_DEALT, EV_DAMAGE_TAKEN, EV_DEATH, EV_HIT,
                          EV_KILL, EV_OBJECTIVE, EV_RESPAWN, EV_ROUND_END, EV_ROUND_START,
                          EV_WEAPON_FIRED, PITCH_DEG, TURN_DEG, make_event, wrap_deg)

PORT_LO, PORT_HI = 41320, 41340          # assignment block (20 ports)
XVFB_DISPLAY = 366
WORK_WIN = r"D:\fps-slr\adapters\work\N0035"
TOP = "/root/ufa-N0035"
RT = f"{TOP}/rt"                         # runtime assembled by hook/build_runtime.sh

BTN_ATTACK, BTN_ACTIVATE = 1, 2          # hook button bits
WEAPON_RELOADING = 4                     # weaponstate_t, src/shared/bg_public.h line 331 (rollout 2026-11-08)
PMF_DUCKED = 1
TEAM_ALIENS, TEAM_HUMANS = 1, 2
TEAMS = {TEAM_ALIENS: "aliens", TEAM_HUMANS: "humans"}
MOVES = {0: (0, 0), 1: (127, 0), 2: (-127, 0), 3: (0, -127), 4: (0, 127)}
NOOP = "0 0 0 0 0 0 0 0"
ASPECT = 4.0 / 3.0                       # the client screenshot's 800 x 600
UNITS_PER_M = 40.0                       # approximate, a 72 unit tall body read as 1.8 m
#: Adapter fixes group scale_estimate: the estimate, its source line and its plausibility
#: check live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).
EYE_HEIGHT = 24.0                        # human viewheight; extra.eye_height_now follows the stance (7 crouched)
#: Torso centre above an actor's pos (the entity origin). The agent plays humans, so its
#: opponents are aliens. The shipped class boxes (configs/classes/*.model.cfg) centre at
#: 0 above the origin for dretch (level0), basilisk (level1) and granger (builder),
#: -4 for marauder (level2), +4.5 for dragoon (level3), +24 for tyrant (level4).
TARGET_HEIGHT = 0.0
#: Pass 3: per actor aim point (contract key aim_height), the centre of the shipped class
#: box above the entity origin, read from configs/classes/<class>.model.cfg in
#: res-players_0.56.dpk (mins z, maxs z, crouchMaxs z). Hits are traced against these boxes.
#: (standing centre, crouched centre, crouched viewheight); aliens have crouchMaxs = maxs.
CLASS_BOX_CENTRE = {
    "level0": (0.0, 0.0, None),          # -15..15
    "level1": (0.0, 0.0, None),          # -15..15
    "level2": (-4.0, -4.0, None),        # -22..14
    "level2upg": (-4.0, -4.0, None),     # -24..16
    "level3": (4.5, 4.5, None),          # -23..32
    "level3upg": (4.0, 4.0, None),       # -29..37
    "level4": (24.0, 24.0, None),        # -22..70
    "builder": (0.0, 0.0, None),         # -20..20
    "builderupg": (0.0, 0.0, None),      # -20..20
    "human_naked": (4.0, -4.0, 7),       # -24..32, crouched -24..16, crouchViewheight 7
    "human_light": (4.0, -4.0, 7),
    "human_medium": (4.0, -4.0, 7),
    "human_bsuit": (-4.5, -9.5, 12),     # -38..29, crouched -38..19, crouchViewheight 12
}
#: Every armed buildable box is symmetric about its origin (configs/buildables/*.model.cfg in
#: res-buildables_0.56.dpk: mgturret, rocketpod -20..20, acid_tube -15..15, spiker and hive
#: -12..12, trapper -15..15), so their aim point is the origin.
BUILDABLE_AIM_HEIGHT = 0.0


def class_aim_height(cls: Any, vh: Any) -> tuple[Any, Any]:
    """Aim point above the origin and the stance, from the shipped class box."""
    box = CLASS_BOX_CENTRE.get(str(cls))
    if box is None:
        return None, None
    stand, crouch, cvh = box
    if cvh is not None and isinstance(vh, (int, float)) and int(vh) == cvh:
        return crouch, "crouched"
    return stand, "standing"

#: Armed buildables are combatants, so they are actors (kind npc). The rest of the base
#: (reactor, overmind, telenodes, eggs) stays in extra.buildables.
ARMED = {"mgturret", "rocketpod", "acid_tube", "spiker", "hive", "trapper"}


class UnvanquishedAdapter(Adapter):
    name = "unvanquished"
    tier = "T1"
    engine = "Daemon (id Tech 3 derived), Unvanquished 0.56.2, native sgame hook"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._pop: Any = None
        self._closed = False
        self._booted_seed: int | None = None
        self._fresh = False
        self._st: dict[str, Any] = {}
        self._ag_last: dict[str, Any] = {}
        self._t0 = 0
        self._tick = 0
        self._was_alive: bool | None = None
        self._intermission = False
        self._team_kills = 0
        self._log = ""
        self.ctl_port = 0
        self.net_port = 0
        self.boots: list[float] = []
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"map": "plat23", "team": "humans", "bots": 4, "sv_fps": 52, "kticks": 7,
                    "connect_timeout": 240.0, "io_timeout": 240.0, "max_steps": 0,
                    "spawn_steps": 300, "aslr_off": True, "server_args": [],
                    # rollout 2026-11-08: a bug build's runtime and home (default: the
                    # adapter's own, as before) and the injected-bug guard list, delivered as
                    # UFA_BUGS (empty = none, the default runtime has no reader for it)
                    "rt": RT, "home": f"{TOP}/home", "ufa_bugs": []}
        self.cfg.update(config or {})
        self._fix = enabled_groups(config)
        self._closed = False
        rt = str(self.cfg["rt"])
        r = run_wsl(f"test -x {rt}/bin/sgame-native-exe && test -x {rt}/bin/daemonded && echo ok",
                    timeout=30)
        if "ok" not in r.stdout:
            raise RuntimeError(f"runtime missing under {rt}: run hook/build_runtime.sh")
        self._boot(seed)

    def _boot(self, seed: int) -> None:
        self._stop_game()
        c = self.cfg
        self._procs = ProcessGroup("unvanquished")
        self.ctl_port = find_free_port(PORT_LO, PORT_HI, kind="tcp")
        self.net_port = find_free_port(self.ctl_port + 1, PORT_HI, kind="udp")
        logs = os.path.join(WORK_WIN, "logs")
        os.makedirs(logs, exist_ok=True)
        self._log = os.path.join(logs, f"server-{int(time.time() * 1000)}.log")
        frame = 1000 // int(c["sv_fps"])
        rt = str(c["rt"])
        argv = (["setarch", "x86_64", "-R"] if c.get("aslr_off", True) else []) + [
            f"{rt}/bin/daemonded", "-libpath", f"{rt}/bin", "-pakpath", f"{rt}/pkg",
            "-homepath", str(c["home"]),
            "-set", "vm.sgame.type", "2", "-set", "vm.timeout", "3600",
            "-set", "net_ip", "127.0.0.1", "-set", "net_port", str(self.net_port),
            "-set", "net_enabled", "1", "-set", "sv_networkScope", "1",
            "-set", "sv_fps", str(c["sv_fps"]), "-set", "g_doWarmup", "0",
            "-set", "g_bot_navgen_onDemand", "-1", *[str(x) for x in c["server_args"]],
            "-set", "thesis_port", str(self.ctl_port), "-set", "thesis_seed", str(max(1, int(seed))),
            "-set", "thesis_kticks", str(c["kticks"]), "-set", "thesis_team", str(c["team"]),
            "+devmap", str(c["map"]),
            "+set", "common.fixedFrameTime", str(frame), "+set", "demo.timedemo", "1",
            "+set", "thesis_go", "1"]
        t0 = time.monotonic()
        bugs = c.get("ufa_bugs") or []
        if isinstance(bugs, str):
            bugs = [b for b in bugs.replace(";", ",").replace(" ", ",").split(",") if b]
        kw = {}
        if rt != RT:
            # The engine gives the sgame VM an empty environment, so the guard list goes in the
            # cvar ufa_bugs ("," = none). The default runtime gets no such argument.
            i = argv.index("+devmap")
            argv[i:i] = ["-set", "ufa_bugs", ",".join(str(b) for b in bugs) or ","]
        self._pop = self._procs.start(argv, wsl=True, cwd=f"{rt}/bin", log_path=self._log, **kw)
        self._wait_listen(float(c["connect_timeout"]))
        self._ch = JsonLineChannel.connect(
            "127.0.0.1", self.ctl_port, timeout=30.0, io_timeout=float(c["io_timeout"]),
            alive=lambda: self._pop.poll() is None)
        self._act(NOOP)
        st = self._line(f"CMD bot fill {int(c['bots'])}") if c["bots"] else self._act(NOOP)
        for _ in range(int(c["spawn_steps"])):
            if (st.get("agent") or {}).get("alive"):
                break
            st = self._act(NOOP)
        else:
            raise RuntimeError("agent never spawned; see " + self._log)
        self._st = st
        self._booted_seed = int(seed)
        self._fresh = True
        self.boots.append(round(time.monotonic() - t0, 2))

    def _wait_listen(self, timeout: float) -> None:
        """Poll ss inside WSL: the Windows relay accepts early and then drops."""
        deadline = time.monotonic() + timeout
        needle = f"127.0.0.1:{self.ctl_port}"
        while time.monotonic() < deadline:
            if self._pop.poll() is not None:
                raise RuntimeError("server exited during boot; see " + self._log)
            if needle in run_wsl(f"ss -ltn | grep {needle} || true", timeout=20).stdout:
                return
            time.sleep(0.2)
        raise TimeoutError(f"hook never listened on {needle}; see {self._log}")

    def _stop_game(self) -> None:
        if self._ch is not None:
            try:
                self._ch.sock.settimeout(2.0)
                self._ch.sock.sendall(b"QUIT\n")
                time.sleep(0.2)
            except OSError:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._stop_game()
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

    @staticmethod
    def _encode(a: Action) -> str:
        fwd, rgt = MOVES[a.move]
        up = -127 if a.crouch else (127 if a.jump else 0)
        buttons = (BTN_ATTACK if a.fire else 0) | (BTN_ACTIVATE if a.use else 0)
        # id Tech: viewangles yaw grows to the left (as the contract), pitch grows DOWN.
        # A continuous look (contract 1.1) rides the same seam as turn and pitch: the hook
        # spreads it evenly over the step's 7 frames, so it is a rate, never one snap (R10).
        if a.look is not None:
            dyaw, dpitch = float(a.look[0]), float(a.look[1])
        else:
            dyaw, dpitch = TURN_DEG[a.turn], PITCH_DEG[a.pitch]
        return (f"{fwd} {rgt} {up} {dyaw:.3f} {-dpitch:.3f} "
                f"{buttons} {a.next_weapon} {a.reload}")

    # ---------------------------------------------------------------- episode
    def reset(self, seed: int) -> dict[str, Any]:
        """A new episode is a new server process: the only route that restores every
        RNG and every entity. See ADAPTER.md for the cost."""
        if not (self._fresh and self._booted_seed == int(seed)):
            self._boot(seed)
        self._fresh = False
        st = self._st
        self._t0 = int(st["time"])
        self._tick = 0
        self._was_alive = True
        self._intermission = False
        self._team_kills = 0
        evs = [make_event(EV_ROUND_START, 0, detail={"seed": int(seed), "map": self.cfg["map"]})]
        return self._to_canonical(st, evs)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if self._intermission:          # the map is over: the server is about to change it
            obs = self._to_canonical(self._st, [])
            return obs, obs["events"]
        st = self._act(self._encode(action))
        self._tick += int(self.cfg["kticks"])
        self._st = st
        obs = self._to_canonical(st, self._events(st))
        return obs, obs["events"]

    # ---------------------------------------------------------------- conversion
    def _events(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        t = self._tick
        ag = st.get("agent") or {}
        cn = "self"                     # contract 1.1: the agent is "self" in source and target
        ev: list[dict[str, Any]] = []
        if ag.get("shots"):
            ev.append(make_event(EV_WEAPON_FIRED, t, source=cn, amount=float(ag["shots"]),
                                 detail=ag.get("weapon")))
        for e in st.get("ev") or []:
            kind = e.get("e")
            info = {k: e.get(k) for k in ("kind", "rel", "mod") if k in e}
            # rollout 2026-11-09, only on a runtime with group 2 of bugs/apply_obs_rollout.py
            info.update({k: e[k] for k in ("perp", "pgd", "base", "raw", "pbf") if k in e})
            if kind == "out":
                enemy = e.get("rel") == "enemy"
                info["friendly_fire"] = not enemy and e.get("rel") == "team"
                if fix_on(self._fix, "events"):
                    # adapter fix "events" (synthesis I7): the meter and the reward read
                    # detail.friendly, and ufa.env.agent_credit_excluded reads detail.kind as the
                    # relation (enemy, team). The hook's kind is the target's kind (client,
                    # buildable), so it moves to target_kind and kind carries the relation.
                    if info["friendly_fire"]:
                        info["friendly"] = True
                    if e.get("rel") in ("enemy", "team"):
                        info["target_kind"] = info.get("kind")
                        info["kind"] = e.get("rel")
                if enemy:
                    ev.append(make_event(EV_HIT, t, source=cn, target=e.get("tgt"),
                                         amount=float(e["amt"]), detail=info))
                ev.append(make_event(EV_DAMAGE_DEALT, t, source=cn, target=e.get("tgt"),
                                     amount=float(e["amt"]), detail=info))
            elif kind == "self":
                info["self_damage"] = True
                ev.append(make_event(EV_DAMAGE_TAKEN, t, source=cn, target=cn,
                                     amount=float(e["amt"]), detail=info))
            elif kind == "in":
                info["hazard"] = e.get("kind") == "world"
                info["friendly_fire"] = e.get("rel") == "team"
                ev.append(make_event(EV_DAMAGE_TAKEN, t, source=e.get("src"), target=cn,
                                     amount=float(e["amt"]), detail=info))
            elif kind == "died":
                info["hazard"] = e.get("kind") == "world"
                info["self_kill"] = e.get("rel") == "self"
                ev.append(make_event(EV_DEATH, t, source=cn if info["self_kill"] else e.get("src"),
                                     target=cn, detail=info))
            elif kind == "killed":
                info["cls"] = e.get("cls")
                if e.get("rel") == "enemy" and e.get("kind") == "client":
                    ev.append(make_event(EV_KILL, t, source=cn, target=e.get("tgt"), detail=info))
                elif e.get("rel") == "enemy" and e.get("kind") == "buildable":
                    ev.append(make_event(EV_OBJECTIVE, t, source=cn, target=e.get("tgt"),
                                         detail={"destroyed": e.get("cls")}))
                elif e.get("rel") == "team":
                    self._team_kills += 1
        alive = bool(ag.get("alive"))
        if alive and self._was_alive is False:
            ev.append(make_event(EV_RESPAWN, t, target=cn))
        self._was_alive = alive
        if st.get("intermission") and not self._intermission:
            self._intermission = True
            ev.append(make_event(EV_ROUND_END, t, detail={"lastwin": TEAMS.get(st.get("lastwin"))}))
        return ev

    def _to_canonical(self, st: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        ag = st.get("agent") or {}
        if "pos" in ag:
            self._ag_last = ag
        src = self._ag_last
        team = src.get("team")
        yaw, pitch = (src.get("ang") or [0.0, 0.0])[:2]
        spawned = bool(ag.get("alive"))
        has_weapon = src.get("weapon") not in (None, "none")
        ammo_mag = int(src["ammo"]) if has_weapon and not src.get("infammo") else None
        reserve = (int(src["clips"]) * int(src["maxammo"])
                   if has_weapon and not src.get("infammo") else None)
        me = {
            "pos": [float(v) for v in (src.get("pos") or [0.0, 0.0, 0.0])],
            "yaw_deg": wrap_deg(float(yaw)),
            "pitch_deg": max(-90.0, min(90.0, -wrap_deg(float(pitch)))),
            "vel": [float(v) for v in src["vel"]] if src.get("vel") else None,
            "hp": float(src.get("hp", 0)) if spawned else 0.0,
            "hp_max": float(src["hpmax"]) if src.get("hpmax") else None,
            "armor": None,
            "weapon": src.get("weapon") if has_weapon else None,
            "ammo_mag": ammo_mag,
            "ammo_reserve": reserve,
            "alive": spawned,
            "crouched": bool(int(src["pmf"]) & PMF_DUCKED) if "pmf" in src else None,
            "fov_deg": float(src["fovy"]) if src.get("fovy") else None,
        }
        actors = []
        for p in st.get("players") or []:
            t = p.get("team")
            act = {"id": p["cn"], "kind": "bot" if p.get("bot") else "player",
                   "team": TEAMS.get(t, str(t)), "pos": [float(v) for v in p["pos"]],
                   "hp": float(p["hp"]), "alive": bool(p["alive"]),
                   "hostile": (t != team) if team else None, "los": bool(p.get("los")),
                   "class": p.get("class")}
            ah, stance = class_aim_height(p.get("class"), p.get("vh"))
            if ah is not None:
                act["aim_height"], act["stance"] = ah, stance
            actors.append(act)
        for b in st.get("buildables") or []:
            if b.get("c") in ARMED:
                t = b.get("team")
                actors.append({"id": f"b{b['id']}", "kind": "npc", "team": TEAMS.get(t, str(t)),
                               "pos": [float(v) for v in b["pos"]], "hp": float(b["hp"]),
                               "alive": float(b["hp"]) > 0, "hostile": (t != team) if team else None,
                               "los": bool(b.get("los")), "class": b.get("c"),
                               "aim_height": BUILDABLE_AIM_HEIGHT})
        done, reason = False, None
        if st.get("intermission"):
            done, reason = True, "intermission"
        ms = int(self.cfg.get("max_steps") or 0)
        if ms and self._tick >= ms * int(self.cfg["kticks"]):
            done, reason = True, "max_steps"
        obs = {
            "tick": self._tick,
            "game_time_s": round((int(st["time"]) - self._t0) / 1000.0, 4),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": self.cfg.get("map"), "server_time_ms": st.get("time"),
                      "match_ms": st.get("match"), "class": src.get("class"),
                      "team": TEAMS.get(team), "eye_height_now": src.get("vh"),
                      "onground": bool(src.get("ground")), "score": src.get("score"),
                      "credits": src.get("credits"), "stamina": src.get("stamina"),
                      "clips": src.get("clips"), "kills": src.get("kills"),
                      "deaths": src.get("deaths"), "team_kills": self._team_kills,
                      "rays": src.get("rays"), "wstate": src.get("wstate"),
                      "spawned": bool(ag.get("spawned")),
                      "view_rebases": src.get("rebases"),
                      **self._rollout_extra(src),
                      "buildables": [dict(id=b["id"], c=b["c"], team=TEAMS.get(b["team"]),
                                          pos=b["pos"], hp=b["hp"])
                                     for b in st.get("buildables") or []]},
        }
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(st, obs, TEAMS)
        return obs

    @staticmethod
    def _rollout_extra(src: Mapping[str, Any]) -> dict[str, Any]:
        """rollout 2026-11-08: fields of a runtime whose hook carries the observation
        additions of bugs/apply_obs_rollout.py. Nothing is added on any other runtime."""
        if "rfn" not in src:
            return {}
        return {"reload_active": src.get("wstate") == WEAPON_RELOADING,
                "refill_n": int(src["rfn"]),
                "refill": {"ammo": src.get("rfammo"), "clips": src.get("rfclips"),
                           "max_ammo": src.get("rfmaxammo"), "max_clips": src.get("rfmaxclips")},
                "spawn_n": int(src.get("spn", 0)), "spawn": {"yaw": src.get("spyaw")}}

    # ---------------------------------------------------------------- scripted aimer
    @staticmethod
    def aim_action(obs: dict[str, Any]) -> Action:
        """Contract actions only: face the nearest enemy client in line of sight and fire,
        otherwise wander. Used by probe_hits.py to prove that shots land."""
        me = obs["self"]
        if not me["alive"]:
            return Action()
        best, bd = None, 1e18
        for a in obs["actors"]:
            if a["hostile"] and a["alive"] and a["los"] and a["kind"] != "npc":
                d = math.dist(a["pos"], me["pos"])
                if d < bd:
                    best, bd = a, d
        rays = obs["extra"].get("rays") or [512] * 9
        if best is None:
            return Action(move=1, turn=0 if rays[4] > 150 else 3)
        dx, dy = best["pos"][0] - me["pos"][0], best["pos"][1] - me["pos"][1]
        dyaw = wrap_deg(math.degrees(math.atan2(dy, dx)) - me["yaw_deg"])
        eye = float(obs["extra"].get("eye_height_now") or 0)
        want = math.degrees(math.atan2(best["pos"][2] - (me["pos"][2] + eye), math.hypot(dx, dy)))
        dp = want - me["pitch_deg"]
        turn = 0
        if abs(dyaw) > 14:
            turn = 3 if dyaw > 0 else 4
        elif abs(dyaw) > 4.6:
            turn = 1 if dyaw > 0 else 2
        pitch = 0 if abs(dp) <= 4.6 else (1 if dp > 0 else 2)
        return Action(turn=turn, pitch=pitch, fire=1 if abs(dyaw) < 14 else 0,
                      move=1 if bd > 400 else 0)

    # ---------------------------------------------------------------- screenshot
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """First person view of the agent, from a stock client following its slot on Xvfb.

        The dedicated server renders nothing. A stock client joins and follows the
        agent; the server only runs while we step, so the agent keeps stepping here.
        """
        if self._ch is None or self._procs is None:
            return False
        cn = self._ag_last.get("cn", 0)
        wait_s = float(self.cfg.get("shot_wait_s", 130.0))
        frame = 1000 // int(self.cfg["sv_fps"])
        # SV_Frame only reads the network in NET_Sleep, which it reaches when a frame's
        # residual is short. fixedFrameTime = frame leaves it never short, so a client
        # would wait for ever. Half a frame restores it; sgame frames stay 19 ms each.
        self._line(f"CMD set common.fixedFrameTime {frame // 2}")
        vport = find_free_port(self.net_port + 1, PORT_HI, kind="udp")
        xv = Xvfb(XVFB_DISPLAY, self._procs, width=800, height=600)
        xv.start()
        clog = os.path.join(WORK_WIN, "logs", f"client-{int(time.time())}.log")
        argv = [f"{RT}/bin/daemon", "-libpath", f"{RT}/bin", "-pakpath", f"{RT}/pkg",
                "-homepath", f"{TOP}/vhome", "-set", "r_fullscreen", "0", "-set", "r_mode", "-1",
                "-set", "r_customWidth", "800", "-set", "r_customHeight", "600",
                "-set", "audio.al.device", "none", "-set", "net_port", str(vport),
                "-set", "cl_allowDownload", "0", "+connect", f"127.0.0.1:{self.net_port}",
                f"+delay {int(wait_s * 550)} follow {cn}",
                f"+delay {int(wait_s * 700)} follow {cn}",
                f"+delay {int(wait_s * 800)} screenshotPNG",
                f"+delay {int(wait_s * 900)} screenshotPNG"]
        pop = self._procs.start(["bash", "-c", "exec " + " ".join(shlex.quote(a) for a in argv)],
                                wsl=True, cwd=f"{RT}/bin", env=dict(xv.env(), LIBGL_ALWAYS_SOFTWARE="1"),
                                log_path=clog)
        t0 = time.monotonic()
        ok = False
        run_wsl(f"rm -rf {TOP}/vhome/screenshots", timeout=20)
        while time.monotonic() - t0 < wait_s and pop.poll() is None:
            ts = time.monotonic()
            a = Action(move=1, turn=0 if (self._ag_last.get("rays") or [512] * 9)[4] > 300 else 4)
            st = self._act(self._encode(a))
            if "pos" in (st.get("agent") or {}):
                self._ag_last = st["agent"]
            time.sleep(max(0.0, 0.133 - (time.monotonic() - ts)))     # real time for the client
        r = run_wsl(f"ls -t {TOP}/vhome/screenshots/*.png 2>/dev/null | head -1", timeout=20)
        src = r.stdout.strip()
        if src:
            from ufa.base import win_to_wsl_path
            run_wsl(f"cp {shlex.quote(src)} {shlex.quote(win_to_wsl_path(os.path.abspath(path)))}",
                    timeout=30)
            ok = os.path.exists(path)
        if not ok:
            ok = xv.screenshot(path)
        self._line(f"CMD set common.fixedFrameTime {frame}")
        return ok

    # ---------------------------------------------------------------- report
    def capabilities(self) -> dict[str, Any]:
        caps = apply_scale_estimate(mark_caps(self._capabilities(), self._fix), "unvanquished", self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def _capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier="T1", engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use",
                     "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "absent", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "derived",
                 "self.alive": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units",
            units_per_m=UNITS_PER_M,
            fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=ASPECT, look=True, target_height=TARGET_HEIGHT,
            notes="Lockstep inside the native sgame: sv_fps 52 (19 ms frames), 7 frames per "
                  "control step, so a step is 133 ms of game time. Reset relaunches the server. "
                  "fov_deg is the class value that the client derives (class fov 90 times 0.75), "
                  "and the agent has no zoom input. Determinism holds with ASLR off "
                  "(setarch, the default): 2,000 steps with bots across a relaunch.")


ADAPTER_CLASS = UnvanquishedAdapter
