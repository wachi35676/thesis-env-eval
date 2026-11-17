"""UFA adapter for nQuake: QuakeWorld deathmatch on mvdsv and KTX, with shipped frogbots.

Tier T1. A guarded hook compiled into the KTX game module (hook/ufa_hook.c) speaks JSON lines over
a local TCP port and holds the server in lockstep: one control step is 10 server frames of 1/75 s.
The agent is a bot client whose usercmd comes from the hook, so it moves through the server's own
SV_RunCmd and PM_PlayerMove, the same path as a human's command.

Build the working copy first: python ufa/adapters/nquake/hook/apply.py apply
"""
from __future__ import annotations

import math
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import enabled_groups, fix_on, mark_caps
from ufa.adapters.nquake import c14 as _c14
from ufa.base import (Adapter, JsonLineChannel, ProcessGroup, Xvfb, make_capabilities, run_wsl,
                      win_to_wsl_path)
from ufa.contract import (ACTION_FIELDS, MOVE_BACK, MOVE_FORWARD, MOVE_LEFT, MOVE_RIGHT, PITCH_DEG,
                          TURN_DEG, Action, empty_obs, make_event, wrap_deg)

PORT_BASE = 40800
DISPLAY = 340
BUILD = "/root/ufa-R63090"
EYE = 22.0              # view_ofs, player origin to camera
TARGET_H = 4.0          # centre of the player box VEC_HULL_MIN/MAX (-24..+32 about origin), KTX client.c
ASPECT = 4.0 / 3.0
FOV_H = 110.0           # nQuake's shipped `fov` (qw/nquake_default.cfg line 1600)
FOV_V = math.degrees(2 * math.atan(math.tan(math.radians(FOV_H) / 2) / ASPECT))
SPEED = 400             # cl_forwardspeed and cl_sidespeed with always run; sv_maxspeed caps at 320
CONFIG = """sys_simulation 1
sv_progtype 1
sv_progsname qwprogs
maxfps 75
maxclients 8
maxspectators 2
exec ktx.cfg
exec matchless.cfg
set k_matchless 1
set k_mode 3
set k_fb_enabled 1
set k_fb_autoadd_limit 0
set k_fb_skill {skill}
set k_idletime 0
set deathmatch {deathmatch}
set teamplay 0
set timelimit {timelimit}
set fraglimit {fraglimit}
sv_antilag 0
"""
SUPPORTED = ("move", "turn", "pitch", "fire", "jump", "next_weapon")


