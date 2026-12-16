"""live_dq8.py: the DQ8 live driver (Dungeon of Quake, more-bugs task, 2026-12-08). A port of the LibreQuake live set driver
(D:/wt/bugs-librequake/bugs-work/repair/live_lq_r1.py, commit 260d248c0) onto this game's proven harness bugs-work/harness/dq_run.py.

The frozen CORE bodies (coach, reflex_v3, random, imported unchanged from D:/wt/core-verify-arch/dungeon_of_quake) PLAY a build with a
list of causes armed, exactly as core_reflex/run.py plays an arm: the same arm objects, PassHarness, play_episode, RestartEnv
(this game restarts on death), CoreMeter and RecordingEnv, 1000 steps. Only the launch differs, as in dq_run.py (disclosed there):
the served build (game_dir under /root/ufa-R00105/b1208 on the WSL root filesystem), the private Wine prefix,
the armed list as ufa_bugs, the lane 45590..45600 on display 428, a close() that kills only the private prefix, the launch gate.

One launch per body, the body's episodes in order; a crash relaunches and retries the episode (at most 3 attempts). Output per body:
<out>/<body>/streams/<body>_g<g>_e<k>.a<attempt>.jsonl.gz, actions, core rows, episodes.jsonl, live.json (launch records with the
UFA_BUGS value read from the running game process's own environment, the DLL sha256 on disk). Resumable.

usage: live_dq8.py --build hook_only|patched --armed <ids|none> --bodies coach,reflex_v3,random --groups g1,g2 --k 3
                   --launch-seed N --out <root> [--steps 1000] [--tag t]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "harness"))
import dq_run  # noqa: E402

GAME = "dungeon_of_quake"
DRIVER_VERSION = "live_dq8 (2026-12-08)"
B1208 = "/root/ufa-R00105/b1208"          # WSL root filesystem (the game does not start from /mnt/d, build script note)
GROUPS_OK = (503700, 503769)                 # the DQ8 extension block (ledger 2026-12-08); nothing else is accepted


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", required=True, choices=("hook_only", "patched"))
    ap.add_argument("--armed", required=True)
    ap.add_argument("--bodies", default="coach,reflex_v3,random")
    ap.add_argument("--groups", required=True)
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--launch-seed", type=int, required=True)
    ap.add_argument("--steps", type=int, default=1000)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="live")
    a = ap.parse_args(argv)

    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES":
            del os.environ[k]
    armed = [] if a.armed in ("", "none") else [x for x in a.armed.split(",") if x]
    if armed and a.build != "patched":
        raise SystemExit("causes can be armed only on the patched build")
    bodies = [b for b in a.bodies.split(",") if b]
    groups = [int(x) for x in a.groups.split(",") if x]
    for g in groups + [a.launch_seed // 10]:
        if not GROUPS_OK[0] <= g <= GROUPS_OK[1]:
            raise SystemExit(f"group {g} is outside the DQ8 block {GROUPS_OK}")
    plan = [(b, g, k) for b in bodies for g in groups for k in range(a.k)]
    dq_run.BUILD_ROOT = B1208                # make_env_dq serves f"{BUILD_ROOT}/{build}/game"; the prefix stays the private one
    root = Path(a.out)
    root.mkdir(parents=True, exist_ok=True)

    from core_reflex import games as G
    from core_reflex import arms as core_arms
    from core_reflex.restart import RestartEnv, config_from_spec
    from core_reflex.run import _build_meter
    from core_reflex.config_games import ALL_CONFIGS_V3
    from oq_trial.arms_base import PassHarness
    from ufa.r1f import plan_f as P
    from ufa.r1f import launch_f as L
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.episode_f import EpisodeCrashed, play_episode
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.registry import load_adapter_class

    G.register_plan(GAME)
    rcfg = config_from_spec(G.GAMES[GAME])
    CoreMeter = _build_meter(ALL_CONFIGS_V3[GAME].units_per_m, float(getattr(ALL_CONFIGS_V3[GAME], "vel_scale", 1.0)),
                             log_look=hasattr(ALL_CONFIGS_V3[GAME], "own_ff_gain_yaw"))
    gdir = f"{B1208}/{a.build}/game"
    binsha = {f: (dq_run.wsl(f"sha256sum {gdir}/{f}").split() or [None])[0] for f in ("UFAHK.dll", "dq_ufa.exe")}
    gate = dq_run.load_gate()

    rc = 0
    for body in bodies:
        todo_b = [(g, k) for b, g, k in plan if b == body]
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
        todo = [(g, k) for g, k in todo_b if (g, k) not in done]
        log(f"{DRIVER_VERSION} body {body} armed {armed} build {a.build} launch seed {a.launch_seed}: {len(done)} done, {len(todo)} to do")
        if not todo:
            continue
        recf = out / "live.json"
        rec = json.loads(recf.read_text(encoding="utf-8")) if recf.exists() else {"launches": [], "relaunches": 0}
        rec.update(driver=DRIVER_VERSION, driver_sha256=sha(__file__), dq_run_sha256=sha(dq_run.__file__), body=body,
                   armed=armed, build=a.build, game_dir=gdir, binary_sha256=binsha, launch_seed=a.launch_seed,
                   steps=a.steps, restart=str(rcfg), tag=a.tag)
        arm = core_arms.make_arm(body, a.launch_seed, GAME)
        arm.launch_seed = a.launch_seed
        rec["arm_class"] = type(arm).__name__
        rec["aim_version"] = getattr(arm, "aim_version", None)
        st = {"env": None, "lrec": None, "ident": None, "meter": None}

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
            if _st["ident"]:
                try:
                    kill_checked(_st["ident"])
                except Exception:                                       # noqa: BLE001
                    pass
                _st["ident"] = None

        def save(_rec=rec, _f=recf):
            _f.write_text(json.dumps(_rec, indent=1, default=str), encoding="utf-8")

        def fresh(_st=st, _arm=arm, _out=out, _rec=rec):
            close()
            adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
            dq_run.private_close(adapter)
            iso = dq_run.apply_lane(adapter)
            slot = gate.acquire(log, game=GAME, tag=f"bugs dungeon_of_quake {a.tag} pid {os.getpid()}", limit_s=6 * 3600)
            pre = dq_run.preflight(log)
            t0 = time.time()
            env, lrec = dq_run.make_env_dq(adapter, a.build, armed, a.launch_seed, _out)
            pid = dq_run.linux_pid(env)
            _st.update(env=env, lrec=lrec, ident=identity(pid) if pid else None)
            penv = dq_run.wsl(f"tr '\\0' '\\n' < /proc/{pid}/environ | grep '^UFA_BUGS=' || echo UFA_BUGS_ABSENT") if pid else None
            _arm.bind(env, env.capabilities())
            _rec["launches"].append({"at": time.strftime("%F %T"), "isolation": iso, "preflight": pre,
                                     "gate": {"version": gate.GATE_VERSION, "others": slot.get("others")},
                                     "launch_s": round(time.time() - t0, 1), "linux_pid_identity": _st["ident"],
                                     "ufa_bugs_in_process_env": penv, "game_dir": lrec.get("config", {}).get("game_dir"),
                                     "ufa_bugs_config": lrec.get("config", {}).get("ufa_bugs"),
                                     "contract": lrec.get("contract"), "server_log": lrec.get("server_log")})
            save()
            log(f"launched pid {pid} UFA_BUGS in process: {(penv or '')[:200]}")
            m = CoreMeter(RecordingEnv(RestartEnv(env, rcfg) if rcfg is not None else env))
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
                        r = play_episode(st["meter"], arm, PassHarness(arm), GAME, f"dq8:{a.tag}:{body}", g, k, seed, a.steps, sp, apth,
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
                    r.update(arm=body, armed=armed, attempt=attempt, build=a.build, stream_file=str(sp))
                    st["meter"].flush(out / "core" / f"{body}_g{g}_e{k}.jsonl.gz")
                    with open(jl, "a", encoding="utf-8") as f:
                        f.write(json.dumps(r, default=str) + "\n")
                    log(f"g{g} e{k}: kills {r.get('kills')} deaths {r.get('deaths')} restarts {r.get('restarts')} wall {r.get('wall_s')}s")
                    break
                else:
                    log(f"g{g} e{k}: gave up after 3 attempts")
                    rc = 2
        finally:
            close()
            rec["ended"] = time.strftime("%F %T")
            rec["leftover"] = dq_run.game_processes()
            save()
    (root / "live.finished").write_text(f"rc={rc} {time.strftime('%F %T')}\n", encoding="utf-8")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
