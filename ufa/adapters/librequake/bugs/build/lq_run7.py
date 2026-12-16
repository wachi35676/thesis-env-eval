"""lq_run7.py (2026-12-07 more-bugs copy of lq_run.py): ONE launch of LibreQuake on a named build with an armed list, a policy, a seed and a step count.
bugs-librequake, 2026-12-03. Launch path of core_reflex.run fresh(): adapter class from plan_f.GAMES, lane by oq_trial.isolation values,
env by UfaEnv14 behind human-like layer 1.1 and aim helper 1.0 (what launch_f.make_env builds), except that check_launch_config is skipped
because it refuses data_dir, game, bugs_bits and ufa_bugs, which this harness sets (brief section 10 allows this in the harness).
usage: lq_run.py --build clean|hook|patched --armed ID,ID --policy noop|scripted:<json>|replay:<actions.jsonl> --seed N [--launch-seed N] --steps N --out DIR
Policies take an optional --aid 'give s 99' style console list (validation aids, recorded).
Changes against lq_run.py (2026-12-07): spec armed_set-2026-12-07.json, builds b1207-*, the guard mask is spread over the engine
cvars scratch1..scratch4 (24 bits each, global bit g -> scratch(g//24+1) bit g%24), sent by this harness before the episode map
load (the adapter is not given bugs_bits or ufa_bugs), a script label "console: <cmd>[; <cmd>]" runs those console commands
(validation aids, recorded in run.json) before the action of that step, and --until-script-end stops when the script is done."""
from __future__ import annotations
import argparse, hashlib, importlib.util, json, os, sys, time
from pathlib import Path

_GATE = None
GAME = "librequake"
LANE = {"PORT_BLOCK": (45400, 45420), "XVFB_DISPLAY": 419}
FIXES = ["contract_1_4"]
LAUNCH_AIM = "1.0"
BUILD_ROOT = "/root/ufa-R00045/bugs/b1207-{}/data"
SPEC = Path(__file__).resolve().parents[1] / "ufa/adapters/librequake/bugs/armed_set-2026-12-07.json"


def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_gate():
    f = Path(r"D:\wt\core-reflex\core_reflex\launch_gate.py")
    sp = importlib.util.spec_from_file_location("core_launch_gate", f)
    m = importlib.util.module_from_spec(sp); sp.loader.exec_module(m); return m


class Noop:
    name = "noop"
    def reset(self, seed): pass
    def __call__(self, obs):
        from ufa.contract import Action
        return Action()


