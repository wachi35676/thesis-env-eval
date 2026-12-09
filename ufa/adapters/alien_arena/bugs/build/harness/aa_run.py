"""aa_run.py: ONE launch of Alien Arena on a named build, with an armed list, a policy, a seed and a step count.

Bug worker for alien_arena, 2026-12-03. Adapted from the Open Quartz harness poc_run.py (D:/wt/oq-poc/harness). The launch path is the CORE
path (adapter ufa.adapters.alien_arena.adapter after core_reflex.games.register_plan, lane values by module constants, contract 1.4 behind
layer 1.1, aim helper 1.0, adapter fix contract_1_4), except that the check that refuses ded_path and ufa_bugs is not used (this harness
sets them). Every game process takes the shared launch gate first. Builds (--build): clean (the adapter default /root/ufa-R16166/build/source/alienarena-ded, the CORE clean pin) | hook | patched | sabotage | dir:/wsl/path/alienarena-ded
(hook, patched, sabotage are /root/ufa-bugs-alien_arena/<name>/build/source/alienarena-ded, built by build_tree_b.sh).
Policies: noop | scripted:<script.json> | replay:<action log .jsonl>[,<stream .jsonl.gz>]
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
ROOT = HARNESS.parent
RUNS = Path("D:/fps-slr/bugs-2026-12/alien_arena/runs")
WORK = r"D:\fps-slr\bugs-2026-12\alien_arena\work"

BLOCKS = {
    # Inside the CORE lane of the game (TCP/UDP 45080..45099, display 403); the adapter picks a free TCP port from PORT_LO (up to PORT_HI, exclusive) and a UDP game port above it.
    # CORE runs alien_arena nowhere at the time of these runs (its units are finished, checked with pgrep before every launch).
    "A": {"PORT_LO": 45090, "PORT_HI": 45100, "XVFB_DISPLAY": 403, "WORK_WIN": WORK},
}
#: every user dir, display and port range some OTHER lane is known to use. A run that would touch one is refused.
FOREIGN_USERDIRS = ()
FOREIGN_DISPLAYS = (0,)
FIXES = ["contract_1_4"]
GAME = "alien_arena"
_GATE_MOD = None
LAUNCH_AIM = "1.0"

BUILD_ROOT = "/root/ufa-bugs-alien_arena"
CLEAN_DED = "/root/ufa-R16166/build/source/alienarena-ded"
RT_CFG = "/root/ufa-R16166/rt/arena/ufa_env.cfg"


def wsl(script: str, timeout: float = 60.0) -> str:
    r = subprocess.run(["wsl.exe", "-d", "Ubuntu", "--exec", "bash", "-c", script], capture_output=True, text=True,
                       timeout=timeout, creationflags=NOWIN)
    return (r.stdout or "").strip()


def sha256_file(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ------------------------------------------------------------------ build name -> WSL progs dir
def resolve_build(spec: str) -> tuple[str, str | None]:
    """(label, WSL path of the dedicated server binary, or None for the adapter default = the CORE clean pin)."""
    if spec == "clean":
        return "clean", None
    if spec.startswith("dir:"):
        return spec, spec[4:]
    if spec in ("hook", "patched", "patchedB", "sabotage"):
        return spec, f"{BUILD_ROOT}/{spec}/build/source/alienarena-ded"
    raise SystemExit(f"unknown build {spec!r}")


# ------------------------------------------------------------------ isolation
def apply_block(adapter, block: str) -> dict:
    """Set the lane constants on every module of the adapter's class chain that defines them, then assert."""
    res = dict(BLOCKS[block])
    if res["XVFB_DISPLAY"] in FOREIGN_DISPLAYS:
        raise SystemExit("block collides with a foreign lane")
    done: dict = {}
    for cls in type(adapter).__mro__:
        mod = sys.modules.get(cls.__module__)
        if mod is None:
            continue
        for k, v in res.items():
            if hasattr(mod, k):
                setattr(mod, k, v)
                done[f"{cls.__module__}.{k}"] = v
    miss = [k for k in res if not any(x.endswith("." + k) for x in done)]
    if miss:
        raise SystemExit(f"adapter defines no {miss}; cannot isolate")
    for cls in type(adapter).__mro__:
        mod = sys.modules.get(cls.__module__)
        for k, v in res.items():
            if mod is not None and hasattr(mod, k):
                assert getattr(mod, k) == v, (cls.__module__, k)
    return done


