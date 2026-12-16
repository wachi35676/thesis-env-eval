"""live_sb10.py: the Cube 2 Sauerbraten live set driver of round SB10 (cube_2_sauerbraten bug worker, 2026-12-10), a port of the
archive CORE run loop D:/wt/core-verify-arch/cube_2_sauerbraten/core_reflex/run.py main() (the path that recorded the CORE and the
verify-2026-12-01 streams of this game) and of the Cube driver D:/wt/bugs-cube/bugs-work/more9/live_cu9.py.

The frozen CORE bodies PLAY the game live, as that run.py plays an arm: same arm objects (coach and reflex_v3 from the archive
core_reflex.arms), PassHarness, play_episode, CoreMeter, RecordingEnv, the lane through oq_trial.isolation, the launch through
ufa.r1f.launch_f.make_env, 1000 steps. The archive of this game predates the supplementary random arm, so ``random`` is the
RandomArm of core_reflex/random_arm.py loaded by file path from the red_eclipse archive (sha256 8ac18af3..., the same file in 62
archives): a uniform random actor over the contract 1.4 actions (ufa.random_body_1_4), seeded from the episode seed. One launch per
body, the episodes of the body in order (the hook resets the map per episode), a crash relaunches and retries the episode (at most
3 attempts). Differences from that run.py, and nothing else:
  * the wait before a launch is the shared launch gate (D:/wt/core-reflex/core_reflex/launch_gate.py, loaded by path, as
    drivers/run_with_floor.py does for this archive), slot held until the game exits;
  * --build patched: the launch config adds the two bug keys the plan entry refuses, binary (the SB10 patched client) and ufa_bugs
    (the armed list, [] for the disarmed twin), with launch_f.check_launch_config narrowed for exactly those two keys holding exactly
    those values. --build clean: the plan's launch config unchanged (the CORE clean pin d5427d12).
  * the channel copy (install_channel): the raw observation key "sb" goes into obs extra.ufa_chan ([] when absent), every leg.
  * the lane: UFA_SB10_LANE=A (TCP 44900..44909, display 397) or B (TCP 44910..44919, display 3971), halves of the CORE lane.
  * arming proof: the game process's own environment (UFA_BUGS, UFA_PORT) read back from /proc at every launch.
Output per body: <out>/<body>/streams/<body>_g<g>_e<k>.a<n>.jsonl.gz, actions, core meter rows, episodes.jsonl and live.json.
Resumable (finished episodes are skipped).

usage: live_sb10.py --armed <ids|all|none> --bodies coach,reflex_v3,random --groups g1,.. --k 3 --launch-seed N --out <root>
                    [--build patched|clean] [--steps 1000]
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

GAME = "cube_2_sauerbraten"
DRIVER_VERSION = "live_sb10 (2026-12-10 r1)"
CLEAN_PIN = "d5427d12a5a5a8c6a9c73d2a6dbf0fa5cb5d77bb802b6ef22ded3b237592900c"
CLEAN_WIN = r"D:\fps-slr\adapters\work\N0306-S\bugs\rollout-2026-11-08\hook\bin\linux_64_client_ufa"
PATCHED_WSL = "/mnt/d/fps-slr/bugs-2026-12/cube_2_sauerbraten/sb10/patched/bin/linux_64_client_ufa"
PATCHED_WIN = r"D:\fps-slr\bugs-2026-12\cube_2_sauerbraten\sb10\patched\bin\linux_64_client_ufa"
RANDOM_ARM_FILE = r"D:\wt\core-verify-arch\red_eclipse\core_reflex\random_arm.py"
RANDOM_ARM_SHA = "8ac18af3422801df29bf954d88ae7ea8fe339b6d77e430a012b85a9223db69d2"
GATE_FILE = r"D:\wt\core-reflex\core_reflex\launch_gate.py"
LANES = {"A": {"PORT_BLOCK": (44900, 44910), "XVFB_DISPLAY": 397}, "B": {"PORT_BLOCK": (44910, 44920), "XVFB_DISPLAY": 3971}}
LANE_NAME = "B" if os.environ.get("UFA_SB10_LANE") == "B" else "A"
NOWIN = 0x08000000


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def load_by_path(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def install_channel() -> None:
    """Copy the raw "sb" list into obs extra.ufa_chan ([] when absent). Recorder only; every leg. Patched on the base class, whose
    _to_canonical the c14 subclass calls through super(); c14.post_obs only adds extra.move_state."""
    from ufa.adapters.cube_2_sauerbraten import adapter as A
    if getattr(A.SauerbratenAdapter, "_sb10_chan", False):
        return
    orig = A.SauerbratenAdapter._to_canonical

    def _to_canonical(self, raw):
        obs = orig(self, raw)
        sb = raw.get("sb") if isinstance(raw, dict) else None
        obs["extra"]["ufa_chan"] = [int(x) for x in sb] if isinstance(sb, list) else []
        return obs
    A.SauerbratenAdapter._to_canonical = _to_canonical
    A.SauerbratenAdapter._sb10_chan = True


def make_env_sb10(L, P, aim_version, launch_seed, unit_dir, adapter, added):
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
    patched = a.build == "patched"
    if a.build not in ("patched", "clean"):
        raise SystemExit(f"unknown build {a.build!r}")
    armed: list = []
    trk_sha = None
    if a.armed not in ("", "none"):
        from ufa.adapters.cube_2_sauerbraten.bugs import custom_2026_12_10 as C
        trk_sha = sha(C.__file__)
        armed = [cid for cid, *_r in C.SPEC] if a.armed == "all" else [x for x in a.armed.split(",") if x]
        for cid in armed:
            if cid not in C.NUM:
                raise SystemExit(f"unknown cause {cid}")
    if armed and not patched:
        raise SystemExit("nothing can be armed on the clean build")
    if patched:
        bin_sha = sha(PATCHED_WIN)
        added = {"binary": PATCHED_WSL, "ufa_bugs": list(armed)}
    else:
        bin_sha = sha(CLEAN_WIN)
        if bin_sha != CLEAN_PIN:
            raise SystemExit(f"the clean binary hashes {bin_sha}, not the CORE clean pin")
        added = {}
    if sha(RANDOM_ARM_FILE) != RANDOM_ARM_SHA:
        raise SystemExit("the random arm file changed")
    bodies = [b for b in a.bodies.split(",") if b]
    groups = [int(x) for x in a.groups.split(",") if x]
    root = Path(a.out)
    root.mkdir(parents=True, exist_ok=True)
    tmp = r"D:\tmp-corereflex-games"
    os.makedirs(tmp, exist_ok=True)
    os.environ["TMP"] = os.environ["TEMP"] = tmp

    gate = load_by_path("core_launch_gate", GATE_FILE)
    from core_reflex import games as G
    from core_reflex import arms as core_arms
    from core_reflex.run import _build_meter
    from core_reflex.config_games import ALL_CONFIGS_V3
    from oq_trial import trialrun, isolation
    from oq_trial.arms_base import PassHarness
    from ufa.r1f import plan_f as P
    from ufa.r1f import launch_f as L
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.episode_f import EpisodeCrashed, play_episode
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.registry import load_adapter_class
    rmod = load_by_path("sb10_random_arm", RANDOM_ARM_FILE)

    spec = G.GAMES[GAME]
    lane = dict(LANES[LANE_NAME])
    trialrun.LANE.clear()
    trialrun.LANE.update(lane)
    CoreMeter = _build_meter(ALL_CONFIGS_V3[GAME].units_per_m)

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

        def wait_gate(_log=log):
            g = gate.acquire(_log, game=GAME, tag=f"bugs cube_2_sauerbraten sb10 {a.tag} pid {os.getpid()}", limit_s=7200)
            return {"free_virtual_gib": g.get("free_virtual_gib"), "free_physical_gib": g.get("free_physical_gib"),
                    "gate_version": gate.GATE_VERSION}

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
        rec.update(driver=DRIVER_VERSION, driver_sha256=sha(__file__), tracker_sha256=trk_sha, body=body, armed=armed,
                   build=a.build, binary=(PATCHED_WSL if patched else CLEAN_WIN), binary_sha256=bin_sha,
                   launch_seed=a.launch_seed, steps=a.steps, tag=a.tag, lane=LANE_NAME, random_arm_sha256=RANDOM_ARM_SHA)
        if body == "random":
            arm = rmod.RandomArm(GAME)
        else:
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
            try:
                gate.release()
            except Exception:                                           # noqa: BLE001
                pass

        def fresh(_st=st, _arm=arm, _out=out, _rec=rec):
            close()
            mem = wait_gate()
            adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
            isolation.VALUES[(GAME, "core")] = dict(lane)
            res = isolation.apply(GAME, "core", adapter)
            t0 = time.time()
            env, lrec = make_env_sb10(L, P, _arm.aim_version, a.launch_seed, _out, adapter, added)
            _st.update(env=env, lrec=lrec)
            pid = trialrun.linux_pid(env)
            _st["ident"] = identity(pid) if pid else None
            got = wsl(f"tr '\\0' '\\n' < /proc/{pid}/environ | grep -E '^UFA_(BUGS|PORT)=' || true") if pid else "no pid"
            exe = wsl(f"sha256sum $(readlink /proc/{pid}/exe) | cut -c1-64") if pid else "no pid"
            _arm.bind(env, env.capabilities())
            _rec["launches"].append({"n": lrec["n"], "at": time.strftime("%F %T"), "memory": mem, "adapter_resources": res,
                                     "launch_s": round(time.time() - t0, 1), "linux_pid_identity": _st["ident"],
                                     "game_env": got, "exe_sha256": exe, "contract": lrec.get("contract"),
                                     "server_log": lrec.get("server_log")})
            save()
            log(f"launch {lrec['n']}: {res}; game env {got!r}; exe {exe[:12]}")
            m = CoreMeter(RecordingEnv(env))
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
                        r = play_episode(st["meter"], arm, PassHarness(arm), GAME, f"sb10:{body}", g, k, seed, a.steps, sp, apth,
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
