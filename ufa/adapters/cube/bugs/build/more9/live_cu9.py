"""live_cu9.py: the Cube live set driver of round CU9 (cube bug worker, 2026-12-09), a port of the archive CORE run loop
D:/wt/core-verify-arch/cube/core_reflex/run.py main() (the path that recorded the spent Cube streams) and of the nQuake driver
D:/wt/bugs-nquake/bugs-work/more9/live_nq9.py.

The frozen CORE bodies (coach, reflex_v3 and random, imported unchanged from the archive) PLAY the game live, exactly as that run.py
plays an arm: same arm objects, PassHarness, play_episode, CoreMeter, RecordingEnv, the lane through oq_trial.isolation, the launch
through ufa.r1f.launch_f.make_env, the launch gate slot through core_reflex.run.wait_memory_floor, 1000 steps, restart off. One launch
per body, the episodes of the body in order (the hook resets the map per episode), a crash relaunches and retries the episode (at most
3 attempts). Differences, and nothing else:
  * --build patched: the launch config adds the two bug keys the plan entry refuses, binary (the CU9 patched client) and ufa_bugs (the
    armed list, [] for the disarmed twin), with launch_f.check_launch_config narrowed for exactly those two keys holding exactly
    those values (the shape of core_reflex/run.py make_env_armed of the main tree). --build clean: the plan's launch config unchanged
    (the CORE clean pin 12773417, D:/fps-slr/adapters/work/R61859/cube/bin_unix/cube_client_ufa).
  * the channel copy (install_channel): the raw observation key "uc" goes into obs extra.ufa_chan ([] when absent), every leg.
  * the lane: UFA_CU9_LANE=A (TCP 45060..45069, display 402) or B (TCP 45070..45079, display 4021), halves of the CORE cube lane.
  * arming proof: the game process's own environment (UFA_BUGS, UFA_PORT) read back from /proc at every launch.
Output per body: <out>/<body>/streams/<body>_g<g>_e<k>.a<n>.jsonl.gz, actions, core meter rows, episodes.jsonl and live.json. Resumable.

usage: live_cu9.py --armed <ids|all|none> --bodies coach,reflex_v3,random --groups g1,.. --k 3 --launch-seed N --out <root>
                   [--build patched|clean] [--steps 1000]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

GAME = "cube"
DRIVER_VERSION = "live_cu9 (2026-12-09 r1)"
CLEAN_PIN = "127734175100028f5657231ba9d95680052dea1b685a99f38830966fcbc41ffe"
CLEAN_WIN = r"D:\fps-slr\adapters\work\R61859\cube\bin_unix\cube_client_ufa"
PATCHED_WSL = "/mnt/d/fps-slr/bugs-2026-12/cube/cu9/patched/bin/cube_client_ufa"
PATCHED_WIN = r"D:\fps-slr\bugs-2026-12\cube\cu9\patched\bin\cube_client_ufa"
LANES = {"A": {"PORT_BLOCK": (45060, 45070), "XVFB_DISPLAY": 402}, "B": {"PORT_BLOCK": (45070, 45080), "XVFB_DISPLAY": 4021}}
LANE_NAME = "B" if os.environ.get("UFA_CU9_LANE") == "B" else "A"
NOWIN = 0x08000000


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def install_channel() -> None:
    """Copy the raw "uc" list into obs extra.ufa_chan ([] when absent). Recorder only; every leg."""
    from ufa.adapters.cube import adapter as A
    if getattr(A.CubeAdapter, "_cu9_chan", False):
        return
    orig = A.CubeAdapter._to_canonical

    def _to_canonical(self, raw):
        obs = orig(self, raw)
        uc = raw.get("uc") if isinstance(raw, dict) else None
        obs["extra"]["ufa_chan"] = [int(x) for x in uc] if isinstance(uc, list) else []
        return obs
    A.CubeAdapter._to_canonical = _to_canonical
    A.CubeAdapter._cu9_chan = True


def make_env_cu9(L, P, aim_version, launch_seed, unit_dir, adapter, added):
    """launch_f.make_env with the plan's launch config plus ``added`` (binary and ufa_bugs, or nothing); check_launch_config is run,
    for this call only, on the config with exactly those keys (holding exactly those values) taken out; every other lock stays."""
    pc = {**dict(P.GAMES[GAME]["launch_config"]), **added}
    if not added:
        return L.make_env(GAME, aim_version, launch_seed, unit_dir, adapter=adapter)
    orig = L.check_launch_config

    def narrow(g, config, plan_config, unit_dir_):
        for k, v in added.items():
            if config.get(k) != v or plan_config.get(k) != v:
                raise L.LaunchRefused(f"{g}: armed launch config key {k} is {config.get(k)!r}, the checked value is {v!r}")
        return orig(g, {k: v for k, v in config.items() if k not in added},
                    {k: v for k, v in plan_config.items() if k not in added}, unit_dir_)
    L.check_launch_config = narrow
    try:
        return L.make_env(GAME, aim_version, launch_seed, unit_dir, adapter=adapter, plan_config=pc)
    finally:
        L.check_launch_config = orig


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--armed", required=True)
    ap.add_argument("--bodies", default="coach,reflex_v3,random")
    ap.add_argument("--groups", required=True)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--launch-seed", type=int, required=True)
    ap.add_argument("--steps", type=int, default=1000)
    ap.add_argument("--build", default="patched")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="live")
    a = ap.parse_args(argv)

    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES":
            del os.environ[k]
    install_channel()
    from ufa.adapters.cube.bugs import custom_2026_12_09 as C
    patched = a.build == "patched"
    if a.build not in ("patched", "clean"):
        raise SystemExit(f"unknown build {a.build!r}")
    armed = [] if a.armed in ("", "none") else ([cid for cid, *_r in C.FINAL] if a.armed == "all" else
                                                 [x for x in a.armed.split(",") if x])
    if armed and not patched:
        raise SystemExit("nothing can be armed on the clean build")
    for cid in armed:
        if cid not in C.NUM:
            raise SystemExit(f"unknown cause {cid}")
    if patched:
        bin_sha = sha(PATCHED_WIN)
        added = {"binary": PATCHED_WSL, "ufa_bugs": list(armed)}
    else:
        bin_sha = sha(CLEAN_WIN)
        if bin_sha != CLEAN_PIN:
            raise SystemExit(f"the clean binary hashes {bin_sha}, not the CORE clean pin")
        added = {}
    bodies = [b for b in a.bodies.split(",") if b]
    groups = [int(x) for x in a.groups.split(",") if x]
    root = Path(a.out)
    root.mkdir(parents=True, exist_ok=True)
    tmp = r"D:\tmp-corereflex-games"
    os.makedirs(tmp, exist_ok=True)
    os.environ["TMP"] = os.environ["TEMP"] = tmp

    from core_reflex import games as G
    from core_reflex import arms as core_arms
    from core_reflex.run import _build_meter, wait_memory_floor
    from core_reflex.restart import RestartEnv, config_from_spec
    from core_reflex.config_games import ALL_CONFIGS_V3
    from oq_trial import trialrun, isolation
    from oq_trial.arms_base import PassHarness
    from ufa.r1f import plan_f as P
    from ufa.r1f import launch_f as L
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.episode_f import EpisodeCrashed, play_episode
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.registry import load_adapter_class

    G.register_plan(GAME)
    spec = G.GAMES[GAME]
    rcfg = config_from_spec(spec)
    lane = dict(LANES[LANE_NAME])
    trialrun.LANE.clear()
    trialrun.LANE.update(lane)
    CoreMeter = _build_meter(ALL_CONFIGS_V3[GAME].units_per_m, float(getattr(ALL_CONFIGS_V3[GAME], "vel_scale", 1.0)))

    rc = 0
    for body in bodies:
        out = root / body
        out.mkdir(parents=True, exist_ok=True)
        logf = open(out / "run.log", "a", encoding="utf-8")

        def log(m, _f=logf):
            s = time.strftime("%H:%M:%S ") + m
            print(s, flush=True)
            _f.write(s + "\n")
            _f.flush()

        jl = out / "episodes.jsonl"
        done = set()
        if jl.exists():
            for ln in jl.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    r = json.loads(ln)
                    done.add((r["group"], r["episode"]))
        todo = [(g, k) for g in groups for k in range(a.k) if (g, k) not in done]
        log(f"{DRIVER_VERSION} body {body} armed {len(armed)} build {a.build} lane {LANE_NAME} {lane} launch seed "
            f"{a.launch_seed}: {len(done)} done, {len(todo)} to do")
        if not todo:
            continue
        recf = out / "live.json"
        rec = json.loads(recf.read_text(encoding="utf-8")) if recf.exists() else {"launches": [], "relaunches": 0}
        rec.update(driver=DRIVER_VERSION, driver_sha256=sha(__file__), tracker_sha256=sha(C.__file__), body=body, armed=armed,
                   build=a.build, binary=(PATCHED_WSL if patched else CLEAN_WIN), binary_sha256=bin_sha,
                   launch_seed=a.launch_seed, steps=a.steps, restart=str(rcfg), tag=a.tag, lane=LANE_NAME)
        arm = core_arms.make_arm(body, a.launch_seed, GAME)
        arm.launch_seed = a.launch_seed
        rec["arm_class"] = type(arm).__name__
        st = {"env": None, "lrec": None, "ident": None, "meter": None}

        def save(_rec=rec, _f=recf):
            _f.write_text(json.dumps(_rec, indent=1, default=str), encoding="utf-8")

        def kill_own(_st=st):
            if _st["ident"]:
                kill_checked(_st["ident"])

        def close(_st=st):
            if _st["env"] is not None:
                try:
                    L.close_launch(_st["env"], _st["lrec"])
                except Exception as e:                                  # noqa: BLE001
                    log(f"close error {e!r}")
                _st["env"] = None

        def fresh(_st=st, _arm=arm, _out=out, _rec=rec):
            close()
            mem = wait_memory_floor(log, game=GAME)
            adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
            isolation.VALUES[(GAME, "core")] = dict(lane)
            res = isolation.apply(GAME, "core", adapter)
            t0 = time.time()
            env, lrec = make_env_cu9(L, P, _arm.aim_version, a.launch_seed, _out, adapter, added)
            _st.update(env=env, lrec=lrec)
            pid = trialrun.linux_pid(env)
            _st["ident"] = identity(pid) if pid else None
            got = wsl(f"tr '\\0' '\\n' < /proc/{pid}/environ | grep -E '^UFA_(BUGS|PORT)=' || true") if pid else "no pid"
            _arm.bind(env, env.capabilities())
            _rec["launches"].append({"n": lrec["n"], "at": time.strftime("%F %T"), "memory": mem, "adapter_resources": res,
                                     "launch_s": round(time.time() - t0, 1), "linux_pid_identity": _st["ident"],
                                     "game_env": got, "contract": lrec.get("contract"), "server_log": lrec.get("server_log")})
            save()
            log(f"launch {lrec['n']}: {res}; game env {got!r}")
            m = CoreMeter(RecordingEnv(env if rcfg is None else RestartEnv(env, rcfg)))
            m.arm = _arm
            _st["meter"] = m

        try:
            for g, k in todo:
                seed = P.episode_seed(g, k)
                for attempt in range(3):
                    if st["env"] is None:
                        fresh()
                    sp = out / "streams" / f"{body}_g{g}_e{k}.a{attempt}.jsonl.gz"
                    apth = out / "actions" / f"{body}_g{g}_e{k}.a{attempt}.jsonl"
                    try:
                        r = play_episode(st["meter"], arm, PassHarness(arm), GAME, f"cu9:{body}", g, k, seed, a.steps, sp, apth,
                                         "exploration", kill_own_game=kill_own,
                                         meta_extra={"launch_seed": a.launch_seed, "attempt": attempt, "ufa_bugs": armed,
                                                     "build": a.build, "driver": DRIVER_VERSION})
                    except EpisodeCrashed as e:
                        log(f"g{g} e{k} attempt {attempt} crashed: {e}")
                        kill_own()
                        close()
                        rec["relaunches"] += 1
                        save()
                        continue
                    r.update(st["meter"].extra())
                    r.update(arm=body, armed_n=len(armed), attempt=attempt, build=a.build, stream_file=str(sp),
                             game_env=(rec["launches"][-1].get("game_env") if rec["launches"] else None))
                    st["meter"].flush(out / "core" / f"{body}_g{g}_e{k}.jsonl.gz")
                    with open(jl, "a", encoding="utf-8") as f:
                        f.write(json.dumps(r, default=str) + "\n")
                    log(f"g{g} e{k}: kills {r.get('kills')} deaths {r.get('deaths')} wall {r.get('wall_s')}s")
                    break
                else:
                    log(f"g{g} e{k}: gave up after 3 attempts")
                    rc = 2
        finally:
            close()
            rec["ended"] = time.strftime("%F %T")
            if st["ident"]:
                rec["leftover"] = str(kill_checked(st["ident"]))
            save()
    (root / f"live.finished.{'-'.join(bodies)}").write_text(f"rc={rc} {time.strftime('%F %T')}\n", encoding="utf-8")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
