"""UFA adapter for Alien Arena (uid R16166), tier T1, CRX (id Tech 2 derived).

The Linux dedicated server alienarena-ded, built from the study's clone with the guarded
hook in hook/ufa_hook.c, runs in WSL Ubuntu. The hook is inert unless UFA_PORT is set. It
listens on loopback, blocks the server frame between control steps, drives one ACE bot
slot from the wire and answers with one JSON line of authoritative state. See ADAPTER.md.

Wire, one line each way:
    -> "ACT <fwd> <side> <updown> <dyaw> <dpitch> <fire> <nextweapon>"
    -> "ITEMS"   (no step, the item entities)
    -> "QUIT"
    <- one JSON line

An episode reset is a process relaunch, because the process seeds rand() once and a boot
takes seconds on ext4.
"""
from __future__ import annotations

import math
import os
import time
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, item_row, mark_caps
from ufa.adapters.alien_arena import c14 as _c14
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import (Action, EV_DAMAGE_DEALT, EV_DAMAGE_TAKEN, EV_DEATH, EV_HIT, EV_KILL,
                          EV_PICKUP, EV_RESPAWN, EV_ROUND_END, EV_ROUND_START, EV_WEAPON_FIRED,
                          PITCH_DEG, TURN_DEG, make_event, wrap_deg)

PORT_LO, PORT_HI = 40020, 40040          # assignment block, 40020 to 40039
XVFB_DISPLAY = 301
WORK_WIN = r"D:\fps-slr\adapters\work\R16166"
TOP = "/root/ufa-R16166"
RT = TOP + "/rt"                         # data1/ and arena/ mirrored from the pristine tree
DED = TOP + "/build/source/alienarena-ded"
CLIENT = TOP + "/build/source/alienarena"
HOME = TOP + "/home"

SPEED = 400                              # the ACE bots' own forward and side command
MOVES = {0: (0, 0), 1: (SPEED, 0), 2: (-SPEED, 0), 3: (0, -SPEED), 4: (0, SPEED)}
UNITS_PER_M = 32.0                       # Quake II convention, about 56 units tall when standing
EYE_HEIGHT = 22.0                        # stock pmove viewheight above the origin, checked live
TARGET_HEIGHT = 4.0                      # centre of the player box (mins z -24, maxs z 32, p_client.c)
ASPECT = 4.0 / 3.0                       # the 800x600 viewer
BOT_NAMES = ["Cyborg", "Hedorah", "Astral", "Gamara", "Ghidora", "Johnny", "Fafa", "Beavis"]

CFG = """set deathmatch 1
set dedicated 1
set dmflags {dmflags}
set maxclients 16
set sv_tickrate {tickrate}
set timedemo 1
set fraglimit {fraglimit}
set timelimit {timelimit}
set sv_botkickthreshold 0
set skill {skill}
set sv_public 0
set public 0
set g_mapvote 0
set allow_download 0
set logfile 0
set hostname ufa
"""


def _eye_fov_v(fov_h: float) -> float:
    return 2.0 * math.degrees(math.atan(math.tan(math.radians(fov_h) / 2.0) / ASPECT))