class Replay:
    name = "replay"
    def __init__(self, path):
        from ufa.r1f.actionlog import read_action_log
        self.rec = read_action_log(path); self.t = 0
    def reset(self, seed): self.t = 0
    def __call__(self, obs):
        from ufa.contract import Action
        self.t += 1
        src = self.rec["intended"].get(self.t) or self.rec["applied"].get(self.t)
        return Action.from_dict(src) if src else Action()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", required=True); ap.add_argument("--armed", default="")
    ap.add_argument("--policy", required=True); ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--launch-seed", type=int, default=None); ap.add_argument("--steps", type=int, default=1000)
    ap.add_argument("--out", required=True); ap.add_argument("--aids", default="", help="semicolon list of console commands run after reset (validation aids)")
    ap.add_argument("--stop-on", default="", help="stop at the first event of this type with source self (e.g. kill)")
    ap.add_argument("--until-script-end", action="store_true")
    a = ap.parse_args(argv)
    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES": del os.environ[k]
    from ufa.r1f import launch_f as L, plan_f as P
    from ufa.r1f.actionlog import RecordingEnv, read_action_log
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.registry import load_adapter_class
    from ufa.bugs.stream import Stream, save_stream
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.reflex import aim_v2
    from oq_trial import isolation
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "lq_run.log", "a", encoding="utf-8")
    def log(m):
        s = time.strftime("%H:%M:%S ") + str(m); print(s, flush=True); logf.write(s + "\n"); logf.flush()
    launch_seed = a.seed if a.launch_seed is None else a.launch_seed
    armed = [x for x in a.armed.split(",") if x]
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    bits = spec["launch"]["config"]["bugs_bits"]
    rec = {"build": a.build, "armed": armed, "policy": a.policy, "seed": a.seed, "launch_seed": launch_seed, "steps_requested": a.steps,
           "lane": {k: list(v) if isinstance(v, tuple) else v for k, v in LANE.items()}, "started": time.strftime("%F %T"), "aids": a.aids}
    global _GATE
    if _GATE is None:
        _GATE = load_gate()
        g = _GATE.acquire(log, game=GAME, tag=f"bugs librequake harness {out.name}")
        rec["gate"] = {k: g.get(k) for k in ("free_virtual_gib", "free_physical_gib")}
    else:
        rec["gate"] = "slot held by this batch process"
    gate = _GATE
    from core_reflex import games as _games
    _games.register_plan(GAME)
    adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
    isolation.VALUES[(GAME, "core")] = dict(LANE)
    rec["isolation"] = isolation.apply(GAME, "core", adapter)
    n, slog = L.next_log_path(out)
    cfg = {"adapter_fixes": list(FIXES), "max_steps": 0, P.LOG_KEY: str(slog)}
    if a.build != "clean":
        cfg["data_dir"] = BUILD_ROOT.format(a.build); cfg["game"] = "ufabugs"
        rec["progs_sha256_source"] = None
    masks = [0, 0, 0, 0]
    for cid in armed:
        g = int(bits[cid]); masks[g // 24] |= 1 << (g % 24)
    rec["masks"] = masks
    layer = aim_v2.make_layer(adapter, {"humanlike_layer": P.LAYER_VERSION, "aim_helper": LAUNCH_AIM}, game=GAME, aim_seed=launch_seed, strict=True)
    assert type(layer) is LAYERS[P.LAYER_VERSION]
    lrec = {"n": n, "game": GAME, "aim_helper": LAUNCH_AIM, "launch_seed": launch_seed, "server_log": str(slog), "started": time.strftime("%F %T"), "contract_env": "UfaEnv14"}
    slog.touch()
    env = UfaEnv14(layer, config=cfg, max_steps=0, launch_seed=launch_seed)
    e = L.E14Env(env, layer)
    ident = None; status = "started"; recs = []
    try:
        e.reset(launch_seed)
        inner = getattr(layer, "inner", None)
        rec["adapter_progs_sha256"] = getattr(inner, "progs_sha256", None)
        ents = []
        for attr in ("_procs",):
            pg = getattr(inner, attr, None)
            ents += [x for x in getattr(pg, "_entries", []) if x.get("linux_pid") and "xvfb" not in " ".join(map(str, x.get("argv") or [])).lower()]
        ident = identity(int(ents[-1]["linux_pid"])) if ents else None
        rec["linux_pid_identity"] = ident
        caps = e.capabilities()
        rec["contract"] = caps.get("contract")
        kind, _, arg = a.policy.partition(":")
        if kind == "noop": pol = Noop()
        elif kind == "replay": pol = Replay(arg.split(",")[0])
        elif kind == "scripted":
            from ufa.bugs.scripted import ScriptedPolicy
            pol = ScriptedPolicy(caps, script=arg); rec["script_sha256"] = sha(arg)
        else: raise SystemExit(f"policy {a.policy}")
        rec_env = RecordingEnv(e)
        rec_env.begin(out / "actions.jsonl", {"label": "lq", "unit": f"lq:{out.name}", "game": GAME, "policy": pol.name, "group": 0, "episode": 0,
                      "seed": a.seed, "aim_helper": LAUNCH_AIM, "launch_seed": launch_seed, "attempt": 0, "build": a.build, "armed": armed})
        for j, m in enumerate(masks):
            inner._raw(f"C scratch{j + 1} {m}")
        pol.reset(a.seed)
        obs = rec_env.reset(a.seed)
        recs.append({"i": 0, "obs": obs, "action": None})
        for cmd in [c for c in a.aids.split(";") if c.strip()]:
            inner._raw("C " + cmd.strip())
        end = "steps"
        seen = 0; rec["console"] = []
        for t in range(1, a.steps + 1):
            act = pol(obs)
            tr = getattr(pol, "trace", [])
            for (_st, _idx, lab) in tr[seen:]:
                if lab.startswith("console:"):
                    for cmd in [c for c in lab[len("console:"):].split(";") if c.strip()]:
                        inner._raw("C " + cmd.strip()); rec["console"].append([t, cmd.strip()])
            seen = len(tr)
            if a.until_script_end and getattr(pol, "i", 0) >= len(getattr(pol, "_flat", [])) and t > 1:
                end = "script end"; break
            obs, _ = rec_env.step(act)
            ap_ = e.last_applied if hasattr(e, "last_applied") else getattr(env, "last_applied", None)
            recs.append({"i": t, "obs": obs, "action": ap_.to_dict() if ap_ is not None else None})
            if (obs.get("episode") or {}).get("done"):
                end = (obs.get("episode") or {}).get("reason") or "done"; break
            if a.stop_on and any(x.get("type") == a.stop_on and x.get("source") == "self" for x in obs.get("events", [])):
                end = "stop_on " + a.stop_on; break
        rec_env.end("complete")
        rec["steps_run"] = len(recs) - 1; rec["end"] = end
        save_stream(out / "stream.jsonl.gz", Stream(recs, meta={"label": "lq", "build": a.build, "armed": armed, "group": 0, "episode": 0, "seed": a.seed,
                                                                "steps_run": len(recs) - 1, "policy": pol.name, "launch_seed": launch_seed}))
        status = "complete"
    except BaseException as ex:
        status = f"stopped {type(ex).__name__}: {repr(ex)[:300]}"; log(status); raise
    finally:
        try:
            L.close_launch(e, lrec)
        except Exception as ex:
            log(f"close error {ex!r}")
        left = kill_checked(ident) if ident else None
        rec["leftover_check"] = left; rec["status"] = status; rec["ended"] = time.strftime("%F %T")
        rec["launch_record"] = {k: lrec.get(k) for k in ("server_log", "server_log_sha256", "ended")}
        (out / "run.json").write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"status": status, "out": str(out), "steps_run": rec.get("steps_run"), "end": rec.get("end")}))
    return 0


def batch(path):
    """A JSON list of argv lists, run one after another inside ONE process and ONE gate slot (one game process at a time)."""
    runs = json.loads(Path(path).read_text(encoding="utf-8"))
    for i, argv in enumerate(runs):
        out = Path(argv[argv.index("--out") + 1])
        if (out / "run.json").exists():
            print("skip (has run.json)", out); continue
        if out.exists():
            out.rename(out.with_name(out.name + time.strftime(".cut-%H%M")))
        try:
            main(argv)
        except BaseException as ex:
            print("run failed", out, repr(ex)[:200], flush=True)
    if _GATE is not None:
        _GATE.release()


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--batch":
        batch(sys.argv[2]); raise SystemExit(0)
    raise SystemExit(main())