class NQuakeAdapter(Adapter):
    name = "nquake"
    tier = "T1"
    engine = "quakeworld (mvdsv + KTX, client ezQuake)"

    def __init__(self) -> None:
        self.group: ProcessGroup | None = None
        self.ch: JsonLineChannel | None = None
        self.cfg: dict[str, Any] = {}
        self.seed = 1
        self.port = PORT_BASE
        self.last: dict[str, Any] | None = None
        self.xvfb: Xvfb | None = None
        self.work = str(Path(__file__).resolve().parent)
        self._fix: frozenset[str] = frozenset()      # adapter fixes 2026-11-14, empty = census behaviour

    # -- lifecycle
    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.cfg = dict(config or {})
        self._fix = enabled_groups(config)
        self.seed = seed
        # Injected-bug builds (ufa/adapters/nquake/bugs, rollout 2026-11-08): config "data_root" (a WSL
        # path) selects a build's own data directory, and "ufa_bugs" is the UFA_BUGS guard list,
        # delivered as that environment variable. Absent, the launch is exactly as before.
        self.data = str(self.cfg.get("data_root") or f"{BUILD}/data")
        r = run_wsl(f"test -x {self.data}/mvdsv && test -f {self.data}/qw/qwprogs.so && echo ok", timeout=30)
        if "ok" not in r.stdout:
            raise RuntimeError("working copy missing, run hook/apply.py apply")
        self.reset(seed)

    def _stop_server(self) -> None:
        if self.ch is not None:
            try:
                self.ch.send([0, 0, 0, 0, 0, 0, 0, 0, 1])
            except OSError:
                pass
            self.ch.close()
            self.ch = None
        if self.group is not None:
            self.group.close()
            self.group = None
            self.xvfb = None

    def _start_server(self, seed: int) -> None:
        self.group = ProcessGroup("nquake")
        m = str(self.cfg.get("map", "aerowalk"))
        # k_random_seed is KTX's own fixed seed; 0 would mean "use the wall clock".
        k_seed = (int(seed) % 2000000) + 1
        env = {"UFA_PORT": str(self.port), "UFA_BOTS": str(self.cfg.get("bots", 3)),
               "UFA_SKILL": str(self.cfg.get("skill", 5)),
               # Opt-in diagnostic only. Default 0 is the shipped respawn: the policy presses fire or jump.
               "UFA_AUTO_RESPAWN": "1" if self.cfg.get("auto_respawn") else "0"}
        # COM_InitArgv keeps only 50 arguments, so the fixed settings live in a server.cfg (see CONFIG).
        cfg = CONFIG.format(deathmatch=int(self.cfg.get("deathmatch", 3)), timelimit=int(self.cfg.get("timelimit", 0)),
                            fraglimit=int(self.cfg.get("fraglimit", 0)), skill=int(self.cfg.get("skill", 5)))
        if self.cfg.get("ufa_bugs") is not None:
            env["UFA_BUGS"] = ",".join(str(x) for x in self.cfg["ufa_bugs"])
        # Ruling H20 (2), 2026-11-10: config "item_list" (default off) asks a KTX hook that has the
        # observation only item list (bugs/make_h20.py) for it. Off, or on a module without the list,
        # the launch and every observation are exactly as before.
        if self.cfg.get("item_list"):
            env["UFA_ITEMS"] = "1"
        data = getattr(self, "data", f"{BUILD}/data")
        run_wsl(f"cat > {data}/qw/server.cfg <<'EOF'\n{cfg}\nEOF", timeout=30, check=True)
        argv = ["setarch", "x86_64", "-R", f"{data}/mvdsv", "-basedir", f"{data}",
                "-port", str(self.port + 1), "+set", "k_random_seed", str(k_seed), "+map", m]
        self.group.start(argv, wsl=True, env=env, log_path=self.cfg.get("log_path"), cwd=data)
        pop = self.group._entries[-1]["popen"]
        deadline = time.monotonic() + float(self.cfg.get("connect_timeout", 90))
        last: Exception | None = None
        while time.monotonic() < deadline:
            if pop.poll() is not None:
                raise RuntimeError(f"mvdsv exited with {pop.returncode}")
            try:
                s = run_wsl(f"ss -ltn 'sport = :{self.port}' | grep -c LISTEN", timeout=20).stdout
            except subprocess.TimeoutExpired:
                continue
            if s.strip().startswith("0") or not s.strip():
                time.sleep(0.1)
                continue
            try:
                ch = JsonLineChannel.connect("127.0.0.1", self.port, timeout=10, io_timeout=60)
                self.first = ch.recv(timeout=60)
                self.ch = ch
                return
            except (OSError, TimeoutError, ConnectionError, ValueError) as e:
                last = e
                time.sleep(0.2)
        raise TimeoutError(f"no hook on port {self.port}: {last}")

    def reset(self, seed: int) -> dict[str, Any]:
        self._stop_server()
        self.seed = seed
        self._start_server(seed)
        self.last = None
        obs = self._to_canonical(self.first)
        obs["events"] = [make_event("round_start", 0, detail={"map": self.first["map"], "seed": seed})]
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(self.first, obs)
        return obs

    def step(self, action: Action, pace: int = 0) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if self.ch is None:
            raise RuntimeError("not launched")
        fwd = {MOVE_FORWARD: SPEED, MOVE_BACK: -SPEED}.get(action.move, 0)
        side = {MOVE_RIGHT: SPEED, MOVE_LEFT: -SPEED}.get(action.move, 0)
        # Contract 1.1: a look (dyaw left+, dpitch up+) goes through the same channel as a turn, and the
        # hook spreads it over the step's 10 frames (ufa_agent_cmd adds dyaw/10 per frame), never a snap.
        look = getattr(action, "look", None)
        if look is not None:
            dyaw, dpitch = float(look[0]), float(look[1])
        else:
            dyaw, dpitch = TURN_DEG[action.turn], PITCH_DEG[action.pitch]
        self.ch.send([fwd, side, round(dyaw, 5), round(dpitch, 5), action.fire, action.jump,
                      10 if action.next_weapon else 0, pace, 0])
        raw = self.ch.recv(timeout=60)
        obs = self._to_canonical(raw)
        if _c14.on(self):          # fix group contract_1_4 (off by default)
            _c14.post_obs(raw, obs)
        return obs, obs["events"]

    def close(self) -> None:
        try:
            self._stop_server()
        except Exception:
            pass

    # -- conversion
    def _to_canonical(self, r: dict[str, Any]) -> dict[str, Any]:
        o = empty_obs()
        s = r["s"]
        o["tick"] = int(r["tick"])
        o["game_time_s"] = float(r["t"])
        w = s["weapon"]
        me = o["self"]
        me.update(pos=list(s["pos"]), vel=list(s["vel"]), yaw_deg=wrap_deg(float(s["yaw"])),
                  pitch_deg=max(-90.0, min(90.0, -float(s["pitch"]))), hp=float(s["hp"]),
                  hp_max=float(s["hpmax"]), armor=float(s["armor"]), weapon=None if w == "none" else w,
                  ammo_mag=None, ammo_reserve=None if w in ("axe", "none") else int(s["ammo"]),
                  alive=bool(s["alive"]), crouched=None, fov_deg=FOV_V)
        o["actors"] = [{"id": a["id"], "kind": "bot", "team": None, "pos": list(a["pos"]), "hp": float(a["hp"]),
                        "alive": bool(a["alive"]), "hostile": True, "los": bool(a["los"])} for a in r["actors"]]
        # The hook names the agent "agent"; the contract's id for the agent is "self".
        sid = lambda x: "self" if x == "agent" else (x or None)
        il = bool(self.cfg.get("item_list"))
        # H20 (2): with the list on, the agent's pickup names the item's entity number in its target
        tid = lambda e: (int(e["target"]) if il and e["type"] == "pickup" and str(e["target"]).isdigit()
                         else sid(e["target"]))
        o["events"] = [make_event(e["type"], int(e["tick"]), sid(e["source"]), tid(e),
                                  float(e["amount"]), e["detail"]) for e in r["events"]]
        if r["done"]:
            o["events"].append(make_event("round_end", int(r["tick"]), detail=r["reason"]))
            o["episode"] = {"done": True, "reason": r["reason"]}
        o["extra"] = {"map": r["map"], "agent_name": r.get("name", ""), "eye_height_now": float(s["eye"]), "frags": s["frags"],
                      "ammo": {k: s[k] for k in ("shells", "nails", "rockets", "cells")},
                      # adapter fix "events" (coach review nquake F6, second half): without the item
                      # list the player's item bit field goes to extra.item_bits, never extra.items
                      **({"items": self.item_rows(r), "item_bits": s["items"]} if il else
                         {"item_bits": s["items"]} if fix_on(self._fix, "events") else {"items": s["items"]}),
                      "armor_type": s["armortype"], "on_ground": bool(s["ground"]),
                      "water_level": s["water"], "actor_frags": {a["id"]: a["frags"] for a in r["actors"]}}
        self.last = o
        return o

    @staticmethod
    def item_rows(r: Mapping[str, Any]) -> list[dict[str, Any]]:
        """Ruling H20 (2): the KTX hook's item list as contract 1.3 ``extra.items`` rows. id is the
        entity number, kind the classname, available the hook's av flag (solid is SOLID_TRIGGER).
        respawn_s is null: the interval is a constant in each touch function of items.c, so it
        comes from params ``items.<kind>.respawn_s``. While the list is on the player's own item
        bit field moves to ``extra.item_bits``."""
        return [{"id": int(x["id"]), "kind": str(x.get("c") or ""),
                 "pos": [float(v) for v in x["pos"]], "available": bool(x.get("av")), "respawn_s": None}
                for x in r.get("it") or [] if isinstance(x, dict)]

    def capabilities(self) -> dict[str, Any]:
        caps = mark_caps(self._capabilities(), self._fix)
        return _c14.caps(caps) if _c14.on(self) else caps

    def _capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier="T1", engine=self.engine,
            actions={k: k in SUPPORTED for k in ACTION_FIELDS},
            obs={"self.pos": "authoritative", "self.vel": "authoritative", "self.yaw_deg": "authoritative",
                 "self.pitch_deg": "authoritative", "self.hp": "authoritative", "self.hp_max": "authoritative",
                 "self.armor": "authoritative", "self.weapon": "authoritative", "self.ammo_mag": "absent",
                 "self.ammo_reserve": "authoritative", "self.alive": "authoritative", "self.crouched": "absent",
                 "self.fov_deg": "derived", "actors": "authoritative", "actors.los": "authoritative",
                 "events": "authoritative", "game_time_s": "authoritative",
                 **({"extra.items": "authoritative"} if self.cfg.get("item_list") else {})},
            speed="lockstep", determinism="expected", headless=True, units="game_units", units_per_m=32.0,
            fov_deg=True, los=True, eye_height=EYE, aspect=ASPECT, look=True, target_height=TARGET_H,
            notes="Lockstep inside the server, 10 frames of 1/75 s per step. Reset relaunches the server. "
                  "No crouch, reload or use in Quake. The screenshot needs a built ezQuake client.")

    # -- screenshot: an ezQuake spectator tracking the agent, on the virtual display
    def screenshot(self, path: str | Any) -> bool:
        ez = f"{BUILD}/ezquake/ezquake-linux-x86_64"
        if self.group is None or self.ch is None:
            return False
        if "ok" not in run_wsl(f"test -x {ez} && echo ok", timeout=30).stdout:
            return False
        out = Path(path).resolve()
        line = 'alias f_spawn "track 1;toggleconsole"'    # the agent joins first, so it holds userid 1
        run_wsl(f"echo {shlex.quote(line)} > {BUILD}/client/qw/ufa_view.cfg", timeout=30, check=True)
        x = Xvfb(int(self.cfg.get("display", DISPLAY)), self.group, width=800, height=600)
        x.start()
        env = {"DISPLAY": x.display, "LIBGL_ALWAYS_SOFTWARE": "1", "SDL_AUDIODRIVER": "dummy"}
        argv = [ez, "-basedir", f"{BUILD}/client", "-nosound", "+set", "vid_fullscreen", "0", "+set", "vid_width", "800",
                "+set", "vid_height", "600", "+set", "name", "camera", "+set", "spectator", "1",
                "+set", "vid_win_width", "800", "+set", "vid_win_height", "600", "+set", "cl_maxfps_menu", "60",
                "+set", "cl_maxfps", "60", "+set", "fov", str(FOV_H), "+set", "vid_xpos", "0", "+set", "vid_ypos", "0",
                "+set", "cl_onload", "none", "+exec", "ufa_view.cfg",
                "+connect", f"127.0.0.1:{self.port + 1}"]
        self.group.start(argv, wsl=True, env=env, log_path=self.cfg.get("client_log"), cwd=f"{BUILD}/client")
        ok = False
        for t in range(int(self.cfg.get("shot_steps", 300))):        # about 40 s at real time
            o = self.last
            seen = [a for a in (o["actors"] if o else []) if a["los"] and a["alive"]]
            a = Action(move=1, turn=3 if t % 30 < 5 else 0, fire=1 if seen else 0, jump=1 if t % 20 == 0 else 0)
            self.step(a, pace=1)
            if t >= int(self.cfg.get("shot_at", 200)) and self.last["self"]["alive"] and (seen or t > 280) and not ok:
                ok = x.screenshot(out)
                break
        return ok and out.exists()


ADAPTER_CLASS = NQuakeAdapter
