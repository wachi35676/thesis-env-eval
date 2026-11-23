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


BASE_COMMIT = "38218335"


def load_base_adapter_class(game: str) -> type:
    """The adapter class exactly as it stands at the branch's base commit (``git show``), for the live
    old-against-new comparison with the group off. Only adapter.py is taken from the base; every other
    module it imports is unchanged on this branch (the pin test proves it)."""
    import subprocess
    import types
    repo = Path(__file__).resolve().parents[1]
    src = subprocess.run(["git", "show", f"{BASE_COMMIT}:ufa/adapters/{game}/adapter.py"], cwd=repo,
                         capture_output=True, check=True).stdout.decode("utf-8")
    mod = types.ModuleType(f"_base_{game}_adapter")
    mod.__file__ = str(repo / "ufa" / "adapters" / game / "adapter.py")
    sys.modules[mod.__name__] = mod
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    return mod.ADAPTER_CLASS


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
    cls = load_base_adapter_class(args.game) if args.base else load_adapter_class(args.game)
    adapter = cls()
    inner = adapter
    if args.layer:
        from .humanlike import HumanLikeLayer
        adapter = HumanLikeLayer(adapter)
    rec: dict[str, Any] = {"ufa_contract": CONTRACT_VERSION, "ufa_contract_ext": CONTRACT_VERSION_1_4,
                           "game": args.game, "mode": args.mode, "groups": groups, "seed": args.seed,
                           "steps_cap": args.steps, "layer": bool(args.layer), "config": config,
                           "adapter_source": f"{BASE_COMMIT}:adapter.py" if args.base else "branch",
                           "pid": os.getpid(), "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                           "shared_before": shared_hashes(args.game)}
    use14 = args.c14
    env = (UfaEnv14 if use14 else UfaEnv)(adapter, config=config, max_steps=args.steps, launch_seed=args.seed)
    body = RandomBody14(None, args.seed) if args.mode == "press" else RandomBody(None, args.seed)
    t0 = time.monotonic()
    hashes, full_hashes, actions, actions13 = [], [], [], []
    c14_steps, zoom_presses, buy_events = 0, 0, 0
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
        script_end = None
        while n < args.steps and not done:
            if args.mode == "fov":
                # 2026-11-24 (H398, coordinator ruling): when the script has nothing more to do it no longer ends
                # the run. The episode runs on with the empty action until it is done, as the first trial's fov
                # run did, so check 7 can print its row. fov_trace (checks 6 and 9) keeps only the scripted
                # steps. Was: a = script(n, info["obs"]); if a is None: break
                a = script(n, info["obs"]) if script_end is None else None
                if a is None:
                    if script_end is None:
                        script_end = n
                    a = Action14()
            else:
                a = body(info["obs"])
            _v, r, term, trunc, info = env.step(a)
            actions.append(a.to_dict())
            a13d = (a.to_action_1_3() if hasattr(a, "to_action_1_3") else a).to_dict()
            actions13.append(a13d)
            hashes.append(sha(info["obs"]))
            if use14:
                full = info["obs_1_4"]
                full_hashes.append(sha(full))
                val(full)
                if script_end is None:    # H398: only the scripted steps go into the fov trace
                    fovs.append((info.get("action_1_4") or {}, full))
                buy_events += sum(1 for e in full.get("events", []) if isinstance(e.get("detail"), dict)
                                  and e["detail"].get("via") == "buy")
                cz = (full.get("extra") or {}).get("c14_zoom")
                if isinstance(cz, dict):
                    c14_steps += 1
                    zoom_presses += int(cz.get("presses") or 0)
                if n == min(40, args.steps - 1):
                    examples["step40"] = full
                if any(e.get("detail", {}).get("via") == "buy" for e in full.get("events", [])
                       if isinstance(e.get("detail"), dict)):
                    examples.setdefault("buy_event_step", {"step": n, "events": full["events"]})
            n += 1
            done = bool(term or trunc)
        rec["steps"] = n
        if args.mode == "fov":
            rec["fov_script_end_step"] = script_end     # H398: the step the script ended, None if it never did
        rec["wall_s"] = round(time.monotonic() - t0, 2)
        rec["done"] = done
        rec["last_obs_episode"] = info["obs"].get("episode")
        rec["obs_hashes"] = hashes
        rec["stream_sha256"] = sha(hashes)
        rec["actions_sha256"] = sha(actions)
        # the 1.3 part of every action: equal between a noop run (RandomBody) and a press run
        # (RandomBody14) of one seed when the 1.4 random body reproduces the 1.3 one (check 7)
        rec["actions13_sha256"] = sha(actions13)
        rec["c14_block_steps"] = c14_steps
        rec["buy_events_total"] = buy_events
        rec["zoom_presses_total"] = zoom_presses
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
            # 2026-11-21 (H301, student decision): the game names the player's knife "butterfly"
            # (pristine src/js/core.js:68 Settings default knife: 'butterfly', actor.js:35 and :77,
            # weapons.js:33-34), so the script waited for "knife" forever. Was: if w == "knife":
            if w == "butterfly":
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


#: Reviewer's seven (2026-11-17) and where each is checked here: (1) group off equals master, live:
#: check 1; (2) group on with zoom and drop at 0, stripped, equals group off, sandstorm zero zoom
#: presses: checks 2 and 8; (3) every observation passes the 1.4 validators, no unclaimed key: check 4
#: (the validator flags unclaimed keys); (4) sandstorm fov narrows and returns with the AWP, knife, drop,
#: c14 block every step: checks 6 and 9; (5) outcomes as ruled: check 7; (6) godot private and shared
#: hashes recorded: check 5; (7) the random body's 1.3 actions reproduce by seed: check 10, and offline in
#: ufa/tests/test_contract_1_4.py. Check 3 (recorded no-op) is extra.
#: The checks, each printed PASS or FAIL (or MISSING when a run is absent), each printed PASS or FAIL (or MISSING when a run is absent):
#: 1 the branch adapter with the group off plays exactly as the base commit's adapter; 2 group on,
#: stripped, equals group off; 3 undeclared zoom and drop change nothing and are counted; 4 every
#: group-on observation validates, with the expected claims and actions; 5 no shared hook-only copy
#: changes (and godot's private copy equals the shared one); 6 sandstorm zoom narrows the live fov,
#: the knife does no heavy attack, drop drops the AWP; 7 the outcome is set at every end (unknown at
#: the adapter's cap, won or lost at the game's own end) and the sandstorm purchase is a buy pickup.
GAMES = {"gsf": "godot_small_fps", "unv": "unvanquished", "ssc": "sandstorm_cla_go"}
DECLARES = {"gsf": {"zoom": False, "drop": False}, "unv": {"zoom": False, "drop": False},
            "ssc": {"zoom": True, "drop": True}, "astra": {"zoom": False, "drop": False}}
EXPECTED_CLAIMS = {
    "gsf": {"extra.move_state", "episode.outcome"},
    "unv": {"extra.move_state", "episode.outcome"},
    "ssc": {"extra.zone", "extra.move_state", "extra.objective", "events.pickup.via_buy", "episode.outcome"},
    "astra": {"extra.objective", "events.pickup.via_buy", "episode.outcome"},
}
BASEG = {"gsf": "def", "unv": "dse", "ssc": "def"}


def _eq(recs: dict[str, Any], a: str, b: str) -> tuple[str, str]:
    if a not in recs or b not in recs:
        return "MISSING", f"{a} or {b} absent"
    ha, hb = recs[a]["obs_hashes"], recs[b]["obs_hashes"]
    first = next((i for i, (x, y) in enumerate(zip(ha, hb)) if x != y), None)
    ok = ha == hb and len(ha) > 1
    return ("PASS" if ok else "FAIL"), f"{a} vs {b}: {len(ha)} and {len(hb)} hashes, first difference {first}"


def compare(d: Path) -> dict[str, Any]:
    recs = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in d.glob("*.json") if p.stem != "compare"}
    checks: list[dict[str, Any]] = []

    def add(n: int, name: str, verdict: str, note: str) -> None:
        checks.append({"check": n, "name": name, "verdict": verdict, "note": note})

    for g in GAMES:
        b = BASEG[g]
        for grp in ("off", b):
            v, n = _eq(recs, f"{g}_noop_{grp}_base", f"{g}_noop_{grp}_off")
            add(1, f"{g} base adapter = branch adapter, group off ({grp})", v, n)
        for grp in ("off", b):
            v, n = _eq(recs, f"{g}_noop_{grp}_off", f"{g}_noop_{grp}_on")
            add(2, f"{g} group on stripped = group off ({grp})", v, n)
        if not any(DECLARES[g].values()):
            v, n = _eq(recs, f"{g}_noop_{b}_off", f"{g}_press_{b}_on")
            z = (recs.get(f"{g}_press_{b}_on") or {}).get("zeroed_counts") or {}
            if v == "PASS" and not (z.get("zoom", 0) > 0 and z.get("drop", 0) > 0):
                v = "FAIL"
            add(3, f"{g} recorded no-op of undeclared zoom and drop", v, n + f", zeroed {z}")
    on = {k: r for k, r in recs.items() if "contract_1_4" in r.get("groups", [])}
    for k, r in sorted(on.items()):
        g = k.split("_")[0]
        ok = (r.get("validator_problem_count") == 0 and not r.get("caps_problems_1_4")
              and set(r.get("claims") or []) == EXPECTED_CLAIMS[g]
              and (r.get("caps") or {}).get("actions_1_4") == DECLARES[g])
        add(4, f"{k} validation, capabilities and claims", "PASS" if ok else "FAIL",
            f"problems {r.get('validator_problem_count')}, caps {r.get('caps_problems_1_4')}, claims {r.get('claims')}")
    for k, r in sorted(recs.items()):
        ok = r.get("shared_unchanged") is True
        note = "shared copies unchanged" if ok else "shared copy changed"
        if k.startswith("gsf") and "contract_1_4" in r.get("groups", []):
            pc = ((r.get("caps") or {}).get("contract_1_4") or {}).get("private_copy") or {}
            same = bool(pc) and pc.get("private_digest") == pc.get("shared_digest")
            ok = ok and same
            note += f", private copy equal {same}, recopied {pc.get('recopied')}"
        add(5, f"{k} shared copies", "PASS" if ok else "FAIL", note)
    f = recs.get("ssc_fov_def_on")
    if f is None:
        add(6, "ssc zoom fov, knife, drop", "MISSING", "ssc_fov_def_on absent")
    else:
        tr = f.get("fov_trace") or []
        # 2026-11-21 (H301): the knife is "butterfly" in this game (see fov_script). Was: t["weapon"] == "knife"
        knife_melee = any(t["weapon"] == "butterfly" and t["zoom"] and any(e.endswith("/melee") for e in t["events"])
                          for t in tr)
        dropped = any(t["drop"] for t in tr) and bool(tr) and tr[-1]["weapon"] != "awp"
        ok = bool((f.get("fov_check") or {}).get("ok")) and not knife_melee and dropped
        add(6, "ssc zoom fov, knife, drop", "PASS" if ok else "FAIL",
            f"fov {f.get('fov_check')}, knife heavy attack under zoom {knife_melee}, AWP dropped {dropped}")
    for k, r in sorted(on.items()):
        if not r.get("done"):
            continue
        o = (r.get("outcome") or {}).get("last_episode") or {}
        ok = o.get("outcome") in ("won", "lost", "unknown")
        if o.get("reason") in ("time_limit", "max_steps"):
            ok = ok and o.get("outcome") == "unknown"
        add(7, f"{k} outcome at the end", "PASS" if ok else "FAIL", f"episode {o}")
    rr = recs.get("ssc_round_def_on")
    o = ((rr or {}).get("outcome") or {}).get("last_episode") or {}
    add(7, "ssc round run reaches the game's own winner", "MISSING" if rr is None else
        ("PASS" if o.get("outcome") in ("won", "lost") else "FAIL"), f"episode {o}")
    pr = recs.get("ssc_press_def_on")
    ex = ((pr or {}).get("examples") or {}).get("buy_event_step")
    add(7, "ssc buy pickup event", "MISSING" if pr is None else ("PASS" if ex else "FAIL"), str(ex)[:200])
    # 8. (reviewer 2) sandstorm with zoom and drop at 0 makes no zoom press at all
    for k in ("ssc_noop_off_on", "ssc_noop_def_on"):
        r = recs.get(k)
        add(8, f"{k} zero zoom presses", "MISSING" if r is None else
            ("PASS" if r.get("zoom_presses_total") == 0 and r.get("c14_block_steps") == r.get("steps") else "FAIL"),
            "" if r is None else f"presses {r.get('zoom_presses_total')}, c14 block on {r.get('c14_block_steps')} of {r.get('steps')} steps")
    # 9. (reviewer 4) the fov returns after the release, and the c14 block is on every step of the fov run
    if f is not None:
        tr = f.get("fov_trace") or []
        base = [t["fov"] for t in tr[:next((i for i, t in enumerate(tr) if t["zoom"]), len(tr))]]
        held = [i for i, t in enumerate(tr) if t["zoom"] and t["weapon"] == "awp"]
        after = [t["fov"] for t in tr[held[-1] + 1:] if t["weapon"] == "awp" and not t["zoom"]] if held else []
        back = bool(base and after and abs(after[-1] - min(base)) < 0.5)
        every = f.get("c14_block_steps") == f.get("steps") and all(t["c14_zoom"] is not None for t in tr)
        add(9, "ssc fov returns after release, c14 block every step", "PASS" if back and every else "FAIL",
            f"base min {min(base) if base else None}, last unzoomed AWP fov {after[-1] if after else None}, "
            f"block every step {every}")
    else:
        add(9, "ssc fov returns after release, c14 block every step", "MISSING", "ssc_fov_def_on absent")
    # 10. (reviewer 7) the 1.4 random body's 1.3 actions reproduce the 1.3 random body by seed, live
    for g in GAMES:
        b = BASEG[g]
        x, y = recs.get(f"{g}_noop_{b}_off"), recs.get(f"{g}_press_{b}_on")
        if x is None or y is None:
            add(10, f"{g} random body 1.3 actions reproduce by seed", "MISSING", "run absent")
            continue
        n = min(x.get("steps") or 0, y.get("steps") or 0)
        ok = x.get("actions13_sha256") == y.get("actions13_sha256") and x.get("steps") == y.get("steps")
        add(10, f"{g} random body 1.3 actions reproduce by seed", "PASS" if ok else
            ("FAIL" if x.get("steps") == y.get("steps") else "MISSING"),
            f"steps {x.get('steps')} and {y.get('steps')} (a sandstorm press run may end earlier; then compare by step {n})")
    # 11. (ruling 6 of 2026-11-17) astra_floor buys only from an explicit list: with no list nothing is
    #     bought, and the group-on stream equals the group-off stream after stripping
    a_off, a_on = recs.get("astra_noop_def_off"), recs.get("astra_noop_def_on")
    if a_off is None or a_on is None:
        add(11, "astra_floor buys nothing without a list", "MISSING", "astra runs absent")
    else:
        ok = (a_on.get("buy_events_total") == 0 and a_on["obs_hashes"] == a_off["obs_hashes"]
              and not (a_on.get("config") or {}).get("buy") and len(a_on["obs_hashes"]) > 1)
        add(11, "astra_floor buys nothing without a list", "PASS" if ok else "FAIL",
            f"buy events {a_on.get('buy_events_total')}, stripped equal {a_on['obs_hashes'] == a_off['obs_hashes']}")
    return {"checks": checks, "verdicts": {v: sum(1 for c in checks if c["verdict"] == v)
                                           for v in ("PASS", "FAIL", "MISSING")}}


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv and argv[0] == "compare":
        res = compare(Path(argv[1]))
        for c in res["checks"]:
            print(f"{c['verdict']:7s} check {c['check']}  {c['name']}  ({c['note']})")
        print("SUMMARY", json.dumps(res["verdicts"]))
        return 0 if res["verdicts"]["FAIL"] == 0 and res["verdicts"]["MISSING"] == 0 else 1
    ap = argparse.ArgumentParser()
    ap.add_argument("game")
    ap.add_argument("--mode", choices=("noop", "press", "fov"), default="noop")
    ap.add_argument("--groups", choices=tuple(BASE_GROUPS), default="off")
    ap.add_argument("--c14", action="store_true")
    ap.add_argument("--layer", action="store_true")
    ap.add_argument("--base", action="store_true", help="adapter.py from the base commit (group must be off)")
    ap.add_argument("--buy", action="store_true", help="sandstorm: opt in armour purchase (press runs)")
    ap.add_argument("--extra-config", default=None)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--steps", type=int, default=150)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.base and a.c14:
        ap.error("--base runs the base commit's adapter, which has no contract_1_4 group")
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
