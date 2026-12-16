"""lq_harness.py: the LibreQuake bug harness interface the live set driver needs (port of the ex_astris worker's ex_run interface,
D:/wt/bugs-ex_astris/bugs-work/harness/ex_run.py, as LIVE-SET-TEST-2026-12-07.md describes). The launch is the one of
bugs-work/lq_run7.py (path proven by the strip hash, the disarmed replays and the replay identity of recorded CORE episodes):
lane 45400..45420 display 419, UfaEnv14 behind human-like layer 1.1 and aim helper 1.0, data_dir and game ufabugs for a bug build,
and the guard mask sent as engine cvars scratch1..scratch4 after the launch reset and before the first episode map load."""
from __future__ import annotations
import hashlib, json, subprocess, sys, time
from pathlib import Path

GAME = "librequake"
import os
# two lanes inside the librequake block of PORTS-LEDGER-CORE.md (45400..45419, display 419), repair round of 2026-12-08:
# lane A 45400..45409 display 419, lane B 45410..45419 display 4191 (env UFA_LQ_LANE=B)
LANE = ({"PORT_BLOCK": (45410, 45420), "XVFB_DISPLAY": 4191} if os.environ.get("UFA_LQ_LANE") == "B"
        else {"PORT_BLOCK": (45400, 45410), "XVFB_DISPLAY": 419})
FIXES = ["contract_1_4"]
LAUNCH_AIM = "1.0"
BUILD_ROOT = "/root/ufa-R00045/bugs/b1208-{}/data"   # repair round builds (2026-12-08)
SPEC = Path(__file__).resolve().parents[2] / "ufa/adapters/librequake/bugs/armed_set-2026-12-08.json"
NOWIN = 0x08000000


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def resolve_build(spec: str):
    name = spec.partition(":")[0]
    if name in ("hook", "patched"):
        return name, BUILD_ROOT.format(name)
    if name == "clean":
        return "clean", ""
    raise SystemExit(f"unknown build {spec!r}")


def apply_block(adapter, block: str) -> dict:
    from oq_trial import isolation
    isolation.VALUES[(GAME, "core")] = dict(LANE)
    return isolation.apply(GAME, "core", adapter)


def preflight(block: str, log) -> dict:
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
    for attr in ("_procs", "_game", "_server"):
        pg = getattr(inner, attr, None)
        ents += [e for e in getattr(pg, "_entries", []) if e.get("linux_pid")
                 and "xvfb" not in " ".join(map(str, e.get("argv") or [])).lower()]
    return int(ents[-1]["linux_pid"]) if ents else None


def masks_for(armed):
    bits = json.loads(SPEC.read_text(encoding="utf-8"))["launch"]["config"]["bugs_bits"]
    m = [0, 0, 0, 0]
    for cid in armed:
        g = int(bits[cid]); m[g // 24] |= 1 << (g % 24)
    return m


def make_env_poc(adapter, block, progs_dir, armed, launch_seed, unit_dir, aids=None):
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    n, log = L.next_log_path(Path(unit_dir))
    cfg = {"adapter_fixes": list(FIXES), "max_steps": 0, P.LOG_KEY: str(log)}
    if progs_dir:
        cfg["data_dir"] = progs_dir; cfg["game"] = "ufabugs"
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": LAUNCH_AIM}, game=GAME,
                              aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    masks = masks_for(armed)
    rec = {"n": n, "game": GAME, "aim_helper": LAUNCH_AIM, "launch_seed": int(launch_seed), "server_log": str(log),
           "started": time.strftime("%Y-%m-%d %H:%M:%S"), "contract_env": "UfaEnv14", "config": cfg, "masks": masks}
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
    for j, m in enumerate(masks):
        inner._raw(f"C scratch{j + 1} {m}")
    rec["contract"] = e.capabilities().get("contract")
    rec["adapter_progs_sha256"] = getattr(inner, "progs_sha256", None)
    return e, rec


def cmdline_of(ident) -> dict:
    if not ident:
        return {}
    pid = ident.get("pid") if isinstance(ident, dict) else None
    return {"cmdline": wsl(f"tr '\0' ' ' < /proc/{pid}/cmdline 2>/dev/null")} if pid else {}
