"""live_xo.py: closed loop (live) driver for xo_beta, more-bugs round 2026-12-08.

Port of the Survive The Night driver (D:/wt/bugs-survive_the_night/bugs-work/live/live_stn_v9.py, itself a port of the Ex Astris
driver, see D:/wt/core-reflex/LIVE-SET-TEST-2026-12-07.md). The frozen CORE bodies (coach, reflex_v3, random, imported unchanged
from D:/wt/core-verify-arch/xo_beta) or a play script (bugs-work/more/scripts_xo.py) PLAY a named build live, exactly as
core_reflex/run.py plays an arm (same arm objects, PassHarness, play_episode, RestartEnv with the game's restart config, CoreMeter,
RecordingEnv, 1000 steps). Differences, the same ones the 2026-12-03 harness made and proved: the env is made as
ufa.r1f.launch_f.make_env makes it, minus check_launch_config, with game_root (the served build) and ufa_bugs (the armed list) in
the launch config, never bug_obs, on the bug lane, through the shared launch gate. Nothing frozen is edited.

usage: live_xo.py --armed <ids|none> --bodies coach,reflex_v3,random,script:looter_v1 --groups g1,.. --k 3 --launch-seed N
                  --build hook|patched --out <root> [--episodes body:g:k,...] [--steps 1000] [--lane A|B]
"""
from __future__ import annotations

import argparse, hashlib, importlib.util as iu, json, os, sys, time
from pathlib import Path

GAME = "xo_beta"
DRIVER_VERSION = "live_xo_v2 (2026-12-08)"  # v2 08:02: script DELEGATE support (script_arm); 08:05: launch_lock; v1 had neither
LANES = {"A": {"PORT_BLOCK": (46290, 46300)}, "B": {"PORT_BLOCK": (46280, 46290)}}
BUILDS = {"hook": "D:/fps-slr/bugs-2026-12/xo_beta/build/hook_only",
          "patched": "D:/fps-slr/bugs-2026-12/xo_beta/more/build/patched"}
GATE = Path(r"D:\wt\core-reflex\core_reflex\launch_gate.py")
HERE = Path(__file__).resolve().parent


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


LOCK = Path(r"D:\fps-slr\bugs-2026-12\xo_beta\tmp\launch.lock")


def _pid_alive(pid: int) -> bool:
    import ctypes
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(h)
    return bool(ok) and code.value == 259                                # STILL_ACTIVE


class launch_lock:
    """One launch of mine at a time (live_xo_v2, 08:05): every xo_beta launch rebuilds the adapter's shared working copy
    (apply_hook.apply, D:/fps-slr/adapters/work/R64399/game) whatever game_root says, so two launches that pass the gate in
    the same second race on it (probe3a and probe3b, 08:03, both failed before any episode)."""

    def __enter__(self):
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                fd = os.open(str(LOCK), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode()); os.close(fd)
                return self
            except FileExistsError:
                try:
                    holder = int(LOCK.read_text().strip() or 0)
                except (OSError, ValueError):
                    holder = 0
                if holder and not _pid_alive(holder):
                    LOCK.unlink(missing_ok=True)
                    continue
                time.sleep(2)

    def __exit__(self, *exc):
        LOCK.unlink(missing_ok=True)
        return False


def make_env_bugs(L, P, adapter, aim_version, launch_seed, unit_dir, game_root, armed):
    """launch_f.make_env with game_root and ufa_bugs added to the launch config (which check_launch_config would refuse)."""
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.reflex import aim_v2
    why = L.env_problem()
    if why:
        raise L.LaunchRefused(why)
    n, log = L.next_log_path(unit_dir)
    cfg = {**dict(P.GAMES[GAME]["launch_config"]), P.LOG_KEY: str(log), "game_root": game_root}
    if armed:
        cfg["ufa_bugs"] = list(armed)
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": aim_version}, game=GAME,
                              aim_seed=launch_seed, strict=True)
    assert type(layer) is LAYERS[P.LAYER_VERSION]
    rec = {"n": n, "game": GAME, "aim_helper": aim_version, "launch_seed": int(launch_seed), "server_log": str(log),
           "started": time.strftime("%F %T"), "contract_env": "UfaEnv14", "config": {k: v for k, v in cfg.items()}}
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
    assert caps.get("contract") == P.CONTRACT and caps["humanlike_layer"]["active"], caps.get("contract")
    assert aim_v2.aim_version_of(layer) == aim_version
    rec["contract"] = caps.get("contract")
    return e, rec


