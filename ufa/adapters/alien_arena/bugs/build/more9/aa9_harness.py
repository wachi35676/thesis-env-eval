"""aa9_harness.py: the Alien Arena bug harness of round AA9 (alien_arena bug worker, 2026-12-09).

Launch path: the CORE path of the 2026-12-03 harness bugs-work/harness/aa_run.py (proven then by replays of recorded CORE episodes,
1001 of 1001 observations equal): the plan entry of core_reflex.games (ufa.adapters.alien_arena.adapter, contract 1.4 through adapter
fix contract_1_4), env UfaEnv14 behind human-like layer 1.1 and aim helper 1.0. Two things differ from the CORE launch and nothing
else: the server binary (the adapter's own config key ded_path; absent = the adapter default, the CORE clean pin) and the lane
(the adapter's module constants PORT_LO, PORT_HI, XVFB_DISPLAY, WORK_WIN). The armed list goes to the adapter's own ufa_bugs config
key, which the adapter passes to the server as the environment variable UFA_BUGS (adapter.py _boot); the harness reads it back from
/proc/<pid>/environ of the server at EVERY boot (every episode relaunches the server).

The symptom channel: the state line key "uc" (a list of channel numbers) that the patched hook prints only on a step where an armed
cause's predicate holds, and the probe key "uf" (the feature word, only with the token AA9-PROBE armed). The shipped adapter drops
unknown keys; install_channel() makes it copy "uc" into obs extra.ufa_chan ([] when absent) and "uf" into extra.ufa_probe (only
when present), for the recorder only. It is installed in every leg (armed, disarmed twin, clean), so the observations of the legs
differ at most in those keys.
Lane A: TCP 45090..45094 (inside the alien_arena CORE lane 45080..45099), display 403, WORK_WIN aa9/work-A. The adapter rewrites
/root/ufa-R16166/rt/arena/ufa_env.cfg (same text every launch) and keeps the server log in WORK_WIN, so one server of this game at a
time on that lane. Lane B (TCP 45095..45099, display 404, WORK_WIN aa9/work-B) has its own runtime folder
/root/ufa-bugs-alien_arena/aa9rtB (symbolic links to every entry of /root/ufa-R16166/rt and rt/arena except its own ufa_env.cfg and
qconsole.log) and its own HOME /root/ufa-bugs-alien_arena/aa9homeB (a copy of /root/ufa-R16166/home made 2026-12-09 05:08), so the
two lanes share no written file; its determinism is checked against recorded clean streams before it is used.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

GAME = "alien_arena"
LANE = "B" if os.environ.get("UFA_AA_LANE") == "B" else "A"
LANES = {"A": {"PORT_LO": 45090, "PORT_HI": 45095, "XVFB_DISPLAY": 403, "WORK_WIN": r"D:\fps-slr\bugs-2026-12\alien_arena\aa9\work-A"},
         "B": {"PORT_LO": 45095, "PORT_HI": 45100, "XVFB_DISPLAY": 404, "WORK_WIN": r"D:\fps-slr\bugs-2026-12\alien_arena\aa9\work-B",
               "RT": "/root/ufa-bugs-alien_arena/aa9rtB", "HOME": "/root/ufa-bugs-alien_arena/aa9homeB"}}
FIXES = ["contract_1_4"]
LAUNCH_AIM = "1.0"
CLEAN_DED = "/root/ufa-R16166/build/source/alienarena-ded"
CLEAN_PIN = "b00902c20d7594f5300d0648dda40f5aabb41dd83f45c59594124e62313b8fbe"
BUILDS = {"clean": None, "patched": "/root/ufa-bugs-alien_arena/aa9patched/build/source/alienarena-ded"}
NOWIN = 0x08000000
GIB = 1 << 30


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def install_channel() -> None:
    """Copy the raw "uc" list into obs extra.ufa_chan ([] when absent) and "uf" into extra.ufa_probe. Recorder only."""
    from ufa.adapters.alien_arena import adapter as A
    if getattr(A.AlienArenaAdapter, "_aa9_chan", False):
        return
    orig = A.AlienArenaAdapter._to_canonical

    def _to_canonical(self, st, events):
        obs = orig(self, st, events)
        uc = st.get("uc") if isinstance(st, dict) else None
        obs["extra"]["ufa_chan"] = [int(x) for x in uc] if isinstance(uc, list) else []
        if isinstance(st, dict) and "uf" in st:
            obs["extra"]["ufa_probe"] = str(st["uf"])
        return obs
    A.AlienArenaAdapter._to_canonical = _to_canonical
    A.AlienArenaAdapter._aa9_chan = True


def apply_lane(adapter) -> dict:
    """Set the lane constants on the adapter module and assert them."""
    from ufa.adapters.alien_arena import adapter as A
    res = dict(LANES[LANE])
    done = {}
    for k, v in res.items():
        if not hasattr(A, k):
            raise SystemExit(f"adapter defines no {k}; cannot isolate")
        setattr(A, k, v)
        done[f"{A.__name__}.{k}"] = v
    for k, v in res.items():
        assert getattr(A, k) == v
    return done


def make_adapter_class():
    from ufa.adapters.alien_arena import adapter as _base

    class Aa9Adapter(_base.AlienArenaAdapter):
        """The shipped adapter; ded_path and ufa_bugs come from the launch config. Every boot records the server's own UFA_BUGS."""

        def _boot(self, seed):
            super()._boot(seed)
            pid = linux_pid(self)
            got = wsl(f"tr '\\0' '\\n' < /proc/{pid}/environ | grep -E '^UFA_(BUGS|PORT)=' || true") if pid else "no pid"
            exe = wsl(f"readlink /proc/{pid}/exe") if pid else ""
            if not hasattr(self, "aa9_starts"):
                self.aa9_starts = []
            self.aa9_starts.append({"seed": int(seed), "linux_pid": pid, "game_env": got, "exe": exe,
                                    "at": time.strftime("%H:%M:%S")})

    return Aa9Adapter


