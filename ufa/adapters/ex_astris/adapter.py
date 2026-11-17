"""UFA adapter for Ex Astris (HydraInteractive, custom C++ "Hydra" engine), tier T1.

Two processes run inside WSL Ubuntu, both built from the patched working copy at
``D:\\fps-slr\\adapters\\work\\R26857\\src`` (hook sources and apply script in
``hook/``):

* ``barcodeserver``: the game's own headless dedicated server. It generates the
  procedural ship, runs the alien and robot AI, bullets and damage, and is the
  authority on health. With ``UFA_SERVER_CTRL_PORT`` set it does not free-run:
  it advances a fixed 1/30 s per tick, only when this adapter asks.
* ``barcodegame``: the game's own client, on a private Xvfb display. With
  ``UFA_CLIENT_CTRL_PORT`` set it skips the menu, joins the server, and runs a
  fixed 1/60 s per frame, only when this adapter asks. The canonical action
  replaces the SDL keyboard and mouse inside PlayerSystem, CameraSystem and
  PerkSystem; the state reply is read from the client ECS (player transform,
  camera, life, weapon; every AI entity with its server-sent health; a Bullet
  ray test for line of sight).

One control step = 8 client frames (8/60 s) followed by 4 server ticks
(4/30 s), both exactly 133.3 ms of game time. Both processes are lockstepped.
Nothing here reads pixels, so by default no frame is drawn. ``render=True`` in
the config draws the last frame of each step, and ``screenshot`` draws one.

Every reset relaunches both processes with ``UFA_SEED`` = the episode seed,
which seeds the server's map generator and both C ``rand()`` streams.
"""
from __future__ import annotations

import math
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.adapters.ex_astris import c14 as _c14
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import Action, MOVE_BACK, MOVE_FORWARD, MOVE_LEFT, MOVE_RIGHT, make_event

UID = "R26857"
PORT_BLOCK = (40480, 40499)
XVFB_DISPLAY = 324
WORK_SRC = "/mnt/d/fps-slr/adapters/work/R26857/src"

FRAMES_PER_STEP = 8          # client frames at 1/60 s
SERVER_TICKS_PER_STEP = 4    # server ticks at 1/30 s
SLOW_DEG, FAST_DEG, PITCH_DEG = 9.2, 27.5, 9.2
EYE_HEIGHT = 3.25            # PLAYER_HEIGHT in gamestate.cpp / netclient.cpp; no stances exist
# Centre of every enemy's body box above its transform: createBox(half (0.5, 1.0, 0.5),
# offset (0, 1, 0)) in server/src/tilegeneration.cpp, so the box spans 0 to 2 units.
TARGET_HEIGHT = 1.0
# Adapter fixes group scale_estimate: the estimate, its source line and its plausibility check
# live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).


def _free_gb() -> float | None:
    """Free physical memory on the Windows host, in GB (None when not measurable)."""
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                            "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                           capture_output=True, text=True, timeout=30)
        return int(r.stdout.strip()) / (1024.0 * 1024.0)
    except Exception:
        return None


def _memory_guard(max_wait_s: float = 600.0) -> None:
    """The brief's rule: below 6 GB wait 60 s and re-check; never start below 4 GB."""
    deadline = time.monotonic() + max_wait_s
    while True:
        free = _free_gb()
        if free is None:
            raise RuntimeError("memory guard could not read free memory; refusing to start the game")
        if free >= 6.0:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(f"memory guard: {free:.2f} GB free after waiting; game not started")
        time.sleep(60.0)


def _canon_pos(v: Any) -> list[float] | None:
    """Game frame is y-up OpenGL (forward = -z). Canonical: x, y = -z_game, z = y_game."""
    if not v:
        return None
    return [float(v[0]), -float(v[2]), float(v[1])]


def _wrap(d: float) -> float:
    d = math.fmod(d + 180.0, 360.0)
    if d <= 0:
        d += 360.0
    return d - 180.0


