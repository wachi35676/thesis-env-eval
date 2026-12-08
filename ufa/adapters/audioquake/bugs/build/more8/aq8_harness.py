"""aq8_harness.py: the AudioQuake bug harness of the AQ8 round (audioquake bug worker, 2026-12-08).

Launch path of bugs-work/aq_run.py (2026-12-03, path proven then by replays of recorded CORE episodes): adapter class from
plan_f.GAMES (adapters14.audioquake), lane by oq_trial.isolation values, env by UfaEnv14 behind human-like layer 1.1 and aim
helper 1.0, check_launch_config not called because it refuses data_dir, bugs_bits and ufa_bugs, which this harness sets (brief
section 10). A bug build is selected by data_dir (/root/ufa-R00305/bugs/b1208-<name>/data); the armed list goes to the adapter's own
bugs_bits/ufa_bugs path, which sends "set ufa_bugs <mask>" once, before the first map load (adapter.py launch()).

The symptom channel: bits 13..23 of the agent edict's flags, which the hook prints raw as self.flags (ufa_hook.c line 354) and
which no game code and no body reads (the engine and the QuakeC test only bits 1..4096; the canonical observation keeps only bit
512 as extra.move_state.on_ground). install_channel() makes the adapter copy (flags >> 13) into obs extra.ufa_chan, for the
recorder only. It is installed in every leg (armed, disarmed twin, clean), so the observations differ only in that key.
Two lanes inside the audioquake block (PORTS-LEDGER-CORE.md note of 2026-12-08): A 45180..45189 display 408, B 45190..45199
display 4081 (env UFA_AQ_LANE=B).
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

GAME = "audioquake"
LANE = ({"PORT_BLOCK": (45190, 45200), "XVFB_DISPLAY": 4081} if os.environ.get("UFA_AQ_LANE") == "B"
        else {"PORT_BLOCK": (45180, 45190), "XVFB_DISPLAY": 408})
FIXES = ["contract_1_4"]
LAUNCH_AIM = "1.0"
BUILD_ROOT = "/root/ufa-R00305/bugs/b1208-{}/data"
SPEC = Path(os.environ.get("AQ8_SPEC") or (Path(__file__).resolve().parents[2] / "ufa/adapters/audioquake/bugs/armed_set-2026-12-08.json"))
NOWIN = 0x08000000
CHAN_SHIFT = 13


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def install_channel() -> None:
    """Copy the raw flags bits 13..23 into obs extra.ufa_chan (None when the hook sends no self). Recorder only."""
    from ufa.adapters.audioquake import adapter as A
    if getattr(A.AudioQuakeAdapter, "_aq8_chan", False):
        return
    orig = A.AudioQuakeAdapter._to_canonical

    def _to_canonical(self, raw):
        obs = orig(self, raw)
        s = raw.get("self")
        obs["extra"]["ufa_chan"] = (int(s["flags"]) >> CHAN_SHIFT) if isinstance(s, dict) and "flags" in s else None
        return obs
    A.AudioQuakeAdapter._to_canonical = _to_canonical
    A.AudioQuakeAdapter._aq8_chan = True


def resolve_build(spec: str):
    name = spec.partition(":")[0]
    if name == "clean":
        return "clean", ""
    if name in ("hook", "patched", "probe"):
        return name, BUILD_ROOT.format(name)
    raise SystemExit(f"unknown build {spec!r}")


def bits_of_spec() -> dict:
    if not SPEC.exists():
        return {}
    return json.loads(SPEC.read_text(encoding="utf-8"))["launch"]["config"]["bugs_bits"]


def mask_for(armed, bits) -> int:
    m = 0
    for cid in armed:
        m |= 1 << int(bits[cid])
    return m


def apply_block(adapter) -> dict:
    from oq_trial import isolation
    isolation.VALUES[(GAME, "core")] = dict(LANE)
    return isolation.apply(GAME, "core", adapter)


def preflight(log) -> dict:
    from ufa.reflex.machine import memory
    GIB = 1024 ** 3
    t0 = time.time()
    while True:
        v, p = memory()
        if v is not None and p is not None and p >= 4 * GIB and v >= 10 * GIB:
            return {"free_virtual_gib": round(v / GIB, 2), "free_physical_gib": round(p / GIB, 2)}
        log(f"memory low: virtual {v} physical {p}; waiting 60 s")
        if time.time() - t0 > 3600:
            raise SystemExit("memory stayed low for one hour")
        time.sleep(60)


def linux_pid(env):
    inner = getattr(getattr(env, "layer", None), "inner", None)
    ents = []
    for attr in ("_procs",):
        pg = getattr(inner, attr, None)
        ents += [e for e in getattr(pg, "_entries", []) if e.get("linux_pid")
                 and "xvfb" not in " ".join(map(str, e.get("argv") or [])).lower()]
    return int(ents[-1]["linux_pid"]) if ents else None


def make_env(adapter, data_dir, armed, bits, launch_seed, unit_dir):
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    n, log = L.next_log_path(Path(unit_dir))
    cfg = {"adapter_fixes": list(FIXES), "max_steps": 0, P.LOG_KEY: str(log)}
    if data_dir:
        cfg["data_dir"] = data_dir
        cfg["bugs_bits"] = dict(bits)
        cfg["ufa_bugs"] = list(armed)
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": LAUNCH_AIM}, game=GAME,
                              aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    mask = mask_for(armed, bits) if data_dir else None
    rec = {"n": n, "game": GAME, "aim_helper": LAUNCH_AIM, "launch_seed": int(launch_seed), "server_log": str(log),
           "started": time.strftime("%Y-%m-%d %H:%M:%S"), "contract_env": "UfaEnv14", "data_dir": data_dir,
           "armed": list(armed), "mask_sent": mask}
    log.touch()
    env = UfaEnv14(layer, config=cfg, max_steps=0, launch_seed=int(launch_seed))
    e = L.E14Env(env, layer)
    try:
        e.reset(int(launch_seed))
    except BaseException as ex:
        rec["launch_error"] = repr(ex)[:400]
        L.close_launch(e, rec)
        raise
    inner = getattr(layer, "inner", None)
    if data_dir:
        # arming proof: ask the engine to print the guard cvar into the server log (one console frame, before the first episode's
        # map load, which reloads the progs and resets every QuakeC counter); read back by game_side_mask()
        inner._raw("C ufa_bugs")
    rec["mask_in_config"] = mask
    rec["contract"] = e.capabilities().get("contract")
    return e, rec
