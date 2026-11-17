"""Contract 1.4 pilot runner: one short game launch per call (plan section 4, step 5).

    python -m ufa.c14_pilot <game> --mode noop|press|fov --groups off|default|default_se
                            [--c14] [--layer] --seed S --steps N --out run.json

* ``noop``   1.3 random body actions (``RandomBody(seed)``), zoom and drop never pressed. Without
             ``--c14`` it drives the plain ``UfaEnv`` (the existing path). With ``--c14`` it drives
             ``UfaEnv14`` with the group ``contract_1_4`` added to the same base groups. The
             per step hash of ``info["obs"]`` (the stripped observation the policy and coach see)
             of the two runs must be equal: the live no-op proof (f).
* ``press``  ``RandomBody14(seed)`` through ``UfaEnv14`` with the group on: zoom and drop pressed at
             probability 0.5. On a game that does not declare them, the stripped stream must equal the
             ``noop`` stream of the same seed (the recorded no-op (g)) and the zeroed presses are
             counted. Every full observation is checked by ``EpisodeValidator14``.
* ``fov``    sandstorm_cla_go only, ruling 6 test, group on, the game's own range mode: the AWP is
             bought through the game's own ``Game.buy`` (range mode: infinite money, buy anywhere, the
             shipped practice range), then a fixed zoom script; fov must narrow while zoom is held.
             Also checks that zoom on the knife does no heavy attack and that drop drops the AWP.

Seeds: practice seeds outside every registered block (the rounds use 300000 and up, every used seed
is at most 239,999). The record carries ``ufa_contract`` "1.3" and ``ufa_contract_ext`` "1.4".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from . import CONTRACT_VERSION
from .adapter_fixes import DEFAULT_GROUPS
from .contract import Action
from .contract_1_4 import (CONTRACT_VERSION_1_4, Action14, EpisodeValidator14, claimed_1_4,
                           validate_capabilities_1_4, zoom_fov_check)
from .registry import load_adapter_class

BASE_GROUPS = {"off": [], "default": list(DEFAULT_GROUPS), "default_se": list(DEFAULT_GROUPS) + ["scale_estimate"]}
SHARED = {
    "sandstorm_cla_go": [Path(r"D:\fps-slr\adapters\work\R49872\src"),
                         Path(r"D:\fps-slr\adapters\work\R49872\hook_manifest.json")],
    "godot_small_fps": [Path(r"D:\fps-slr\adapters\work\R48774\game")],
}


def canon(o: Any) -> str:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=str)


def sha(o: Any) -> str:
    return hashlib.sha256(canon(o).encode()).hexdigest()


def tree_hash(p: Path, skip_dirs: tuple[str, ...] = ()) -> dict[str, Any]:
    if p.is_file():
        return {"sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "files": 1}
    if not p.exists():
        return {"missing": True}
    h = hashlib.sha256()
    n = 0
    for f in sorted(x for x in p.rglob("*") if x.is_file()):
        rel = f.relative_to(p).as_posix()
        if any(rel.startswith(d + "/") for d in skip_dirs):
            continue
        h.update(rel.encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
        n += 1
    return {"sha256": h.hexdigest(), "files": n}


def shared_hashes(game: str) -> dict[str, Any]:
    out = {}
    for p in SHARED.get(game, []):
        out[str(p)] = tree_hash(p)
        if p.is_dir():
            out[str(p) + " (without .godot)"] = tree_hash(p, (".godot",))
    return out


def run(args: argparse.Namespace) -> dict[str, Any]:
    from .coach.coach import RandomBody
    from .env import UfaEnv
    from .env_1_4 import UfaEnv14
    from .random_body_1_4 import RandomBody14

    groups = list(BASE_GROUPS[args.groups]) + (["contract_1_4"] if args.c14 else [])
    config: dict[str, Any] = {"adapter_fixes": groups}
    if args.game == "sandstorm_cla_go" and args.buy:
        config["buy"] = ["kevlar"]
    # the adapter's own step cap, so a capped episode ends with done and an "unknown" outcome
    config["max_steps"] = args.steps
    if args.mode == "fov":
        config.update({"mode": "range"})
    if args.extra_config:
        config.update(json.loads(args.extra_config))
    cls = load_adapter_class(args.game)
    adapter = cls()
    inner = adapter
    if args.layer:
        from .humanlike import HumanLikeLayer
        adapter = HumanLikeLayer(adapter)
    rec: dict[str, Any] = {"ufa_contract": CONTRACT_VERSION, "ufa_contract_ext": CONTRACT_VERSION_1_4,
                           "game": args.game, "mode": args.mode, "groups": groups, "seed": args.seed,
                           "steps_cap": args.steps, "layer": bool(args.layer), "config": config,
                           "pid": os.getpid(), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "shared_before": shared_hashes(args.game)}
    use14 = args.c14
    env = (UfaEnv14 if use14 else UfaEnv)(adapter, config=config, max_steps=args.steps, launch_seed=args.seed)
    body = RandomBody14(None, args.seed) if args.mode == "press" else RandomBody(None, args.seed)
    t0 = time.monotonic()
    hashes, full_hashes, actions = [], [], []
    examples: dict[str, Any] = {}
    fovs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    try:
        _v, info = env.reset(seed=args.seed)
        caps = adapter.capabilities()
        rec["caps"] = caps
        rec["caps_problems_1_4"] = validate_capabilities_1_4(caps)
        rec["claims"] = list(claimed_1_4(caps))
        val = EpisodeValidator14(caps) if use14 else None
        hashes.append(sha(info["obs"]))
        if use14:
            full = info["obs_1_4"]
            full_hashes.append(sha(full))
            val(full)
            examples["reset"] = full
        if args.mode == "fov":
            script = fov_script(env, inner)
        n = 0
        done = False
        while n < args.steps and not done:
            if args.mode == "fov":
                a = script(n, info["obs"])
                if a is None:
                    break
            else:
                a = body(info["obs"])
            _v, r, term, trunc, info = env.step(a)
            actions.append(a.to_dict())
            hashes.append(sha(info["obs"]))
            if use14:
                full = info["obs_1_4"]
                full_hashes.append(sha(full))
                val(full)
                fovs.append((info.get("action_1_4") or {}, full))
                if n == min(40, args.steps - 1):
                    examples["step40"] = full
                if any(e.get("detail", {}).get("via") == "buy" for e in full.get("events", [])
                       if isinstance(e.get("detail"), dict)):
                    examples.setdefault("buy_event_step", {"step": n, "events": full["events"]})
            n += 1
            done = bool(term or trunc)
        rec["steps"] = n
        rec["wall_s"] = round(time.monotonic() - t0, 2)
        rec["done"] = done
        rec["last_obs_episode"] = info["obs"].get("episode")
        rec["obs_hashes"] = hashes
        rec["stream_sha256"] = sha(hashes)
        rec["actions_sha256"] = sha(actions)
        if use14:
            rec["full_stream_sha256"] = sha(full_hashes)
            rec["validator_problems"] = [list(p) for p in val.problems[:50]]
            rec["validator_problem_count"] = len(val.problems)
            rec["outcome"] = {"value": val.outcome, "step": val.outcome_step,
                              "last_episode": (info.get("obs_1_4") or {}).get("episode")}
            rec["zeroed_counts"] = info.get("zeroed_counts")
            rec["pressed_counts"] = info.get("pressed_counts")
            examples["last"] = info.get("obs_1_4")
            rec["examples"] = examples
            if args.mode == "fov":
                # ruling 6: held steps against the steps BEFORE the first zoom only (camera.fov is damped
                # and a release passes scope level 2, so steps after a release can still read narrow)
                first = next((i for i, (a, _f) in enumerate(fovs) if a.get("zoom")), len(fovs))
                held_awp = [(a, f) for a, f in fovs if a.get("zoom") and f["self"]["weapon"] == "awp"]
                rec["fov_check"] = zoom_fov_check(fovs[:first] + held_awp)
                rec["fov_check"]["baseline"] = "steps before the first zoom, held steps with the AWP"
                rec["fov_trace"] = [{"step": i, "zoom": a.get("zoom", 0), "drop": a.get("drop", 0),
                                     "fov": f["self"]["fov_deg"], "weapon": f["self"]["weapon"],
                                     "c14_zoom": f["extra"].get("c14_zoom"),
                                     "events": [e["type"] + ("/melee" if isinstance(e.get("detail"), dict)
                                                             and e["detail"].get("melee") else "")
                                                for e in f["events"]]}
                                    for i, (a, f) in enumerate(fovs)]
    finally:
        env.close()
    rec["shared_after"] = shared_hashes(args.game)
    rec["shared_unchanged"] = rec["shared_before"] == rec["shared_after"]
    return rec


def fov_script(env: Any, inner: Any):
    """Range mode script for sandstorm_cla_go. Buys the AWP through the game's own buy call (range mode:
    infinite money, buy anywhere), then: 6 steps zoom 0, 10 zoom 1, 6 zoom 0, then knife (next_weapon
    until the knife) with zoom 1 for 6 steps, then back to the AWP and drop it."""
    cdp = inner._need()
    r = cdp.eval("(function(){var g=Engine.game,P=g.player;var ok=g.buy(P,'awp',true);"
                 "return JSON.stringify({ok:ok,primary:P.inv.primary?P.inv.primary.id:null,slot:P.slot});})()")
    inner.c14_fov_buy = json.loads(r)
    plan: list[Action14] = []
    plan += [Action14()] * 6
    plan += [Action14(zoom=1)] * 10
    plan += [Action14()] * 6
    state = {"phase": -1, "k": 0, "base": 0}

    def step(n: int, obs: dict[str, Any]) -> Action14 | None:
        w = (obs.get("self") or {}).get("weapon")
        if state["phase"] == -1:                      # cycle until the AWP is in hand
            if w == "awp":
                state["phase"], state["base"] = -2, n
            else:
                state["k"] += 1
                if state["k"] > 40:
                    return None
                return Action14(next_weapon=1) if state["k"] % 3 == 1 else Action14()
        if state["phase"] == -2:                      # the fixed zoom plan
            i = n - state["base"]
            if i < len(plan):
                return plan[i]
            state["phase"], state["k"] = 0, 0
        if state["phase"] == 0:                       # cycle to the knife
            if w == "knife":
                state["phase"], state["k"] = 1, 0
                return Action14(zoom=1)
            state["k"] += 1
            return Action14(next_weapon=1) if state["k"] % 3 == 1 else Action14()
        if state["phase"] == 1:                       # zoom held on the knife
            state["k"] += 1
            if state["k"] < 6:
                return Action14(zoom=1)
            state["phase"], state["k"] = 2, 0
            return Action14()
        if state["phase"] == 2:                       # back to the AWP
            if w == "awp":
                state["phase"], state["k"] = 3, 0
                return Action14(drop=1)
            state["k"] += 1
            if state["k"] > 40:
                return None
            return Action14(next_weapon=1) if state["k"] % 3 == 1 else Action14()
        state["k"] += 1
        return Action14() if state["k"] < 6 else None

    return step


#: The pairs the batch must make equal (stripped stream hashes), and the press runs whose stripped
#: stream must equal a noop run because the game declares neither zoom nor drop (recorded no-op).
EQUAL_PAIRS = [("gsf_noop_off_off", "gsf_noop_off_on"), ("gsf_noop_def_off", "gsf_noop_def_on"),
               ("gsf_noop_def_off", "gsf_press_def_on"),
               ("unv_noop_off_off", "unv_noop_off_on"), ("unv_noop_dse_off", "unv_noop_dse_on"),
               ("unv_noop_dse_off", "unv_press_dse_on"),
               ("ssc_noop_off_off", "ssc_noop_off_on"), ("ssc_noop_def_off", "ssc_noop_def_on")]


def compare(d: Path) -> dict[str, Any]:
    """Read every run record in ``d`` and check the equal pairs, validation, shared copies and fov."""
    recs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in d.glob("*.json")}
    out: dict[str, Any] = {"pairs": [], "runs": {}}
    for a, b in EQUAL_PAIRS:
        if a in recs and b in recs:
            ha, hb = recs[a]["obs_hashes"], recs[b]["obs_hashes"]
            first = next((i for i, (x, y) in enumerate(zip(ha, hb)) if x != y), None)
            out["pairs"].append({"a": a, "b": b, "equal": ha == hb, "steps": [len(ha), len(hb)],
                                 "first_difference": first})
        else:
            out["pairs"].append({"a": a, "b": b, "equal": None, "missing": [x for x in (a, b) if x not in recs]})
    for k, r in recs.items():
        out["runs"][k] = {"steps": r.get("steps"), "wall_s": r.get("wall_s"),
                          "validator_problem_count": r.get("validator_problem_count"),
                          "caps_problems_1_4": r.get("caps_problems_1_4"), "claims": r.get("claims"),
                          "outcome": r.get("outcome"), "zeroed": r.get("zeroed_counts"),
                          "shared_unchanged": r.get("shared_unchanged"), "fov_check": r.get("fov_check")}
    return out


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "compare":
        res = compare(Path(argv[1]))
        print(json.dumps(res, indent=1, default=str))
        return 0 if all(p["equal"] for p in res["pairs"]) else 1
    ap = argparse.ArgumentParser()
    ap.add_argument("game")
    ap.add_argument("--mode", choices=("noop", "press", "fov"), default="noop")
    ap.add_argument("--groups", choices=tuple(BASE_GROUPS), default="off")
    ap.add_argument("--c14", action="store_true")
    ap.add_argument("--layer", action="store_true")
    ap.add_argument("--buy", action="store_true", help="sandstorm: opt in armour purchase (press runs)")
    ap.add_argument("--extra-config", default=None)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--steps", type=int, default=150)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.mode in ("press", "fov") and not a.c14:
        ap.error("press and fov need --c14")
    if 200_000 <= a.seed < 1_000_000:
        ap.error("seed inside the registered range; use a practice seed (>= 1,000,000)")
    rec = run(a)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rec, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: rec.get(k) for k in ("game", "mode", "groups", "steps", "wall_s", "stream_sha256",
                                               "validator_problem_count", "outcome", "zeroed_counts",
                                               "shared_unchanged", "fov_check")}, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