def script_arm(name: str, launch_seed: int = 0):
    """A play script as an arm. A script class with DELEGATE = <body> also gets that frozen body (built by core_arms.make_arm
    exactly as for a normal run), steps it on every observation and receives its action as a second argument; the script then
    decides per step which action to send (live_xo_v2, 2026-12-08)."""
    from oq_trial.arms_base import TrialArm
    sp = iu.spec_from_file_location("scripts_xo", HERE / "scripts_xo.py")
    mod = iu.module_from_spec(sp); sp.loader.exec_module(mod)
    cls = mod.SCRIPTS[name]
    deleg = getattr(cls, "DELEGATE", None)
    if deleg:
        from core_reflex import arms as core_arms
        dele = core_arms.make_arm(deleg, launch_seed, GAME)
        dele.launch_seed = launch_seed
    else:
        dele = None

    class ScriptArm(TrialArm):
        aim_version = "1.0" if dele is None else dele.aim_version

        def __init__(self):
            super().__init__()
            self.name = f"script_{name}"
            self.pol = None
            self.counters = {"steps": 0}

        def bind(self, env, caps):
            self.env = env
            self.pol = cls(caps, 0)
            self.counters = {"steps": 0}
            if dele is not None:
                dele.bind(env, caps)

        def reset(self, seed):
            self.pol.reset(int(seed))
            self.info = {}
            if dele is not None:
                dele.reset(seed)

        def dead_step(self):
            if dele is not None:
                dele.dead_step()

        def step(self, obs):
            self.counters["steps"] += 1
            self.info = {"owner": self.name}
            if dele is None:
                return self.pol(obs)
            return self.pol(obs, dele.step(obs))
    return ScriptArm(), sha(HERE / "scripts_xo.py")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--armed", required=True)
    ap.add_argument("--bodies", default="coach,reflex_v3")
    ap.add_argument("--groups", default="")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--episodes", default="")
    ap.add_argument("--launch-seed", type=int, required=True)
    ap.add_argument("--steps", type=int, default=1000)
    ap.add_argument("--build", default="patched", choices=sorted(BUILDS))
    ap.add_argument("--lane", default="A", choices=sorted(LANES))
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="live")
    a = ap.parse_args(argv)
    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES":
            del os.environ[k]
    tmp = r"D:\fps-slr\bugs-2026-12\xo_beta\tmp"
    os.makedirs(tmp, exist_ok=True)
    os.environ["TMP"] = os.environ["TEMP"] = tmp
    armed = [] if a.armed in ("", "none") else [x for x in a.armed.split(",") if x]
    if armed and a.build == "hook":
        raise SystemExit("nothing may be armed on the hook-only build")
    bodies = [b for b in a.bodies.split(",") if b]
    if a.episodes:
        plan = [(b, int(g), int(k)) for b, g, k in (x.rsplit(":", 2) for x in a.episodes.split(",") if x)]
        bodies = list(dict.fromkeys(b for b, _, _ in plan))
    else:
        groups = [int(x) for x in a.groups.split(",") if x]
        plan = [(b, g, k) for b in bodies for g in groups for k in range(a.k)]
    root = Path(a.out); root.mkdir(parents=True, exist_ok=True)
    LANE = LANES[a.lane]

    from core_reflex import games as G
    from core_reflex import arms as core_arms
    from core_reflex.restart import RestartEnv, config_from_spec
    from core_reflex.run import _build_meter
    from core_reflex.config_games import ALL_CONFIGS_V3
    from oq_trial.arms_base import PassHarness
    from oq_trial import isolation
    from oq_trial.gamerun import host_pids
    from ufa.r1f import plan_f as P
    from ufa.r1f import launch_f as L
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.episode_f import EpisodeCrashed, play_episode
    from ufa.registry import load_adapter_class

    G.register_plan(GAME)
    spec = G.GAMES[GAME]
    rcfg = config_from_spec(spec)
    cfgv3 = ALL_CONFIGS_V3[GAME]
    CoreMeter = _build_meter(cfgv3.units_per_m, float(getattr(cfgv3, "vel_scale", 1.0)), log_look=hasattr(cfgv3, "own_ff_gain_yaw"))
    sp_ = iu.spec_from_file_location("core_launch_gate", GATE)
    gate = iu.module_from_spec(sp_); sp_.loader.exec_module(gate)
    work = BUILDS[a.build]

    rc = 0
    for body in bodies:
        todo_b = [(g, k) for b, g, k in plan if b == body]
        if not todo_b:
            continue
        bname = body.replace(":", "_")
        out = root / bname; out.mkdir(parents=True, exist_ok=True)
        logf = open(out / "run.log", "a", encoding="utf-8")

        def log(m, _f=logf):
            s = time.strftime("%H:%M:%S ") + m
            print(s, flush=True); _f.write(s + "\n"); _f.flush()

        jl = out / "episodes.jsonl"
        done = set()
        if jl.exists():
            for ln in jl.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    r = json.loads(ln); done.add((r["group"], r["episode"]))
        todo = [(g, k) for g, k in todo_b if (g, k) not in done]
        log(f"{DRIVER_VERSION} body {body} armed {len(armed)} build {a.build} launch seed {a.launch_seed}: {len(done)} done, {len(todo)} to do")
        if not todo:
            continue
        recf = out / "live.json"
        rec = json.loads(recf.read_text(encoding="utf-8")) if recf.exists() else {"launches": [], "relaunches": 0}
        rec.update(driver=DRIVER_VERSION, driver_sha256=sha(__file__), body=body, armed=armed, build=a.build, game_root=work,
                   launch_seed=a.launch_seed, steps=a.steps, restart=str(rcfg), tag=a.tag, lane={k: list(v) for k, v in LANE.items()})
        if body.startswith("script:"):
            arm, ssha = script_arm(body[7:], a.launch_seed)
            rec["script_sha256"] = ssha
        else:
            arm = core_arms.make_arm(body, a.launch_seed, GAME)
        arm.launch_seed = a.launch_seed
        rec["arm_class"] = type(arm).__name__; rec["aim_version"] = arm.aim_version
        st = {"env": None, "lrec": None, "meter": None}

        def close(_st=st):
            if _st["env"] is not None:
                try:
                    L.close_launch(_st["env"], _st["lrec"])
                except Exception as e:                                  # noqa: BLE001
                    log(f"close error {e!r}")
                _st["env"] = None

        def save(_rec=rec, _f=recf):
            _f.write_text(json.dumps(_rec, indent=1, default=str), encoding="utf-8")

        def fresh(_st=st, _arm=arm, _out=out, _rec=rec):
            close()
            adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
            isolation.VALUES[(GAME, "core")] = dict(LANE)
            iso = isolation.apply(GAME, "core", adapter)
            for cls in type(adapter).__mro__:
                mod = sys.modules.get(cls.__module__)
                if mod is not None and hasattr(mod, "PORT_BLOCK"):
                    assert tuple(mod.PORT_BLOCK) == LANE["PORT_BLOCK"], (cls.__module__, mod.PORT_BLOCK)
            gate.acquire(log, game=GAME, tag=f"bugs {GAME} {a.tag}")
            t0 = time.time()
            with launch_lock():
                env, lrec = make_env_bugs(L, P, adapter, _arm.aim_version, a.launch_seed, _out, work, armed)
            _st.update(env=env, lrec=lrec)
            _arm.bind(env, env.capabilities())
            _rec["launches"].append({"at": time.strftime("%F %T"), "isolation": iso, "gate_version": gate.GATE_VERSION,
                                     "launch_s": round(time.time() - t0, 1), "host_pids": host_pids(env),
                                     "contract": lrec.get("contract"), "server_log": lrec.get("server_log"),
                                     "config": lrec.get("config")})
            save()
            m = CoreMeter(RecordingEnv(env if rcfg is None else RestartEnv(env, rcfg)))
            m.arm = _arm
            _st["meter"] = m

        try:
            for g, k in todo:
                seed = P.episode_seed(g, k)
                for attempt in range(3):
                    if st["env"] is None:
                        fresh()
                    sp = out / "streams" / f"{bname}_g{g}_e{k}.a{attempt}.jsonl.gz"
                    apth = out / "actions" / f"{bname}_g{g}_e{k}.a{attempt}.jsonl"
                    try:
                        r = play_episode(st["meter"], arm, PassHarness(arm), GAME, f"livexo:{body}", g, k, seed, a.steps, sp, apth,
                                         "exploration", kill_own_game=lambda: None,
                                         meta_extra={"launch_seed": a.launch_seed, "attempt": attempt, "ufa_bugs": armed,
                                                     "build": a.build, "driver": DRIVER_VERSION})
                    except EpisodeCrashed as e:
                        log(f"g{g} e{k} attempt {attempt} crashed: {e}")
                        close(); rec["relaunches"] += 1; save()
                        continue
                    r.update(st["meter"].extra())
                    r.update(arm=body, armed=armed, attempt=attempt, build=a.build, stream_file=str(sp))
                    st["meter"].flush(out / "core" / f"{bname}_g{g}_e{k}.jsonl.gz")
                    with open(jl, "a", encoding="utf-8") as f:
                        f.write(json.dumps(r, default=str) + "\n")
                    log(f"g{g} e{k}: kills {r.get('kills')} deaths {r.get('deaths')} restarts {r.get('restarts')} wall {r.get('wall_s')}s")
                    break
                else:
                    log(f"g{g} e{k}: gave up after 3 attempts"); rc = 2
        finally:
            close(); rec["ended"] = time.strftime("%F %T"); save()
    (root / "live.finished").write_text(f"rc={rc} {time.strftime('%F %T')}\n", encoding="utf-8")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
