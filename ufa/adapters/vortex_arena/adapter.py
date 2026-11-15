"""UFA adapter for Vortex Arena (uid R15601), Godot 4.6 .NET, tier T1.

The official Windows release runs from a WORKING COPY under ``--headless --fixed-fps 72`` with
its C# host assemblies rebuilt from the release commit plus one added file (``hook/NetGame.Ufa.cs``)
and two insertions in ``game/net/NetGame.cs``. The hook listens on a TCP port in this game's block,
blocks at the top of each ``NetGame._Process`` frame until the adapter sends a command, then lets
exactly N 72 Hz server ticks run (one render frame is one tick at ``--fixed-fps 72``). The local
player's input is fed through the game's own ``SampleInput`` seam, so it travels the real
client pipeline (predict, encode, ENet, server authority, snapshot).

Frame: the game uses Quake axes (z up, yaw counter-clockwise from +x, angles.x positive looks down),
which is the canonical frame, so only the pitch sign is flipped (done in the hook).
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps, item_row
from ufa.base import Adapter, JsonLineChannel, ProcessGroup, find_free_port, make_capabilities
from ufa.contract import PITCH_DEG, TURN_DEG, Action, make_event, validate_obs

from ufa.adapters.vortex_arena.hook import apply as hook_apply

PORT_BLOCK = (41380, 41399)
TICRATE = 72.0
STEP_TICKS = 9.6      # 133.3 ms of game time at 72 Hz; steps alternate 9 and 10 ticks
LOG_DIR = Path(r"D:\fps-slr\adapters\work\R15601\logs")
#: adapter_fixes group scale. The game's own source converts Quake units to metres with
#: 0.0254 everywhere it does so (game/client/DamageTextLayer.cs "Coords inch to metre is the
#: engine-wide 0.0254", game/hud/PhysicsPanel.cs speed unit 2 = 0.0254 m/s per qu/s).
QU_PER_M = 1.0 / 0.0254
#: Set True once hook/NetGame.Ufa.cs sends ``extra.ufa_items`` (queued hook change). Until
#: then the items group publishes a list only when the field is present and never claims it.
HOOK_SENDS_ITEMS = False
EXE_NAME = "VortexArena.exe"


class VortexArenaAdapter(Adapter):
    name = "vortex_arena"
    tier = "T1"
    engine = "godot-4.6-dotnet"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._proc = None
        self._k = 0
        self._eye_height: float | None = None
        self._steps = 0
        self.config: dict[str, Any] = {}
        self._resets = 0
        self._fix: frozenset[str] = frozenset()   # adapter_fixes groups, empty = census behaviour

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self._fix = enabled_groups(config)
        self.config = {"map": "stormkeep", "gametype": "dm", "bots": 4, "skill": None,
                       "connect_timeout": 240.0, "max_steps": 0, "log_path": None,
                       "debug_validate": False, "extra_args": [], "window": False,
                       # pass 3: opt-in diagnostic only. Default False keeps the shipped respawn view snap.
                       "zero_view_at_mark": False,
                       # private rollout 2026-11-08 (observation and delivery only, defaults keep the shipped runtime):
                       # game_dir selects a private build copy, ufa_bugs is the set list delivered as UFA_BUGS,
                       # bugs_obs claims the rollout extension's contract 1.3 key extra.score.
                       "game_dir": None, "ufa_bugs": [], "bugs_obs": False, **(config or {})}
        game_dir = Path(self.config["game_dir"]) if self.config.get("game_dir") else hook_apply.GAME
        if self.config.get("game_dir"):
            if not (game_dir / EXE_NAME).exists():
                raise RuntimeError(f"no {EXE_NAME} in game_dir {game_dir}")
        elif not (hook_apply.GAME / EXE_NAME).exists() or not (hook_apply.BUILD / "VortexArena.csproj").exists():
            hook_apply.apply()
        lo, hi = PORT_BLOCK
        ufa_port = find_free_port(lo, hi)
        game_port = find_free_port(ufa_port + 1, hi)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        log = self.config["log_path"] or str(LOG_DIR / f"game-{int(time.time())}-{os.getpid()}.log")
        env = {"UFA_PORT": str(ufa_port)}
        armed = [str(x) for x in (self.config.get("ufa_bugs") or [])]
        if armed or self.config.get("game_dir"):
            env["UFA_BUGS"] = ",".join(armed)   # always set on a rollout copy, so an inherited value never arms
        mode = (["--windowed", "--resolution", "1280x720", "--position", "-3000,-3000"] if self.config["window"]
                else ["--headless"])
        argv = [str(game_dir / EXE_NAME), *mode, "--fixed-fps", "72", "--audio-driver", "Dummy",
                "--host", str(self.config["map"]), "--gametype", str(self.config["gametype"]),
                "--bots", str(int(self.config["bots"])), "--port", str(game_port),
                "--cvar", "cl_autopause", "0", "--no-save-config"]
        for kv in self.config["extra_args"]:
            argv += list(kv)
        self._procs = ProcessGroup(label=self.name)
        self._proc = self._procs.start(argv, cwd=str(game_dir), env=env, log_path=log)
        proc = self._proc
        self._ch = JsonLineChannel.connect("127.0.0.1", ufa_port, timeout=float(self.config["connect_timeout"]),
                                           io_timeout=180.0, alive=lambda: proc.poll() is None)
        hello = self._ch.recv(timeout=240.0)
        if "hello" not in hello:
            raise RuntimeError(f"unexpected greeting {hello!r}")
        self._resets = 0

    def _call(self, msg: dict[str, Any], timeout: float = 120.0) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        reply = self._ch.request(msg, timeout=timeout)
        if "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    def _idle(self, n: int = 1) -> dict[str, Any]:
        return self._call({"cmd": "step", "ticks": n, "action": _action_msg(Action())})

    def reset(self, seed: int) -> dict[str, Any]:
        self._call({"cmd": "seed", "seed": int(seed)})
        if self._resets > 0:
            self._call({"cmd": "console", "line": "restart"})
        # wait for a live, playable body (warmup and the pre match countdown freeze the player)
        raw = self._call({"cmd": "obs"})
        deadline_steps = 72 * 40
        i = 0
        while i < deadline_steps:
            ex = raw["extra"]
            if (raw["self"]["alive"] and not ex["is_observer"] and ex["match_live"] and ex["on_ground"]
                    and not ex["match_ended"]):
                break
            raw = self._idle(6)
            i += 6
        # settle a few ticks, then rebase
        raw = self._idle(6)
        raw = self._call({"cmd": "mark", "zero_view": bool(self.config.get("zero_view_at_mark"))})
        self._resets += 1
        self._k = 0
        self._steps = 0
        obs = self._to_canonical(raw, reset=True)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        n = int(math.floor((self._k + 1) * STEP_TICKS + 1e-9) - math.floor(self._k * STEP_TICKS + 1e-9))
        self._k += 1
        msg = {"cmd": "step", "ticks": n, "action": _action_msg(action)}
        raw = self._call(msg)
        self._steps += 1
        obs = self._to_canonical(raw)
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "quit"})
            except Exception:
                pass
            try:
                self._ch.close()
            except Exception:
                pass
            self._ch = None
        if self._proc is not None:
            try:
                self._proc.wait(timeout=8)
            except Exception:
                pass
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None
        self._proc = None

    def capabilities(self) -> dict[str, Any]:
        caps = make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "use"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative", "self.pitch_deg": "authoritative",
                 "self.vel": "authoritative", "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_reserve": "authoritative", "self.ammo_mag": "absent",
                 "self.alive": "authoritative", "self.crouched": "authoritative", "self.fov_deg": "derived",
                 "actors": "authoritative", "actors.los": "authoritative", "events": "derived",
                 **({"extra.score": "authoritative"} if self.config.get("bugs_obs") else {})},
            speed="lockstep", determinism="none", headless=True,
            units="game_units", units_per_m=None, fov_deg=True, los=True,
            eye_height=self._eye_height if self._eye_height is not None else 35.0,
            aspect=16 / 9, look=True, target_height=10.5, turn_deg={"slow": 8.55, "fast": 25.66},
            notes=("Godot 4.6 .NET host rebuilt from the release commit with one added hook file. "
                   "Listen server in the same process with N HavocBot bots, DM on stormkeep by default. "
                   "Lockstep via --fixed-fps 72, 9.6 ticks per control step. Units are Quake units. "
                   "fov_deg is the vertical fov derived from the cvar fov (horizontal) at an assumed 16:9."))
        if fix_on(self._fix, "scale"):
            caps["units_per_m"] = QU_PER_M          # 1 qu = 0.0254 m, the game's own constant
        if fix_on(self._fix, "events"):
            # the hook already sends next_weapon as impulse 10 (NetGame.Ufa.cs line 227) and
            # the census random arm switched weapon on those presses: declared, not added
            caps["actions"]["next_weapon"] = True
        if fix_on(self._fix, "items") and HOOK_SENDS_ITEMS:
            caps["obs"]["extra.items"] = "authoritative"
        return mark_caps(caps, self._fix)

    # ------------------------------------------------------------------ canonical
    def _to_canonical(self, raw: dict[str, Any], reset: bool = False) -> dict[str, Any]:
        s = raw["self"]
        ex = dict(raw["extra"])
        tick = int(raw["tick"])
        self._eye_height = float(ex["eye_height_now"])
        events = []
        if reset:
            events.append(make_event("round_start", tick, detail={"map": ex.get("map")}))
        for e in raw["events"]:
            det = e.get("detail")
            if fix_on(self._fix, "events"):
                det = friendly_detail(det)
            events.append(make_event(e["type"], tick, source=e.get("source"), target=e.get("target"),
                                     amount=float(e.get("amount") or 0.0), detail=det))
        if fix_on(self._fix, "items") and isinstance(ex.get("ufa_items"), list):
            ex["items"] = items_from_hook(ex["ufa_items"])
        done = bool(raw["episode"]["done"])
        reason = raw["episode"]["reason"]
        mx = int(self.config.get("max_steps") or 0)
        if not done and mx > 0 and self._steps >= mx:
            done, reason = True, "max_steps"
        obs = {
            "tick": tick, "game_time_s": float(raw["game_time_s"]),
            "self": s, "actors": raw["actors"], "events": events,
            "episode": {"done": done, "reason": reason},
            "extra": ex,
        }
        if self.config.get("debug_validate"):
            probs = validate_obs(obs)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return obs

    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        """First person PNG written by the game itself (viewport image, never the desktop).

        The headless runtime draws nothing, so this stops the headless game, runs a short scripted drive in an
        off-screen window (not full screen, no focus), saves the viewport and then relaunches headless."""
        if self._ch is None:
            return False
        target = str(Path(path).resolve())
        cfg = dict(self.config)
        if cfg.get("window"):
            r = self._call({"cmd": "screenshot", "path": target})
            return bool(r.get("ok"))
        self.close()
        ok = False
        try:
            shot = VortexArenaAdapter()
            try:
                shot.launch(1, {**cfg, "window": True, "log_path": None})
                o = shot.reset(1)
                for _ in range(int(cfg.get("shot_steps", 60))):
                    o, _ev = shot.step(_aim_action(o))
                ok = bool(shot._call({"cmd": "screenshot", "path": target}).get("ok"))
            finally:
                shot.close()
        finally:
            self.launch(1, cfg)
            self.reset(1)
        return ok


def friendly_detail(det: Any) -> Any:
    """adapter_fixes group events: the hook marks team damage and team kills with a detail
    STRING starting ``friendly_fire`` (NetGame.Ufa.cs lines 83, 84 and 106). The meter and the
    rewards read ``detail.friendly`` from a dict, so such a detail becomes
    ``{"friendly": True, "death_type": ..., "hook_detail": original}``. Every other
    detail is returned unchanged."""
    if isinstance(det, str) and det.startswith("friendly_fire"):
        return {"friendly": True, "death_type": det.split(":", 1)[1] if ":" in det else "",
                "hook_detail": det}
    return det


def items_from_hook(rows: list[Any]) -> list[dict[str, Any]]:
    """adapter_fixes group items: consumer for the queued hook field ``extra.ufa_items``, rows
    ``{id, kind, pos, available, respawn_s}`` with ``pos`` already in Quake axes, which are the
    canonical frame. Inactive until the hook is rebuilt with the field."""
    out = []
    for r in rows:
        if isinstance(r, dict) and isinstance(r.get("pos"), (list, tuple)) and len(r["pos"]) == 3:
            rs = r.get("respawn_s")
            out.append(item_row(r.get("id"), str(r.get("kind")), r["pos"], r.get("available"),
                                respawn_s=rs if isinstance(rs, (int, float)) else None))
    return out


def _aim_action(o: dict[str, Any]) -> Action:
    """Scripted aimer on the canonical obs: face the nearest visible live actor and fire."""
    s = o["self"]
    best = None
    for ac in o["actors"]:
        if ac["alive"] and ac["los"]:
            d = math.dist(ac["pos"], s["pos"])
            if best is None or d < best[0]:
                best = (d, ac)
    if best is None:
        return Action(move=1, turn=2 if o["tick"] % 20 < 10 else 0)
    ac = best[1]
    dx, dy = ac["pos"][0] - s["pos"][0], ac["pos"][1] - s["pos"][1]
    dz = ac["pos"][2] - (s["pos"][2] + float(o["extra"]["eye_height_now"]))
    ey = (math.degrees(math.atan2(dy, dx)) - s["yaw_deg"] + 180.0) % 360.0 - 180.0
    ep = math.degrees(math.atan2(dz, math.hypot(dx, dy))) - s["pitch_deg"]
    turn = 0 if abs(ey) < 3 else (3 if ey > 15 else 1 if ey > 0 else 4 if ey < -15 else 2)
    pitch = 0 if abs(ep) < 3 else (1 if ep > 0 else 2)
    return Action(move=0 if abs(ey) < 10 else 1, turn=turn, pitch=pitch,
                  fire=1 if abs(ey) < 12 and abs(ep) < 10 else 0)


def _action_msg(action: Action) -> dict[str, Any]:
    a = action.to_dict()
    if action.look is not None:      # continuous look: the hook spreads it over the step's ticks (rate, R10)
        dyaw, dpitch = float(action.look[0]), float(action.look[1])
    else:
        dyaw, dpitch = TURN_DEG[a["turn"]], PITCH_DEG[a["pitch"]]
    return {"move": a["move"], "dyaw": dyaw, "dpitch": dpitch, "fire": a["fire"],
            "jump": a["jump"], "crouch": a["crouch"], "reload": a["reload"], "use": a["use"],
            "next_weapon": a["next_weapon"]}


ADAPTER_CLASS = VortexArenaAdapter