def foreign_progs() -> dict:
    """Read only: sha256 of the CORE clean server and of the shared runtime cfg the adapter rewrites at every launch (recorded before and after)."""
    return {"clean_server": wsl(f"sha256sum {CLEAN_DED} | cut -c1-16"), "rt_cfg_before_launch_rewrite": wsl(f"sha256sum {RT_CFG} | cut -c1-16")}


def preflight(block: str, log) -> dict:
    """Machine rules: free physical >= 10 GiB and free virtual >= 15 GiB (wait and re-measure, never launch under
    them); our ports free (Windows bind test and WSL ss); display lock absent; no other process of ours on this block."""
    from ufa.reflex.machine import memory
    b = BLOCKS[block]
    t0 = time.time()
    while True:
        v, p = memory()
        if v is not None and p is not None and p >= 4 * GIB and v >= 10 * GIB:   # the framework runner rule (API.md section 7), the shared gate adds its own
            mem = {"free_virtual_gib": round(v / GIB, 2), "free_physical_gib": round(p / GIB, 2)}
            break
        log(f"memory low: virtual {v and round(v / GIB, 2)} physical {p and round(p / GIB, 2)}; waiting 60 s")
        if time.time() - t0 > 3600:
            raise SystemExit("memory stayed low for one hour; stopping")
        time.sleep(60)
    lo, hi = b["PORT_LO"], b["PORT_HI"] - 1
    ss = wsl("ss -H -ltnu 2>/dev/null")
    busy = []
    for ln in ss.splitlines():
        for tok in ln.split():
            if ":" in tok:
                try:
                    port = int(tok.rsplit(":", 1)[1])
                except ValueError:
                    continue
                if lo <= port <= hi:
                    busy.append(ln.strip())
    netstat = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, creationflags=NOWIN).stdout
    for ln in netstat.splitlines():
        cols = ln.split()
        if len(cols) < 3 or cols[0] not in ("TCP", "UDP"):
            continue
        if "TIME_WAIT" in cols:          # a closed connection of an earlier run of ours; the hook binds with SO_REUSEADDR and the adapter skips a busy port
            continue
        try:
            port = int(cols[1].rsplit(":", 1)[1])          # the LOCAL address only (a TIME_WAIT of a client socket does not block us)
        except (ValueError, IndexError):
            continue
        if lo <= port <= hi:
            busy.append("win: " + ln.strip())
    if busy:
        raise SystemExit(f"ports of block {block} are not free: {busy[:3]}")
    lock = wsl(f"test -e /tmp/.X{b['XVFB_DISPLAY']}-lock && echo LOCK || echo free")
    if "LOCK" in lock:
        raise SystemExit(f"display lock /tmp/.X{b['XVFB_DISPLAY']}-lock exists")
    ours = wsl("pgrep -fc '[a]lienarena-ded' || true")
    n_ours = int(ours.split()[-1]) if ours.split() else 0
    if n_ours >= 1:
        raise SystemExit(f"{n_ours} alien arena server process(es) already running (one at a time: the adapter's cfg file is shared)")
    return {"memory": mem, "ports_free": f"{lo}..{hi}", "display_lock": "absent",
            "our_game_processes_running": n_ours}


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


