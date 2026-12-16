r"""nz_run.py: launches of Nazi Zombies: Portable on a named build for the bug phase (worker bugs-nazi_zombies_portable, 2026-12-03).

The launch path is the one CORE plays with (fresh() of core_reflex/run.py at the frozen tag): the adapter class from
ufa.r1f.plan_f.GAMES[game]["adapter_module"] after core_reflex.games.register_plan, the lane by oq_trial.isolation.apply,
contract 1.4 behind human-like layer 1.1 with aim helper 1.0 (UfaEnv14 and aim_v2.make_layer exactly as launch_f.make_env),
except that launch_f.check_launch_config is not used, because that check exists to refuse the bug keys that this harness sets
(copied from D:\wt\oq-poc\harness\poc_run.py, the Open Quartz proof of concept). The ONLY differences from a CORE launch are
the served build (game_root and manifest) and the armed list (ufa_bugs with bugs_masks), both delivered by the adapter's own route.

Builds: shipped | hook (the hook only build, equal to the shipped pin) | patched | sabotage
Policies: noop | random | scripted:<script.json> | replay:<actions.jsonl>

Every launch takes the shared gate (core_reflex/launch_gate.py) before the game starts and holds its slot until the process ends.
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

GAME = "nazi_zombies_portable"
HARNESS = Path(__file__).resolve().parent
LANE = {"PORT_BLOCK": (45370, 45380), "XVFB_DISPLAY": 417}          # inside the game's CORE lane (45360..45379, display 417)
GAME_ROOT = "/root/ufa-N0305/bugs/bugs2612/game"
BUILDS = {
    "shipped": {},
    "hook": {},                                                      # the hook only build IS the shipped pin (proved by hash)
    "patched": {"game_root": GAME_ROOT, "manifest": "nzp_patched.fmf"},
    "sabotage": {"game_root": GAME_ROOT, "manifest": "nzp_sab.fmf"},
    "hookonly_rebuilt": {"game_root": GAME_ROOT, "manifest": "nzp_hookonly.fmf"},
    "patchedB": {"game_root": GAME_ROOT, "manifest": "nzp_patchedB.fmf"},        # 2026-12-03b rework set (21 candidates)
    "sabB": {"game_root": GAME_ROOT, "manifest": "nzp_sabB.fmf"},
    "patchedC": {"game_root": GAME_ROOT, "manifest": "nzp_patchedC.fmf"},        # 2026-12-04 rework set (20 candidates)
    "sabC": {"game_root": GAME_ROOT, "manifest": "nzp_sabC.fmf"},
    "patchedD": {"game_root": GAME_ROOT, "manifest": "nzp_patchedD.fmf"},        # 2026-12-07 more-bugs set (69 causes)
    "sabD": {"game_root": GAME_ROOT, "manifest": "nzp_sabD.fmf"},
    "patchedE": {"game_root": GAME_ROOT, "manifest": "nzp_patchedE.fmf"},        # 2026-12-08 repair set NZE (48 causes)
    "sabE": {"game_root": GAME_ROOT, "manifest": "nzp_sabE.fmf"},
}
SPEC = Path(os.environ.get("NZ_SPEC") or (Path(__file__).resolve().parents[1] / "ufa" / "adapters" / "nazi_zombies_portable" / "bugs" / "armed_set_2026-12-04.json"))  # NZ_SPEC: 2026-12-07 set
CATALOGUE = r"C:\Users\wasif\Documents\GitHub\thesis-bug-study\catalog\bugs-with-sources.csv"
FIXES = ["contract_1_4"]
LAUNCH_AIM = "1.0"
_GATE = None


def sha256_file(p) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def take_gate(log, tag):
    global _GATE
    f = Path(r"D:\wt\core-reflex\core_reflex\launch_gate.py")
    spec = importlib.util.spec_from_file_location("core_launch_gate", f)
    _GATE = importlib.util.module_from_spec(spec)
    sys.modules["core_launch_gate"] = _GATE
    spec.loader.exec_module(_GATE)
    return _GATE.acquire(log, game=GAME, tag=tag)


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
    if spec == "random":
        from ufa.bugs.policies import RandomPolicy
        return RandomPolicy(caps), {}
    kind, _, arg = spec.partition(":")
    if kind == "scripted":
        from ufa.bugs.scripted import ScriptedPolicy
        return ScriptedPolicy(caps, script=arg), {"script": arg, "script_sha256": sha256_file(arg)}
    if kind == "replay":
        return ReplayPolicy(arg), {"replay_actions": arg, "replay_actions_sha256": sha256_file(arg)}
    raise SystemExit(f"unknown policy {spec!r}")


def linux_pid(env):
    inner = getattr(getattr(env, "layer", None), "inner", None)
    ents = []
    for attr in ("_procs", "_game", "_server"):
        pg = getattr(inner, attr, None)
        ents += [e for e in getattr(pg, "_entries", []) if e.get("linux_pid")
                 and "xvfb" not in " ".join(map(str, e.get("argv") or [])).lower()]
    return int(ents[-1]["linux_pid"]) if ents else None


def masks():
    return json.loads(SPEC.read_text(encoding="utf-8"))["launch"]["config"]["bugs_masks"]


def make_env_nz(adapter, build, armed, launch_seed, unit_dir):
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    why = L.env_problem()
    if why:
        raise SystemExit(why)
    n, log = L.next_log_path(unit_dir)
    cfg = {"adapter_fixes": list(FIXES), "max_steps": 0, P.LOG_KEY: str(log), **BUILDS[build]}
    if armed:
        cfg["ufa_bugs"] = list(armed)
        cfg["bugs_masks"] = masks()
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": LAUNCH_AIM}, game=GAME,
                              aim_seed=launch_seed, strict=True)
    if type(layer) is not LAYERS[P.LAYER_VERSION]:
        raise RuntimeError("the layer is not exactly layer 1.1")
    rec = {"n": n, "game": GAME, "aim_helper": LAUNCH_AIM, "launch_seed": int(launch_seed), "server_log": str(log),
           "started": time.strftime("%Y-%m-%d %H:%M:%S"), "contract_env": "UfaEnv14", "config": {k: v for k, v in cfg.items() if k != "bugs_masks"}}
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
    return e, rec


def run_one(build, armed, policy, seed, launch_seed, steps, out, tag="", stop_on_oracle=None, log=print):
    """One launch, one episode. Returns the run record. stop_on_oracle: list of (oracle spec dict) checked every step, run ends at the first firing."""
    sys.path.insert(0, r"D:\wt\core-verify-arch\nazi_zombies_portable")
    from core_reflex import games as G
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.registry import load_adapter_class
    from ufa.bugs.stream import Stream, save_stream
    from oq_trial import isolation
    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES":
            del os.environ[k]
    G.register_plan(GAME)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    record = {"build": build, "armed": list(armed), "policy": policy, "seed": seed, "launch_seed": launch_seed, "steps_requested": steps,
              "lane": {k: list(v) if isinstance(v, tuple) else v for k, v in LANE.items()}, "fixes": FIXES, "aim_helper": LAUNCH_AIM,
              "layer": P.LAYER_VERSION, "contract": P.CONTRACT, "started": time.strftime("%Y-%m-%d %H:%M:%S"), "out": str(out), "tag": tag}
    adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
    isolation.VALUES[(GAME, "core")] = dict(LANE)
    record["isolation"] = isolation.apply(GAME, "core", adapter)
    g = take_gate(log, f"bugs {GAME} {tag}")
    record["gate"] = {k: g.get(k) for k in ("free_physical_gib", "free_virtual_gib", "reused") if k in g}
    env = lrec = ident = None
    status = "started"
    recs = []
    end_reason = None
    try:
        t0 = time.time()
        env, lrec = make_env_nz(adapter, build, armed, launch_seed, out)
        record["launch_s"] = round(time.time() - t0, 1)
        pid = linux_pid(env)
        ident = identity(pid) if pid else None
        record["linux_pid_identity"] = ident
        caps = env.capabilities()
        pol, pextra = make_policy(policy, caps)
        record.update(pextra)
        rec_env = RecordingEnv(env)
        meta = {"label": "bugs", "experiment": "bugs-2026-12", "unit": f"bugs:{tag}", "game": GAME, "policy": pol.name, "group": 0,
                "episode": 0, "seed": seed, "aim_helper": LAUNCH_AIM, "launch_seed": launch_seed, "attempt": 0, "build": build, "armed": list(armed)}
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
            if stop_on_oracle and t % 5 == 0:
                s = Stream(recs, meta={})
                if any(len(f(s)) for f in stop_on_oracle):
                    end_reason = "oracle fired"
                    break
        rec_env.end("complete")
        record["steps_run"] = len(recs) - 1
        record["end_reason"] = end_reason
        record["episode_wall_s"] = round(time.time() - t1, 2)
        sm = {"label": "bugs", "build": build, "armed": list(armed), "group": 0, "episode": 0, "seed": seed, "steps_run": len(recs) - 1,
              "policy": pol.name, "launch_seed": launch_seed}
        save_stream(out / "stream.jsonl.gz", Stream(recs, meta=sm))
        record["stream"] = str(out / "stream.jsonl.gz")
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
        record["status"] = status
        record["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (out / "run.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
        log(f"run record {out / 'run.json'} status {status}")
    return record


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--build", required=True, choices=sorted(BUILDS))
    ap.add_argument("--armed", default="")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--launch-seed", type=int, default=None)
    ap.add_argument("--steps", type=int, default=1000)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="")
    ap.add_argument("--stop-bug", default="", help="stop at the first firing of this cause's oracle (checked every 5 steps), body self")
    a = ap.parse_args(argv)
    armed = [x for x in a.armed.split(",") if x]
    stops = None
    if a.stop_bug:
        from ufa.bugs import Params
        from ufa.bugs.oracles import ORACLES
        from ufa.bugs.spec import load_armed_set
        import ufa.adapters.nazi_zombies_portable.bugs.custom_2026_12_03 as _c1                  # noqa: F401
        import ufa.adapters.nazi_zombies_portable.bugs.custom_2026_12_03b as _c2                 # noqa: F401
        aset = load_armed_set(SPEC, catalogue=CATALOGUE)
        orc = aset.cause(a.stop_bug).oracle
        stops = [lambda s, orc=orc: [f for f in ORACLES[orc["type"]](s, Params({}), orc) if str(f.body) == "self"]]
    run_one(a.build, armed, a.policy, a.seed, a.launch_seed if a.launch_seed is not None else a.seed, a.steps, a.out, a.tag, stop_on_oracle=stops)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
