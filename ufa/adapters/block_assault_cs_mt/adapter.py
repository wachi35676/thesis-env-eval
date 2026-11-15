"""UFA adapter for block_assault (CS:MT), a Luanti 5.18 game (uid R64391).

Tier T1. A world mod (``hook/ufa_hook``) runs inside the dedicated server of a
WORKING COPY (``D:\\fps-slr\\adapters\\work\\R64391``) and speaks newline JSON
over local TCP. It reads authoritative server state (player object, bots table,
game callbacks) and relays the agent's inputs:

* look (turn, pitch) is set on the server with ``set_look_horizontal/vertical``;
* keys and mouse buttons go to the agent's own Luanti client through a
  persistent ``xdotool`` pipe on this game's Xvfb display (``:310``), because
  Luanti computes player movement on the client and the server API cannot set
  player controls.

Processes (all inside WSL Ubuntu, all owned by one ProcessGroup): Xvfb :310,
``luantiserver`` (UDP port + hook TCP port from the block 40200..40219) and the
``luanti`` client joined as ``agent``. The server runs in real time; the hook
answers a ``step`` after 133.3 ms of SERVER game time (summed globalstep dtime).
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, find_free_port,
                      make_capabilities, run_wsl, win_to_wsl_path)
from ufa.contract import ACTOR_NULLABLE, SELF_NULLABLE, Action, validate_obs

HERE = Path(__file__).resolve().parent
HOOK_DIR = win_to_wsl_path(HERE / "hook")
PORT_BLOCK = (40200, 40219)
DISPLAY = 310
RUN_DIR = "/tmp/ufa_R64391/run"
WORK = "/mnt/d/fps-slr/adapters/work/R64391"


class BlockAssaultAdapter(Adapter):
    name = "block_assault_cs_mt"
    tier = "T1"
    engine = "luanti-5.18"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._xvfb: Xvfb | None = None
        self._ch: JsonLineChannel | None = None
        self._last: dict[str, Any] | None = None
        self.config: dict[str, Any] = {}

    # ------------------------------------------------------------------ lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"ready_timeout": 180.0, "settle_s": 3.0, **(config or {})}
        self._reap_display()
        lo, hi = PORT_BLOCK
        udp = find_free_port(lo, hi, kind="udp")
        hook = find_free_port(udp + 1, hi)
        self.ports = (udp, hook)
        r = run_wsl(f"bash {HOOK_DIR}/prep_run.sh {RUN_DIR} {udp} {hook} :{DISPLAY} {int(seed)}",
                    timeout=900)
        if "prep ok" not in r.stdout:
            raise RuntimeError(f"prep_run failed: {r.stdout[-500:]} {r.stderr[-500:]}")
        # Private set rollout 2026-11-08 (bugs/ARMED-SET-2026-11-08.md), opt-in. config "game_tree"
        # is the WSL path of a private set copy (holding games/block_assault), config "ufa_bugs" the
        # set ids, written to server.conf as the setting ufa_bugs. The copy runs from its own
        # Linux cache. With neither key the default working copy and cache run exactly as before.
        bugs = [str(b) for b in (self.config.get("ufa_bugs") or [])]
        cache_env: dict[str, str] = {}
        if self.config.get("game_tree"):
            tree = str(self.config["game_tree"]).rstrip("/")
            cache = "/tmp/ufa_R64391/cache-" + tree.split("/")[-1]
            r = run_wsl(f"bash {HOOK_DIR}/../bugs/ba_cache.sh {tree} {cache} {RUN_DIR} "
                        f"'{','.join(bugs)}'", timeout=900)
            if "cache ok" not in r.stdout:
                raise RuntimeError(f"ba_cache failed: {r.stdout[-500:]} {r.stderr[-500:]}")
            cache_env = {"UFA_CACHE": cache}
        elif bugs:
            raise RuntimeError("ufa_bugs needs an armed-set game tree (config key 'game_tree')")
        self._procs = ProcessGroup(label=self.name)
        try:
            self._xvfb = Xvfb(DISPLAY, self._procs, width=960, height=540)
            self._xvfb.start()
            server = self._procs.start(["bash", f"{HOOK_DIR}/run_server.sh", RUN_DIR], wsl=True,
                                       env={"DISPLAY": f":{DISPLAY}", **cache_env})
            self._ch = JsonLineChannel.connect("127.0.0.1", hook, timeout=120.0, io_timeout=30.0,
                                               alive=lambda: server.poll() is None)
            # the hook binds while mods load; it only answers once the server loop runs
            self._ch.request({"cmd": "status"}, timeout=300.0)
            self._procs.start(["bash", f"{HOOK_DIR}/run_client.sh", RUN_DIR, str(udp)], wsl=True,
                              env={**self._xvfb.env(), **cache_env})
            self._wait_playable(float(self.config["ready_timeout"]))
            # point the X pointer at the client window so keyboard focus (PointerRoot) lands on it
            self._call({"cmd": "xdo", "lines": ["mousemove 480 270"]})
            time.sleep(float(self.config["settle_s"]))
        except Exception as exc:
            tail = self._server_errors()
            self.close()
            if tail:
                raise RuntimeError(f"{type(exc).__name__}: {exc}; server log: {tail}") from exc
            raise

    @staticmethod
    def _server_errors() -> str:
        try:
            r = run_wsl(f"grep -E 'ERROR|in function' {RUN_DIR}/server.log | grep -v TouchScreen "
                        "| tail -8 | cut -c1-200", timeout=20)
            return r.stdout.strip()
        except Exception:
            return ""

    def _wait_playable(self, timeout: float) -> None:
        deadline = time.monotonic() + timeout
        st: dict[str, Any] = {}
        while time.monotonic() < deadline:
            st = self._call({"cmd": "status"})
            if st.get("playing") and (st.get("hp") or 0) > 0:
                return
            time.sleep(1.0)
        raise TimeoutError(f"agent never became playable: {st}")

    def reset(self, seed: int) -> dict[str, Any]:
        # Episode start: live body at its team spawn, in a running round. Guns do not
        # fire in the 20 s preparation phase, so wait through it (a map change takes longer).
        # Shipped behaviour by default: a dead body stays in spectator until the game
        # puts it back at the next round (up to the shipped 300 s round limit), so the
        # wait is long. `revive_diagnostic=True` restores the earlier shortcut (the
        # game's own team allocation called at once), a gameplay change, opt-in only.
        revive = bool(self.config.get("revive_diagnostic", False))
        deadline = time.monotonic() + float(self.config.get("reset_timeout", 420.0))
        st = self._call({"cmd": "revive"}) if revive else self._call({"cmd": "status"})
        last_revive = time.monotonic()
        while time.monotonic() < deadline:
            st = self._call({"cmd": "status"})
            # `settled`: the game respawns everybody 0.5 s after a match starts, so a body
            # handed over before then is teleported during the episode's first steps
            if (st.get("playing") and (st.get("hp") or 0) > 0 and st.get("match_started")
                    and st.get("settled")):
                break
            if revive and not st.get("playing") and time.monotonic() - last_revive > 3.0:
                self._call({"cmd": "revive"})
                last_revive = time.monotonic()
            time.sleep(0.25)
        else:
            raise TimeoutError(f"no live body in a running round: {st}")
        raw = self._call({"cmd": "reset", "seed": int(seed),
                          "refill_mags_diagnostic": bool(self.config.get("refill_mags_diagnostic",
                                                                         False))})
        self._last = self._to_canonical(raw)
        return self._last

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raw = self._call({"cmd": "step", "action": action.to_dict()})
        self._last = self._to_canonical(raw)
        return self._last, self._last["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "close"})
            except Exception:
                pass
            try:
                self._ch.close()
            except Exception:
                pass
            self._ch = None
        if self._procs is not None:
            try:
                self._procs.close()
            except Exception:
                pass
            self._procs = None
        self._xvfb = None
        self._reap_display()

    @staticmethod
    def _reap_display() -> None:
        """Backstop: Xvfb once survived ProcessGroup.close (its recorded pid was missing).
        Display :310 belongs to this game alone, and its lock file names the pid."""
        try:
            run_wsl(f"bash {HOOK_DIR}/reap_display.sh {DISPLAY}", timeout=20)
        except Exception:
            pass

    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch", "reload", "next_weapon"],
            obs={"self.pos": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.vel": "authoritative",
                 "self.hp": "authoritative", "self.armor": "authoritative",
                 "self.weapon": "authoritative", "self.ammo_mag": "authoritative",
                 "self.ammo_reserve": "authoritative", "self.fov_deg": "authoritative",
                 "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative"},
            speed="realtime", determinism="none", headless=True,
            units="m", units_per_m=1.0, fov_deg=True, los=True,
            eye_height=1.47, aspect=16 / 9,
            look=True, target_height=1.0,
            notes=("Luanti dedicated server + agent client on WSL Xvfb :310. Look is set "
                   "server side; movement keys and mouse buttons reach the client through "
                   "xdotool. Real time (no engine timescale), so not deterministic: bots, "
                   "network and client frame timing are free running. `use` has no "
                   "equivalent and is a no-op; reload holds aux1 (E) across the game's 0.2 s "
                   "poll. The game's scope toggle (right click) is not in the action contract "
                   "and is never pressed. next_weapon presses the number key of the next "
                   "hotbar slot holding a weapon. Contract 1.1: look is applied as a rate, "
                   "its share of the step's rotation added on every server tick "
                   "(~4 per step); target_height 1.0 m is the torso of the bots' 1.7 m "
                   "collision box. game_time_s is the engine's game clock "
                   "(core.get_gametime, whole seconds) with the sub-second part "
                   "mirrored from the engine's own dtime. headless means no desktop "
                   "window: a client still renders on Xvfb, because movement is client side. "
                   "Pass 3: fire presses only on the 0 to 1 edge and holds; "
                   "extra.fire_needs_release is set every step (true unless the held gun "
                   "is automatic). Discrete turn and pitch are spread over the step's "
                   "ticks like look. Episode start waits for the game's own respawn; "
                   "revive_diagnostic and refill_mags_diagnostic are opt-in only."))

    # ------------------------------------------------------------------ internals
    def _call(self, msg: dict[str, Any]) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        try:
            # 120 s, not less: a map change blocks the server for 16 s or more on this machine
            reply = self._ch.request(msg, timeout=120.0)
        except ConnectionError:
            # The hook's socket closes first when the server dies. Give the server time to
            # write the Lua error to its log before close() kills it.
            time.sleep(4.0)
            raise
        if isinstance(reply, dict) and "error" in reply:
            raise RuntimeError(f"game error: {reply['error']}")
        return reply

    @staticmethod
    def _fix(v: Any) -> Any:
        # core.write_json writes an empty Lua table as {} ; lists must be lists
        return [] if v in ({}, None) else v

    def _to_canonical(self, raw: dict[str, Any]) -> dict[str, Any]:
        raw["events"] = self._fix(raw.get("events", []))
        raw["actors"] = self._fix(raw.get("actors", []))
        for e in raw["events"]:
            for k in ("source", "target", "amount", "detail"):
                e.setdefault(k, None)
        # The hook leaves unknown values as absent JSON keys (a Lua table cannot hold
        # nil and core.null does not survive write_json on this engine). Restore the
        # contract's explicit nulls here, in the one conversion point.
        for k in SELF_NULLABLE:
            raw["self"].setdefault(k, None)
        for act in raw["actors"]:
            for k in ACTOR_NULLABLE:
                act.setdefault(k, None)
        raw["episode"].setdefault("reason", None)
        if self.config.get("debug_validate"):
            probs = validate_obs(raw)
            if probs:
                raise ValueError("non-canonical obs: " + "; ".join(probs[:5]))
        return raw

    # ------------------------------------------------------------------ optional
    def screenshot(self, path: str | os.PathLike[str]) -> bool:
        if self._xvfb is None:
            return False
        return self._xvfb.screenshot(path)


ADAPTER_CLASS = BlockAssaultAdapter