def make_env_poc(adapter, block, progs_dir, armed, launch_seed, unit_dir, aids=None):
    """The trial's ``make_env`` with the bug keys allowed (see the module text)."""
    from ufa.env_1_4 import UfaEnv14
    from ufa.humanlike_v1_1 import LAYERS
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.reflex import aim_v2
    why = L.env_problem()
    if why:
        raise SystemExit(why)
    n, log = L.next_log_path(unit_dir)
    cfg = {"adapter_fixes": list(FIXES), "max_steps": 0, P.LOG_KEY: str(log)}
    if progs_dir:
        cfg["ded_path"] = progs_dir          # the adapter's own key for a build's server binary (a bug harness only; CORE's check refuses it)
    if armed:
        cfg["ufa_bugs"] = list(armed)
    for k, v in (aids or {}).items():              # setup aids, validation runs only (bots, skill, maxplayers); recorded in run.json
        cfg[k] = int(v)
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
    inner = getattr(layer, "inner", None)
    rec["adapter_ded_path"] = (getattr(inner, "cfg", {}) or {}).get("ded_path")
    return e, rec


def cmdline_of(ident) -> dict:
    """The command line the engine process actually received, decoded from the recorded identity."""
    import base64
    if not ident or not ident.get("cmdline_b64"):
        return {}
    parts = base64.b64decode(ident["cmdline_b64"]).split(b"\0")
    args = [x.decode("utf-8", "replace") for x in parts if x]
    out = {"argv": args}
    if "ufa_bugs" in args:
        i = args.index("ufa_bugs")
        out["ufa_bugs_received"] = args[i + 1] if i + 1 < len(args) else None
    else:
        out["ufa_bugs_received"] = None
    if "-userdir" in args:
        out["userdir_received"] = args[args.index("-userdir") + 1]
    return out


def parse_crc(lines) -> list:
    """Numbers the engine's own log gives next to the word progs (the phase A table calls it the progs CRC)."""
    import re
    out = []
    for ln in lines:
        if "progs" in ln.lower():
            out += re.findall(r"crc\D{0,6}(-?\d+)", ln, flags=re.I)
            out += re.findall(r"(-?\d+)\s+crc", ln, flags=re.I)
    return out


def engine_log_lines(path: Path) -> list[str]:
    out = []
    try:
        for ln in path.read_bytes().decode("utf-8", errors="replace").splitlines():
            low = ln.lower()
            if "progs" in low or "crc" in low:
                out.append(ln.strip()[:240])
    except OSError:
        pass
    return out[:40]


# ------------------------------------------------------------------ compare (replay policy)
def compare_with_record(rec, new_log_path, stream_path, my_stream_records) -> dict:
    from ufa.r1f.actionlog import comparable, obs_sha, read_action_log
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


