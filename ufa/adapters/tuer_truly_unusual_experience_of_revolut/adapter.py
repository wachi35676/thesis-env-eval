"""UFA adapter for TUER (Truly Unusual Experience of Revolution), Ardor3D on JOGL, Java.

Tier T1. The shipped Linux release runs in WSL under Xvfb with an overlay jar ahead of
tuer.jar on the classpath (built by hook/apply.py into a working copy). The overlay patches
four game classes behind one guard and adds ``engine.ufa.UfaHook``, which turns the main loop
into lockstep on a virtual clock (60 frames per game second, 8 frames per control step) and
speaks newline-delimited JSON on a port inside this game's block.

Input travels the game's own path: key and mouse events are queued where the NEWT wrappers
queue them. Conversion to the canonical frame lives in ``_to_canonical``:
game (x, y up, z) -> canonical (x, -z, up), yaw = atan2(-dir.z, dir.x).
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl)
from ufa.contract import Action, make_event, wrap_deg
from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, item_row, apply_scale_estimate
from ufa.adapters.tuer_truly_unusual_experience_of_revolut import c14 as _c14

HERE = Path(__file__).resolve().parent
PORT_BLOCK = (41260, 41280)
XVFB_DISPLAY = 363
MIRROR = "/var/tmp/ufa-R61990"
OVERLAY_WORK = Path(r"D:\fps-slr\adapters\work\R61990\overlay\ufa-overlay.jar")
DEV = Path(r"D:\fps-slr\adapters\work\R61990\dev")
EYE = 0.5
TARGET_HEIGHT = 0.41    # measured soldier world-bound centre above the floor (pos z 0), see ADAPTER.md "Contract 1.1 pass"
MAIN = "engine.service.Ardor3DGameServiceProvider"
#: Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default.
#: items. The reply carries no item list today. The consumer below turns a reply field
#: "items" (rows {"id", "kind", "x", "z"} read from the level's collectibleObjectsList, see
#: the queued hook patch) into extra.items. The capability claim waits for that rebuilt
#: hook: set HOOK_SENDS_ITEMS True in the same change that pins the new overlay jar.
HOOK_SENDS_ITEMS = False
#: Adapter fixes group scale_estimate: the estimate, its source line and its plausibility
#: check live in ufa/adapter_fixes.py SCALE_ESTIMATES (ruling H46, eye height over 1.6 m).


class TuerAdapter(Adapter):
    name = "tuer_truly_unusual_experience_of_revolut"
    tier = "T1"
    engine = "ardor3d-jogl-java"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._xvfb: Xvfb | None = None
        self._prev_pos: list[float] | None = None
        self._prev_t = 0.0
        self.config: dict[str, Any] = {}
        self.relaunches = 0     # fresh-launch resets done by reset() (ruling H17)
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        # With many games sharing WSL, a first GL or wsl.exe call can fail or stall; retry whole.
        self._fix = enabled_groups(config)
        last: Exception | None = None
        for attempt in range(3):
            try:
                self._launch_once(config)
                return
            except (OSError, TimeoutError, subprocess.SubprocessError, RuntimeError) as e:
                last = e
                self.close()
                time.sleep(5 + 5 * attempt)
        raise RuntimeError(f"launch failed three times: {last}")

    def _launch_once(self, config: Mapping[str, Any] | None) -> None:
        self.config = {"level": "1", "preroll": 0,   # pass 3: shipped start is the default; 1 is an opt-in diagnostic
                        "draw_every": 1000000, "max_steps": 0,
                       "connect_timeout": 60.0, "boot_timeout": 240.0, **(config or {})}
        # Opt-in keys of the injected-bug rollout (2026-11-09). Absent, the launch is exactly as before.
        #   private_root  WSL folder holding a private overlay jar and HOME (a bug build, never the default mirror)
        #   ufa_bugs      list of armed cause ids, delivered as the environment variable UFA_BUGS
        #   step_timeout  reply timeout of one step in seconds (default 60, as before)
        priv = self.config.get("private_root")
        if priv:
            r = run_wsl(f"test -f {priv}/ufa-overlay.jar && test -d {priv}/home && test -x {MIRROR}/tuer/jre/bin/java && echo ok")
            if "ok" not in r.stdout:
                raise RuntimeError(f"private_root {priv} is not built (needs ufa-overlay.jar, home/ and the release mirror)")
            jar, home = f"{priv}/ufa-overlay.jar", f"{priv}/home"
        else:
            r = run_wsl(f"test -f {MIRROR}/ufa-overlay.jar && test -x {MIRROR}/tuer/jre/bin/java && echo ok")
            if "ok" not in r.stdout or not OVERLAY_WORK.exists():
                subprocess.run([sys.executable, str(HERE / "hook" / "apply.py")], check=True, timeout=900)
            jar, home = f"{MIRROR}/ufa-overlay.jar", f"{MIRROR}/home"
        self._procs = ProcessGroup(label=self.name)
        self._xvfb = Xvfb(int(self.config.get("display", XVFB_DISPLAY)), self._procs, width=640, height=360)
        self._xvfb.start()
        port = find_free_port(*PORT_BLOCK)
        env = {**self._xvfb.env(), "HOME": home, "UFA_PORT": str(port),
               "UFA_LEVEL": str(self.config["level"]), "UFA_PREROLL": str(int(self.config["preroll"])),
               "UFA_DRAW_EVERY": str(int(self.config["draw_every"])), "LIBGL_ALWAYS_SOFTWARE": "1",
               "ALSOFT_DRIVERS": "null"}
        bugs = self.config.get("ufa_bugs")
        if bugs is not None:
            env["UFA_BUGS"] = bugs if isinstance(bugs, str) else ",".join(str(b) for b in bugs)
        argv = [f"{MIRROR}/tuer/jre/bin/java", "-server", "-Xmx256m", "-XX:MaxDirectMemorySize=128M",
                "--add-opens=java.base/java.nio=ALL-UNNAMED", f"-Duser.home={home}", "-Djava.net.preferIPv4Stack=true",
                "-cp", f"{jar}:{MIRROR}/tuer/tuer.jar", MAIN]
        DEV.mkdir(parents=True, exist_ok=True)
        proc = self._procs.start(argv, wsl=True, env=env, cwd=f"{MIRROR}/tuer",
                                 log_path=self.config.get("log_path", DEV / "game.log"))
        deadline = time.monotonic() + float(self.config["connect_timeout"])
        while True:         # the WSL relay accepts before the guest listens, so poll ss first
            if proc.poll() is not None:
                raise ConnectionError("java exited before the hook listened; see game.log")
            if f":{port} " in run_wsl(f"ss -ltn | grep ':{port} ' || true", timeout=20).stdout:
                break
            if time.monotonic() > deadline:
                raise TimeoutError(f"hook did not listen on {port}")
            time.sleep(0.2)
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=30.0, io_timeout=60.0,
                                           alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        obs = self._reset_once(seed)
        # Fresh-launch reset (delegated ruling 2026-11-05 item 8, applied 2026-11-09 under ruling H17).
        # The shipped restart path can collect an item during the level load when the previous episode
        # ended beside it (the ammunition box carry-over, pass 3 diag4.py), so the episode would start
        # with that inventory and without that item. A fresh launch never does this. With the shipped
        # start (preroll 0), any pickup on the reset observation therefore means the in-process reset did
        # not give the fresh-launch state, and the adapter restarts the game process and resets again,
        # which is the fresh-launch state by construction. Config fresh_reset=False restores the old
        # in-process behaviour, for diagnosis only.
        if (self.config.get("fresh_reset", True) and not int(self.config.get("preroll", 0))
                and any(e["type"] == "pickup" for e in obs["events"])):
            cfg = dict(self.config)
            self.close()
            self.launch(int(seed), cfg)
            self.relaunches += 1
            obs = self._reset_once(seed)
            if any(e["type"] == "pickup" for e in obs["events"]):
                raise RuntimeError("fresh launch reset still carried a pickup")
        return obs

    def _reset_once(self, seed: int) -> dict[str, Any]:
        raw = self._call({"cmd": "reset", "seed": int(seed) & 0x7FFFFFFF}, float(self.config["boot_timeout"]))
        self._prev_pos, self._prev_t = None, 0.0
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        d = action.to_dict()
        a = [d[k] for k in ("move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon")]
        msg: dict[str, Any] = {"cmd": "step", "a": a}
        if action.look is not None:     # contract 1.1: applied by the hook as a rate over 8 frames
            msg["look"] = [float(action.look[0]), float(action.look[1])]
        raw = self._call(msg, float(self.config.get("step_timeout", 60.0)))
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "close"})
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None
        self._xvfb = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "reload", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "derived", "self.hp": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.weapon": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "derived", "events": "authoritative"},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units",
            units_per_m=None,
            fov_deg=True, los=True,
            eye_height=EYE, aspect=640 / 360, turn_deg={"slow": 9.167, "fast": 27.5},
            look=True, target_height=TARGET_HEIGHT,
            notes="Xvfb + llvmpipe, virtual clock, 8 frames per step, drawing skipped between screenshots. No jump, and crouch and use are empty in "
                  "the shipped game. The episode starts as shipped, unarmed; config preroll=1 is an opt-in diagnostic that scripts "
                  "the pickup of ammunition and two weapons on reset.")
        if fix_on(self._fix, "items") and HOOK_SENDS_ITEMS:
            caps["obs"]["extra.items"] = "authoritative"
        caps = apply_scale_estimate(mark_caps(caps, self._fix), "tuer_truly_unusual_experience_of_revolut", self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None or self._xvfb is None:
            return False
        self._call({"cmd": "draw"}, 30.0)
        return self._xvfb.screenshot(path)

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any], timeout: float) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=timeout)
        if "error" in reply:
            raise RuntimeError(f"hook error: {reply['error']}")
        return reply

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        x, y, z = raw["loc"]
        dx, dy, dz = raw["dir"]
        tick = int(raw["tick"])
        # game time from the game's own ApplicativeTimer (GameState.timer), relative to the reset obs
        t = float(raw["gt"]) if raw.get("gt") is not None else tick / 60.0
        pos = [x, -z, 0.0]
        vel = None
        if self._prev_pos is not None and t > self._prev_t:
            vel = [(pos[i] - self._prev_pos[i]) / (t - self._prev_t) for i in range(3)]
        self._prev_pos, self._prev_t = pos, t
        hp = float(raw["hp"])
        alive = hp > 0
        reason = None
        if not alive:
            reason = "death"
        elif raw.get("status") == "COMPLETED":
            reason = "mission_completed"
        elif raw.get("status") == "FAILED":
            reason = "mission_failed"
        actors = [{"id": e["id"], "kind": "enemy_ai", "team": None, "pos": [e["x"], -e["z"], 0.0],
                   "hp": float(e["hp"]), "alive": bool(e["alive"]), "hostile": True, "los": e["los"]}
                  for e in raw["enemies"]]
        obs = {
            "tick": tick, "game_time_s": t,
            "self": {"pos": pos, "yaw_deg": wrap_deg(math.degrees(math.atan2(-dz, dx))),
                     "pitch_deg": math.degrees(math.asin(max(-1.0, min(1.0, dy)))), "vel": vel,
                     "hp": hp, "hp_max": 100.0, "armor": None, "weapon": raw.get("weapon"),
                     "ammo_mag": raw.get("mag"), "ammo_reserve": raw.get("reserve"), "alive": alive,
                     "crouched": None, "fov_deg": float(raw["fov"])},
            "actors": actors, "events": self._events(raw["events"]),
            "episode": {"done": reason is not None, "reason": reason},
            "extra": {"level": raw.get("level"), "weapon_state": raw.get("pstate"), "game_state": raw.get("state"),
                      "mission_status": raw.get("status"), "killed": raw.get("killed"),
                      "shots": raw.get("shots"), "hits": raw.get("hits"),
                      "enemy_shots": raw.get("enemy_shots"), "eye_height_now": y},
        }
        if fix_on(self._fix, "items") and isinstance(raw.get("items"), list):
            obs["extra"]["items"] = self._items(raw["items"])
        return obs

    @staticmethod
    def _items(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Hook item rows to contract 1.3 rows. Game (x, z) maps to canonical (x, -z, 0), as
        for the soldiers. The hook lists only nodes still in the level, so every listed row
        is available (a collected node leaves the list, which the coach reads as gone)."""
        return [item_row(r["id"], str(r["kind"]), [float(r["x"]), -float(r["z"]), 0.0],
                         r.get("available", True), label=r.get("label"))
                for r in rows]

    @staticmethod
    def _events(raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        # Same-frame order comes from identity-hashed maps, so sort to keep runs comparable.
        for e in sorted(raw, key=lambda r: (r["tick"], r["t"], str(r["src"]), str(r["tgt"]))):
            t, tick, src, tgt, amt, fatal = e["t"], e["tick"], e["src"], e["tgt"], e["amt"], e["fatal"]
            if t == "shot":
                out.append(make_event("weapon_fired", tick, "self"))
            elif t == "enemy_hit":
                if src == "self":
                    out.append(make_event("hit", tick, "self", tgt, amt))
                    out.append(make_event("damage_dealt", tick, "self", tgt, amt))
                    if fatal:
                        out.append(make_event("kill", tick, "self", tgt))
                else:       # the shipped projectile loop lets one soldier hit another
                    out.append(make_event("damage_dealt", tick, src, tgt, amt, "enemy_friendly_fire"))
                    if fatal:
                        out.append(make_event("kill", tick, src, tgt, None, "enemy_friendly_fire"))
            elif t == "player_hit":
                out.append(make_event("damage_taken", tick, src, "self", amt))
                if fatal:
                    out.append(make_event("death", tick, src, "self"))
            elif t == "pickup":
                out.append(make_event("pickup", tick, "self", tgt, amt))
            elif t == "objective":
                out.append(make_event("objective", tick, None, tgt))
            elif t == "mission_end":
                out.append(make_event("round_end", tick, None, None, None, tgt))
                out.append(make_event("level_change", tick, None, None, None, tgt))
            elif t == "round_start":
                out.append(make_event("round_start", tick))
        return out


ADAPTER_CLASS = TuerAdapter
