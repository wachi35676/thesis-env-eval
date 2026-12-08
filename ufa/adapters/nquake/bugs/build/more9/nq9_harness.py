"""nq9_harness.py: the nQuake bug harness of round NQ9 (nquake bug worker, 2026-12-09).

Launch path: the CORE path of bugs-work/nq_run.py (2026-12-03, proven then by replays of recorded CORE episodes, 1001 of 1001
observations equal): the plan entry of core_reflex.games (adapters14.nquake, contract 1.4 through adapter fix contract_1_4), env
UfaEnv14 behind human-like layer 1.1 and aim helper 1.0. Two things differ from adapters14.nquake and nothing else: the data folder
(config data_root, one folder per build and lane, /root/bugs-nquake/nq9/<build>-<lane>/data, built by build_tree9.sh) and the hook
port of the lane. adapters14.nquake forces its own lane copy of the clean data, so the harness uses the shipped NQuakeAdapter
(the class adapters14.nquake derives from) with the lane port set at launch; observations and actions are the shipped ones.
The armed list goes to the adapter's own ufa_bugs config key, which the adapter passes to the game process as UFA_BUGS
(adapter.py _start_server); the harness reads it back from /proc/<pid>/environ at every launch.

The symptom channel: the observation key "uc" (a list of channel numbers) that the patched hook prints only on a step where an
armed cause's gate first passes in a life. The shipped adapter drops unknown keys; install_channel() makes it copy the list into
obs extra.ufa_chan ([] when the key is absent), for the recorder only. It is installed in every leg (armed, disarmed twin, clean),
so the observations of the legs differ at most in that key.
Lanes inside the nquake CORE lane 45720..45739 (PORTS-LEDGER-CORE.md): A hook 45730 (mvdsv UDP 45731), B hook 45734 (UDP 45735);
env UFA_NQ_LANE=B selects B.
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

GAME = "nquake"
LANE = "B" if os.environ.get("UFA_NQ_LANE") == "B" else "A"
HOOK_PORT = {"A": 45730, "B": 45734}[LANE]
FIXES = ["contract_1_4"]
LAUNCH_AIM = "1.0"
BUILD_ROOT = "/root/bugs-nquake/nq9/{}-{}/data"
NOWIN = 0x08000000
GIB = 1 << 30


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def install_channel() -> None:
    """Copy the raw "uc" list into obs extra.ufa_chan ([] when absent). Recorder only."""
    from ufa.adapters.nquake import adapter as A
    if getattr(A.NQuakeAdapter, "_nq9_chan", False):
        return
    orig = A.NQuakeAdapter._to_canonical

    def _to_canonical(self, raw):
        obs = orig(self, raw)
        uc = raw.get("uc") if isinstance(raw, dict) else None
        obs["extra"]["ufa_chan"] = [int(x) for x in uc] if isinstance(uc, list) else []
        return obs
    A.NQuakeAdapter._to_canonical = _to_canonical
    A.NQuakeAdapter._nq9_chan = True


def resolve_build(name: str):
    """(label, data_root): clean = the hook only build nq9-hook (its module equals the CORE clean pin 25095721, checked by hash at
    every launch), patched = nq9-patched."""
    if name in ("clean", "hook"):
        return "clean", BUILD_ROOT.format("nq9-hook", LANE)
    if name == "patched":
        return "patched", BUILD_ROOT.format("nq9-patched", LANE)
    raise SystemExit(f"unknown build {name!r}")


def make_adapter_class():
    from ufa.adapters.nquake import adapter as _base

    class Nq9Adapter(_base.NQuakeAdapter):
        """The shipped adapter on the lane's hook port; data_root and ufa_bugs come from the launch config."""

        def launch(self, seed, config=None):
            self.port = HOOK_PORT
            self.nq9_starts = []
            super().launch(seed, config)

        def _start_server(self, seed):
            # every episode relaunches the server (adapter.reset); each start records the game process's own UFA_BUGS
            super()._start_server(seed)
            pid = linux_pid(self)
            got = wsl(f"tr '\\0' '\\n' < /proc/{pid}/environ | grep -E '^UFA_(BUGS|PORT)=' || true") if pid else "no pid"
            self.nq9_starts.append({"seed": int(seed), "linux_pid": pid, "game_env": got, "at": time.strftime("%H:%M:%S")})

    return Nq9Adapter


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
    ss = wsl("ss -H -ltnu 2>/dev/null")
    busy = [ln.strip() for ln in ss.splitlines() if any(f":{q} " in ln + " " for q in (HOOK_PORT, HOOK_PORT + 1))]
    if busy:
        raise SystemExit(f"ports {HOOK_PORT} and {HOOK_PORT + 1} are not free: {busy[:3]}")
    return {"memory": mem, "lane": LANE, "ports": [HOOK_PORT, HOOK_PORT + 1]}


def linux_pid(adapter):
    ents = [e for e in getattr(getattr(adapter, "group", None), "_entries", []) if e.get("linux_pid")]
    return int(ents[-1]["linux_pid"]) if ents else None


def make_env(adapter, data_root, armed, launch_seed, unit_dir, patched):
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    n, log = L.next_log_path(Path(unit_dir))
    cfg = {**dict(P.GAMES[GAME]["launch_config"]), P.LOG_KEY: str(log), "data_root": data_root}
    if patched:
        cfg["ufa_bugs"] = list(armed)
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": LAUNCH_AIM}, game=GAME,
                              aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    rec = {"n": n, "game": GAME, "aim_helper": LAUNCH_AIM, "launch_seed": int(launch_seed), "server_log": str(log),
           "started": time.strftime("%Y-%m-%d %H:%M:%S"), "contract_env": "UfaEnv14", "data_root": data_root,
           "armed": list(armed), "ufa_bugs_sent": (",".join(armed) if patched else None), "lane": LANE, "hook_port": HOOK_PORT}
    log.touch()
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


def game_env_received(adapter) -> str:
    """The UFA_BUGS and UFA_PORT entries of the game process's own environment (the arming proof of this launch)."""
    pid = linux_pid(adapter)
    if not pid:
        return "no pid"
    return wsl(f"tr '\\0' '\\n' < /proc/{pid}/environ | grep -E '^UFA_(BUGS|PORT)=' || true")


def install_runner() -> None:
    """For a runner that launches through the CORE plan (adapters14.nquake, runner F3): the channel copy, plus ONE change to
    adapters14.nquake.NQuake14Adapter.launch: a launch config whose data_root is an NQ9 build folder (/root/bugs-nquake/nq9/...,
    the folders build_tree9.sh makes, the module hashed by the runner) is served as given instead of the lane's private copy of
    the clean data. Every other launch is unchanged. Sets NQuakeAdapter._nq9_runner."""
    install_channel()
    from ufa.adapters.nquake import adapter as A
    import importlib
    m = importlib.import_module("adapters14.nquake")
    if getattr(m.NQuake14Adapter, "_nq9_runner", False):
        A.NQuakeAdapter._nq9_runner = True
        return
    orig = m.NQuake14Adapter.launch

    def launch(self, seed, config=None):
        dr = str((config or {}).get("data_root") or "")
        if dr.startswith("/root/bugs-nquake/nq9/"):
            self.port = int(m.PORT_BLOCK[0])
            return A.NQuakeAdapter.launch(self, seed, config)
        return orig(self, seed, config)
    m.NQuake14Adapter.launch = launch
    m.NQuake14Adapter._nq9_runner = True
    A.NQuakeAdapter._nq9_runner = True
