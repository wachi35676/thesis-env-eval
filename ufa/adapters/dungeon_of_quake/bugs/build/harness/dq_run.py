"""dq_run.py: ONE launch of Dungeon of Quake on a named build with an armed list, a policy, a seed and a step count.

Bug phase 2026-12-03 harness (brief section 5 step 2, adapted from D:/wt/oq-poc/harness/poc_run.py). It builds its environment the way
``fresh()`` of the CORE runner does (core_reflex/run.py of the frozen tag): the adapter class of ``ufa.r1f.plan_f.GAMES``
after ``core_reflex.games.register_plan``, the lane applied to the adapter module, ``UfaEnv14`` behind human-like layer 1.1 with the
CORE aim helper, wrapped in ``RestartEnv`` and ``RecordingEnv`` exactly as ``fresh()`` does. Only these differ from the CORE launch,
and each is disclosed in the results:
  * the served build: game_dir and wine_prefix (private trees under /root/ufa-R00105/bugs1203) and ufa_bugs (the armed list) are
    config keys. ``check_launch_config`` is not used, because it exists to REFUSE exactly these keys (brief section 10);
  * the lane is a sub block of this game's own lane (ports 45590..45600, display 428);
  * ``adapter.close`` is replaced inside this process so that it kills the wineserver of the PRIVATE prefix, not the prefix of the
    CORE runs (the shipped close() kills ``/root/r00105/wp``);
  * the launch gate (core_reflex/launch_gate.py, loaded by path) is taken before the game starts and held until this process exits.

Builds (--build): hook_only | patched | sabotage      (served from /root/ufa-R00105/bugs1203/<name>/game)
Policies (--policy): noop | scripted:<script.json> | replay:<action log .jsonl>[,<CORE stream .jsonl.gz>]
Outputs under --out: stream.jsonl.gz, actions.jsonl (replayable), run.json (the run record), compare.json (replay policy only).
Run with run_dq.cmd (it sets PYTHONPATH and the interpreter).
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
import types
from pathlib import Path

GIB = 1 << 30
NOWIN = 0x08000000 if os.name == "nt" else 0
GAME = "dungeon_of_quake"
HERE = Path(__file__).resolve().parent
WORK = Path(r"D:\fps-slr\bugs-2026-12\dungeon_of_quake")
LANE = {"PORT_BLOCK": (45590, 45600), "DISPLAY": 428}        # inside the CORE lane (45580, 45600), display 428
AIM_VERSION = "1.0"                                           # the aim helper of the CORE arms (confirm/coach/episodes meta)
GATE_PATH = r"D:\wt\core-reflex\core_reflex\launch_gate.py"
BUILD_ROOT = "/root/ufa-R00105/bugs1203"
PREFIX = f"{BUILD_ROOT}/wp"
FIXES = ["contract_1_4"]
SEED_GROUPS_BLOCK = (473700, 473799)


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def sha256_file(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_gate():
    spec = importlib.util.spec_from_file_location("core_launch_gate", GATE_PATH)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ------------------------------------------------------------------ isolation
def apply_lane(adapter) -> dict:
    """Set PORT_BLOCK and DISPLAY on every module of the adapter's class chain that defines them, then assert."""
    done: dict = {}
    for cls in type(adapter).__mro__:
        mod = sys.modules.get(cls.__module__)
        if mod is None:
            continue
        for k, v in LANE.items():
            if hasattr(mod, k):
                setattr(mod, k, v)
                done[f"{cls.__module__}.{k}"] = list(v) if isinstance(v, tuple) else v
    for k in LANE:
        if not any(x.endswith("." + k) for x in done):
            raise SystemExit(f"adapter defines no {k}; cannot isolate")
    for cls in type(adapter).__mro__:
        mod = sys.modules.get(cls.__module__)
        for k, v in LANE.items():
            if mod is not None and hasattr(mod, k):
                assert getattr(mod, k) == v, (cls.__module__, k)
    return done


def private_close(adapter):
    """The adapter's own close(), with the wineserver of the PRIVATE prefix killed instead of /root/r00105/wp."""
    from ufa.base import run_wsl

    def close(self) -> None:
        if self._ch is not None:
            try:
                self._ch.send({"cmd": "close"})
            except Exception:
                pass
            self._ch.close()
            self._ch = None
        if self._procs is not None:
            try:
                run_wsl(f"WINEPREFIX={PREFIX} wineserver -k 2>/dev/null; true", timeout=20)
            except Exception:
                pass
            self._procs.close()
            self._procs = None
        self._xvfb = None
    adapter.close = types.MethodType(close, adapter)


def game_processes() -> str:
    """Our game's processes anywhere in WSL: the CORE runs and this harness share one display, so refuse to start beside any."""
    return wsl("pgrep -af 'dq_ufa.exe|Xvfb :428' | grep -v pgrep | head -5")


