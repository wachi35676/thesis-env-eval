"""UFA adapter for Digital Paint: Paintball 2 (Quake 2 engine, SVN r1008, closed game module build 48).

Tier T1. The engine source is GPL, so a working copy is rebuilt as a 32 bit client plus listen
server with a hook (hook/ufa_hook.c, hook/ufa_cl.c, hook/apply_work.py). The hook replaces the main
loop by a lockstep loop on a loopback socket. The game logic stays the shipped gamei386.so.
Run hook/apply_work.py and then hook/build.sh once; `launch` only starts the result.
"""
from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, JsonLineChannel, ProcessGroup, Xvfb, make_capabilities, run_wsl, win_to_wsl_path
from ufa.contract import Action, make_event

PORT_BLOCK = (40360, 40380)
DISPLAY = 318
RUN_DIR = "/root/ufa-r61857"
VID_W, VID_H = 640, 480
MAX_CLIENTS = 16
#: Hook events that map one to one onto the closed list.
PASS_THROUGH = {"objective", "round_start", "round_end", "respawn"}


def _fields(text: str) -> dict[str, int]:
    """Parse the hook's `key=int key=int` detail string."""
    out: dict[str, int] = {}
    for part in str(text).split():
        k, _, v = part.partition("=")
        try:
            out[k] = int(v)
        except ValueError:
            pass
    return out


def norm_deg(a: float) -> float:
    a = (a + 180.0) % 360.0 - 180.0
    return 180.0 if a == -180.0 else a


