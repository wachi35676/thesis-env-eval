"""UFA adapter for Claude of Duty (R00049), a three.js team deathmatch FPS.

Tier T1: a JS hook (``hook/ufa_hook.js``) is injected into the game page by a
Node driver (``hook/driver.mjs``) that runs Playwright's headless Chromium and
serves a working copy of the game's built ``dist/``. The game boots in its own
lockstep capture mode (``?capture=1&lockstep=1``, shipped in src/dev/shots.js),
so the engine advances only when the hook calls ``engine.step()``; every call is
exactly 1/60 s of game time. One control step = 8 frames = 133.3 ms = 16 physics
ticks at the game's 120 Hz.

Capture mode does not garrison the level, so ``reset`` re-seeds the AI, physics
and weapon RNG streams from the episode seed and calls the shipped
``ai.populate()``: the same two squads of three soldiers normal play creates.
``Math.random`` is replaced by a seeded generator before any game script runs.
Each reset reloads the page (about 30 s of boot), which makes episodes
independent and repeatable.

Frame conversion: three.js is y-up with yaw 0 looking down -z. Canonical
x = x, y = -z, z = y; yaw_deg = 90 + yaw (degrees), pitch as is.
"""
from __future__ import annotations

import math
import os
import shutil
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import Action, make_event, wrap_deg, STEP_S

from ufa.adapters.claude_of_duty import c14 as _c14

HERE = Path(__file__).resolve().parent
HOOK_DIR = HERE / "hook"
PORT_BLOCK = (40280, 40300)
PRISTINE = Path(r"D:\fps-slr\games\R00049-claude-of-duty\src")
WORK = Path(r"D:\fps-slr\adapters\work\R00049")
PLAYWRIGHT = PRISTINE / "node_modules" / "playwright" / "index.mjs"   # read-only use
FRAMES_PER_STEP = 8
FRAME_S = 1.0 / 60.0
TARGET_HEIGHT = 1.23      # torso centre above a soldier's pos: rig Hips 0.98 .. Neck 1.475 (src/ai/rig.js), torso hit boxes
EYE_HEIGHT = 1.66          # UNITS.playerHeight 1.78 - eyeOffset 0.12 (src/core/config.js)


def apply_work_copy(force: bool = False) -> Path:
    """Copy the pristine built game to the working copy (the pristine tree is never written)."""
    dist = WORK / "dist"
    if force and dist.exists():
        shutil.rmtree(dist)
    if not (dist / "index.html").exists():
        WORK.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PRISTINE / "dist", dist)
    return dist


def revert_work_copy() -> None:
    shutil.rmtree(WORK / "dist", ignore_errors=True)