class AlienArenaAdapter(Adapter):
    name = "alien_arena"
    tier = "T1"
    engine = "CRX (id Tech 2 derived), Alien Arena 7.72 source build, in-game C hook"

    def __init__(self) -> None:
        self.cfg: dict[str, Any] = {}
        self._procs = ProcessGroup("alien-arena-aux")
        self._server: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._pop: Any = None
        self._closed = False
        self._src: dict[str, Any] = {}
        self._f0 = 0
        self._t0 = 0.0
        self._tick = 0
        self._was_alive: bool | None = None
        self._inter = False
        self._log = ""
        self._boot_seed: int | None = None
        self._fresh = False
        self._items: list[dict[str, Any]] = []
        self._last: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour
        self.ctl_port = 0
        self.net_port = 0

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = {"map": "dm-deathray", "bots": 3, "skill": 1, "tickrate": 100, "fraglimit": 0,
                    "timelimit": 0, "dmflags": 2359312, "connect_timeout": 90.0, "io_timeout": 60.0,
                    "max_steps": 0, "spawn_steps": 60,
                    "argv_prefix": ["setarch", "x86_64", "-R"]}
        self.cfg.update(config or {})
        self._fix = enabled_groups(config)
        self._closed = False
        c = self.cfg
        os.makedirs(os.path.join(WORK_WIN, "logs"), exist_ok=True)
        cfg = CFG.format(**{k: c[k] for k in ("dmflags", "tickrate", "fraglimit", "timelimit", "skill")})
        run_wsl(f"mkdir -p {HOME}/.local/share; cat > {RT}/arena/ufa_env.cfg <<'UFAEOF'\n{cfg}UFAEOF\n",
                timeout=30, check=True)
        self._boot(seed)

    def _boot(self, seed: int) -> None:
        c = self.cfg
        self._stop_server()
        self.ctl_port = find_free_port(PORT_LO, PORT_HI, kind="tcp")
        self.net_port = find_free_port(self.ctl_port + 1, PORT_HI, kind="udp")
        self._log = os.path.join(WORK_WIN, "logs", "server.log")
        with open(self._log, "w", encoding="ascii"):
            pass                                  # the log of the last boot only
        # Injected-bug builds (ufa/adapters/alien_arena/bugs, rollout 2026-11-08): config "ded_path"
        # (a WSL path) selects a build's own dedicated server binary, and "ufa_bugs" is the UFA_BUGS
        # guard list, delivered as that environment variable. Absent, the launch is exactly as before.
        argv = list(c.get("argv_prefix") or []) + [
            str(c.get("ded_path") or DED), "+set", "ip", "127.0.0.1", "+set", "port", str(self.net_port),
            "+exec", "ufa_env.cfg", "+map", str(c["map"])]
        names = ",".join((BOT_NAMES * 3)[:int(c["bots"])])
        env = {"UFA_PORT": self.ctl_port, "UFA_SEED": max(1, int(seed)), "UFA_BOTS": names,
               "HOME": HOME}
        if c.get("ufa_bugs") is not None:
            env["UFA_BUGS"] = ",".join(str(x) for x in c["ufa_bugs"])
        # Ruling H20 (2), 2026-11-10: config "item_list" (default off) asks a hook that has the
        # observation only item list (bugs/make_h20.py) to append it to every state line. Off, or on
        # a hook without the list, the launch and every observation are exactly as before.
        if c.get("item_list"):
            env["UFA_ITEMS"] = 1
        self._server = ProcessGroup("alien-arena")
        self._pop = self._server.start(argv, wsl=True, cwd=RT, env=env, log_path=self._log)
        deadline = time.monotonic() + float(c["connect_timeout"])
        while time.monotonic() < deadline:          # the relay accepts early, so poll inside WSL
            if self._pop.poll() is not None:
                raise RuntimeError("server exited during boot; see " + self._log)
            r = run_wsl(f"ss -ltn 'sport = :{self.ctl_port}' | grep -c LISTEN", timeout=20)
            if r.stdout.strip().startswith("1"):
                break
            time.sleep(0.1)
        else:
            raise TimeoutError("hook never listened; see " + self._log)
        self._ch = JsonLineChannel.connect(
            "127.0.0.1", self.ctl_port, timeout=20.0, io_timeout=float(c["io_timeout"]),
            alive=lambda: self._pop.poll() is None)
        noop = "0 0 0 0 0 0 0"
        st = self._line("ACT " + noop)
        for _ in range(int(c["spawn_steps"])):
            if st.get("spawned"):
                break
            st = self._line("ACT " + noop)
        else:
            raise RuntimeError("agent never spawned; see " + self._log)
        self._items = self._line("ITEMS").get("items", [])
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
        fwd, side = MOVES[a.move]
        updown = 1 if a.jump else (-1 if a.crouch else 0)
        # id Tech: yaw grows to the left (as the contract), pitch grows DOWN.
        # The hook divides the step's delta over its 13 or 14 ticks (rate, ruling R10)
        # and clamps pitch to +/-89 deg. A look replaces turn and pitch, which are 0 then.
        if a.look is not None:
            dyaw, dpitch = float(a.look[0]), float(a.look[1])
        else:
            dyaw, dpitch = TURN_DEG[a.turn], PITCH_DEG[a.pitch]
        return (f"{fwd} {side} {updown} {dyaw:.4f} {-dpitch:.4f} "
                f"{int(a.fire)} {int(a.next_weapon)}")

    # ---------------------------------------------------------------- episode
    def reset(self, seed: int) -> dict[str, Any]:
        if not (self._fresh and self._boot_seed == int(seed)):
            self._boot(seed)
        self._fresh = False
        st = self._last
        self._f0 = int(st["f"])
        self._t0 = float(st["t"])
        self._tick = 0
        self._was_alive = True
        self._inter = bool(st.get("inter"))
        evs = [make_event(EV_ROUND_START, 0, detail={"seed": int(seed), "map": self.cfg["map"]})]
        obs = self._to_canonical(st, evs)
        if not self.cfg.get("item_list") and not self._static_items_on():
            obs["extra"]["items"] = self._items
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(st, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        self._fresh = False
        st = self._line("ACT " + self._encode(action))
        self._last = st
        self._tick = int(st["f"]) - self._f0
        obs = self._to_canonical(st, self._events(st))
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(st, obs)
        return obs, obs["events"]

    # ---------------------------------------------------------------- conversion
    def _events(self, st: dict[str, Any]) -> list[dict[str, Any]]:
        t = self._tick
        cn = st.get("cn")                 # the agent's client number, kept in detail
        me = "self"                       # contract convention for the agent (the dummy's)
        ev: list[dict[str, Any]] = []
        mod = st.get("mod")
        # adapter fix "events" (coach review alien_arena F8): the hook's shot counter falls back
        # when the respawn clears resp.weapon_shots, so the difference goes negative. A negative
        # difference is that reset, not a shot, and is not published as weapon_fired.
        if st.get("shots") and not (fix_on(self._fix, "events") and float(st["shots"]) < 0):
            ev.append(make_event(EV_WEAPON_FIRED, t, source=me, amount=float(st["shots"]),
                                 detail=st.get("weapon")))
        if st.get("hits"):
            ev.append(make_event(EV_HIT, t, source=me, amount=float(st["hits"]), detail={"mod": mod, "cn": cn}))
        if st.get("dmg_out"):
            ev.append(make_event(EV_DAMAGE_DEALT, t, source=me, amount=float(st["dmg_out"]),
                                 detail={"mod": mod, "cn": cn}))
        if st.get("dmg_in"):
            ev.append(make_event(EV_DAMAGE_TAKEN, t, source=st.get("attacker"), target=me,
                                 amount=float(st["dmg_in"]), detail={"kind": "enemy", "mod": mod, "cn": cn}))
        if st.get("dmg_self"):
            ev.append(make_event(EV_DAMAGE_TAKEN, t, source=me, target=me,
                                 amount=float(st["dmg_self"]), detail={"kind": "self", "mod": mod, "cn": cn}))
        if st.get("dmg_world"):
            ev.append(make_event(EV_DAMAGE_TAKEN, t, source="world", target=me,
                                 amount=float(st["dmg_world"]), detail={"kind": "hazard", "mod": mod, "cn": cn}))
        if st.get("d_kills"):
            ev.append(make_event(EV_KILL, t, source=me, target=st.get("victim"),
                                 amount=float(st["d_kills"]), detail={"mod": mod, "cn": cn}))
        if st.get("d_deaths"):
            k = st.get("killer")
            kind = "self" if k == cn else ("hazard" if not k or k > 16 else "enemy")
            ev.append(make_event(EV_DEATH, t, source=k if kind == "enemy" else None, target=me,
                                 amount=float(st["d_deaths"]), detail={"kind": kind, "mod": mod, "cn": cn}))
        if st.get("d_pick"):
            if self.cfg.get("item_list"):
                # contract 1.3 shape (ufa/README.md): the taker in source, the item id in target and
                # detail.item_id. One event per step as before; detail.item_ids lists every id taken.
                ids = [int(i) for i in (st.get("pid") or [])]
                ev.append(make_event(EV_PICKUP, t, source=me, target=ids[0] if ids else me,
                                     amount=float(st["d_pick"]),
                                     detail={"kind": st.get("pick"), "item_id": ids[0] if ids else None,
                                             "item_ids": ids}))
            else:
                ev.append(make_event(EV_PICKUP, t, target=me, amount=float(st["d_pick"]),
                                     detail=st.get("pick")))
        if "alive" in st:
            alive = bool(st["alive"])
            if alive and self._was_alive is False:
                ev.append(make_event(EV_RESPAWN, t, target=me))
            self._was_alive = alive
        inter = bool(st.get("inter"))
        if inter and not self._inter:
            ev.append(make_event(EV_ROUND_END, t, detail={"intermission": True}))
        self._inter = inter
        return ev

    def _to_canonical(self, st: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        if "pos" in st:
            self._src = st
        src = self._src
        yaw, pitch = (src.get("ang") or [0.0, 0.0])[:2]
        fov = float(src.get("fov") or 90.0)
        me = {
            "pos": [float(v) for v in (src.get("pos") or [0.0, 0.0, 0.0])],
            "yaw_deg": wrap_deg(float(yaw)),
            "pitch_deg": max(-90.0, min(90.0, -wrap_deg(float(pitch)))),
            "vel": [float(v) for v in src["vel"]] if src.get("vel") else None,
            "hp": float(src.get("hp", 0)),
            "hp_max": float(src["hpmax"]) if "hpmax" in src else None,
            "armor": float(src["armor"]) if "armor" in src else None,
            "weapon": (src.get("weapon") or None),
            "ammo_mag": None,
            "ammo_reserve": int(src["ammo"]) if src.get("ammo_ok") else None,
            "alive": bool(src.get("alive")),
            "crouched": bool(src["ducked"]) if "ducked" in src else None,
            "fov_deg": _eye_fov_v(fov),
        }
        actors = [{"id": p["cn"], "kind": "bot", "team": None if p.get("team", 2) == 2 else str(p["team"]),
                   "pos": [float(v) for v in p["pos"]], "hp": float(p["hp"]), "alive": bool(p["alive"]),
                   "hostile": True, "los": bool(p.get("los")), "name": p.get("name")}
                  for p in st.get("p") or []]
        done, reason = False, None
        if st.get("inter"):
            done, reason = True, "intermission"
        ms = int(self.cfg.get("max_steps") or 0)
        if ms and self._tick * 15 >= ms * 2 * int(self.cfg["tickrate"]):
            done, reason = True, "max_steps"
        return {
            "tick": self._tick,
            "game_time_s": round((float(st["t"]) - self._t0) / 1000.0, 4),
            "self": me, "actors": actors, "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": self.cfg.get("map"), "server_frame": st.get("f"),
                      "eye_height_now": float(src["vh"]) if "vh" in src else EYE_HEIGHT,
                      "fov_h_deg": fov, "score": src.get("score"),
                      "onground": bool(src.get("ground")),
                      **({"items": self.item_rows(st)} if self.cfg.get("item_list") else
                         ({"items": self.static_item_rows(self._items)} if self._static_items_on() else {}))},
        }

    def _static_items_on(self) -> bool:
        """adapter fix "items" (coach review alien_arena F3): the default hook's ITEMS list, which
        reached only the reset observation as raw rows keyed ``c``, is published in the contract
        1.3 shape on every observation. Not with ``item_list``, whose H20 rows take precedence."""
        return fix_on(self._fix, "items") and not self.cfg.get("item_list")

    @staticmethod
    def static_item_rows(items: Any) -> list[dict[str, Any]]:
        """The default hook's ITEMS reply (one ``{"c": classname, "pos": [x, y, z]}`` per item edict,
        in edict order, read once per boot) as contract 1.3 rows. id is ``s<n>``, the position in
        that list, stable for the boot. kind is the game's classname. available is null: the default
        hook does not say whether an item is waiting to respawn."""
        return [item_row(f"s{n}", str(r.get("c") or ""), r["pos"], None)
                for n, r in enumerate(items or []) if isinstance(r, dict) and r.get("pos") is not None]

    @staticmethod
    def item_rows(st: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Ruling H20 (2): the hook's item list as contract 1.3 ``extra.items`` rows. id is the
        edict number, kind the classname, available the hook's av flag. respawn_s is null: the
        interval is a constant in each pickup function, not an entity field, so it comes from
        params ``items.<kind>.respawn_s``."""
        return [{"id": int(r["id"]), "kind": str(r.get("c") or ""),
                 "pos": [float(v) for v in r["pos"]], "available": bool(r.get("av")),
                 "respawn_s": None}
                for r in st.get("it") or [] if isinstance(r, dict)]

    # ---------------------------------------------------------------- scripted aimer
    @staticmethod
    def aim_action(obs: dict[str, Any], *, move: bool = True) -> Action:
        """Turn and pitch toward the nearest live enemy with los, firing when near its line.

        Contract actions only, so it proves that shots land through the policy's own surface.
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
        dz = best["pos"][2] - (me["pos"][2] + eye)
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
        """The agent's first person view, rendered by a real client on the virtual display.

        The dedicated server renders nothing. A spectator client built from the same source
        joins on Xvfb with software GL, and the hook copies the agent's player state onto it.
        The server only runs while we step, so the scripted aimer keeps stepping.
        """
        if self._ch is None:
            return False
        xv = Xvfb(XVFB_DISPLAY, self._procs, width=800, height=600)
        xv.start()
        vport = find_free_port(self.net_port + 1, PORT_HI, kind="udp")
        vhome = TOP + "/vhome"
        run_wsl(f"mkdir -p {vhome}/.local/share", timeout=30, check=True)
        argv = [CLIENT, "+set", "vid_fullscreen", "0", "+set", "vid_width", "800",
                "+set", "vid_height", "600", "+set", "r_mode", "-1", "+set", "s_initsound", "0",
                "+set", "in_mouse", "0", "+set", "port", str(vport), "+set", "name", "ufa_view",
                "+set", "spectator", "1", "+set", "allow_download", "0",
                "+connect", f"127.0.0.1:{self.net_port}"]
        clog = os.path.join(WORK_WIN, "logs", "client.log")
        env = dict(xv.env(), LIBGL_ALWAYS_SOFTWARE="1", HOME=vhome)
        pop = self._procs.start(argv, wsl=True, cwd=RT, env=env, log_path=clog)
        t0 = time.monotonic()
        wait_s = float(self.cfg.get("shot_wait_s", 150.0))
        obs = self._to_canonical(self._last, [])
        ok = False
        best = 0
        while time.monotonic() - t0 < wait_s and pop.poll() is None:
            obs, _ = self.step(self.aim_action(obs))
            time.sleep(0.03)
            ready = time.monotonic() - t0 > float(self.cfg.get("shot_min_s", 45.0))
            if ready and obs["self"]["alive"] and any(a.get("los") and a["alive"] for a in obs["actors"]):
                ok = xv.screenshot(path)
                best += 1
                if best >= 2:
                    break
        if not ok and pop.poll() is None:
            ok = xv.screenshot(path)
        return ok

    # ---------------------------------------------------------------- report
    def capabilities(self) -> dict[str, Any]:
        caps = mark_caps(self._capabilities(), self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def _capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier="T1", engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "absent", "self.ammo_reserve": "authoritative",
                 "self.alive": "authoritative", "self.crouched": "authoritative",
                 "self.fov_deg": "derived", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "authoritative",
                 **({"extra.items": "authoritative"} if self.cfg.get("item_list") or self._static_items_on()
                    else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=UNITS_PER_M, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=ASPECT, look=True, target_height=TARGET_HEIGHT,
            notes="Lockstep inside the game module at the shipped sv_tickrate 100; control steps "
                  "are 13, 13 and 14 ticks in turn, 133.33 ms on average. Reset relaunches the "
                  "server with a seeded rand(). fov_deg is the vertical angle derived from the "
                  "server's horizontal ps.fov at 4:3. extra.eye_height_now follows crouch. look is "
                  "applied as a rate over the step's 13 or 14 ticks by the hook. game_time_s is "
                  "level.framenum * FRAMETIME, the game's own level.time.")


ADAPTER_CLASS = AlienArenaAdapter