def preflight(log) -> dict:
    t0 = time.time()
    while True:
        busy = game_processes()
        if not busy:
            break
        log(f"another process of this game is running, waiting 60 s: {busy[:160]}")
        if time.time() - t0 > 3 * 3600:
            raise SystemExit("another process of this game kept running for 3 hours; stopping")
        time.sleep(60)
    lock = wsl("test -e /tmp/.X428-lock && echo LOCK || echo free")
    if "LOCK" in lock:                                   # nothing runs on :428 (checked just above): our own stale lock
        wsl("rm -f /tmp/.X428-lock /tmp/.X11-unix/X428")
        log("removed a stale /tmp/.X428-lock")
    lo, hi = LANE["PORT_BLOCK"]
    ss = wsl("ss -H -ltn 2>/dev/null")
    busy_ports = [ln.strip() for ln in ss.splitlines() for tok in ln.split() if ":" in tok
                  and tok.rsplit(":", 1)[1].isdigit() and lo <= int(tok.rsplit(":", 1)[1]) < hi]
    if busy_ports:
        raise SystemExit(f"ports {lo}..{hi} are not free: {busy_ports[:3]}")
    return {"ports_free": f"{lo}..{hi - 1}", "display_lock": "absent", "other_game_processes": "none"}


# ------------------------------------------------------------------ policies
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


# ------------------------------------------------------------------ launch
def linux_pid(env):
    inner = getattr(getattr(env, "layer", None), "inner", None)
    ents = []
    for attr in ("_procs", "_game", "_server"):
        pg = getattr(inner, attr, None)
        ents += [e for e in getattr(pg, "_entries", []) if e.get("linux_pid")
                 and "xvfb" not in " ".join(map(str, e.get("argv") or [])).lower()]
    return int(ents[-1]["linux_pid"]) if ents else None