def linux_pid(adapter):
    pg = getattr(adapter, "_server", None)
    ents = [e for e in getattr(pg, "_entries", []) if e.get("linux_pid")]
    return int(ents[-1]["linux_pid"]) if ents else None


def preflight(log) -> dict:
    from ufa.reflex.machine import memory
    t0 = time.time()
    while True:
        v, p = memory()
        if v is not None and p is not None and p >= 4 * GIB and v >= 10 * GIB:
            mem = {"free_virtual_gib": round(v / GIB, 2), "free_physical_gib": round(p / GIB, 2)}
            break
        log(f"memory low: virtual {v} physical {p}; waiting 60 s")
        if time.time() - t0 > 3600:
            raise SystemExit("memory stayed low for one hour")
        time.sleep(60)
    lo, hi = LANES[LANE]["PORT_LO"], LANES[LANE]["PORT_HI"]
    ss = wsl("ss -H -ltnu 2>/dev/null")
    busy = []
    for ln in ss.splitlines():
        for tok in ln.split():
            if ":" in tok:
                try:
                    port = int(tok.rsplit(":", 1)[1])
                except ValueError:
                    continue
                if lo <= port < hi:
                    busy.append(ln.strip())
    if busy:
        raise SystemExit(f"ports {lo}..{hi - 1} are not free: {busy[:3]}")
    mine = wsl(f"pgrep -fa '[a]lienarena-ded' | grep -c ufa-bugs-alien_arena/aa9 || true")
    return {"memory": mem, "lane": LANE, "ports": [lo, hi - 1], "aa9_servers_running": mine}


def make_env(adapter, ded_path, armed, launch_seed, unit_dir, patched):
    from pathlib import Path
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    why = L.env_problem()
    if why:
        raise SystemExit(why)
    n, log = L.next_log_path(Path(unit_dir))
    cfg = {"adapter_fixes": list(FIXES), "max_steps": 0, P.LOG_KEY: str(log)}
    if ded_path:
        cfg["ded_path"] = ded_path
    if patched:
        cfg["ufa_bugs"] = list(armed)
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": LAUNCH_AIM}, game=GAME,
                              aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    rec = {"n": n, "game": GAME, "aim_helper": LAUNCH_AIM, "launch_seed": int(launch_seed), "server_log": str(log),
           "started": time.strftime("%Y-%m-%d %H:%M:%S"), "contract_env": "UfaEnv14", "ded_path": ded_path,
           "armed": list(armed), "ufa_bugs_sent": (",".join(armed) if patched else None), "lane": LANE}
    log.touch()
    (log.parent / f"launch-{n}-reserved").unlink(missing_ok=True)
    env = UfaEnv14(layer, config=cfg, max_steps=0, launch_seed=int(launch_seed))
    e = L.E14Env(env, layer)
    try:
        e.reset(int(launch_seed))
    except BaseException as ex:
        rec["launch_error"] = repr(ex)[:400]
        L.close_launch(e, rec)
        raise
    caps = e.capabilities()
    if caps.get("contract") != P.CONTRACT or not caps["humanlike_layer"]["active"] or aim_v2.aim_version_of(layer) != LAUNCH_AIM:
        L.close_launch(e, rec)
        raise RuntimeError(f"wrong launch: contract {caps.get('contract')}, layer {caps['humanlike_layer']}")
    rec["contract"] = caps.get("contract")
    return e, rec


def install_runner() -> None:
    """For a runner that launches through the CORE plan (runner F3): the channel copy only. The build is chosen by the adapter's
    own ded_path key. Sets AlienArenaAdapter._aa9_runner."""
    install_channel()
    from ufa.adapters.alien_arena import adapter as A
    A.AlienArenaAdapter._aa9_runner = True
