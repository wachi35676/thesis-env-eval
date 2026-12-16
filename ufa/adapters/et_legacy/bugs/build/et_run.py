"""et_run.py: ONE fresh launch of ET: Legacy on a named runtime, with an armed list, a policy, a seed and a step count. Bug harness for bugs-et_legacy.

Method copied from D:\\wt\\oq-poc\\harness\\poc_run.py. The launch path is CORE's own (adapter adapters14.et_legacy, contract 1.4 behind UfaEnv14,
human-like layer 1.1, aim helper 1.0, adapter fix contract_1_4, lane TCP 46020..46040 display 451 applied by oq_trial.isolation as in
core_reflex/run.py fresh()), except that ``check_launch_config`` is not used (it REFUSES rt, home and ufa_bugs, which this harness sets), and that
the served build is a runtime copy named by --build. The slot of the shared launch gate is taken before the game starts and held until exit.

Builds (--build):  clon | hook | patc | sabo  ->  WSL runtime /root/bg-et-<name>/rt (19 characters, the same length as /root/ufa-R48712/rt).
Policies (--policy): noop | scripted:<script.json> | replay:<actions.a0.jsonl>[,<stream.jsonl.gz>]
Outputs under --out: stream.jsonl.gz, actions.jsonl, run.json (and compare.json for replay).
"""
from __future__ import annotations
import argparse, hashlib, json, os, subprocess, sys, time
from pathlib import Path

NOWIN = 0x08000000 if os.name == "nt" else 0
GAME = "et_legacy"
LAUNCH_AIM = "1.0"
LANE = {"PORT_LO": 46020, "PORT_HI": 46040, "XVFB_DISPLAY": 451}
PARAMS = "D:/wt/bugs-et_legacy/ufa/adapters/et_legacy/bugs/params_2026-12-03.json"
GATE_FILE = Path(r"D:\wt\core-reflex\core_reflex\launch_gate.py")
RT0 = "/root/ufa-R48712/rt"
BUILDS = {n: f"/root/bg-et-{n}/rt" for n in ("clon", "hook", "patc", "sabo")}


def wsl(script, timeout=60.0):
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True, timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def sha256_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_gate():
    import importlib.util
    spec = importlib.util.spec_from_file_location("core_launch_gate", GATE_FILE)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class NoopPolicy:
    name = "noop"
    def reset(self, seed): pass
    def __call__(self, obs):
        from ufa.contract import Action
        return Action()


class ReplayPolicy:
    name = "replay"
    def __init__(self, path):
        from ufa.r1f.actionlog import read_action_log
        self.rec = read_action_log(path); self.t = 0
    def reset(self, seed): self.t = 0
    def __call__(self, obs):
        from ufa.contract import Action
        self.t += 1
        src = self.rec["intended"].get(self.t)
        if src is None: src = self.rec["applied"].get(self.t)
        return Action.from_dict(src) if src else Action()


def make_policy(spec, caps):
    if spec == "noop": return NoopPolicy(), {}
    kind, _, arg = spec.partition(":")
    if kind == "scripted":
        from ufa.bugs.scripted import ScriptedPolicy
        return ScriptedPolicy(caps, script=arg), {"script": arg, "script_sha256": sha256_file(arg)}
    if kind == "replay":
        a, _, s = arg.partition(",")
        return ReplayPolicy(a), {"replay_actions": a, "replay_actions_sha256": sha256_file(a), "replay_stream": s or None, "replay_stream_sha256": sha256_file(s) if s else None}
    raise SystemExit(f"unknown policy {spec!r}")


def linux_pid(env):
    inner = getattr(getattr(env, "layer", None), "inner", None)
    ents = []
    for attr in ("_procs", "_game", "_server"):
        pg = getattr(inner, attr, None)
        ents += [e for e in getattr(pg, "_entries", []) if e.get("linux_pid") and "xvfb" not in " ".join(map(str, e.get("argv") or [])).lower()]
    return int(ents[-1]["linux_pid"]) if ents else None


