"""Combat determinism check (ADAPTER-DESIGN.md section 10.5). Standard library only.

    python -m ufa.replay <adapter> --out replay.json --steps 600 --seeds 1 2

Why: the smoke check's random agent rarely fights, so a game can pass smoke's
determinism check and still diverge once shots land (Cube did). This drives the
adapter with a seeded COMBAT policy instead:

  * ``aim`` = 1 on every step; the aim macro decides fire, so ammunition is not spent blind
    (``ufa.aim``), so the agent turns onto perceivable targets and shoots;
  * when the observation offers no perceivable target the policy sweeps with a
    fast turn (the macro does nothing without a target, so the turn is applied),
    in a direction drawn per segment;
  * a seeded move pattern: segments of 4 to 12 steps, each with one move value;
  * reload when the magazine reads 0, and next_weapon every 8th step when the
    reserve reads 0 too, so a long run keeps shooting.

For every seed it runs three episodes of ``--steps`` steps from ``reset(seed)``:
``first`` and ``second_in_process`` in one launched process, then, after
``close()`` and a launch of a NEW adapter instance, ``fresh_launch``. Each step's
observation is reduced to ``ufa.smoke.obs_signature`` (floats rounded to 4 places,
tick relative to the reset observation) and hashed (sha256, 16 hex chars).
Comparisons: ``in_process`` (first vs second_in_process) and ``fresh_launch``
(first vs fresh_launch), each with the first divergence step and the diverging
fields. It also counts agent-attributed ``hit``, ``damage_dealt`` and ``kill``
events (source "self" or null), so the report proves combat actually happened.

Verdict ``deterministic_in_combat``:
  "no combat reached"  no agent hit or damage_dealt event in any run;
  true                 combat reached and every comparison identical;
  false                combat reached and some comparison diverged.
``deterministic`` carries the raw comparison result regardless of combat.
Exit code 0 = true, 1 = "no combat reached", 2 = false or not measured.
Never runs longer than ``--timeout``; ``close()`` is always called.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import random
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from . import CONTRACT_VERSION
from .aim import ActionResolver, perceivable_targets
from .base import Adapter
from .contract import MOVE_NONE, TURN_LEFT_FAST, TURN_NONE, TURN_RIGHT_FAST, Action
from .smoke import obs_signature

COMBAT_EVENTS = ("hit", "damage_dealt", "kill")


# ======================================================================= policy

class CombatPolicy:
    """Seeded: aim every step (the macro fires on target; no blind fire), sweep when nothing is perceivable, move in segments."""

    def __init__(self, seed: int) -> None:
        self.seed = int(seed)
        self.reset()

    def reset(self) -> None:
        self.rng = random.Random(self.seed * 104729 + 7)
        self._left = 0
        self._t = 0
        self._move = MOVE_NONE
        self._sweep = TURN_LEFT_FAST

    def __call__(self, obs: dict[str, Any] | None) -> Action:
        if self._left <= 0:
            self._left = self.rng.randint(4, 12)
            self._move = self.rng.randrange(5)
            self._sweep = TURN_LEFT_FAST if self.rng.random() < 0.5 else TURN_RIGHT_FAST
        self._left -= 1
        self._t += 1
        me = (obs or {}).get("self") or {}
        if me.get("alive") is False:
            # Many games (Quake family, g_forced_respawn 0) respawn only on a fresh press,
            # as a player would press. Click jump on alternate steps while dead (policy v4).
            return Action(jump=int(self._t % 2 == 0))
        turn = TURN_NONE if perceivable_targets(obs) else self._sweep
        mag, reserve = me.get("ammo_mag"), me.get("ammo_reserve")
        reload = next_weapon = 0
        if mag == 0:                 # keep the fight going: reload, or switch when dry
            if reserve in (0, None):     # no reserve, or a game with one pool and no reload: switch
                next_weapon = int(self._t % 8 == 0)
            else:
                reload = 1
        return Action(move=self._move, turn=turn, fire=0, aim=1, reload=reload, next_weapon=next_weapon)


# ======================================================================= runs

def step_hash(sig: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(sig, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def run_episode(ad: Adapter, res: ActionResolver, seed: int, steps: int) -> dict[str, Any]:
    """One seeded combat episode; returns signatures, hashes and combat counts."""
    pol = CombatPolicy(seed)
    res.reset(seed)
    obs = ad.reset(seed)
    sig = obs_signature(obs)
    t0 = sig["tick"] or 0
    sig["tick"] = 0
    sigs = [sig]
    combat = {k: 0 for k in COMBAT_EVENTS}
    combat_any_source = {k: 0 for k in COMBAT_EVENTS}
    fired = 0
    first_hit_step = None
    done_reason = None
    n = 0
    for n in range(1, steps + 1):
        obs, _ = ad.step(res(pol(obs), obs))
        sig = obs_signature(obs)
        sig["tick"] = (sig["tick"] or 0) - t0
        sigs.append(sig)
        for e in obs.get("events", []) or []:
            t = e.get("type")
            if t == "weapon_fired" and e.get("source") == "self":
                fired += 1
            if t in COMBAT_EVENTS:
                combat_any_source[t] += 1
                if e.get("source") == "self":
                    combat[t] += 1
                    if first_hit_step is None and t in ("hit", "damage_dealt"):
                        first_hit_step = n
        ep = obs.get("episode") or {}
        if ep.get("done"):
            done_reason = ep.get("reason") or "done"
            break
    return {"steps": n, "done_reason": done_reason, "combat": combat,
            "combat_any_source": combat_any_source, "weapon_fired": fired,
            "first_hit_step": first_hit_step, "hashes": [step_hash(s) for s in sigs], "_sigs": sigs}


def compare(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """First step whose signature differs, and which fields differ there."""
    sa, sb = a["_sigs"], b["_sigs"]
    for i, (x, y) in enumerate(zip(sa, sb)):
        if x != y:
            fields = [k for k in x if x.get(k) != y.get(k)]
            return {"identical": False, "first_divergence_step": i, "diverging_fields": fields,
                    "example": {f: [x.get(f), y.get(f)] for f in fields[:3]},
                    "hashes": [a["hashes"][i], b["hashes"][i]]}
    if len(sa) != len(sb):
        i = min(len(sa), len(sb))
        return {"identical": False, "first_divergence_step": i, "diverging_fields": ["episode_length"],
                "example": {"episode_length": [len(sa) - 1, len(sb) - 1]}, "hashes": None}
    return {"identical": True, "first_divergence_step": None, "diverging_fields": [],
            "example": None, "hashes": None}


def _public(run: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in run.items() if not k.startswith("_")}


# ======================================================================= driver

def run_replay(adapter: type[Adapter] | Callable[[], Adapter], *, steps: int = 600,
               seeds: list[int] | tuple[int, ...] = (1, 2), config: dict[str, Any] | None = None,
               humanlike: bool = False, relaunch: bool = True, launch_seed: int | None = None,
               timeout_s: float = 1800.0, close_timeout_s: float = 60.0,
               spec: str | None = None) -> dict[str, Any]:
    """Run the combat determinism check and return the report dict (see module docstring)."""
    t_start = time.monotonic()
    seeds = [int(s) for s in seeds]
    launch_seed = seeds[0] if launch_seed is None else int(launch_seed)
    report: dict[str, Any] = {
        "ufa_contract": CONTRACT_VERSION, "adapter_spec": spec,
        "started_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "args": {"steps": steps, "seeds": seeds, "config": config or {}, "humanlike": humanlike,
                 "relaunch": relaunch, "launch_seed": launch_seed, "timeout_s": timeout_s},
        "policy": "aim=1 every step, fire decided by the aim macro (policy v4, 2026-11-04 03:33: v2 stopped blind fire, v3 switches weapon when the reserve is None, v4 clicks jump while dead so press-to-respawn games respawn; earlier runs used fire=1 every step); fast sweep turn when no perceivable target; "
                  "seeded move segments of 4 to 12 steps; reload on an empty magazine",
        "seeds": {}, "errors": [], "timed_out": False,
    }
    state: dict[str, Any] = {"ad": None}
    runs: dict[int, dict[str, dict[str, Any]]] = {s: {} for s in seeds}

    def make() -> tuple[Adapter, ActionResolver]:
        ad = adapter()
        if humanlike:
            from .humanlike import HumanLikeLayer
            ad = HumanLikeLayer(ad)
        state["ad"] = ad
        ad.launch(launch_seed, config or {})
        caps = ad.capabilities()
        report.setdefault("capabilities", {"look": caps.get("look"), "humanlike": caps.get("humanlike"),
                                           "humanlike_layer": caps.get("humanlike_layer"),
                                           "determinism": caps.get("determinism"),
                                           "speed": caps.get("speed")})
        report.setdefault("adapter", {"class": type(ad).__name__, "name": ad.name, "engine": ad.engine})
        return ad, ActionResolver(ad).configure(caps)

    def macro_counters(ad: Adapter, res: ActionResolver) -> dict[str, Any]:
        m = getattr(ad, "macro", None) if res.passthrough else res.macro
        return dict(getattr(m, "counters", {}) or {})

    def body() -> None:
        try:
            ad, res = make()
            for s in seeds:
                runs[s]["first"] = run_episode(ad, res, s, steps)
                runs[s]["second_in_process"] = run_episode(ad, res, s, steps)
            report["aim_macro"] = {"process_1": macro_counters(ad, res)}
            if relaunch:
                _bounded_close(ad, report, close_timeout_s)
                state["ad"] = None
                ad, res = make()
                for s in seeds:
                    runs[s]["fresh_launch"] = run_episode(ad, res, s, steps)
                report["aim_macro"]["process_2"] = macro_counters(ad, res)
        except Exception as e:
            report["errors"].append(f"{type(e).__name__}: {e}")
            report["traceback"] = traceback.format_exc(limit=8)

    th = threading.Thread(target=body, name="ufa-replay", daemon=True)
    th.start()
    th.join(timeout_s)
    if th.is_alive():
        report["timed_out"] = True
        report["errors"].append(f"global timeout after {timeout_s:.0f}s")
    if state["ad"] is not None:
        _bounded_close(state["ad"], report, close_timeout_s)
    th.join(5.0)

    totals = {k: 0 for k in COMBAT_EVENTS}
    totals["weapon_fired"] = 0
    first_div = None
    all_identical, any_compared = True, False
    for s in seeds:
        r = runs[s]
        comps: dict[str, Any] = {}
        if "first" in r and "second_in_process" in r:
            comps["in_process"] = compare(r["first"], r["second_in_process"])
        if "first" in r and "fresh_launch" in r:
            comps["fresh_launch"] = compare(r["first"], r["fresh_launch"])
        for name, c in comps.items():
            any_compared = True
            if not c["identical"]:
                all_identical = False
                if first_div is None:
                    first_div = {"seed": s, "comparison": name, "step": c["first_divergence_step"],
                                 "fields": c["diverging_fields"]}
        for run in r.values():
            for k in COMBAT_EVENTS:
                totals[k] += run["combat"][k]
            totals["weapon_fired"] += run["weapon_fired"]
        report["seeds"][str(s)] = {"runs": {k: _public(v) for k, v in r.items()}, "comparisons": comps}
    report["combat"] = totals
    report["wall_s_total"] = round(time.monotonic() - t_start, 2)
    report["verdict"] = verdict(report, any_compared, all_identical, first_div)
    return report


def verdict(r: dict[str, Any], any_compared: bool, all_identical: bool,
            first_div: dict[str, Any] | None) -> dict[str, Any]:
    reasons: list[str] = list(r.get("errors") or [])
    c = r.get("combat") or {}
    landed = int(c.get("hit", 0)) + int(c.get("damage_dealt", 0))
    combat = landed > 0
    expected = 3 * len(r["args"]["seeds"]) if r["args"]["relaunch"] else 2 * len(r["args"]["seeds"])
    measured = sum(len(v["runs"]) for v in r["seeds"].values())
    complete = any_compared and not r.get("errors") and measured == expected
    if not complete:
        dic: Any = "not measured"
        reasons.append(f"only {measured} of {expected} runs completed")
        det = None if not any_compared else all_identical
    else:
        det = all_identical
        dic = "no combat reached" if not combat else bool(all_identical)
    if complete and not combat:
        reasons.append("no agent hit or damage_dealt event in any run: combat determinism not tested")
    if det is False and first_div:
        reasons.append(f"diverged: seed {first_div['seed']}, {first_div['comparison']}, step "
                       f"{first_div['step']}, fields {first_div['fields']}")
    return {"deterministic_in_combat": dic, "deterministic": det, "combat_reached": combat,
            "landed": landed, "kills": int(c.get("kill", 0)), "first_divergence": first_div,
            "runs_completed": measured, "runs_expected": expected, "reasons": reasons}


def _bounded_close(ad: Adapter, report: dict[str, Any], timeout_s: float) -> None:
    def go() -> None:
        try:
            ad.close()
        except Exception as e:
            report["errors"].append(f"close: {type(e).__name__}: {e}")
    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(timeout_s)
    if t.is_alive():
        report["errors"].append(f"close() did not return within {timeout_s:.0f}s")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.replay", description="UFA combat determinism check.")
    ap.add_argument("adapter", help="module path, file path or slug, optionally :ClassName")
    ap.add_argument("--out", default="replay.json")
    ap.add_argument("--steps", type=int, default=600)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2])
    ap.add_argument("--config", default=None, help="JSON string or path to a JSON file for launch()")
    ap.add_argument("--humanlike", action="store_true", help="run through HumanLikeLayer")
    ap.add_argument("--no-relaunch", action="store_true", help="skip the fresh-launch comparison")
    ap.add_argument("--timeout", type=float, default=1800.0, help="global timeout in seconds")
    a = ap.parse_args(argv)

    from .registry import load_adapter_class
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    config: dict[str, Any] = {}
    if a.config:
        p = Path(a.config)
        config = json.loads(p.read_text(encoding="utf-8") if p.exists() else a.config)
    try:
        cls = load_adapter_class(a.adapter)
    except Exception as e:
        rep = {"adapter_spec": a.adapter, "errors": [f"import: {type(e).__name__}: {e}"],
               "verdict": {"deterministic_in_combat": "not measured", "reasons": [f"cannot import adapter: {e}"]}}
        out.write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(f"not measured: cannot import adapter: {e}")
        return 2
    rep = run_replay(cls, steps=a.steps, seeds=a.seeds, config=config, humanlike=a.humanlike,
                     relaunch=not a.no_relaunch, timeout_s=a.timeout, spec=a.adapter)
    out.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    v = rep["verdict"]
    print(f"deterministic_in_combat={v['deterministic_in_combat']} deterministic={v['deterministic']} "
          f"combat={rep.get('combat')} runs {v['runs_completed']}/{v['runs_expected']}")
    for reason in v["reasons"]:
        print("  -", reason)
    print(f"report: {out}")
    dic = v["deterministic_in_combat"]
    return 0 if dic is True else (1 if dic == "no combat reached" else 2)


if __name__ == "__main__":
    sys.exit(main())