class ExAstrisAdapter(Adapter):
    name = "ex_astris"
    tier = "T1"
    engine = "hydra (custom C++, OpenGL, SDL2, Bullet)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._srv: JsonLineChannel | None = None
        self._cli: JsonLineChannel | None = None
        self.config: dict[str, Any] = {}
        self._seed = 0
        self._tick = 0
        self._last: dict[str, Any] | None = None
        self._prev_raw: dict[str, Any] | None = None
        self._srv_sent = 0
        self._clock0 = 0.0                       # client game clock at the reset observation
        self._claimed = {"dmg_player": 0.0, "ai_killed": 0}  # server counters already spent on events
        self._log_dir = Path(os.environ.get("UFA_EX_ASTRIS_LOGS", r"D:\fps-slr\adapters\work\R26857\logs"))
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"warmup_steps": 120, "connect_timeout": 90.0, "render_all": False, "render": False,
                       "max_steps": 0, "work_src": WORK_SRC, "ufa_bugs": [], **(config or {})}
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(XVFB_DISPLAY, self._procs)
        # Rollout 2026-11-08: the display is this game's own (README port/display block). A
        # previous launch's Xvfb can still be releasing its lock when the next launch starts,
        # so wait up to 60 s for our own lock to clear instead of failing the cell at once.
        # A lock whose owner pid no longer exists is stale and is removed (no process is killed).
        for _ in range(30):
            try:
                if "busy" not in run_wsl(f"f=/tmp/.X{XVFB_DISPLAY}-lock; if [ -e $f ]; then p=$(tr -d ' ' < $f); "
                           f"if [ -n \"$p\" ] && [ ! -e /proc/$p ]; then rm -f $f /tmp/.X11-unix/X{XVFB_DISPLAY}; echo cleared; "
                           f"else echo busy; fi; else echo free; fi",
                                         timeout=20).stdout:
                    break
            except Exception:
                break
            time.sleep(2.0)
        self._xvfb.start()
        self._start_game(seed)

    def _start_game(self, seed: int) -> None:
        assert self._procs is not None and self._xvfb is not None
        _memory_guard()
        self._seed = int(seed)
        lo, hi = PORT_BLOCK
        game_port = find_free_port(lo, hi)
        srv_ctrl = find_free_port(game_port + 1, hi)
        cli_ctrl = find_free_port(srv_ctrl + 1, hi)
        # Rollout 2026-11-08 (ufa/bugs): work_src selects the run directory of a build (hook-only,
        # patched or sabotage); UFA_BUGS, the single guard list, goes to both processes and is
        # set only when the list is not empty, so every guarded branch takes the shipped path.
        work = str(self.config.get("work_src") or WORK_SRC)
        libs = work
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        benv = {"UFA_BUGS": ",".join(bugs)} if bugs else {}
        senv = {"LD_LIBRARY_PATH": libs, "UFA_SEED": str(self._seed),
                "UFA_SERVER_PORT": str(game_port), "UFA_SERVER_CTRL_PORT": str(srv_ctrl), **benv}
        srv_pop = self._procs.start(["./barcodeserver"], cwd=work, env=senv, wsl=True,
                                    log_path=(self._log_dir / "server.log") if self.config.get("server_log") else None)
        timeout = float(self.config["connect_timeout"])
        self._srv = JsonLineChannel.connect("127.0.0.1", srv_ctrl, timeout=timeout, io_timeout=120.0,
                                            alive=lambda: srv_pop.poll() is None)
        cenv = {"LD_LIBRARY_PATH": libs, "UFA_SEED": str(self._seed), **self._xvfb.env(),
                "UFA_SERVER_ADDR": "127.0.0.1", "UFA_SERVER_PORT": str(game_port),
                "UFA_CLIENT_CTRL_PORT": str(cli_ctrl), "SDL_AUDIODRIVER": "dummy", **benv}
        if self.config.get("render_all"):
            cenv["UFA_RENDER_ALL"] = "1"
        if self.config.get("present_all"):      # old behaviour, kept to measure its cost
            cenv["UFA_PRESENT_ALL"] = "1"
        if self.config.get("profile"):          # adds per-section timings to the raw client reply
            cenv["UFA_PROFILE"] = "1"
        cli_pop = self._procs.start(["./barcodegame"], cwd=work, env=cenv, wsl=True,
                                    log_path=(self._log_dir / "client.log") if self.config.get("client_log") else None)
        self._cli = JsonLineChannel.connect("127.0.0.1", cli_ctrl, timeout=timeout, io_timeout=120.0,
                                            alive=lambda: cli_pop.poll() is None)
        self._srv_pop, self._cli_pop = srv_pop, cli_pop
        self._srv_sent = 0

    def _stop_game(self) -> None:
        for ch in (self._cli, self._srv):
            if ch is not None:
                try:
                    ch.send({"cmd": "quit"})
                except Exception:
                    pass
                ch.close()
        self._cli = self._srv = None
        if self._procs is not None:
            # close only the two game processes; keep Xvfb (first entry) alive
            entries = [e for e in self._procs._entries if not e.get("done")]
            game = [e for e in entries if e.get("argv") and e["argv"][0] in ("./barcodeserver", "./barcodegame")]
            from ufa.base import _kill_tracked
            _kill_tracked(game)

    def reset(self, seed: int) -> dict[str, Any]:
        if self._procs is None:
            raise RuntimeError("adapter not launched")
        if self._cli is not None:
            self._stop_game()
        self._start_game(seed)
        # Warm up: the server sends the map, freezes and then unfreezes the player.
        raw = self._raw_step({}, )
        ready = 0
        for _ in range(int(self.config["warmup_steps"])):
            p = raw.get("player") or {}
            if raw.get("state") == "game" and p and not p.get("frozen") and raw.get("actors"):
                ready += 1
                if ready >= 3:
                    break
            raw = self._raw_step({})
        self._tick = 0
        self._prev_raw = None
        obs = self._to_canonical(raw, first=True)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        cmd: dict[str, Any] = {}
        if action.move == MOVE_FORWARD:
            cmd["fwd"] = True
        elif action.move == MOVE_BACK:
            cmd["back"] = True
        elif action.move == MOVE_LEFT:
            cmd["left"] = True
        elif action.move == MOVE_RIGHT:
            cmd["right"] = True
        # cameraYaw increases to the RIGHT (mouse x); canonical yaw increases to the left.
        # cameraPitch increases DOWN (mouse y); canonical pitch is positive up.
        # The hook divides dyaw/dpitch by the step's 8 client frames and adds one share per
        # frame (CameraSystem), so a turn or a look is a RATE, never a one-tick snap (R10).
        if action.look is not None:
            # contract 1.1: turn and pitch are 0 while look is set. The hook clamps pitch
            # to the game's own +-89.9999 deg.
            dy, dp = float(action.look[0]), float(action.look[1])
            if dy:
                cmd["dyaw"] = math.radians(-dy)
            if dp:
                cmd["dpitch"] = math.radians(-dp)
        else:
            turn = {0: 0.0, 1: -SLOW_DEG, 2: SLOW_DEG, 3: -FAST_DEG, 4: FAST_DEG}[int(action.turn)]
            if turn:
                cmd["dyaw"] = math.radians(turn)
            pitch = {0: 0.0, 1: -PITCH_DEG, 2: PITCH_DEG}[int(action.pitch)]
            if pitch:
                cmd["dpitch"] = math.radians(pitch)
        if action.fire:
            cmd["fire"] = True
        if action.jump:
            cmd["jump"] = True
        if action.reload:
            cmd["reload"] = True
        if action.use:
            cmd["ability"] = True
        raw = self._raw_step(cmd)
        self._tick += 1
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        self._last = obs
        return obs, obs["events"]

    def close(self) -> None:
        try:
            self._stop_game()
        except Exception:
            pass
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "reload", "use"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.ammo_mag": "authoritative",
                 "self.fov_deg": "authoritative", "actors": "authoritative",
                 "actors.los": "authoritative", "events": "derived",
                 "extra.reload_active": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=None,
            fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=1280 / 720, look=True, target_height=TARGET_HEIGHT,
            notes=("Client and dedicated server both lockstepped by a guarded env-var patch. "
                   "pos is the feet; the eye is 3.25 units higher and the game has no stance. crouch "
                   "and next_weapon do not exist in the game (one weapon). use = the active perk "
                   "ability key (F), which does nothing: shipped code never grants an ability. "
                   "look is applied as a rate over the 8 client frames of a step. target_height 1.0 is the "
                   "enemy body box centre. The game has no clock of its own: game_time_s is the sum of "
                   "the delta the game's own systems consumed, counted in the hook. Events come from "
                   "authoritative counters on the server. Every reset relaunches both processes."))
        caps = mark_caps(caps, self._fix)
        caps = apply_scale_estimate(caps, "ex_astris", self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    # ------------------------------------------------------------------ internals
    def _raw_step(self, cmd: dict[str, Any]) -> dict[str, Any]:
        if self._cli is None or self._srv is None:
            raise RuntimeError("adapter not launched")
        # Delivery barrier (2026-11-04): each side waits, before it reads the network, until
        # every byte the other side had sent by its last reply is in its socket. Without it a
        # world packet could land one step late under host load (replay divergence, seed 1).
        msg = {"cmd": "step", "frames": FRAMES_PER_STEP, "render": bool(self.config.get("render")),
               "expect_recv": int(self._srv_sent), **cmd}
        raw = self._cli.request(msg, timeout=120.0)
        srv = self._srv.request({"cmd": "tick", "n": SERVER_TICKS_PER_STEP,
                                 "expect_recv": int(raw.get("net_sent") or 0)}, timeout=120.0)
        self._srv_sent = int(srv.get("net_sent") or 0)
        raw["server"] = srv
        return raw

    def _to_canonical(self, raw: dict[str, Any], first: bool = False) -> dict[str, Any]:
        p = raw.get("player") or {}
        state = raw.get("state")
        alive = bool(state == "game" and p and (p.get("hp") is None or p["hp"] > 0))
        yaw = pitch = None
        if p.get("yaw") is not None:
            yaw = _wrap(90.0 - math.degrees(p["yaw"]))
            # weapon recoil can overshoot the camera clamp for one frame
            pitch = max(-90.0, min(90.0, -math.degrees(p["pitch"])))
        mag = p.get("mag")
        reserve = p.get("reserve")
        self_obs = {
            # the game's own transform is the camera; canonical pos is the feet
            "pos": [c - d for c, d in zip(_canon_pos(p["pos"]), (0.0, 0.0, EYE_HEIGHT))] if p.get("pos")
                   else (self._last["self"]["pos"] if self._last else [0.0, 0.0, 0.0]),
            "yaw_deg": yaw if yaw is not None else (self._last["self"]["yaw_deg"] if self._last else 0.0),
            "pitch_deg": pitch if pitch is not None else (self._last["self"]["pitch_deg"] if self._last else 0.0),
            "vel": _canon_pos(p.get("vel")),
            "hp": p.get("hp") if p else 0.0,
            "hp_max": p.get("hp_max"),
            "armor": None,
            "weapon": "plasma_rifle" if p else None,
            "ammo_mag": mag,
            "ammo_reserve": None if reserve is None or (p.get("reserve_max") == 0) else reserve,
            "alive": alive,
            "crouched": None,
            "fov_deg": p.get("fov"),
        }
        actors = []
        for a in raw.get("actors", []):
            hp = a.get("hp")
            actors.append({
                "id": int(a["id"]), "kind": "enemy_ai", "team": "aliens",
                "pos": _canon_pos(a.get("pos")), "hp": hp,
                "alive": hp is None or hp > 0, "hostile": True, "los": a.get("los"),
            })
        if first:
            self._clock0 = float(raw.get("clock") or 0.0)
        events = self._derive_events(raw, self_obs, actors, first)
        srv = raw.get("server") or {}
        done, reason = False, None
        if state == "lose" or (state == "game" and not alive and p):
            done, reason = True, "death"
        elif state == "win":
            done, reason = True, "win"
        elif state not in ("game",):
            done, reason = True, f"client_state_{state}"
        max_steps = int(self.config.get("max_steps") or 0)
        if not done and max_steps and self._tick >= max_steps:
            done, reason = True, "max_steps"
        obs = {
            "tick": self._tick,
            "game_time_s": round(float(raw.get("clock") or 0.0) - self._clock0, 6),
            "self": self_obs,
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"client_state": state, "client_frame": raw.get("frame"),
                      "server_ticks": srv.get("ticks"), "level": srv.get("level"),
                      "server_ai": srv.get("ai"), "server_players": srv.get("players"),
                      "pickups": raw.get("pickups"), "perks": p.get("perks"),
                      "reloading": p.get("reloading"), "shots_total": raw.get("shots"),
                      "reload_active": (bool(p.get("reloading")) if p.get("reloading") is not None else None),
                      "seed": self._seed, "frozen": p.get("frozen"),
                      "eye_height_now": EYE_HEIGHT,
                      "client_clock_s": raw.get("clock"), "server_clock_s": srv.get("clock"),
                      "net_barrier": {"client_waits": raw.get("net_waits"), "client_timeouts": raw.get("net_timeouts"),
                                      "server_waits": srv.get("net_waits"), "server_timeouts": srv.get("net_timeouts")},
                      "server_counters": {k: srv.get(k) for k in (
                          "hits_ai", "dmg_ai", "hits_spawner", "dmg_spawner", "hits_player",
                          "dmg_player", "headshots", "ai_killed")},
                      "units": "game units, y-up in game; pos is the feet"},
        }
        self._prev_raw = {"raw": raw, "self": self_obs, "actors": {a["id"]: a for a in actors},
                          "level": srv.get("level")}
        return obs

    def _derive_events(self, raw: dict[str, Any], s: dict[str, Any], actors: list[dict[str, Any]],
                       first: bool) -> list[dict[str, Any]]:
        t = self._tick
        if first or self._prev_raw is None:
            srv0 = raw.get("server") or {}
            self._claimed = {"dmg_player": float(srv0.get("dmg_player") or 0.0),
                             "ai_killed": int(srv0.get("ai_killed") or 0)}
            return [make_event("round_start", t, detail={"seed": self._seed})]
        ev: list[dict[str, Any]] = []
        prev = self._prev_raw
        pr = prev["raw"]
        shots = int(raw.get("shots") or 0) - int(pr.get("shots") or 0)
        for _ in range(max(0, shots)):
            ev.append(make_event("weapon_fired", t, source="self", detail={"derived": True}))
        hp0, hp1 = prev["self"].get("hp"), s.get("hp")
        # The client sees this step what the server did in the previous one. Health the
        # client raised by itself (the HP perks) is undone by the next server update: that
        # fall is not damage, so only the server's own damage count may back an event.
        srv_prev = pr.get("server") or {}
        if hp0 is not None and hp1 is not None and hp1 < hp0:
            spare = float(srv_prev.get("dmg_player") or 0.0) - self._claimed["dmg_player"]
            if spare > 0:
                self._claimed["dmg_player"] += min(spare, hp0 - hp1)
                ev.append(make_event("damage_taken", t, target="self", amount=round(hp0 - hp1, 3),
                                     detail={"server_dmg_player": srv_prev.get("dmg_player")}))
        if prev["self"].get("alive") and not s.get("alive"):
            ev.append(make_event("death", t, target="self", detail={"derived": True}))
        cur = {a["id"]: a for a in actors}
        # outside GameState the client reports no actors at all; that is not a mass kill
        actors_readable = raw.get("state") == "game" and pr.get("state") == "game" and s.get("alive")

        def server_kill() -> bool:
            """Spend one kill the server counted. A level rebuild deletes AI uncounted."""
            if int(srv_prev.get("ai_killed") or 0) <= self._claimed["ai_killed"]:
                return False
            self._claimed["ai_killed"] += 1
            return True

        for aid, a0 in prev["actors"].items():
            a1 = cur.get(aid)
            h0 = a0.get("hp")
            if a1 is not None:
                h1 = a1.get("hp")
                if h0 is not None and h1 is not None and h1 < h0:
                    ev.append(make_event("damage_dealt", t, source="self", target=aid,
                                         amount=round(h0 - h1, 3),
                                         detail={"derived": "enemy hp drop; damage applies only on the "
                                                 "server and enemy projectiles cannot hit enemies"}))
                    ev.append(make_event("hit", t, source="self", target=aid, amount=round(h0 - h1, 3),
                                         detail={"derived": True}))
                    if h1 <= 0 < h0 and server_kill():
                        ev.append(make_event("kill", t, source="self", target=aid,
                                             detail={"server_ai_killed": srv_prev.get("ai_killed")}))
            elif h0 is not None and h0 > 0 and actors_readable and server_kill():
                # the server deletes a killed AI entity in the same tick it dies
                ev.append(make_event("kill", t, source="self", target=aid,
                                     detail={"server_ai_killed": srv_prev.get("ai_killed")}))
        p0 = (pr.get("player") or {}).get("perks")
        p1 = (raw.get("player") or {}).get("perks")
        if p0 is not None and p1 is not None and p1 > p0:
            if fix_on(self._fix, "events"):
                # adapter fixes group events: the agent took it, so source is "self" as in
                # every other adapter (the coach's weapon review keys on source "self")
                ev.append(make_event("pickup", t, source="self", target="self",
                                     detail={"derived": "perk count", "kind": "perk"}))
            else:
                ev.append(make_event("pickup", t, target="self", detail={"derived": "perk count"}))
        lv0, lv1 = prev.get("level"), (raw.get("server") or {}).get("level")
        if lv0 is not None and lv1 is not None and lv1 != lv0:
            ev.append(make_event("level_change", t, detail={"from": lv0, "to": lv1}))
            ev.append(make_event("objective", t, detail={"level_cleared": lv0}))
        if raw.get("state") == "win" and pr.get("state") != "win":
            ev.append(make_event("round_end", t, detail={"result": "win"}))
        return ev

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._xvfb is None:
            return False
        if self._cli is not None:
            self._cli.request({"cmd": "render"}, timeout=120.0)  # no game time passes
        return self._xvfb.screenshot(path)


ADAPTER_CLASS = ExAstrisAdapter