def make_env_et(adapter, rt, armed, launch_seed, unit_dir):
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    why = L.env_problem()
    if why: raise SystemExit(why)
    n, log = L.next_log_path(unit_dir)
    cfg = dict(P.GAMES[GAME]["launch_config"]); cfg[P.LOG_KEY] = str(log)
    cfg["rt"] = rt; cfg["home"] = rt; cfg["ufa_bugs"] = list(armed)
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": LAUNCH_AIM}, game=GAME, aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]: raise RuntimeError("the layer is not exactly layer 1.1")
    rec = {"n": n, "game": GAME, "aim_helper": LAUNCH_AIM, "launch_seed": int(launch_seed), "server_log": str(log), "started": time.strftime("%Y-%m-%d %H:%M:%S"), "contract_env": "UfaEnv14", "config": cfg}
    log.touch()
    (log.parent / f"launch-{n}-reserved").unlink(missing_ok=True)
    env = UfaEnv14(layer, config=cfg, max_steps=0, launch_seed=int(launch_seed))
    e = L.E14Env(env, layer)
    try:
        e.reset(int(launch_seed))
    except BaseException as ex:
        rec["launch_error"] = repr(ex)[:400]; L.close_launch(e, rec); raise
    caps = e.capabilities()
    problems = []
    if caps.get("contract") != P.CONTRACT: problems.append(f"contract reads {caps.get('contract')!r}")
    if not caps["humanlike_layer"]["active"]: problems.append("human-like layer not active")
    if aim_v2.aim_version_of(layer) != LAUNCH_AIM: problems.append("wrong aim helper")
    if problems:
        L.close_launch(e, rec); raise RuntimeError("; ".join(problems))
    rec["contract"] = caps.get("contract")
    return e, rec