class Paintball2Adapter(Adapter):
    name = "digital_paint_paintball_2"
    tier = "T1"
    engine = "quake2 (paintball2 r1008, gamei386.so build 48)"

    def __init__(self) -> None:
        self._procs: ProcessGroup | None = None
        self._ch: JsonLineChannel | None = None
        self._x: Xvfb | None = None
        self.config: dict[str, Any] = {}
        self._t0_ms = 0
        self._tick = 0
        self._last_map = ""
        self._last_obs: dict[str, Any] | None = None
        self._seed = 0
        self._team_kills = 0
        self._jail_hits = 0

    # ---------------------------------------------------------------- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.config = {"map": "nhb", "bots": 7, "maxclients": MAX_CLIENTS, "max_steps": 0,
                       "extra_cvars": {}, "port": None, "log_path": None, "setarch": True,
                       "connect_timeout": 60.0, **(config or {})}
        chk = run_wsl(f"test -x {RUN_DIR}/paintball2 && echo ok", timeout=20)
        if "ok" not in chk.stdout:
            script = win_to_wsl_path(Path(__file__).parent / "hook" / "mirror.sh")
            r = run_wsl(f"tr -d '\\r' < {script} | bash", timeout=300)
            if r.returncode != 0:
                raise RuntimeError(f"{RUN_DIR} is missing and {script} failed: {r.stdout.strip()}")
        port = int(self.config["port"] or self._free_port())
        self._procs = ProcessGroup(label=self.name)
        self._x = Xvfb(DISPLAY, self._procs, width=VID_W, height=VID_H)
        self._x.start()
        env = {**self._x.env(), "HOME": f"{RUN_DIR}/home", "LIBGL_ALWAYS_SOFTWARE": "1",
               "UFA_HOOK_PORT": str(port)}
        cvars = {"s_initsound": 0, "vid_fullscreen": 0, "gl_mode": 3, "vid_ref": "pbgl", "public": 0,
                 "dedicated": 0, "cl_locknetfps": 1, "cl_cmdrate": 80, "cl_maxfps": 0,
                 "maxclients": self.config["maxclients"], "name": "agent", **self.config["extra_cvars"]}
        argv = ["./paintball2"]
        for k, v in cvars.items():
            argv += ["+set", str(k), str(v)]
        if self.config["setarch"]:
            argv = ["setarch", "x86_64", "-R", *argv]
        run_wsl(f"mkdir -p {RUN_DIR}/home", timeout=20)
        proc = self._procs.start(argv, wsl=True, env=env, cwd=RUN_DIR, log_path=self.config.get("log_path"))
        self._wait_listening(port, float(self.config["connect_timeout"]), proc)
        self._ch = JsonLineChannel.connect("127.0.0.1", port, timeout=20.0, io_timeout=120.0,
                                           alive=lambda: proc.poll() is None)

    def _free_port(self) -> int:
        out = run_wsl("ss -ltn | awk '{print $4}'", timeout=20).stdout
        used = {int(x.rsplit(":", 1)[1]) for x in out.split() if ":" in x and x.rsplit(":", 1)[1].isdigit()}
        for p in range(*PORT_BLOCK):
            if p not in used:
                return p
        raise RuntimeError("no free port in the block")

    def _wait_listening(self, port: int, timeout: float, proc: Any) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if proc.poll() is not None:
                raise RuntimeError("paintball2 exited during start")
            if f":{port}" in run_wsl(f"ss -ltn | grep ':{port} ' || true", timeout=15).stdout:
                return
            time.sleep(0.25)
        raise TimeoutError(f"hook did not listen on {port}")

    def reset(self, seed: int) -> dict[str, Any]:
        self._seed = int(seed)
        raw = self._call(f"reset {self._seed & 0x7fffffff} {self.config['map']} {self.config['bots']} 0")
        self._t0_ms = int(raw.get("svrt", 0))
        self._tick = 0
        self._team_kills = self._jail_hits = 0
        self._last_map = raw.get("map", "")
        ev = [make_event("round_start", tick=0, source="game", detail={"map": self._last_map, "seed": self._seed})]
        self._last_obs = self._to_canonical(raw, ev)
        return self._last_obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        a = action
        raw = self._call(f"step {a.move} {a.turn} {a.pitch} {a.fire} {a.jump} {a.crouch} 0 0 {a.next_weapon}")
        self._tick += 1
        obs = self._to_canonical(raw, self._events(raw))
        self._last_obs = obs
        return obs, obs["events"]

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.sock.sendall(b"quit\n")
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            self._procs.close()
            self._procs = None
            try:
                run_wsl(f"rm -f /tmp/.X{DISPLAY}-lock /tmp/.X11-unix/X{DISPLAY}", timeout=15)
            except Exception:
                pass
        self._x = None

    def capabilities(self) -> dict[str, Any]:
        A = "authoritative"
        return make_capabilities(
            tier=self.tier, engine=self.engine,
            actions=["move", "turn", "pitch", "fire", "jump", "crouch"],
            obs={"self.pos": A, "self.yaw_deg": A, "self.pitch_deg": A, "self.vel": A, "self.hp": "derived",
                 "self.alive": A, "self.crouched": A, "self.fov_deg": "derived", "self.ammo_mag": A,
                 "actors": A, "actors.los": A, "events": A, "game_time_s": A},
            speed="lockstep", determinism="expected", headless=True,
            units="game_units", units_per_m=40.0, fov_deg=True, los=True,
            eye_height=22.0, aspect=VID_W / VID_H,
            notes=("Listen server plus local client under Xvfb, rendering off except for screenshots. "
                   "A hit eliminates a player, so hp is 1 or 0. No reload (markers feed from the hopper), "
                   "no use action and no second weapon at spawn. units_per_m=40 is approximate."))

    # ---------------------------------------------------------------- internals
    def _call(self, line: str) -> dict[str, Any]:
        if self._ch is None:
            raise RuntimeError("adapter not launched")
        self._ch.sock.sendall((line + "\n").encode())
        reply = self._ch.recv(timeout=120.0)
        if not reply.get("ok"):
            raise RuntimeError(f"hook error: {reply.get('error')}")
        return reply

    def _events(self, raw: Mapping[str, Any]) -> list[dict[str, Any]]:
        t = self._tick
        out: list[dict[str, Any]] = []

        def who(i: int) -> str:
            return "agent" if i == 0 else f"bot{i}" if i > 0 else "world"

        for e in raw.get("ev", []):
            k, src, tgt, amt = e["t"], int(e["src"]), int(e["tgt"]), float(e["amt"])
            det = _fields(e.get("det", ""))
            friendly = det.get("ateam", -1) == det.get("tteam", -2) and det.get("ateam", -1) > 0
            if k == "raw_fire":
                if src == 0:
                    out.append(make_event("weapon_fired", tick=t, source="agent", amount=1, detail="fire_paintball"))
            elif k == "raw_damage":
                if det.get("ajail") or det.get("tjail"):
                    # paint in the jail room eliminates nobody, so it is never a hit
                    self._jail_hits += 1 if src == 0 else 0
                elif tgt == src:
                    if src == 0:
                        out.append(make_event("damage_taken", tick=t, source="agent", target="agent", amount=amt,
                                              detail={"self_damage": True, **det}))
                elif src == 0 and tgt >= 0:
                    d = {"friendly_fire": friendly, **det}
                    out.append(make_event("hit", tick=t, source="agent", target=who(tgt), amount=amt, detail=d))
                    out.append(make_event("damage_dealt", tick=t, source="agent", target=who(tgt), amount=amt, detail=d))
                elif tgt == 0:
                    out.append(make_event("damage_taken", tick=t, source=who(src), target="agent", amount=amt,
                                          detail={"friendly_fire": friendly, **det}))
            elif k == "raw_kill":
                if src == 0 and tgt > 0:
                    if friendly:
                        self._team_kills += 1      # a team kill is never an agent kill
                    else:
                        out.append(make_event("kill", tick=t, source="agent", target=who(tgt), amount=1, detail="eliminated"))
                elif tgt == 0:
                    out.append(make_event("death", tick=t, source=who(src), target="agent", amount=1,
                                          detail={"self": src == 0, "hazard": src < 0, "friendly_fire": friendly}))
            elif k in PASS_THROUGH:
                if k == "respawn" and src != 0:
                    continue
                out.append(make_event(k, tick=t, source=who(src) if src != -1 else "game", amount=0, detail=e["det"]))
        if raw.get("map") and raw.get("map") != self._last_map:
            out.append(make_event("level_change", tick=t, source="game", detail=raw.get("map")))
            self._last_map = raw["map"]
        if int(raw.get("lost", 0)):
            out.append(make_event("error", tick=t, source="hook", amount=int(raw["lost"]), detail="event queue overflow"))
        return out

    def _to_canonical(self, raw: Mapping[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        st = raw.get("st") or [0] * 32
        alive = bool(raw.get("alive"))
        voff = float(raw.get("voff", 22.0))
        fov_x = float(raw.get("fov") or 90.0)
        fov_y = math.degrees(2 * math.atan(math.tan(math.radians(fov_x) / 2) * VID_H / VID_W))
        ang = raw.get("ang") or [0.0, 0.0]
        pitch = norm_deg(float(ang[0]))
        me = {"pos": raw.get("pos") or [0.0, 0.0, 0.0], "yaw_deg": norm_deg(float(ang[1])), "pitch_deg": -pitch,
              "vel": raw.get("vel") or [0.0, 0.0, 0.0], "hp": 1 if alive else 0, "hp_max": 1, "armor": None,
              "weapon": raw.get("gun") or None, "ammo_mag": int(st[9]), "ammo_reserve": None, "alive": alive,
              "crouched": bool(int(raw.get("pmf", 0)) & 1), "fov_deg": fov_y}
        actors = [{"id": int(a["id"]), "kind": "bot", "team": a["team"], "pos": a["pos"],
                   "hp": 1 if a["alive"] else 0, "alive": bool(a["alive"]), "hostile": a["enemy"] == 1,
                   "los": bool(a["los"])} for a in raw.get("actors", [])]
        done, reason = False, None
        max_steps = int(self.config.get("max_steps") or 0)
        if int(raw.get("pmt", 0)) == 4:
            done, reason = True, "intermission"
        elif max_steps and self._tick >= max_steps:
            done, reason = True, "max_steps"
        return {"tick": self._tick, "game_time_s": (int(raw.get("svrt", 0)) - self._t0_ms) / 1000.0, "self": me,
                "actors": actors, "events": events, "episode": {"done": done, "reason": reason},
                "extra": {"map": raw.get("map"), "team": raw.get("team"), "sv_time_ms": raw.get("svt"),
                          "sv_framenum": raw.get("lvl"), "eye_height_now": voff, "pm_type": raw.get("pmt"),
                          "co2": int(st[5]), "frags": int(st[14]),
                          "hits_to_kill": raw.get("htk"), "blocked_outbound": raw.get("blocked"),
                          "in_jail": bool(raw.get("jail")), "team_kills": self._team_kills,
                          "jail_hits": self._jail_hits}}

    def screenshot(self, path: Any) -> bool:
        if self._x is None or self._ch is None:
            return False
        self._call("render")
        return self._x.screenshot(path)


ADAPTER_CLASS = Paintball2Adapter