def make_env_dq(adapter, build, armed, launch_seed, unit_dir):
    """``ufa.r1f.launch_f.make_env`` with the build keys allowed (see the module text)."""
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    why = L.env_problem()
    if why:
        raise SystemExit(why)
    n, log = L.next_log_path(unit_dir)
    cfg = {**dict(P.GAMES[GAME]["launch_config"]), P.LOG_KEY: str(log)}
    cfg["game_dir"] = f"{BUILD_ROOT}/{build}/game"
    cfg["wine_prefix"] = PREFIX
    if armed:
        cfg["ufa_bugs"] = list(armed)
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": AIM_VERSION}, game=GAME,
                              aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    rec = {"n": n, "game": GAME, "aim_helper": AIM_VERSION, "launch_seed": int(launch_seed), "server_log": str(log),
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
    if aim_v2.aim_version_of(layer) != AIM_VERSION:
        problems.append("wrong aim helper")
    if problems:
        L.close_launch(e, rec)
        raise RuntimeError("; ".join(problems))
    rec["contract"] = caps.get("contract")
    return e, rec


# ------------------------------------------------------------------ compare (replay policy)
def compare_with_record(rec, new_log_path, stream_path, my_stream_records) -> dict:
    from ufa.r1f.actionlog import comparable, read_action_log
    from ufa.r1f.replay import first_diff, load_record
    mine = read_action_log(new_log_path)
    out = {"recorded_steps": max(rec["intended"] or [0]), "mine_steps": max(mine["intended"] or [0]),
           "obs_sha_compared": 0, "obs_sha_differ": 0, "applied_compared": 0, "applied_differ": 0,
           "full_obs_compared": 0, "full_obs_differ": 0, "first_diff": None}
    for t in sorted(set(rec["obs_sha"]) | set(mine["obs_sha"])):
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


# ------------------------------------------------------------------ main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--build", required=True, choices=("hook_only", "patched", "patched2", "sabotage"))
    ap.add_argument("--armed", default="", help="comma list of cause ids, default none")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--seed", type=int, default=None, help="episode seed (replay: from the action log)")
    ap.add_argument("--launch-seed", type=int, default=None, help="launch seed (default the episode seed)")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="")
    ap.add_argument("--state-key", default="", help="bug id (or label) under which the run is noted in bugs-work/state.json")
    a = ap.parse_args(argv)

    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES":
            del os.environ[k]
    sys.path.insert(0, str(Path(r"D:\wt\core-verify-arch\dungeon_of_quake")))
    from core_reflex import games as G
    from core_reflex.restart import RestartEnv, config_from_spec
    G.register_plan(GAME)
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.registry import load_adapter_class
    from ufa.bugs.stream import Stream, save_stream

    armed = [x for x in a.armed.split(",") if x]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "dq_run.log", "a", encoding="utf-8")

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
        if m.get("aim_helper", AIM_VERSION) != AIM_VERSION:
            raise SystemExit(f"the recorded episode used aim helper {m.get('aim_helper')}")
    if seed is None:
        raise SystemExit("--seed is required")
    launch_seed = seed if launch_seed is None else launch_seed
    steps = 1000 if steps is None else steps
    grp = seed // 10
    if not (SEED_GROUPS_BLOCK[0] <= grp <= SEED_GROUPS_BLOCK[1]):
        raise SystemExit(f"episode seed {seed} is outside this game's block 4737xx")

    record = {"run_id": time.strftime("%Y%m%d-%H%M%S") + (f"-{a.tag}" if a.tag else ""), "build": a.build, "armed": armed,
              "policy": a.policy, "seed": seed, "launch_seed": launch_seed, "steps_requested": steps, "lane": {k: list(v) if isinstance(v, tuple) else v for k, v in LANE.items()},
              "fixes": FIXES, "aim_helper": AIM_VERSION, "layer": P.LAYER_VERSION, "contract": P.CONTRACT,
              "started": time.strftime("%Y-%m-%d %H:%M:%S"), "out": str(out), "state_key": a.state_key,
              "game_dir": f"{BUILD_ROOT}/{a.build}/game", "wine_prefix": PREFIX}
    record["game_dll_sha256"] = (wsl(f"sha256sum {BUILD_ROOT}/{a.build}/game/UFAHK.dll").split() or [None])[0]
    record["game_exe_sha256"] = (wsl(f"sha256sum {BUILD_ROOT}/{a.build}/game/dq_ufa.exe").split() or [None])[0]
    adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
    private_close(adapter)
    record["isolation"] = apply_lane(adapter)
    gate = load_gate()
    t0 = time.time()
    g = gate.acquire(log, game=GAME, tag=f"bugs dungeon_of_quake {a.tag or a.build} pid {os.getpid()}", limit_s=6 * 3600)
    record["gate"] = {"waited_s": round(time.time() - t0, 1), "free_virtual_gib": g.get("free_virtual_gib"),
                      "free_physical_gib": g.get("free_physical_gib"), "others": g.get("others"), "version": gate.GATE_VERSION}
    record["preflight"] = preflight(log)
    log(f"launch build={a.build} armed={armed} policy={a.policy} seed={seed} launch_seed={launch_seed} steps={steps} dll={record['game_dll_sha256'][:12]}")
    env = lrec = ident = None
    status = "started"
    recs = []
    try:
        t0 = time.time()
        env, lrec = make_env_dq(adapter, a.build, armed, launch_seed, out)
        record["launch_s"] = round(time.time() - t0, 1)
        pid = linux_pid(env)
        ident = identity(pid) if pid else None
        record["linux_pid_identity"] = ident
        caps = env.capabilities()
        pol, pextra = make_policy(a.policy, caps)
        record.update(pextra)
        rcfg = config_from_spec(G.GAMES[GAME])
        rec_env = RecordingEnv(env if rcfg is None else RestartEnv(env, rcfg))
        meta = {"label": "bugs", "experiment": "bugs-2026-12", "unit": f"dq:{record['run_id']}", "game": GAME, "policy": pol.name,
                "group": grp, "episode": seed - grp * 10, "seed": seed, "aim_helper": AIM_VERSION, "launch_seed": launch_seed,
                "attempt": 0, "build": a.build, "armed": armed}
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
        sm = {"label": "bugs", "build": a.build, "armed": armed, "group": grp, "episode": seed - grp * 10, "seed": seed,
              "steps_run": len(recs) - 1, "policy": pol.name, "launch_seed": launch_seed}
        save_stream(out / "stream.jsonl.gz", Stream(recs, meta=sm))
        record["stream"] = str(out / "stream.jsonl.gz")
        if a.policy.startswith("replay:"):
            rec0 = read_action_log(a.policy[7:].split(",")[0])
            cmp_ = compare_with_record(rec0, out / "actions.jsonl", record.get("replay_stream"), recs)
            (out / "compare.json").write_text(json.dumps(cmp_, indent=1, default=str), encoding="utf-8")
            record["compare"] = {k: cmp_[k] for k in ("equal", "first_diff", "obs_sha_compared", "obs_sha_differ",
                                                       "applied_compared", "applied_differ", "full_obs_compared", "full_obs_differ")}
        status = "complete"
    except BaseException as ex:                                      # noqa: BLE001
        status = f"stopped {type(ex).__name__}: {repr(ex)[:300]}"
        log(status)
        raise
    finally:
        if env is not None:
            L.close_launch(env, lrec)
            record["launch_record"] = {k: lrec.get(k) for k in ("n", "server_log", "server_log_sha256", "server_log_bytes", "ended", "close_error")}
        record["leftover_game_check"] = kill_checked(ident) if ident else None
        record["leftover_after"] = game_processes()
        record["status"] = status
        record["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (out / "run.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
        log(f"run record {out / 'run.json'} status {status}")
    print(json.dumps({"status": status, "out": str(out), "steps_run": record.get("steps_run"), "compare": record.get("compare")}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
