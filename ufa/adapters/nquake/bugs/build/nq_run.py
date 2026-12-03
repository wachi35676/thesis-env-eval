"""nq_run.py: ONE launch of nQuake on a named build, with an armed list, a policy, a seed and a step count.

Bug worker for nquake, 2026-12-03. Adapted from the Xonotic and Open Quartz bug harnesses. The launch path is the CORE path (adapter plan entry
registered by core_reflex.games.register_plan, contract 1.4 behind human-like layer 1.1 and aim helper 1.0, adapter fix contract_1_4, the
adapter's own lockstep protocol) except for three things that CORE refuses and a bug harness needs: the served data directory (config key
data_root, one directory per build under /root/bugs-nquake/builds/<name>/data), the guard list (config key ufa_bugs) and the hook port, which is
set on the adapter object (the lane's first port, 45730, mvdsv UDP 45731). The adapter class is the shipped NQuakeAdapter itself, the class
adapters14.nquake derives from, so observations and actions are the shipped ones. Every game process takes the shared launch gate first.
Builds: hook | patched (/root/bugs-nquake/builds/<name>/data). Policies: noop | scripted:<script.json> | replay:<action log>[,<stream>].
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

GIB = 1 << 30
NOWIN = 0x08000000 if os.name == "nt" else 0
HARNESS = Path(__file__).resolve().parent
RUNS = Path("D:/fps-slr/bugs-2026-12/nquake/runs")
GAME = "nquake"
FIXES = ["contract_1_4"]
LAUNCH_AIM = "1.0"
HOOK_PORT = 45730                       # inside the CORE lane 45720..45739, never the lane's default first port 45720
BUILD_ROOT = "/root/bugs-nquake/builds"
_GATE_MOD = None


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def sha256_file(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def resolve_build(spec: str) -> tuple[str, str]:
    """(label, WSL data directory)."""
    if spec.startswith("dir:"):
        return spec, spec[4:].rstrip("/")
    return spec, f"{BUILD_ROOT}/{spec}/data"


def make_adapter_class():
    from ufa.adapters.nquake import adapter as _base

    class NqHarnessAdapter(_base.NQuakeAdapter):
        """The shipped adapter on the bug harness port. Everything else (data_root, ufa_bugs) comes from the launch config."""

        def launch(self, seed, config=None):
            self.port = HOOK_PORT
            super().launch(seed, config)

    return NqHarnessAdapter


def preflight(log) -> dict:
    """Free physical >= 4 GiB and free virtual >= 10 GiB (the framework runner rule of API.md section 7, wait and re-measure); our two ports free; no game process of ours on them."""
    from ufa.reflex.machine import memory
    t0 = time.time()
    while True:
        v, p = memory()
        if v is not None and p is not None and p >= 4 * GIB and v >= 10 * GIB:
            mem = {"free_virtual_gib": round(v / GIB, 2), "free_physical_gib": round(p / GIB, 2)}
            break
        log(f"memory low: virtual {v and round(v / GIB, 2)} physical {p and round(p / GIB, 2)}; waiting 60 s")
        if time.time() - t0 > 3600:
            raise SystemExit("memory stayed low for one hour; stopping")
        time.sleep(60)
    ss = wsl("ss -H -ltnu 2>/dev/null")
    busy = [ln.strip() for ln in ss.splitlines() if any(f":{q}" in ln for q in (HOOK_PORT, HOOK_PORT + 1))]
    if busy:
        raise SystemExit(f"ports {HOOK_PORT} and {HOOK_PORT + 1} are not free: {busy[:3]}")
    ours = wsl(f"pgrep -fc '[m]vdsv.*-port {HOOK_PORT + 1}' || true")
    n_ours = int(ours.split()[-1]) if ours.split() else 0
    if n_ours:
        raise SystemExit(f"{n_ours} of our game processes are already running")
    return {"memory": mem, "ports_free": f"{HOOK_PORT},{HOOK_PORT + 1}", "our_game_processes_running": n_ours}


class NoopPolicy:
    name = "noop"

    def reset(self, seed):
        pass

    def __call__(self, obs):
        from ufa.contract import Action
        return Action()


class ReplayPolicy:
    """Feeds the intended action of a recorded R-1b action log, step by step."""
    name = "replay"

    def __init__(self, actions_path):
        from ufa.r1f.actionlog import read_action_log
        self.rec = read_action_log(actions_path)
        self.t = 0

    def reset(self, seed):
        self.t = 0

    def __call__(self, obs):
        from ufa.contract import Action
        self.t += 1
        src = self.rec["intended"].get(self.t)
        if src is None:
            src = self.rec["applied"].get(self.t)
        return Action.from_dict(src) if src else Action()


def make_policy(spec: str, caps):
    if spec == "noop":
        return NoopPolicy(), {}
    kind, _, arg = spec.partition(":")
    if kind == "scripted":
        from ufa.bugs.scripted import ScriptedPolicy
        pol = ScriptedPolicy(caps, script=arg)
        return pol, {"script": arg, "script_sha256": sha256_file(arg)}
    if kind == "replay":
        a, _, s = arg.partition(",")
        pol = ReplayPolicy(a)
        return pol, {"replay_actions": a, "replay_actions_sha256": sha256_file(a), "replay_stream": s or None,
                     "replay_stream_sha256": sha256_file(s) if s else None}
    raise SystemExit(f"unknown policy {spec!r}")


def make_env_poc(data_root, armed, launch_seed, unit_dir):
    """The CORE make_env with the build key and the bug keys allowed (module text)."""
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    why = L.env_problem()
    if why:
        raise SystemExit(why)
    n, log = L.next_log_path(unit_dir)
    cfg = {**dict(P.GAMES[GAME]["launch_config"]), P.LOG_KEY: str(log), "data_root": data_root}
    if armed:
        cfg["ufa_bugs"] = list(armed)
    adapter = make_adapter_class()()
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": LAUNCH_AIM}, game=GAME,
                              aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    rec = {"n": n, "game": GAME, "aim_helper": LAUNCH_AIM, "launch_seed": int(launch_seed), "server_log": str(log),
           "started": time.strftime("%Y-%m-%d %H:%M:%S"), "contract_env": "UfaEnv14", "config": cfg}
    log.touch()
    (log.parent / f"launch-{n}-reserved").unlink(missing_ok=True)
    env = UfaEnv14(layer, config=cfg, max_steps=0, launch_seed=int(launch_seed))
    e = L.E14Env(env, layer)
    try:
        e.reset(int(launch_seed))                       # the launch: the first reset of a UfaEnv launches the game
    except BaseException as ex:
        rec["launch_error"] = repr(ex)[:400]
        L.close_launch(e, rec)
        raise
    caps = e.capabilities()
    problems = []
    if caps.get("contract") != P.CONTRACT:
        problems.append(f"contract reads {caps.get('contract')!r}")
    if not caps["humanlike_layer"]["active"]:
        problems.append("human-like layer not active")
    if aim_v2.aim_version_of(layer) != LAUNCH_AIM:
        problems.append("wrong aim helper")
    if problems:
        L.close_launch(e, rec)
        raise RuntimeError("; ".join(problems))
    rec["contract"] = caps.get("contract")
    return e, rec, adapter


def compare_with_record(rec, new_log_path, stream_path, my_stream_records) -> dict:
    from ufa.r1f.actionlog import comparable, read_action_log
    from ufa.r1f.replay import first_diff, load_record
    mine = read_action_log(new_log_path)
    out = {"recorded_steps": max(rec["intended"] or [0]), "mine_steps": max(mine["intended"] or [0]),
           "obs_sha_compared": 0, "obs_sha_differ": 0, "applied_compared": 0, "applied_differ": 0,
           "full_obs_compared": 0, "full_obs_differ": 0, "first_diff": None}
    steps = sorted(set(rec["obs_sha"]) | set(mine["obs_sha"]))
    for t in steps:
        if t in rec["obs_sha"] and t in mine["obs_sha"]:
            out["obs_sha_compared"] += 1
            if rec["obs_sha"][t] != mine["obs_sha"][t]:
                out["obs_sha_differ"] += 1
                out["first_diff"] = out["first_diff"] or {"step": t, "what": "obs_sha"}
        else:
            out["first_diff"] = out["first_diff"] or {"step": t, "what": "step present on one side only"}
        if t in rec["applied"] and t in mine["applied"]:
            out["applied_compared"] += 1
            d = first_diff(rec["applied"][t], mine["applied"][t])
            if d:
                out["applied_differ"] += 1
                out["first_diff"] = out["first_diff"] or {"step": t, "what": "applied action", "path": d}
    if stream_path:
        theirs = load_record(None, stream_path)
        for r in my_stream_records:
            t = r["i"]
            if theirs["obs"].get(t) is None:
                continue
            out["full_obs_compared"] += 1
            d = first_diff(comparable(theirs["obs"][t]), comparable(r["obs"]))
            if d:
                out["full_obs_differ"] += 1
                if out["first_diff"] is None or t < out["first_diff"]["step"] or out["first_diff"].get("what") == "obs_sha":
                    out["first_diff"] = {"step": t, "what": "full obs", "path": d}
    n = out["recorded_steps"]
    out["equal"] = (out["obs_sha_differ"] == 0 and out["applied_differ"] == 0 and out["full_obs_differ"] == 0
                    and out["first_diff"] is None and out["recorded_steps"] == out["mine_steps"]
                    and out["obs_sha_compared"] == n + 1 and out["applied_compared"] == n
                    and (not stream_path or out["full_obs_compared"] == n + 1))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--build", required=True)
    ap.add_argument("--armed", default="")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--launch-seed", type=int, default=None)
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--tag", default="")
    ap.add_argument("--spec", default=None, help="armed set spec to evaluate the stream with (gate, oracle) after the run")
    a = ap.parse_args(argv)

    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES":
            del os.environ[k]
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.bugs.stream import Stream, save_stream

    label, data_root = resolve_build(a.build)
    armed = [x for x in a.armed.split(",") if x]
    run_id = time.strftime("%Y%m%d-%H%M%S") + (f"-{a.tag}" if a.tag else "")
    out = Path(a.out) if a.out else RUNS / run_id
    out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "nq_run.log", "a", encoding="utf-8")

    def log(m):
        s = time.strftime("%H:%M:%S ") + m
        print(s, flush=True)
        logf.write(s + "\n")
        logf.flush()

    seed, launch_seed, steps = a.seed, a.launch_seed, a.steps
    if a.policy.startswith("replay:"):
        from ufa.r1f.actionlog import read_action_log
        arec = read_action_log(a.policy[7:].split(",")[0])
        m = arec["meta"]
        seed = int(m["seed"]) if seed is None else seed
        launch_seed = int(m["launch_seed"]) if launch_seed is None else launch_seed
        steps = max(arec["intended"] or [0]) if steps is None else steps
        if m.get("aim_helper", LAUNCH_AIM) != LAUNCH_AIM:
            raise SystemExit(f"the recorded episode used aim helper {m.get('aim_helper')}; this harness launches {LAUNCH_AIM}")
    if seed is None:
        raise SystemExit("--seed is required")
    launch_seed = seed if launch_seed is None else launch_seed
    steps = 1000 if steps is None else steps

    record = {"run_id": run_id, "build": a.build, "build_label": label, "data_root": data_root, "armed": armed, "policy": a.policy, "seed": seed,
              "launch_seed": launch_seed, "steps_requested": steps, "hook_port": HOOK_PORT, "udp_port": HOOK_PORT + 1, "fixes": FIXES,
              "aim_helper": LAUNCH_AIM, "layer": P.LAYER_VERSION, "contract": P.CONTRACT, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "out": str(out),
              "check_launch_override": "config keys data_root and ufa_bugs set in this harness process only (brief section 10)"}
    r = wsl(f"sha256sum {data_root}/qw/qwprogs.so {data_root}/mvdsv")
    record["served_sha256"] = r.split()
    if len(record["served_sha256"]) != 4:
        raise SystemExit(f"no build in {data_root}")
    from core_reflex import games as _G
    _G.register_plan(GAME)
    pre = preflight(log)
    record["preflight"] = pre
    import importlib.util as _iu
    global _GATE_MOD
    if _GATE_MOD is None:                           # the gate is loaded once per process, so a batch keeps its slot (acquire is idempotent per module)
        _gf = Path("D:/wt/core-reflex/core_reflex/launch_gate.py")
        _sp = _iu.spec_from_file_location("core_launch_gate", _gf)
        _GATE_MOD = _iu.module_from_spec(_sp)
        _sp.loader.exec_module(_GATE_MOD)
    _slot = _GATE_MOD.acquire(log, game=GAME, tag=f"bugs nquake {a.tag or run_id}", limit_s=3600)
    record["gate"] = {"version": _GATE_MOD.GATE_VERSION, "free_virtual_gib": _slot.get("free_virtual_gib"),
                      "free_physical_gib": _slot.get("free_physical_gib"), "others_held": _slot.get("others_held")}
    log(f"launch build={label} armed={armed} policy={a.policy} seed={seed} launch_seed={launch_seed} steps={steps} pre={pre}")
    env = lrec = ident = None
    status = "started"
    recs = []
    try:
        from oq_trial import trialrun
        t0 = time.time()
        env, lrec, adapter = make_env_poc(data_root, armed, launch_seed, out)
        record["launch_s"] = round(time.time() - t0, 1)
        _ents = [e for e in getattr(getattr(adapter, 'group', None), '_entries', []) if e.get('linux_pid')]
        pid = int(_ents[-1]['linux_pid']) if _ents else None
        ident = identity(pid) if pid else None
        record["linux_pid_identity"] = ident
        if pid:
            env_has = wsl(f"tr '\\0' '\\n' < /proc/{pid}/environ | grep -E '^UFA_(BUGS|PORT)='")
            record["game_env_received"] = env_has
            want = ",".join(armed)
            got = [x.split("=", 1)[1] for x in env_has.splitlines() if x.startswith("UFA_BUGS=")]
            if (armed and got != [want]) or (not armed and got not in ([], [""])):
                raise RuntimeError(f"the game process received UFA_BUGS {got!r}, wanted {want!r}")
        caps = env.capabilities()
        pol, pextra = make_policy(a.policy, caps)
        record.update(pextra)
        rec_env = RecordingEnv(env)
        meta = {"label": "bugs", "experiment": "bugs-2026-12", "unit": f"bugs:{run_id}", "game": GAME, "policy": pol.name, "group": 0, "episode": 0,
                "seed": seed, "aim_helper": LAUNCH_AIM, "launch_seed": launch_seed, "attempt": 0, "build": label, "armed": armed}
        rec_env.begin(out / "actions.jsonl", meta)
        pol.reset(seed)
        t1 = time.time()
        obs = rec_env.reset(seed)
        recs.append({"i": 0, "obs": obs, "action": None})
        end_reason = "steps"
        for t in range(1, steps + 1):
            a_ = pol(obs)
            obs, _ev = rec_env.step(a_)
            ap_ = env.last_applied
            recs.append({"i": t, "obs": obs, "action": ap_.to_dict() if ap_ is not None else None})
            if (obs.get("episode") or {}).get("done"):
                end_reason = (obs.get("episode") or {}).get("reason") or "done"
                break
        rec_env.end("complete")
        record["steps_run"] = len(recs) - 1
        record["end_reason"] = end_reason
        record["episode_wall_s"] = round(time.time() - t1, 2)
        sm = {"label": "bugs", "build": label, "armed": armed, "group": 0, "episode": 0, "seed": seed, "steps_run": len(recs) - 1,
              "policy": pol.name, "launch_seed": launch_seed}
        save_stream(out / "stream.jsonl.gz", Stream(recs, meta=sm))
        record["stream"] = str(out / "stream.jsonl.gz")
        if a.policy.startswith("replay:"):
            from ufa.r1f.actionlog import read_action_log
            rec0 = read_action_log(a.policy[7:].split(",")[0])
            cmp_ = compare_with_record(rec0, out / "actions.jsonl", record.get("replay_stream"), recs)
            (out / "compare.json").write_text(json.dumps(cmp_, indent=1, default=str), encoding="utf-8")
            record["compare"] = {k: cmp_[k] for k in ("equal", "first_diff", "obs_sha_compared", "obs_sha_differ", "applied_compared",
                                                       "applied_differ", "full_obs_compared", "full_obs_differ")}
        status = "complete"
    except BaseException as ex:                                      # noqa: BLE001
        status = f"stopped {type(ex).__name__}: {repr(ex)[:300]}"
        log(status)
        raise
    finally:
        if env is not None:
            L.close_launch(env, lrec)
            record["launch_record"] = {k: lrec.get(k) for k in ("n", "server_log", "server_log_sha256", "server_log_bytes", "ended", "close_error")}
        left = kill_checked(ident) if ident else None
        record["leftover_game_check"] = left
        record["leftover_mvdsv_after"] = wsl(f"pgrep -fc '[m]vdsv.*-port {HOOK_PORT + 1}' || true")
        record["server_cfg_left"] = wsl(f"ls -la {data_root}/qw/server.cfg 2>/dev/null | head -2")
        import ufa.bugs.scripted as _sc
        record["scripted_py_sha256"] = sha256_file(_sc.__file__)
        record["status"] = status
        record["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (out / "run.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
        log(f"run record {out / 'run.json'} status {status}")
    print(json.dumps({"status": status, "out": str(out), "steps_run": record.get("steps_run"), "compare": record.get("compare")}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