# ------------------------------------------------------------------ main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--build", required=True)
    ap.add_argument("--armed", default="", help="comma list of cause ids, default none")
    ap.add_argument("--policy", required=True)
    ap.add_argument("--seed", type=int, default=None, help="episode seed (replay: from the action log)")
    ap.add_argument("--launch-seed", type=int, default=None, help="launch seed (default the episode seed)")
    ap.add_argument("--steps", type=int, default=None, help="steps (replay: the recorded count)")
    ap.add_argument("--block", choices=sorted(BLOCKS), default="A")
    ap.add_argument("--out", default=None)
    ap.add_argument("--tag", default="")
    ap.add_argument("--bots", type=int, default=None, help="setup aid: bot count (adapter default 3)")
    ap.add_argument("--skill", type=int, default=None, help="setup aid: bot skill (adapter default 1)")
    ap.add_argument("--maxplayers", type=int, default=None, help="setup aid: maxplayers (adapter default 4)")
    a = ap.parse_args(argv)
    aids = {k: v for k, v in (("bots", a.bots), ("skill", a.skill), ("maxplayers", a.maxplayers)) if v is not None}

    for k in list(os.environ):
        if k.startswith("UFA_BUG") or k == "UFA_ADAPTER_FIXES":
            del os.environ[k]
    from ufa.r1f import launch_f as L
    from ufa.r1f import plan_f as P
    from ufa.r1f.actionlog import RecordingEnv
    from ufa.r1f.pidkill import identity, kill_checked
    from ufa.registry import load_adapter_class
    from ufa.bugs.stream import Stream, save_stream

    label, progs_dir = resolve_build(a.build)
    armed = [x for x in a.armed.split(",") if x]
    run_id = time.strftime("%Y%m%d-%H%M%S") + (f"-{a.tag}" if a.tag else "")
    out = Path(a.out) if a.out else RUNS / run_id
    out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "poc_run.log", "a", encoding="utf-8")

    def log(m):
        s = time.strftime("%H:%M:%S ") + m
        print(s, flush=True)
        logf.write(s + "\n")
        logf.flush()

    seed, launch_seed, steps, meta_aim = a.seed, a.launch_seed, a.steps, LAUNCH_AIM
    if a.policy.startswith("replay:"):
        from ufa.r1f.actionlog import read_action_log
        arec = read_action_log(a.policy[7:].split(",")[0])
        m = arec["meta"]
        seed = int(m["seed"]) if seed is None else seed
        launch_seed = int(m["launch_seed"]) if launch_seed is None else launch_seed
        steps = max(arec["intended"] or [0]) if steps is None else steps
        meta_aim = m.get("aim_helper", LAUNCH_AIM)
        if meta_aim != LAUNCH_AIM:
            raise SystemExit(f"the recorded episode used aim helper {meta_aim}; this harness launches {LAUNCH_AIM}")
    if seed is None:
        raise SystemExit("--seed is required")
    launch_seed = seed if launch_seed is None else launch_seed
    steps = 1000 if steps is None else steps

    record = {"run_id": run_id, "build": a.build, "build_label": label, "progs_dir": progs_dir, "armed": armed,
              "policy": a.policy, "seed": seed, "launch_seed": launch_seed, "steps_requested": steps,
              "block": a.block, "block_values": {k: list(v) if isinstance(v, tuple) else v
                                                  for k, v in BLOCKS[a.block].items()},
              "fixes": FIXES, "aim_helper": LAUNCH_AIM, "layer": P.LAYER_VERSION, "contract": P.CONTRACT,
              "started": time.strftime("%Y-%m-%d %H:%M:%S"), "out": str(out), "setup_aids": aids}
    ded = progs_dir or CLEAN_DED
    record["server_binary"] = ded
    record["server_binary_sha256"] = (wsl(f"sha256sum {ded}").split() or [None])[0]
    if not record["server_binary_sha256"]:
        raise SystemExit(f"no server binary {ded}")

    from core_reflex import games as _G
    _G.register_plan(GAME)
    adapter = load_adapter_class(P.GAMES[GAME]["adapter_module"])()
    record["isolation"] = apply_block(adapter, a.block)
    pre = preflight(a.block, log)
    record["preflight"] = pre
    import importlib.util as _iu
    global _GATE_MOD
    if _GATE_MOD is None:                           # load the gate once per process, so a batch keeps its slot (acquire is idempotent per module)
        _gf = Path("D:/wt/core-reflex/core_reflex/launch_gate.py")
        _sp = _iu.spec_from_file_location("core_launch_gate", _gf)
        _GATE_MOD = _iu.module_from_spec(_sp)
        _sp.loader.exec_module(_GATE_MOD)
    _gm = _GATE_MOD
    _slot = _gm.acquire(log, game=GAME, tag=f"bugs alien_arena {a.tag or run_id}", limit_s=3600)
    record["gate"] = {"version": _gm.GATE_VERSION, "free_virtual_gib": _slot.get("free_virtual_gib"),
                      "free_physical_gib": _slot.get("free_physical_gib"), "others_held": _slot.get("others_held")}
    record["foreign_progs_before"] = foreign_progs()
    t_epoch = wsl("date +%s")
    record["wsl_epoch_before"] = t_epoch
    log(f"launch build={label} armed={armed} policy={a.policy} seed={seed} launch_seed={launch_seed} "
        f"steps={steps} block={a.block} pre={pre}")
    env = lrec = ident = None
    status = "started"
    recs = []
    try:
        t0 = time.time()
        env, lrec = make_env_poc(adapter, a.block, progs_dir, armed, launch_seed, out, aids)
        record["launch_s"] = round(time.time() - t0, 1)
        pid = linux_pid(env)
        ident = identity(pid) if pid else None
        record["linux_pid_identity"] = ident
        record["adapter_ded_path"] = lrec.get("adapter_ded_path")
        if (progs_dir or None) != (record["adapter_ded_path"] or None):
            raise RuntimeError(f"the adapter was given server {record['adapter_ded_path']}, the build is {progs_dir}")
        record["cmdline_received"] = cmdline_of(ident)
        # the bug list reaches the engine as the environment variable UFA_BUGS (adapter.py _boot), so read it from the process itself
        record["ufa_bugs_received"] = wsl(f"tr '\\0' '\\n' < /proc/{pid}/environ 2>/dev/null | grep '^UFA_BUGS=' | head -1 || true") if pid else None
        record["engine_crc_lines"] = engine_log_lines(Path(lrec["server_log"]))
        record["progs_crc_from_engine_log"] = parse_crc(record["engine_crc_lines"])
        caps = env.capabilities()
        pol, pextra = make_policy(a.policy, caps)
        record.update(pextra)
        rec_env = RecordingEnv(env)
        meta = {"label": "poc", "experiment": "H467", "unit": f"poc:{run_id}", "game": GAME, "policy": pol.name,
                "group": 0, "episode": 0, "seed": seed, "aim_helper": LAUNCH_AIM, "launch_seed": launch_seed,
                "attempt": 0, "build": label, "armed": armed}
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
        sm = {"label": "poc", "build": label, "armed": armed, "group": 0, "episode": 0, "seed": seed,
              "steps_run": len(recs) - 1, "policy": pol.name, "launch_seed": launch_seed}
        save_stream(out / "stream.jsonl.gz", Stream(recs, meta=sm))
        record["stream"] = str(out / "stream.jsonl.gz")
        if a.policy.startswith("replay:"):
            from ufa.r1f.actionlog import read_action_log
            rec0 = read_action_log(a.policy[7:].split(",")[0])
            cmp_ = compare_with_record(rec0, out / "actions.jsonl", record.get("replay_stream"), recs)
            (out / "compare.json").write_text(json.dumps(cmp_, indent=1, default=str), encoding="utf-8")
            record["compare"] = {k: cmp_[k] for k in ("equal", "first_diff", "obs_sha_compared", "obs_sha_differ",
                                                       "applied_compared", "applied_differ", "full_obs_compared",
                                                       "full_obs_differ")}
        status = "complete"
    except BaseException as ex:                                      # noqa: BLE001
        status = f"stopped {type(ex).__name__}: {repr(ex)[:300]}"
        log(status)
        raise
    finally:
        if env is not None:
            L.close_launch(env, lrec)
            record["launch_record"] = {k: lrec.get(k) for k in ("n", "server_log", "server_log_sha256",
                                                                "server_log_bytes", "ended", "close_error")}
            record["engine_log_progs_lines"] = engine_log_lines(Path(lrec["server_log"]))
            record["server_log_tail"] = lrec.get("server_log_tail")
        left = kill_checked(ident) if ident else None
        record["leftover_game_check"] = left
        record["foreign_progs_after"] = foreign_progs()
        record["foreign_progs_unchanged"] = record["foreign_progs_before"] == record["foreign_progs_after"]
        import ufa.bugs.scripted as _sc
        record["scripted_py_sha256"] = sha256_file(_sc.__file__)
        record["clean_build_dir_changed"] = wsl(
            f"find /root/ufa-R16166/build/source -maxdepth 1 -newermt @{t_epoch or 0} -type f 2>/dev/null | head -20")
        record["leftover_alien_processes"] = wsl("pgrep -fc '[a]lienarena-ded' || true")
        record["status"] = status
        record["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (out / "run.json").write_text(json.dumps(record, indent=1, default=str), encoding="utf-8")
        log(f"run record {out / 'run.json'} status {status}")
    print(json.dumps({"status": status, "out": str(out), "steps_run": record.get("steps_run"),
                      "compare": record.get("compare")}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
