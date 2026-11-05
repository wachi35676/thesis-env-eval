"""Combat determinism check (ADAPTER-DESIGN.md section 10.5). Standard library only.

    python -m ufa.replay <adapter> --out replay.json --steps 600 --seeds 1 2
    python -m ufa.replay <adapter> --policy v4 --shared-process     (the layout and policy before 2026-11-05)

Why: the smoke check's random agent rarely fights, so a game can pass smoke's
determinism check and still diverge once shots land (Cube did). This drives the
adapter with a seeded COMBAT policy instead.

Policy v5 (the default from 2026-11-05) seeks combat. Policy v4 only swept the view
when it saw no target, so in games where enemies start out of sight it never fought
(godot_small_fps, greywatch, system_hazard, the_communist_dogifesto, tuer, xo_beta,
phantom_overload and others). v5 does this:

  * ``aim`` = 1 on every step while alive. The aim macro (``ufa.aim``) turns onto a
    perceivable target and decides fire, so no ammunition is spent blind. With no
    target the macro does nothing and the policy's own turn and pitch apply.
  * With a target: move forward while the nearest target is more than 8 m away,
    otherwise strafe left or right in seeded segments of 6 steps.
  * With no target, explore: move forward; every 12 to 23 steps (drawn from the
    seed) turn fast for 1 to 3 steps in a seeded direction; when the position moved
    less than 0.25 m over the last 4 steps the agent is taken to be blocked and turns
    fast for 2 to 6 steps in a seeded direction, jumping once; level the view when
    pitch is more than 10 deg off; press ``use`` on alternate steps when ``extra``
    lists an item, pickup or interactable within 2 m and the adapter declares ``use``.
  * Always: reload when the magazine reads 0, and next_weapon every 8th step when the
    reserve reads 0 or None too; while dead, click jump on alternate steps so games
    that respawn only on a press respawn.
  * Metres are converted with ``capabilities()["units_per_m"]`` (1 when unstated).

The policy is deterministic: its choices depend only on the seed, the step number and
the observations it has been given. Its random choices are sha256 values keyed by
seed and step (``seeded_unit``), not a stream, and its only memory is the last few
positions for the blocked check. So two runs that receive the same observations send
the same actions, and any divergence the check reports comes from the game.
Policy v4 (``--policy v4``) is kept unchanged: a fast sweep turn when no target is
perceivable and seeded move segments of 4 to 12 steps.

Processes. From 2026-11-05 every seed starts from a fresh adapter process, because a
seed that is not the first episode of its process can inherit state from the episode
before it (et_legacy's seed 2 diverged at step 1 for that reason). For every seed:

  * a REFERENCE process is launched (with ``--launch-seed``, or the seed itself) and
    runs ``first`` then ``second_in_process``, then is closed;
  * with relaunch on, a FRESH process is launched the same way and runs
    ``fresh_launch``, then is closed.

So ``first`` and ``fresh_launch`` are both the first episode of a new process, and
``second_in_process`` is the same seed again inside the reference process. With two
seeds this is four launches where the old layout had two. ``--shared-process`` gives
the old layout (one process for every seed's first two runs, one for every fresh run,
launched with the first seed).

Each step's observation is reduced to ``ufa.smoke.obs_signature`` (floats rounded to 4
places, tick relative to the reset observation) and hashed (sha256, 16 hex chars).
Comparisons per seed: ``in_process`` (first vs second_in_process) and ``fresh_launch``
(first vs fresh_launch), each with the first divergence step and the diverging
fields. It also counts agent-attributed ``hit``, ``damage_dealt`` and ``kill`` events
(source "self"), so the report proves combat actually happened.

replay.json fields added on 2026-11-05 (nothing was renamed or removed):
``policy_version`` ("v4" or "v5"); ``process_layout`` ("per_seed" or "shared");
``processes`` (one record per launch: number, role "reference" or "fresh",
launch_seed, planned and completed runs, aim macro counters, wall_s);
``seeds.<s>.processes`` (which process number ran each run); ``aim_macro.per_seed``
(counters per seed and role); ``args.policy``, ``args.process_per_seed`` and
``args.launch_seeds``. ``aim_macro.process_1`` and ``process_2`` remain, summed over
the reference and fresh processes. ``args.launch_seed`` is null in the per-seed
layout unless one launch seed was forced. ``policy`` still holds the text description.

Verdict ``deterministic_in_combat``:
  "no combat reached"  no agent hit or damage_dealt event in any run;
  true                 combat reached and every comparison identical;
  false                combat reached and some comparison diverged.
``deterministic`` carries the raw comparison result regardless of combat.
Exit code 0 = true, 1 = "no combat reached", 2 = false or not measured.
Never runs longer than ``--timeout``; ``close()`` is always called. A seed whose
process fails is recorded in ``errors`` and the other seeds still run, but the
verdict is then "not measured".
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import math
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
from .contract import (MOVE_FORWARD, MOVE_LEFT, MOVE_NONE, MOVE_RIGHT, PITCH_DOWN, PITCH_NONE, PITCH_UP,
                       TURN_LEFT_FAST, TURN_NONE, TURN_RIGHT_FAST, Action)
from .smoke import obs_signature

COMBAT_EVENTS = ("hit", "damage_dealt", "kill")


# ======================================================================= policy

POLICY_VERSIONS = ("v4", "v5")
DEFAULT_POLICY = "v5"

POLICY_DESCRIPTIONS = {
    "v4": "aim=1 every step, fire decided by the aim macro (policy v4, 2026-11-04 03:33: v2 stopped blind fire, "
          "v3 switches weapon when the reserve is None, v4 clicks jump while dead so press-to-respawn games "
          "respawn; earlier runs used fire=1 every step); fast sweep turn when no perceivable target; "
          "seeded move segments of 4 to 12 steps; reload on an empty magazine",
    "v5": "policy v5 (2026-11-05), seeks combat: with a perceivable target it keeps v4 (aim=1, the aim macro "
          "decides fire) and also moves forward while the nearest target is beyond 8 m, strafing in seeded "
          "segments of 6 steps inside it; with no target it explores: forward, a seeded fast turn burst of 1 "
          "to 3 steps every 12 to 23 steps, an escape turn of 2 to 6 fast steps in a seeded direction (with "
          "one jump) when the position moved less than 0.25 m over 4 steps, the view levelled when pitch is "
          "beyond 10 deg, use pressed on alternate steps when an item or pickup is within 2 m and the adapter "
          "declares use; reload and weapon switch as v4; jump clicked on alternate steps while dead",
}


def _ammo_action(me: dict[str, Any], t: int) -> tuple[int, int]:
    """(reload, next_weapon) as policy v4: reload an empty magazine, switch every 8th step when dry."""
    mag, reserve = me.get("ammo_mag"), me.get("ammo_reserve")
    if mag == 0:                     # keep the fight going: reload, or switch when dry
        if reserve in (0, None):     # no reserve, or a game with one pool and no reload: switch
            return 0, int(t % 8 == 0)
        return 1, 0
    return 0, 0


class CombatPolicy:
    """Policy v4. Seeded: aim every step (the macro fires on target; no blind fire), sweep when
    nothing is perceivable, move in segments."""

    version = "v4"

    def __init__(self, seed: int, caps: dict[str, Any] | None = None) -> None:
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
        reload, next_weapon = _ammo_action(me, self._t)
        return Action(move=self._move, turn=turn, fire=0, aim=1, reload=reload, next_weapon=next_weapon)


def seeded_unit(seed: int, *keys: Any) -> float:
    """A number in [0, 1) that depends only on the seed and the keys.

    Built from sha256, never from Python's ``hash()``, so it is the same in every
    process (string hashing is randomised per process).
    """
    h = hashlib.sha256(repr((int(seed),) + tuple(keys)).encode("utf-8")).digest()
    return int.from_bytes(h[:8], "big") / 2.0 ** 64


def _xyz(v: Any) -> tuple[float, float, float] | None:
    if isinstance(v, (list, tuple)) and len(v) == 3:
        try:
            return float(v[0]), float(v[1]), float(v[2])
        except (TypeError, ValueError):
            return None
    return None


#: ``extra`` keys an adapter may use to list items, pickups or usable objects. A row
#: counts only when it is a dict with a 3D ``pos`` and is not marked unavailable.
ITEM_KEYS: tuple[str, ...] = ("items", "pickups", "interactables")


def near_item(obs: dict[str, Any] | None, radius: float) -> bool:
    """True when ``extra`` reports an available item, pickup or interactable within
    ``radius`` (horizontal distance, game units) of ``self.pos``."""
    if not obs:
        return False
    me = _xyz((obs.get("self") or {}).get("pos"))
    extra = obs.get("extra") or {}
    if me is None or not isinstance(extra, dict):
        return False
    for key in ITEM_KEYS:
        rows = extra.get(key)
        if not isinstance(rows, list):
            continue
        for r in rows:
            if not isinstance(r, dict):
                continue
            if r.get("available") is False or r.get("avail") is False or r.get("active") is False:
                continue
            p = _xyz(r.get("pos"))
            if p is not None and math.hypot(p[0] - me[0], p[1] - me[1]) <= radius:
                return True
    return False


class CombatPolicyV5:
    """Policy v5: v4's combat behaviour plus exploration that seeks combat.

    Every choice is a function of the seed, the step number and the observations seen
    so far, nothing else. Random choices come from ``seeded_unit(seed, ...)`` keyed by
    the step or the segment, never from a stream whose position could drift, and the
    only memory is the last ``STUCK_WINDOW`` positions (for the obstacle check) and the
    step an escape turn ends. Two instances with one seed fed one observation sequence
    return one action sequence (tested).

    With a perceivable target: aim = 1 (the macro turns and decides fire, no blind
    fire), move forward while the nearest target is beyond ``APPROACH_M``, otherwise
    strafe left or right in seeded segments of ``SEG`` steps.

    With no perceivable target (the macro does nothing then, so the turn applies):
      * move forward;
      * every ``period`` steps (12 to 23, drawn from the seed) a fast turn burst of
        1 to 3 steps, its direction drawn per burst;
      * obstacle handling: when the position moved less than ``STUCK_M`` over the last
        ``STUCK_WINDOW`` steps, an escape turn of 2 to 6 fast steps (55 to 165 deg)
        in a seeded direction, with one jump on its first step;
      * the view is levelled (pitch toward 0) when it is more than ``LEVEL_DEG`` off;
      * use is pressed on alternate steps when an item is within ``USE_M`` and the
        adapter declares ``use``.
    Always: reload and weapon switch as v4; while dead, jump on alternate steps.
    Distances in metres are converted with ``capabilities()["units_per_m"]`` (1 when
    the adapter does not state it).
    """

    version = "v5"
    APPROACH_M = 8.0
    SEG = 6
    STUCK_WINDOW = 4
    STUCK_M = 0.25
    USE_M = 2.0
    LEVEL_DEG = 10.0

    def __init__(self, seed: int, caps: dict[str, Any] | None = None) -> None:
        self.seed = int(seed)
        caps = caps or {}
        upm = caps.get("units_per_m")
        self.units_per_m = float(upm) if isinstance(upm, (int, float)) and upm > 0 else 1.0
        acts = caps.get("actions") or {}
        self.can_use = bool(acts.get("use")) if isinstance(acts, dict) else False
        self.period = 12 + int(seeded_unit(self.seed, "period") * 12)
        self.reset()

    def reset(self) -> None:
        self._t = 0
        self._recent: list[tuple[float, float]] = []
        self._escape_until = 0
        self._escape_turn = TURN_NONE

    def _stuck(self, me: dict[str, Any]) -> bool:
        p = _xyz(me.get("pos"))
        if p is None:
            return False
        self._recent.append((p[0], p[1]))
        if len(self._recent) > self.STUCK_WINDOW + 1:
            self._recent.pop(0)
        if len(self._recent) <= self.STUCK_WINDOW:
            return False
        (x0, y0), (x1, y1) = self._recent[0], self._recent[-1]
        return math.hypot(x1 - x0, y1 - y0) < self.STUCK_M * self.units_per_m

    def __call__(self, obs: dict[str, Any] | None) -> Action:
        self._t += 1
        t = self._t
        me = (obs or {}).get("self") or {}
        if me.get("alive") is False:
            self._recent.clear()                 # a respawn moves the body; restart the window
            self._escape_until = 0
            return Action(jump=int(t % 2 == 0))
        reload, next_weapon = _ammo_action(me, t)
        stuck = self._stuck(me)
        targets = perceivable_targets(obs)
        if targets:
            self._escape_until = 0
            mp = _xyz(me.get("pos")) or (0.0, 0.0, 0.0)
            dist = min(math.dist(mp, _xyz(a.get("pos")) or mp) for a in targets)
            if dist > self.APPROACH_M * self.units_per_m:
                move = MOVE_FORWARD
            else:
                move = MOVE_LEFT if seeded_unit(self.seed, "strafe", t // self.SEG) < 0.5 else MOVE_RIGHT
            return Action(move=move, aim=1, reload=reload, next_weapon=next_weapon)

        jump = 0
        if t < self._escape_until:
            turn = self._escape_turn
        elif stuck:
            n = 2 + int(seeded_unit(self.seed, "escape_len", t) * 5)
            left = seeded_unit(self.seed, "escape_dir", t) < 0.5
            self._escape_turn = TURN_LEFT_FAST if left else TURN_RIGHT_FAST
            self._escape_until = t + n
            self._recent.clear()
            turn, jump = self._escape_turn, 1
        else:
            k, phase = divmod(t, self.period)
            burst = 1 + int(seeded_unit(self.seed, "burst_len", k) * 3)
            if phase < burst:
                turn = TURN_LEFT_FAST if seeded_unit(self.seed, "burst_dir", k) < 0.5 else TURN_RIGHT_FAST
            else:
                turn = TURN_NONE
        pitch = PITCH_NONE
        pd = me.get("pitch_deg")
        if isinstance(pd, (int, float)) and abs(pd) > self.LEVEL_DEG:
            pitch = PITCH_DOWN if pd > 0 else PITCH_UP
        use = int(self.can_use and t % 2 == 0 and near_item(obs, self.USE_M * self.units_per_m))
        return Action(move=MOVE_FORWARD, turn=turn, pitch=pitch, jump=jump, use=use, aim=1,
                      reload=reload, next_weapon=next_weapon)


POLICIES: dict[str, Callable[..., Any]] = {"v4": CombatPolicy, "v5": CombatPolicyV5}


def make_policy(version: str, seed: int, caps: dict[str, Any] | None = None) -> Any:
    """Build a policy by version name ("v4" or "v5")."""
    if version not in POLICIES:
        raise ValueError(f"unknown policy {version!r}, choose from {POLICY_VERSIONS}")
    return POLICIES[version](seed, caps)


# ======================================================================= runs

def step_hash(sig: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(sig, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def run_episode(ad: Adapter, res: ActionResolver, seed: int, steps: int, *,
                policy: str = DEFAULT_POLICY, caps: dict[str, Any] | None = None) -> dict[str, Any]:
    """One seeded combat episode; returns signatures, hashes and combat counts."""
    pol = make_policy(policy, seed, caps)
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
               spec: str | None = None, policy: str = DEFAULT_POLICY,
               process_per_seed: bool = True) -> dict[str, Any]:
    """Run the combat determinism check and return the report dict (see module docstring).

    ``process_per_seed`` (default True): every seed gets its own reference process
    (``first`` then ``second_in_process``) and, with ``relaunch``, its own fresh process
    (``fresh_launch``), each launched with ``launch_seed`` or, when that is None, with the
    seed itself. False restores the old layout: one process runs every seed's ``first``
    and ``second_in_process``, a second process every seed's ``fresh_launch``, both
    launched with ``launch_seed`` or the first seed.
    """
    if policy not in POLICIES:
        raise ValueError(f"unknown policy {policy!r}, choose from {POLICY_VERSIONS}")
    t_start = time.monotonic()
    seeds = [int(s) for s in seeds]
    fixed_launch = None if launch_seed is None else int(launch_seed)
    if process_per_seed:
        launch_seeds = {s: (s if fixed_launch is None else fixed_launch) for s in seeds}
        args_launch = fixed_launch
    else:
        shared = seeds[0] if fixed_launch is None else fixed_launch
        launch_seeds = {s: shared for s in seeds}
        args_launch = shared
    layout = "per_seed" if process_per_seed else "shared"
    report: dict[str, Any] = {
        "ufa_contract": CONTRACT_VERSION, "adapter_spec": spec,
        "started_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "args": {"steps": steps, "seeds": seeds, "config": config or {}, "humanlike": humanlike,
                 "relaunch": relaunch, "launch_seed": args_launch, "timeout_s": timeout_s,
                 "policy": policy, "process_per_seed": process_per_seed,
                 "launch_seeds": {str(s): ls for s, ls in launch_seeds.items()}},
        "policy": POLICY_DESCRIPTIONS[policy],
        "policy_version": policy,
        "process_layout": layout,
        "processes": [],
        "seeds": {}, "errors": [], "timed_out": False,
    }
    state: dict[str, Any] = {"ad": None}
    runs: dict[int, dict[str, dict[str, Any]]] = {s: {} for s in seeds}
    run_process: dict[int, dict[str, int]] = {s: {} for s in seeds}
    macro: dict[str, Any] = {"process_1": {}}
    if relaunch:
        macro["process_2"] = {}
    if process_per_seed:
        macro["per_seed"] = {}

    def make(lseed: int) -> tuple[Adapter, ActionResolver, dict[str, Any]]:
        ad = adapter()
        if humanlike:
            from .humanlike import HumanLikeLayer
            ad = HumanLikeLayer(ad)
        state["ad"] = ad
        ad.launch(lseed, config or {})
        caps = ad.capabilities()
        report.setdefault("capabilities", {"look": caps.get("look"), "humanlike": caps.get("humanlike"),
                                           "humanlike_layer": caps.get("humanlike_layer"),
                                           "determinism": caps.get("determinism"),
                                           "speed": caps.get("speed")})
        report.setdefault("adapter", {"class": type(ad).__name__, "name": ad.name, "engine": ad.engine})
        return ad, ActionResolver(ad).configure(caps), caps

    def macro_counters(ad: Adapter, res: ActionResolver) -> dict[str, Any]:
        m = getattr(ad, "macro", None) if res.passthrough else res.macro
        return dict(getattr(m, "counters", {}) or {})

    def add_counters(into: dict[str, Any], c: dict[str, Any]) -> None:
        for k, v in c.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                into[k] = into.get(k, 0) + v
            else:
                into[k] = v

    def process(role: str, lseed: int, plan: list[tuple[int, str]]) -> None:
        """Launch one adapter process, run ``plan`` (seed, run name) in order, close it."""
        n = len(report["processes"]) + 1
        rec: dict[str, Any] = {"process": n, "role": role, "launch_seed": lseed,
                               "runs": [f"{s}:{name}" for s, name in plan], "completed": []}
        report["processes"].append(rec)
        t0 = time.monotonic()
        try:
            ad, res, caps = make(lseed)
            for s, name in plan:
                runs[s][name] = run_episode(ad, res, s, steps, policy=policy, caps=caps)
                run_process[s][name] = n
                rec["completed"].append(f"{s}:{name}")
            c = macro_counters(ad, res)
            rec["aim_macro"] = c
            add_counters(macro["process_1" if role == "reference" else "process_2"], c)
            if process_per_seed:
                macro["per_seed"].setdefault(str(plan[0][0]), {})[
                    "reference" if role == "reference" else "fresh_launch"] = c
        finally:
            if state["ad"] is not None:
                _bounded_close(state["ad"], report, close_timeout_s)
                state["ad"] = None
            rec["wall_s"] = round(time.monotonic() - t0, 2)

    def guarded(role: str, lseed: int, plan: list[tuple[int, str]]) -> bool:
        try:
            process(role, lseed, plan)
            return True
        except Exception as e:
            where = ", ".join(f"seed {s} {name}" for s, name in plan[:2])
            report["errors"].append(f"{type(e).__name__} ({role} process, {where}): {e}")
            report.setdefault("traceback", traceback.format_exc(limit=8))
            return False

    def body() -> None:
        if process_per_seed:
            for s in seeds:
                ok = guarded("reference", launch_seeds[s], [(s, "first"), (s, "second_in_process")])
                if ok and relaunch:
                    guarded("fresh", launch_seeds[s], [(s, "fresh_launch")])
        else:
            lseed = launch_seeds[seeds[0]]
            plan = [(s, name) for s in seeds for name in ("first", "second_in_process")]
            if guarded("reference", lseed, plan) and relaunch:
                guarded("fresh", lseed, [(s, "fresh_launch") for s in seeds])

    report["aim_macro"] = macro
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
        report["seeds"][str(s)] = {"runs": {k: _public(v) for k, v in r.items()}, "comparisons": comps,
                                   "processes": dict(run_process[s])}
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
    ap.add_argument("--policy", choices=POLICY_VERSIONS, default=DEFAULT_POLICY,
                    help="combat policy: v5 (default) explores to seek combat, v4 is the older sweep policy")
    ap.add_argument("--shared-process", action="store_true",
                    help="old layout: all seeds in one reference process and one fresh process, "
                         "instead of a fresh process per seed")
    ap.add_argument("--launch-seed", type=int, default=None,
                    help="seed passed to launch() for every process (default: the episode seed per "
                         "process, or the first seed with --shared-process)")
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
                     relaunch=not a.no_relaunch, timeout_s=a.timeout, spec=a.adapter,
                     policy=a.policy, process_per_seed=not a.shared_process, launch_seed=a.launch_seed)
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