class ClaudeOfDutyAdapter(Adapter):
    name = "claude_of_duty"
    tier = "T1"
    engine = "three.js r180 (browser, headless Chromium via Playwright)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self._tick0 = 0
        self._t0 = 0.0
        self._done = False
        self._made = 0
        self.config: dict[str, Any] = {}
        self._fix: frozenset[str] = frozenset()

    # ------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"max_episode_s": 600.0, "quality": "low", "width": 640, "height": 360,
                       "connect_timeout": 90.0, "node": "node", **(config or {})}
        # Adapter fixes of 2026-11-14 (ufa/adapter_fixes.py), all off by default. ``events``
        # publishes extra.reload_active from the hook's ``reloading`` (wp.reloading) on every
        # step, not only with bug_obs, so a default run and the census see the same key.
        self._fix = enabled_groups(config)
        # Rollout 2026-11-08 bug injection keys. Absent, the launch is exactly the default one.
        #   src_root  a private source tree whose built dist/ is served instead of the work copy
        #   ufa_bugs  the armed cause ids, delivered as window.UFA_BUGS before any game script
        #   bug_obs   adds the observation-only fields the armed set needs (extra.score,
        #             extra.reload_active, event detail att_dist, gtime and head)
        dist = Path(self.config["src_root"]) / "dist" if self.config.get("src_root") else apply_work_copy()
        lo, hi = PORT_BLOCK
        ctl = find_free_port(lo, hi)
        http = find_free_port(ctl + 1, hi)
        self._procs = ProcessGroup(label=self.name)
        proc = self._procs.start(
            [self.config["node"], str(HOOK_DIR / "driver.mjs"), f"--port={ctl}", f"--http-port={http}",
             f"--dist={dist}", f"--playwright={PLAYWRIGHT}", f"--q={self.config['quality']}",
             f"--w={int(self.config['width'])}", f"--h={int(self.config['height'])}"]
            + ([f"--ufa-bugs={','.join(str(b) for b in self.config['ufa_bugs'])}"] if self.config.get("ufa_bugs") else [])
            + (["--bug-obs=1"] if self.config.get("bug_obs") else []),
            cwd=str(HOOK_DIR), log_path=self.config.get("log_path"))
        self._ch = JsonLineChannel.connect("127.0.0.1", ctl, timeout=float(self.config["connect_timeout"]),
                                           io_timeout=300.0, alive=lambda: proc.poll() is None)

    def reset(self, seed: int) -> dict[str, Any]:
        r = self._call({"cmd": "reset", "seed": int(seed) & 0xFFFFFFFF}, timeout=400.0)
        st = r["state"]
        self._tick0 = int(st["tick"])
        self._t0 = float(st["elapsed"])
        self._done = False
        self._made = int(r.get("made", 0))
        obs = self._to_canonical(st)
        obs["events"].insert(0, make_event("round_start", 0, detail={"seed": int(seed), "enemies": self._made}))
        obs["extra"]["boot_ms"] = r.get("boot_ms")
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(st, obs)
        self._last = obs
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if self._done and self._last is not None:
            # episode over: hold the terminal observation, game is not advanced
            obs = dict(self._last)
            obs["events"] = []
            return obs, []
        st = self._call({"cmd": "step", "action": action.to_dict()}, timeout=120.0)["state"]
        obs = self._to_canonical(st)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(st, obs)
        self._last = obs
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "close"})
                self._ch.recv(timeout=10.0)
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

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "use", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.weapon": "authoritative",
                 "self.ammo_mag": "authoritative", "self.ammo_reserve": "authoritative",
                 "self.crouched": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative",
                 "episode": "derived",
                 **({"extra.score": "authoritative", "extra.reload_active": "authoritative"}
                    if self.config.get("bug_obs") else {}),
                 **({"extra.reload_active": "authoritative"}
                    if fix_on(self._fix, "events") and not self.config.get("bug_obs") else {})},
            speed="lockstep", determinism="expected", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=EYE_HEIGHT, look=True, target_height=TARGET_HEIGHT, aspect=float(self.config.get("width", 640)) / float(self.config.get("height", 360)),
            notes=("Single life, no respawn in this build: the episode ends on death, on clearing the six "
                   "enemies, or at max_episode_s (600 s, the HUD clock). `use` (KeyF) is bound but nothing "
                   "in the shipped world reacts to it. Each reset reloads the page. Events come from the "
                   "game's own event bus; the kill event's self attribution is derived from the last "
                   "damage source on that soldier (player rounds carry no source)."))
        caps = mark_caps(caps, self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._ch is None:
            return False
        r = self._call({"cmd": "screenshot", "path": str(Path(path).resolve())}, timeout=120.0)
        return bool(r.get("ok")) and Path(path).exists()

    # ------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any], timeout: float) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=timeout)
        if "error" in reply:
            raise RuntimeError(f"driver error: {reply['error']}")
        return reply

    @staticmethod
    def _v(p: list[float] | None) -> list[float] | None:
        if p is None:
            return None
        return [float(p[0]), float(-p[2]), float(p[1])]

    def _to_canonical(self, st: dict[str, Any]) -> dict[str, Any]:
        tick = int(st["tick"]) - self._tick0
        game_t = float(st["elapsed"]) - self._t0   # engine.time.elapsed, the game's own clock
        alive = not bool(st["dead"])
        events = []
        for e in st.get("events", []):
            ev = make_event(e["type"], int(e["tick"]) - self._tick0, e.get("source"), e.get("target"),
                            e.get("amount"), e.get("detail"))
            events.append(ev)
        actors = []
        n_alive = 0
        for a in st.get("actors", []):
            n_alive += bool(a["alive"])
            actors.append({"id": a["id"], "kind": "enemy_ai", "team": int(a.get("team") or 1),
                           "pos": self._v(a["pos"]), "hp": float(a["hp"]) if a.get("hp") is not None else None,
                           "alive": bool(a["alive"]), "hostile": True, "los": a.get("los")})
        done, reason = False, None
        if not alive:
            done, reason = True, "death"
        elif self._made > 0 and n_alive == 0:
            done, reason = True, "enemies_cleared"
        elif game_t >= float(self.config.get("max_episode_s", 600.0)) - 1e-9:
            done, reason = True, "time_limit"
        if done and not self._done and reason != "death":
            events.append(make_event("round_end", tick, detail={"reason": reason}))
        self._done = done
        stance = st.get("stance")
        obs = {
            "tick": tick, "game_time_s": round(game_t, 6),
            "self": {
                "pos": self._v(st["pos"]),
                "yaw_deg": wrap_deg(90.0 + math.degrees(float(st["yaw"]))),
                "pitch_deg": max(-90.0, min(90.0, math.degrees(float(st["pitch"])))),
                "vel": self._v(st.get("vel")),
                "hp": float(st["hp"]), "hp_max": float(st["hp_max"]), "armor": None,
                "weapon": st.get("weapon"),
                "ammo_mag": int(st["mag"]) if st.get("mag") is not None else None,
                "ammo_reserve": int(st["reserve"]) if st.get("reserve") is not None else None,
                "alive": alive,
                "crouched": (stance != "stand") if stance is not None else None,
                "fov_deg": float(st["fov"]),
            },
            "actors": actors,
            "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": {"map": "desert_town", "mode": "TDM", "stance": stance,
                      "reloading": bool(st.get("reloading")), "reloads_completed": int(st.get("reloads") or 0),
                      "ai_on_ai_hits": int(st.get("ai_on_ai_hits") or 0),
                      # pass 3: only the auto mode repeats while held; the pistol is semi only and rifle/smg
                      # can sit in burst or semi, so the aim macro must release between shots there.
                      "fire_needs_release": (st.get("fire_mode") != "auto"),
                      "fire_mode": st.get("fire_mode"),
                      "enemies_alive": n_alive, "engine_frame": int(st["frame"]), "eye_height_now": float(st["eye"]) if st.get("eye") is not None else None,
                      "frames_per_step": FRAMES_PER_STEP, "step_s": STEP_S},
        }
        if self.config.get("bug_obs"):
            # the game's only kill ledger is the HUD match score (ui/index.js line 201)
            obs["extra"]["score"] = {"self": int(st["score_us"]) if st.get("score_us") is not None else None,
                                     "kills": None, "teams": None}
            # unrounded engine clock: the 6 decimal rounding above makes a rate computed from two
            # steps (health regeneration, 34 per s) differ from the game's own by about 1e-5
            obs["game_time_s"] = game_t
            obs["extra"]["reload_active"] = bool(st.get("reloading"))
        elif fix_on(self._fix, "events"):
            obs["extra"]["reload_active"] = bool(st.get("reloading"))
        return obs


ADAPTER_CLASS = ClaudeOfDutyAdapter