def compare_with_record(rec, new_log_path, stream_path, my_stream_records):
    from ufa.r1f.actionlog import comparable, read_action_log
    from ufa.r1f.replay import first_diff, load_record
    mine = read_action_log(new_log_path)
    out = {"recorded_steps": max(rec["intended"] or [0]), "mine_steps": max(mine["intended"] or [0]), "obs_sha_compared": 0, "obs_sha_differ": 0,
           "applied_compared": 0, "applied_differ": 0, "full_obs_compared": 0, "full_obs_differ": 0, "first_diff": None}
    for t in sorted(set(rec["obs_sha"]) | set(mine["obs_sha"])):
        if t in rec["obs_sha"] and t in mine["obs_sha"]:
            out["obs_sha_compared"] += 1
            if rec["obs_sha"][t] != mine["obs_sha"][t]:
                out["obs_sha_differ"] += 1; out["first_diff"] = out["first_diff"] or {"step": t, "what": "obs_sha"}
        else:
            out["first_diff"] = out["first_diff"] or {"step": t, "what": "step present on one side only"}
        if t in rec["applied"] and t in mine["applied"]:
            out["applied_compared"] += 1
            d = first_diff(rec["applied"][t], mine["applied"][t])
            if d:
                out["applied_differ"] += 1; out["first_diff"] = out["first_diff"] or {"step": t, "what": "applied action", "path": d}
    if stream_path:
        theirs = load_record(None, stream_path)
        for r in my_stream_records:
            t = r["i"]
            if theirs["obs"].get(t) is None: continue
            out["full_obs_compared"] += 1
            d = first_diff(comparable(theirs["obs"][t]), comparable(r["obs"]))
            if d:
                out["full_obs_differ"] += 1
                if out["first_diff"] is None or t < out["first_diff"]["step"] or out["first_diff"].get("what") == "obs_sha":
                    out["first_diff"] = {"step": t, "what": "full obs", "path": d}
    n = out["recorded_steps"]
    out["equal"] = (out["obs_sha_differ"] == 0 and out["applied_differ"] == 0 and out["full_obs_differ"] == 0 and out["first_diff"] is None and out["recorded_steps"] == out["mine_steps"]
                    and out["obs_sha_compared"] == n + 1 and out["applied_compared"] == n and (not stream_path or out["full_obs_compared"] == n + 1))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", required=True, choices=sorted(BUILDS))
    ap.add_argument("--armed", default="")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--launch-seed", type=int, default=None)
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="")
    ap.add_argument("--stop-oracle", default="", help="registered oracle name: stop the episode at its first agent firing (checked every 20 steps)")
    ap.add_argument("--episodes", type=int, default=1, help="episodes inside this launch (episode seeds seed, seed+1 ...); replay uses 1")
    a = ap.parse_args(argv)
    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES": del os.environ[k]
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.registry import load_adapter_class
    from ufa.bugs.stream import Stream, save_stream
    import core_reflex.games as G
    from oq_trial import isolation
    G.register_plan(GAME)
    rt = BUILDS[a.build]
    armed = [x for x in a.armed.split(",") if x]
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "et_run.log", "a", encoding="utf-8")
    def log(m):
        s = time.strftime("%H:%M:%S ") + m; print(s, flush=True); logf.write(s + "\n"); logf.flush()
    seed, launch_seed, steps = a.seed, a.launch_seed, a.steps
    if a.policy.startswith("replay:"):
        from ufa.r1f.actionlog import read_action_log
        arec = read_action_log(a.policy[7:].split(",")[0]); m = arec["meta"]
        seed = int(m["seed"]) if seed is None else seed
        launch_seed = int(m["launch_seed"]) if launch_seed is None else launch_seed
        steps = max(arec["intended"] or [0]) if steps is None else steps
        if m.get("aim_helper", LAUNCH_AIM) != LAUNCH_AIM: raise SystemExit("aim helper differs")
    if seed is None: raise SystemExit("--seed is required")
    launch_seed = seed if launch_seed is None else launch_seed
    steps = 1000 if steps is None else steps
    record = {"build": a.build, "rt": rt, "armed": armed, "policy": a.policy, "seed": seed, "launch_seed": launch_seed, "steps_requested": steps, "lane": LANE,
              "aim_helper": LAUNCH_AIM, "layer": P.LAYER_VERSION, "contract": P.CONTRACT, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "out": str(out), "tag": a.tag}
    record["qagame_sha256"] = wsl(f"sha256sum {rt}/legacy/qagame.mp.x86_64.so").split(" ")[0]
    record["etlded_sha256"] = wsl(f"sha256sum {rt}/etlded.x86_64").split(" ")[0]
    record["det_shim_sha256"] = wsl(f"sha256sum {rt}/det_shim.so").split(" ")[0]
    gate = load_gate()
    g = gate.acquire(log, game=GAME, tag=f"bugs et_legacy {a.tag}", limit_s=7200)
    record["gate"] = {"free_virtual_gib": g.get("free_virtual_gib"), "free_physical_gib": g.get("free_physical_gib"), "version": gate.GATE_VERSION}
    adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
    isolation.VALUES[(GAME, "core")] = dict(LANE)
    record["isolation"] = isolation.apply(GAME, "core", adapter)
    log(f"launch build={a.build} armed={armed} policy={a.policy} seed={seed} launch_seed={launch_seed} steps={steps}")
    env = lrec = ident = None
    status = "started"; recs_all = []
    try:
        t0 = time.time()
        env, lrec = make_env_et(adapter, rt, armed, launch_seed, out)
        record["launch_s"] = round(time.time() - t0, 1)
        pid = linux_pid(env); ident = identity(pid) if pid else None
        record["linux_pid_identity"] = ident
        caps = env.capabilities()
        pol, pextra = make_policy(a.policy, caps); record.update(pextra)
        rec_env = RecordingEnv(env)
        for ep in range(a.episodes):
            es = seed + ep
            recs = []
            meta = {"label": "bugs", "unit": f"bugs-et:{a.tag}", "game": GAME, "policy": pol.name, "group": launch_seed, "episode": ep, "seed": es, "aim_helper": LAUNCH_AIM,
                    "launch_seed": launch_seed, "attempt": 0, "build": a.build, "armed": armed}
            alog = out / ("actions.jsonl" if a.episodes == 1 else f"actions_e{ep}.jsonl")
            rec_env.begin(alog, meta)
            pol.reset(es)
            obs = rec_env.reset(es)
            recs.append({"i": 0, "obs": obs, "action": None})
            end_reason = "steps"
            stop_at = None
            for t in range(1, steps + 1):
                if stop_at is not None:
                    break
                a_ = pol(obs)
                obs, _ev = rec_env.step(a_)
                ap_ = env.last_applied
                recs.append({"i": t, "obs": obs, "action": ap_.to_dict() if ap_ is not None else None})
                if (obs.get("episode") or {}).get("done"):
                    end_reason = (obs.get("episode") or {}).get("reason") or "done"; break
                if a.stop_oracle and t % 20 == 0:
                    from ufa.bugs.oracles import ORACLES
                    from ufa.bugs.params import Params
                    import importlib
                    importlib.import_module("ufa.adapters.et_legacy.bugs.custom_20261203")
                    fires = ORACLES[a.stop_oracle](Stream(recs), Params(json.load(open(PARAMS))), {})
                    if fires:
                        end_reason = "oracle %s fired at step %s" % (a.stop_oracle, fires[0].step); break
            rec_env.end("complete")
            sm = {"label": "bugs", "build": a.build, "armed": armed, "group": int(launch_seed), "episode": ep, "seed": es, "steps_run": len(recs) - 1, "policy": pol.name, "launch_seed": launch_seed, "end_reason": end_reason}
            sp = out / ("stream.jsonl.gz" if a.episodes == 1 else f"stream_e{ep}.jsonl.gz")
            save_stream(sp, Stream(recs, meta=sm))
            recs_all.append((ep, recs, sp, alog, end_reason))
            if end_reason.startswith("oracle"):
                break
        record["steps_run"] = [len(r[1]) - 1 for r in recs_all]
        record["end_reason"] = [r[4] for r in recs_all]
        record["streams"] = [str(r[2]) for r in recs_all]
        # last state of the game-side counters, for the record
        if a.policy.startswith("replay:"):
            from ufa.r1f.actionlog import read_action_log
            rec0 = read_action_log(a.policy[7:].split(",")[0])
            cmp_ = compare_with_record(rec0, recs_all[0][3], record.get("replay_stream"), recs_all[0][1])
            (out / "compare.json").write_text(json.dumps(cmp_, indent=1, default=str), encoding="utf-8")
            record["compare"] = {k: cmp_[k] for k in ("equal", "first_diff", "obs_sha_compared", "obs_sha_differ", "applied_compared", "applied_differ", "full_obs_compared", "full_obs_differ")}
        status = "complete"
    except BaseException as ex:
        status = f"stopped {type(ex).__name__}: {repr(ex)[:300]}"; log(status); raise
    finally:
        if env is not None:
            L.close_launch(env, lrec)
            record["launch_record"] = {k: lrec.get(k) for k in ("n", "server_log", "server_log_sha256", "server_log_bytes", "ended", "close_error")}
        left = kill_checked(ident) if ident else None
        record["leftover_game_check"] = left
        record["cfg_left_in_home"] = wsl(f"ls {rt}/legacy/*.cfg 2>/dev/null | head")
        record["status"] = status; record["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (out / "run.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
        log(f"run record {out / 'run.json'} status {status}")
    print(json.dumps({"status": status, "out": str(out), "steps_run": record.get("steps_run"), "compare": record.get("compare")}, default=str))
    return 0


def batch(path):
    """Run every entry of a JSON list (each a list of et_run arguments) in ONE process, so the shared launch gate slot is taken once and kept (acquire is idempotent per process).
    Entries run strictly one after another. A finished entry (its run.json says complete) is skipped, so the batch is resumable."""
    items = json.load(open(path))
    for argv in items:
        out = Path(argv[argv.index("--out") + 1])
        rj = out / "run.json"
        if rj.exists() and json.loads(rj.read_text(encoding="utf-8")).get("status") == "complete":
            print("skip complete", out, flush=True); continue
        if out.exists() and any(out.iterdir()):
            out.rename(out.with_name(out.name + ".cut-" + time.strftime("%H%M%S")))
        try:
            main(argv)
        except BaseException as ex:                       # noqa: BLE001
            print("entry failed", out, repr(ex)[:300], flush=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--batch":
        raise SystemExit(batch(sys.argv[2]))
    raise SystemExit(main())
