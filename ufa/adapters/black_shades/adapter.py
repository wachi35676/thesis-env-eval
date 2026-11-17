"""UFA adapter for Black Shades 2.5.2 (T1, in-engine C++ hook, lockstep).

The hook (``hook/ufa_hook.cpp``) replaces the shipped frame loop with a request loop
when UFA_BS_PORT is set. Each control step runs eight fixed 1/60 s game ticks through
the game's own Game::Tick() and Game::DrawGLScene(), and reports the person array.

The game is Linux here: it runs in WSL Ubuntu under Xvfb, from the working copy at
D:\\fps-slr\\adapters\\work\\R64227 built by ``hook/build.sh``.

Game frame: x and z span the ground and y is up, with camera.rotation 0 facing -z.
Canonical frame: x = game x, y = -game z, z = game y. That keeps the frame right
handed. ``camera.rotation`` grows to the right, so yaw_deg = 90 - rotation, and
``camera.rotation2`` grows downward, so pitch_deg = -rotation2.
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, apply_scale_estimate
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import Action, STEP_S, make_event, wrap_deg
from ufa.adapters.black_shades import c14 as _c14

PORT_BLOCK = (40180, 40199)
XVFB_DISPLAY = 309
WORK_WSL = "/mnt/d/fps-slr/adapters/work/R64227"
BINARY = f"{WORK_WSL}/inst/bin/blackshades"
HOME_WSL = "/root/ufa-R64227-home"       # config and score files of the hooked run

TICKS_PER_STEP = 8                        # 8 / 60 s = 133.3 ms
WIDTH, HEIGHT = 800, 600                  # the shipped default window
# Torso point: the abdomen joint, which the game's own shooters aim at (GameDraw.cpp
# 669). Measured 2026-11-04 over 792 animated actor readings after 60 steps on levels
# 0 and 3: median 4.75 above pos (range 4.47 to 5.25). See ADAPTER.md, contract 1.1.
TARGET_HEIGHT = 4.75
# Steps before the shipped game lets the gun fire: the level start reload (1.483 s = 89
# ticks) plus the 15 tick gun raise, at 8 ticks per step. See ADAPTER.md, Fire timing.
READY_AFTER_STEPS = -(-(89 + 15) // TICKS_PER_STEP)   # 13
EYE_HEIGHT = 6.5                          # measured at rest: eye z 7.51, pos z 1.0; game units
# Adapter fixes group scale_estimate: the estimate, its source line and its plausibility check
# live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).

WEAPONS = {0: "none", 1: "sniper_rifle", 2: "assault_rifle", 3: "magnum", 4: "handgun",
           5: "grenade", 6: "knife", 7: "shotgun"}
KIND = {"assassin": "enemy_ai", "zombie": "enemy_ai", "civilian": "npc", "vip": "npc"}
TEAM = {"assassin": "assassins", "zombie": "zombies", "civilian": "civilians", "vip": "vip"}


def _pos(v: list[float]) -> list[float]:
    """Game (x, y up, z) to canonical (x, y, z up)."""
    return [v[0], -v[2], v[1]]


def _who(i: int) -> Any:
    """Hook person index to an event party: 0 is the agent ("self"), -1 is nobody."""
    if i < 0:
        return None
    return "self" if i == 0 else i


def _detail(text: str, friendly_key: bool = False) -> Any:
    """Turn the hook's comma separated marks into a dict, for filtering by a reader.

    ``friendly_key`` (adapter fixes group ``events``, SYNTHESIS I7): also set the shared
    ``friendly`` key that ufa/env.py and ufa/coach/acceptance.py read, beside the game's own
    ``friendly_fire`` mark. Off by default, so the census output is unchanged.
    """
    if not text:
        return None
    parts = text.split(",")
    out: dict[str, Any] = {}
    for mark in parts:
        if mark == "friendly_fire":
            out["friendly_fire"] = True
            if friendly_key:
                out["friendly"] = True
        elif mark == "corpse":
            out["corpse"] = True
        elif mark == "bleed":
            out["bleed"] = True          # health lost after an earlier hit by this source
        elif mark == "bullet_absorbed":
            out["bullet_absorbed"] = True  # the game restores person 0 to 100 on a bullet hit
        elif mark == "hazard_or_own_grenade":
            out["hazard"] = True         # own grenade or a fall: no person is the source
    if not out:
        return text
    if parts[-1] in KIND:
        out["victim"] = parts[-1]
    return out


class BlackShadesAdapter(Adapter):
    name = "black_shades"
    tier = "T1"
    engine = "custom C++ with Zig 0.11 (Black Shades 2.5.2)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._xvfb: Xvfb | None = None
        self._last: dict[str, Any] | None = None
        self._time0 = 0.0                 # level timer at the reset observation
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()   # adapter fixes 2026-11-14, empty = census

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"port_block": PORT_BLOCK, "display": XVFB_DISPLAY, "mission": 0,
                       "connect_timeout": 60.0, "work_inst": f"{WORK_WSL}/inst", "ufa_bugs": [],
                       **(config or {})}
        if _c14.on(self):          # fix group contract_1_4 (off by default): fail closed before any start
            _c14.check_launch(config, self.config, WORK_WSL)
        lo, hi = self.config["port_block"]
        port = find_free_port(lo, hi)
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config["display"]), self._procs, width=WIDTH, height=HEIGHT)
        # Rollout 2026-11-08: the display is this game's own (README port/display block). A
        # previous launch's Xvfb can still be releasing its lock when the next launch starts,
        # so wait up to 60 s for our own lock to clear instead of failing the cell at once.
        # A lock whose owner pid no longer exists is stale and is removed (no process is killed).
        n = int(self.config["display"])
        for _ in range(30):
            try:
                if "busy" not in run_wsl(f"f=/tmp/.X{n}-lock; if [ -e $f ]; then p=$(tr -d ' ' < $f); "
                           f"if [ -n \"$p\" ] && [ ! -e /proc/$p ]; then rm -f $f /tmp/.X11-unix/X{n}; echo cleared; "
                           f"else echo busy; fi; else echo free; fi", timeout=20).stdout:
                    break
            except Exception:
                break
            time.sleep(2.0)
        self._xvfb.start()
        run_wsl(f"mkdir -p {HOME_WSL}/config {HOME_WSL}/data", timeout=20)
        env = {**self._xvfb.env(), "UFA_BS_PORT": str(port), "ALSOFT_DRIVERS": "null",
               "XDG_CONFIG_HOME": f"{HOME_WSL}/config", "XDG_DATA_HOME": f"{HOME_WSL}/data",
               "LIBGL_ALWAYS_SOFTWARE": "1"}
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.env(env)
        # Rollout 2026-11-08 (ufa/bugs): work_inst selects the install prefix of a build
        # (hook-only, patched or sabotage); UFA_BUGS, the single guard list, is set only
        # when the list is not empty, so every guarded branch takes the shipped path.
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        if bugs:
            env["UFA_BUGS"] = ",".join(bugs)
        binary = f"{self.config['work_inst']}/bin/blackshades"
        proc = self._procs.start([binary], cwd=WORK_WSL, env=env, wsl=True,
                                 log_path=self.config.get("log_path"))
        # The Windows side of the WSL localhost relay accepts before the game listens and
        # then drops the socket, so a cold start must wait for the listener inside WSL.
        deadline = time.monotonic() + float(self.config["connect_timeout"])
        while True:
            if proc.poll() is not None:
                raise ConnectionError("game exited before listening")
            r = run_wsl(f"ss -ltnH 'sport = :{port}' | grep -q LISTEN && echo up", timeout=20)
            if "up" in r.stdout:
                break
            if time.monotonic() > deadline:
                raise TimeoutError(f"game not listening on {port}")
            time.sleep(0.25)
        self._ch = JsonLineChannel.connect("127.0.0.1", port,
                                           timeout=float(self.config["connect_timeout"]),
                                           io_timeout=60.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed),
                          "mission": int(self.config.get("mission", 0))})
        self._time0 = float(raw["timeremaining"])
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        # jump stays 0: the game has no jump, and an unsupported field must be a no-op.
        # The hook still maps slot 4 to the dive; nothing here sends it.
        a = [action.move, action.turn, action.pitch, action.fire, 0,
             action.crouch, action.reload, action.use, action.next_weapon]
        msg: dict[str, Any] = {"cmd": "step", "a": a, "ticks": TICKS_PER_STEP}
        if action.look is not None:
            # contract 1.1: the hook spreads this canonical delta over the 8 ticks
            # (rate, never a snap) and ignores turn and pitch, which are 0 anyway.
            msg["look_yaw"] = float(action.look[0])
            msg["look_pitch"] = float(action.look[1])
        raw = self._call(msg)
        self._last = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, self._last)
        return self._last, self._last["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "close"})
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        auth = "authoritative"
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "crouch", "reload", "use"],
            obs={"self.pos": auth, "self.yaw_deg": auth, "self.pitch_deg": auth,
                 "self.hp": auth, "self.fov_deg": auth, "actors": auth,
                 "actors.los": auth, "events": "derived", "extra.reload_active": auth},
            speed="lockstep", determinism="expected", headless=False,
            units="game_units", units_per_m=None,
            fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, aspect=WIDTH / HEIGHT,
            look=True, target_height=TARGET_HEIGHT,
            ready_after_steps=READY_AFTER_STEPS,
            notes="Lockstep at 60 Hz through the game's own Tick and Draw. Needs a GL "
                  "window, so it runs under Xvfb. No jump exists, so jump is a no-op; "
                  "the game's dive is not reachable through the contract. next_weapon "
                  "exists only behind the game's debug flag. use is disarm, or taking a "
                  "gun from a body when crouched. game_time_s reads the level timer. "
                  "Bots target the VIP, never the player, and a bullet that strikes the "
                  "player is absorbed by the game: see ADAPTER.md.")
        caps = mark_caps(caps, self._fix)
        caps = apply_scale_estimate(caps, "black_shades", self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._xvfb is None:
            return False
        return bool(self._xvfb.screenshot(Path(path)))

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=60.0)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        s = raw["self"]
        tick = int(raw["tick"])
        pitch = max(-90.0, min(90.0, -float(s["rot2"])))
        ammo = int(s["ammo"])
        me = {"pos": _pos(s["pos"]), "yaw_deg": wrap_deg(90.0 - float(s["rot"])),
              "pitch_deg": pitch, "vel": _pos(s["vel"]), "hp": float(s["health"]),
              "hp_max": 100.0, "armor": None, "weapon": WEAPONS.get(s["gun"], str(s["gun"])),
              "ammo_mag": max(ammo, 0), "ammo_reserve": int(s["reloads"]),
              "alive": float(s["health"]) > 0.0, "crouched": int(s["anim"]) == 7,
              "fov_deg": 10.0 if s["zoom"] else 90.0}
        actors = []
        for a in raw["actors"]:
            t = a["type"]
            actors.append({"id": int(a["id"]), "kind": KIND.get(t, "npc"), "pos": _pos(a["pos"]),
                           "alive": float(a["health"]) > 0.0 and bool(a["existing"]),
                           "team": TEAM.get(t),
                           "hp": float(a["health"]),
                           "hostile": t in ("assassin", "zombie"),
                           "los": a["los"] == 1})
        fk = fix_on(self._fix, "events")
        events = [make_event(e["type"], e["tick"], _who(e["source"]), _who(e["target"]),
                             e["amount"], _detail(e["detail"], fk)) for e in raw["events"]]
        reason = raw.get("reason") or None
        # The game's own clock: Tick() lowers timeremaining by the frame multiplier.
        game_time = self._time0 - float(raw["timeremaining"])
        return {"tick": tick, "game_time_s": game_time, "self": me, "actors": actors,
                "events": events, "episode": {"done": bool(raw["done"]), "reason": reason},
                "extra": {"mission": raw["mission"], "score": raw["score"],
                          "time_remaining_s": raw["timeremaining"],
                          "eye": _pos(s["eye"]), "facing": _pos(s["facing"]),
                          "eye_height_now": float(s["eye"][1]) - float(s["pos"][1]),
                          "aiming": bool(s["aiming"]), "aim_amount": s["aimamount"],
                          "reloading_s": s["reloading"],
                          # contract 1.3: the game's own reload state (Person.cpp sets
                          # reloading = 3 when a reload starts and counts it down)
                          "reload_active": float(s["reloading"]) > 0,
                          # Pass 3: every weapon but the player's assault rifle fires
                          # once per press (GameTick.cpp 1593-1594); the grenade throws
                          # on release and melee whacks once per press. The rifle is
                          # automatic while firing holds, but a held trigger whose press
                          # was cleared (gun not yet up, reload, jog) never resumes, so
                          # it also needs a release then.
                          "fire_needs_release": (WEAPONS.get(s["gun"]) != "assault_rifle"
                                                 or not bool(s.get("firing", 0))),
                          "view_distance": raw["viewdistance"], "step_s": STEP_S}}


ADAPTER_CLASS = BlackShadesAdapter
