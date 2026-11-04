"""The common smoke harness (ADAPTER-DESIGN.md section 6 item 3). Standard library only.

    python -m ufa.smoke <adapter_module_or_path> --out smoke.json --episodes 3 --steps 600 --seed 1

``<adapter>`` is a dotted module (``ufa.adapters._dummy.adapter``), a file path
(``ufa/adapters/_dummy/adapter.py``), a folder slug (``_dummy``), optionally with
``:ClassName``. The harness:

  1. launches the adapter (``--config`` JSON is passed to ``launch``);
  2. runs a uniform random agent for ``--episodes`` x ``--steps``, validating
     every observation against the canonical schema (its actions,
     ``aim`` included, are resolved by ``ufa.aim.ActionResolver`` exactly as
     ``UfaEnv`` resolves them, so an adapter never receives ``aim`` or an
     undeclared ``look``);
  3. measures steps per wall second and the real-time factor (game s / wall s);
  4. determinism: two runs of ``--det-steps`` (200) steps with the same seed and
     the same actions, compared step by step;
  5. responsiveness probes: move -> pos, turn -> yaw, pitch -> pitch,
     fire -> weapon_fired or ammo change, jump -> z; look (only when the adapter
     declares ``capabilities()["look"]``) -> a +5 deg look changes yaw by 5 deg
     within LOOK_TOL_DEG on each of 3 steps; aim -> ``Action(aim=1)`` resolves
     through the aim macro and steps without error (it does not require a hit);
  6. event-type coverage over everything above;
  7. a screenshot through the adapter's optional ``screenshot(path)``;
  8. writes a JSON report whose ``verdict`` block summarises it all.

It never hangs: the whole run has a global ``--timeout`` and ``close()`` is
always called (itself bounded). Exit code 0 = PASS, 1 = PARTIAL, 2 = FAIL.
"""
from __future__ import annotations

import argparse
import collections
import datetime as _dt
import json
import math
import platform
import random
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from . import CONTRACT_VERSION
from .aim import ActionResolver
from .base import Adapter, validate_capabilities
from .contract import (EVENT_TYPES, MOVE_BACK, MOVE_FORWARD, MOVE_LEFT, MOVE_RIGHT, PITCH_DOWN,
                       PITCH_UP, TURN_LEFT_SLOW, TURN_RIGHT_FAST, Action, validate_obs, wrap_deg)

CORE_PROBES = ("move", "turn", "fire")        # must pass for a PASS verdict
ALL_PROBES = ("move", "turn", "pitch", "fire", "jump", "look", "aim")
LOOK_PROBE_DEG = 5.0
LOOK_TOL_DEG = 0.5


# ======================================================================= helpers

def obs_signature(obs: dict[str, Any], nd: int = 4) -> dict[str, Any]:
    """The parts of an obs compared by the determinism check (rounded floats)."""
    def r(v: Any) -> Any:
        if isinstance(v, float):
            return round(v, nd)
        if isinstance(v, (list, tuple)):
            return [r(x) for x in v]
        return v
    s = obs.get("self", {})
    return {
        "tick": obs.get("tick"),
        "self.pos": r(s.get("pos")), "self.yaw_deg": r(s.get("yaw_deg")),
        "self.pitch_deg": r(s.get("pitch_deg")), "self.hp": r(s.get("hp")),
        "self.ammo_mag": s.get("ammo_mag"), "self.alive": s.get("alive"),
        "actors": sorted((str(a.get("id")), r(a.get("pos")), r(a.get("hp")), a.get("alive"))
                         for a in obs.get("actors", [])),
        "events": sorted(e.get("type", "?") for e in obs.get("events", [])),
    }


class _Recorder:
    """Shared state: validation tallies and event coverage across every phase."""

    def __init__(self) -> None:
        self.checked = 0
        self.invalid = 0
        self.problems: collections.Counter[str] = collections.Counter()
        self.events: collections.Counter[str] = collections.Counter()
        self.sample_obs: dict[str, Any] | None = None

    def see(self, obs: Any) -> dict[str, Any]:
        self.checked += 1
        probs = validate_obs(obs)
        if probs:
            self.invalid += 1
            for p in probs:
                self.problems[p] += 1
        if isinstance(obs, dict):
            for e in obs.get("events", []) or []:
                if isinstance(e, dict):
                    self.events[str(e.get("type"))] += 1
            if self.sample_obs is None and not probs:
                self.sample_obs = _trim(obs)
        return obs


def _trim(obs: dict[str, Any], limit: int = 20000) -> dict[str, Any]:
    o = json.loads(json.dumps(obs, default=str))
    if len(json.dumps(o)) > limit:
        o["extra"] = {"<trimmed>": f"extra omitted, keys: {sorted(obs.get('extra', {}))[:40]}"}
    if len(json.dumps(o)) > limit:
        o["actors"] = o.get("actors", [])[:8]
    return o


def _phase(report: dict[str, Any], name: str, fn: Callable[[], Any]) -> Any:
    t0 = time.monotonic()
    rec: dict[str, Any] = {"status": "running"}
    report["phases"][name] = rec
    try:
        out = fn()
        rec["status"] = "ok"
        return out
    except Exception as e:  # recorded, never raised: later phases still run
        rec.update(status="error", error=f"{type(e).__name__}: {e}",
                   traceback=traceback.format_exc(limit=8))
        report["errors"].append(f"{name}: {type(e).__name__}: {e}")
        return None
    finally:
        rec["seconds"] = round(time.monotonic() - t0, 3)


def _horiz(a: list[float], b: list[float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


# ======================================================================= phases

def _episodes(ad: Adapter, rec: _Recorder, n_ep: int, n_steps: int, seed: int,
              res: ActionResolver | None = None) -> dict[str, Any]:
    rng = random.Random(seed)
    res = res or ActionResolver(ad)
    eps = []
    wall_total = game_total = 0.0
    steps_total = 0
    for ep in range(n_ep):
        res.reset(seed + ep)
        obs = rec.see(ad.reset(seed + ep))
        g0 = obs.get("game_time_s", 0.0) or 0.0
        wall = 0.0
        alive_steps = 0
        done_reason = None
        n = 0
        for n in range(1, n_steps + 1):
            a = res(Action.random(rng), obs)
            t0 = time.perf_counter()
            obs, _ev = ad.step(a)
            wall += time.perf_counter() - t0
            rec.see(obs)
            alive_steps += bool((obs.get("self") or {}).get("alive"))
            ep_info = obs.get("episode") or {}
            if ep_info.get("done"):
                done_reason = ep_info.get("reason") or "done"
                break
        game = (obs.get("game_time_s", 0.0) or 0.0) - g0
        eps.append({"episode": ep, "seed": seed + ep, "steps": n, "wall_s": round(wall, 3),
                    "game_s": round(game, 3), "alive_fraction": round(alive_steps / max(1, n), 3),
                    "done_reason": done_reason})
        wall_total += wall
        game_total += game
        steps_total += n
    return {"episodes": eps, "steps": steps_total, "wall_s": round(wall_total, 3),
            "game_s": round(game_total, 3),
            "steps_per_s": round(steps_total / wall_total, 2) if wall_total > 0 else None,
            "real_time_factor": round(game_total / wall_total, 3) if wall_total > 0 else None,
            "game_s_per_step": round(game_total / steps_total, 5) if steps_total else None}


def _determinism(ad: Adapter, rec: _Recorder, seed: int, n: int,
                 relaunch: Callable[[], None] | None,
                 res: ActionResolver | None = None) -> dict[str, Any]:
    runs = []
    res = res or ActionResolver(ad)
    for k in range(2):
        if k == 1 and relaunch is not None:
            relaunch()
        rng = random.Random(seed * 7919 + 13)
        res.reset(seed)
        obs = rec.see(ad.reset(seed))
        sigs = [obs_signature(obs)]
        t0 = sigs[0]["tick"] or 0          # compare ticks relative to the reset obs
        sigs[0]["tick"] = 0
        for _ in range(n):
            obs, _ = ad.step(res(Action.random(rng), obs))
            sg = obs_signature(rec.see(obs))
            sg["tick"] = (sg["tick"] or 0) - t0
            sigs.append(sg)
        runs.append(sigs)
    first = None
    fields: list[str] = []
    for i, (a, b) in enumerate(zip(*runs)):
        if a != b:
            first = i
            fields = [k for k in a if a[k] != b[k]]
            break
    return {"steps": n, "relaunched": relaunch is not None, "deterministic": first is None,
            "first_divergence_step": first, "diverging_fields": fields,
            "example": None if first is None else {f: [runs[0][first][f], runs[1][first][f]]
                                                    for f in fields[:3]}}


def _probes(ad: Adapter, rec: _Recorder, seed: int, caps: dict[str, Any],
            res: ActionResolver | None = None) -> dict[str, Any]:
    supported = dict(caps.get("actions", {})) if isinstance(caps, dict) else {}
    supported["look"] = bool(caps.get("look")) if isinstance(caps, dict) else False
    res = res or ActionResolver(ad).configure(caps)
    noop = Action.noop()

    def fresh() -> dict[str, Any]:
        obs = rec.see(ad.reset(seed))
        for _ in range(3):
            obs, _ = ad.step(noop)
            rec.see(obs)
        for _ in range(40):                     # wait for a live body
            if (obs.get("self") or {}).get("alive"):
                break
            obs, _ = ad.step(noop)
            rec.see(obs)
        return obs

    def run(a: Action, k: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        seq, evs = [], []
        for _ in range(k):
            obs, ev = ad.step(a)
            rec.see(obs)
            seq.append(obs)
            evs.extend(obs.get("events", []) or [])
        return seq, evs

    out: dict[str, Any] = {}

    def record(name: str, passed: bool, measure: dict[str, Any]) -> None:
        sup = bool(supported.get(name, False))
        status = "pass" if passed else ("fail" if sup else "unsupported")
        if passed and not sup:
            measure["note"] = "declared unsupported but the game responded"
        out[name] = {"status": status, "declared_supported": sup, **measure}

    # move: baseline drift with noops, then each direction until one moves the body
    o0 = fresh()
    seq, _ = run(noop, 4)
    base = _horiz(o0["self"]["pos"], seq[-1]["self"]["pos"])
    moved: dict[str, float] = {}
    for mv, nm in ((MOVE_FORWARD, "forward"), (MOVE_BACK, "back"), (MOVE_LEFT, "left"), (MOVE_RIGHT, "right")):
        p0 = seq[-1]["self"]["pos"]
        seq, _ = run(Action(move=mv), 6)
        moved[nm] = round(_horiz(p0, seq[-1]["self"]["pos"]), 4)
    thr = max(1e-3, 3 * base)
    record("move", any(v > thr for v in moved.values()),
           {"displacement": moved, "noop_drift": round(base, 4), "threshold": round(thr, 4)})

    # turn: realised yaw per step, fast right and slow left
    o0 = fresh()
    seq, _ = run(Action(turn=TURN_RIGHT_FAST), 3)
    fast = [abs(wrap_deg(seq[i]["self"]["yaw_deg"] - (o0 if i == 0 else seq[i - 1])["self"]["yaw_deg"]))
            for i in range(3)]
    o1 = seq[-1]
    seq, _ = run(Action(turn=TURN_LEFT_SLOW), 3)
    slow = [abs(wrap_deg(seq[i]["self"]["yaw_deg"] - (o1 if i == 0 else seq[i - 1])["self"]["yaw_deg"]))
            for i in range(3)]
    record("turn", max(fast + slow) > 1.0,
           {"realised_fast_deg_per_step": round(sum(fast) / 3, 3),
            "realised_slow_deg_per_step": round(sum(slow) / 3, 3)})

    # pitch
    o0 = fresh()
    up, _ = run(Action(pitch=PITCH_UP), 3)
    dn, _ = run(Action(pitch=PITCH_DOWN), 3)
    d_up = up[-1]["self"]["pitch_deg"] - o0["self"]["pitch_deg"]
    d_dn = dn[-1]["self"]["pitch_deg"] - up[-1]["self"]["pitch_deg"]
    record("pitch", abs(d_up) > 0.5 or abs(d_dn) > 0.5,
           {"delta_up_deg": round(d_up, 3), "delta_down_deg": round(d_dn, 3)})

    # fire: alternate press/release so semi-automatic weapons fire too
    o0 = fresh()
    fired = 0
    ammo_changed = False
    last_mag = o0["self"].get("ammo_mag")
    for i in range(12):
        seq, evs = run(Action(fire=1 if i % 2 == 0 else 0), 1)
        fired += sum(1 for e in evs if e.get("type") == "weapon_fired")
        mag = seq[-1]["self"].get("ammo_mag")
        ammo_changed |= mag is not None and last_mag is not None and mag != last_mag
        last_mag = mag
    record("fire", fired > 0 or ammo_changed, {"weapon_fired_events": fired, "ammo_changed": ammo_changed})

    # jump
    o0 = fresh()
    z0 = o0["self"]["pos"][2]
    seq, _ = run(Action(jump=1), 1)
    seq2, _ = run(noop, 6)
    zmax = max(o["self"]["pos"][2] for o in seq + seq2)
    record("jump", zmax - z0 > 0.05, {"max_rise": round(zmax - z0, 4)})

    # stance and inventory verbs: a failure is a warning, never a status change
    o0 = fresh()
    seq, _ = run(Action(crouch=1), 4)
    crouched = any(o["self"].get("crouched") for o in seq)
    eyes = [(o.get("extra") or {}).get("eye_height_now") for o in [o0] + seq]
    eye_moved = len({e for e in eyes if isinstance(e, (int, float))}) > 1
    record("crouch", bool(crouched or eye_moved), {"crouched_seen": bool(crouched), "eye_height_moved": eye_moved})

    o0 = fresh()
    w0 = o0["self"].get("weapon")
    seq, _ = run(Action(next_weapon=1), 1)
    seq2, _ = run(noop, 6)
    weapons = {o["self"].get("weapon") for o in seq + seq2} - {None}
    record("next_weapon", any(w != w0 for w in weapons), {"weapon_before": w0, "weapons_after": sorted(map(str, weapons))})

    o0 = fresh()
    seq, _ = run(Action(fire=1), 6)
    m0 = seq[-1]["self"].get("ammo_mag")
    seq, _ = run(Action(reload=1), 1)
    seq2, _ = run(noop, 40)
    mags = [o["self"].get("ammo_mag") for o in seq + seq2]
    record("reload", m0 is not None and any(m is not None and m > m0 for m in mags), {"mag_before": m0, "mag_max_after": max([m for m in mags if m is not None], default=None)})

    # look: only for adapters that declare it; one that does not is never sent a look
    if supported["look"]:
        # A game whose own turn limit is below the probe size (bSerene caps turning at 2.29 deg
        # per step, declared in humanlike.turn_deg) is probed inside that limit.
        tdeg = ((caps.get("humanlike") or {}).get("turn_deg") or {}) if isinstance(caps, dict) else {}
        cap_deg = min([float(v) for v in tdeg.values() if isinstance(v, (int, float)) and v > 0] or [LOOK_PROBE_DEG * 2])
        probe = LOOK_PROBE_DEG if cap_deg >= LOOK_PROBE_DEG else round(0.8 * cap_deg, 4)
        tol = LOOK_TOL_DEG * probe / LOOK_PROBE_DEG
        o0 = fresh()
        prev, realised = o0, []
        for _ in range(3):
            seq, _ = run(Action(look=(probe, 0.0)), 1)
            realised.append(round(wrap_deg(seq[-1]["self"]["yaw_deg"] - prev["self"]["yaw_deg"]), 4))
            prev = seq[-1]
        # A shipped one-frame input lag (Quake family: SV_Frame reads input before the client
        # sends) moves part of step 1 into step 2. Accept that, but only when the later steps
        # are exact and no step turns faster than commanded, so a snap or rate leak still fails.
        steady = all(abs(r - probe) <= tol for r in realised[1:])
        no_overshoot = all(r <= probe + tol for r in realised)
        exact = abs(realised[0] - probe) <= tol
        lagged = 0.5 * probe <= realised[0] < probe - tol
        ok = steady and no_overshoot and (exact or lagged)
        record("look", ok, {"commanded_deg": probe, "realised_yaw_deg": realised,
                            "tolerance_deg": round(tol, 4), "game_turn_limit_deg": None if probe == LOOK_PROBE_DEG else cap_deg,
                            "first_step_lag_deg": None if exact else round(probe - realised[0], 4)})
    else:
        out["look"] = {"status": "unsupported", "declared_supported": False,
                       "note": "capabilities()['look'] is false, so no look was sent"}

    # aim: resolves through the macro and steps without error (no hit is required)
    o0 = fresh()
    res.reset(seed)
    obs, n_target, n_fire, n_look = o0, 0, 0, 0
    for _ in range(6):
        a = res(Action(aim=1), obs)
        obs, _ = ad.step(a)
        rec.see(obs)
        # with the layer, the macro runs inside ad.step: read what it decided afterwards
        applied = (getattr(ad, "last_applied", None) or a) if res.passthrough else a
        macro = getattr(ad, "macro", None) if res.passthrough else res.macro
        n_look += applied.look is not None
        n_fire += applied.fire
        n_target += (getattr(macro, "last", None) or {}).get("target") is not None
    record("aim", True, {"steps": 6, "steps_with_target": n_target,
                         "looks_sent": n_look, "fire_pressed": n_fire,
                         "resolved_by": "HumanLikeLayer" if res.passthrough else "ActionResolver"})
    return out


# ======================================================================= driver

def run_smoke(adapter: Adapter | type[Adapter], *, episodes: int = 3, steps: int = 600, seed: int = 1,
              det_steps: int = 200, config: dict[str, Any] | None = None,
              screenshot: str | Path | None = None, det_relaunch: bool = False,
              humanlike: bool = False, timeout_s: float = 1800.0,
              close_timeout_s: float = 60.0, spec: str | None = None) -> dict[str, Any]:
    """Run every smoke phase and return the report dict (see module docstring)."""
    t_start = time.monotonic()
    report: dict[str, Any] = {
        "ufa_contract": CONTRACT_VERSION, "adapter_spec": spec,
        "started_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "host": {"python": sys.version.split()[0], "platform": platform.platform()},
        "args": {"episodes": episodes, "steps": steps, "seed": seed, "det_steps": det_steps,
                 "config": config or {}, "det_relaunch": det_relaunch, "humanlike": humanlike,
                 "timeout_s": timeout_s},
        "phases": {}, "errors": [], "timed_out": False,
    }
    rec = _Recorder()
    state: dict[str, Any] = {"ad": None, "launched": False}

    def body() -> None:
        def make() -> None:
            ad = adapter() if isinstance(adapter, type) else adapter
            if humanlike:
                from .humanlike import HumanLikeLayer
                ad = HumanLikeLayer(ad)
            state["ad"] = ad
            report["adapter"] = {"class": type(ad).__name__, "name": ad.name, "tier": ad.tier,
                                 "engine": ad.engine}
            ad.launch(seed, config or {})
            state["launched"] = True
        _phase(report, "launch", make)
        ad: Adapter | None = state["ad"]
        if ad is None or not state["launched"]:
            return
        caps = _phase(report, "capabilities", ad.capabilities) or {}
        report["capabilities"] = caps
        report["capability_problems"] = validate_capabilities(caps)
        res = ActionResolver(ad).configure(caps)
        report["episodes"] = _phase(report, "episodes", lambda: _episodes(ad, rec, episodes, steps, seed, res))

        def relaunch() -> None:
            ad.close()
            ad.launch(seed, config or {})
        report["determinism"] = _phase(report, "determinism", lambda: _determinism(
            ad, rec, seed, det_steps, relaunch if det_relaunch else None, res))
        report["probes"] = _phase(report, "probes", lambda: _probes(ad, rec, seed, caps, res))
        if screenshot is not None:
            def shot() -> dict[str, Any]:
                ok = bool(ad.screenshot(str(screenshot)))
                return {"ok": ok, "path": str(screenshot) if ok else None}
            report["screenshot"] = _phase(report, "screenshot", shot)
        if humanlike and isinstance(getattr(ad, "counters", None), dict):
            report["humanlike"] = {"supported": getattr(ad, "supported", None),
                                   "reason": getattr(ad, "reason", None), **ad.counters}

    th = threading.Thread(target=body, name="ufa-smoke", daemon=True)
    th.start()
    th.join(timeout_s)
    if th.is_alive():
        report["timed_out"] = True
        report["errors"].append(f"global timeout after {timeout_s:.0f}s")
    # close() is ALWAYS called, and is itself bounded
    ad = state["ad"]
    if ad is not None:
        ct = threading.Thread(target=lambda: _safe_close(ad, report), daemon=True)
        ct.start()
        ct.join(close_timeout_s)
        if ct.is_alive():
            report["errors"].append(f"close() did not return within {close_timeout_s:.0f}s")
    th.join(5.0)
    report["validation"] = {"obs_checked": rec.checked, "obs_invalid": rec.invalid,
                            "top_problems": rec.problems.most_common(20)}
    report["events_seen"] = dict(rec.events)
    report["sample_obs"] = rec.sample_obs
    report["wall_s_total"] = round(time.monotonic() - t_start, 2)
    report["verdict"] = verdict(report)
    return report


def _safe_close(ad: Adapter, report: dict[str, Any]) -> None:
    try:
        ad.close()
        report["phases"]["close"] = {"status": "ok"}
    except Exception as e:
        report["phases"]["close"] = {"status": "error", "error": f"{type(e).__name__}: {e}"}
        report["errors"].append(f"close: {e}")


def verdict(r: dict[str, Any]) -> dict[str, Any]:
    """PASS: launched, every phase ok, schema clean, move/turn/fire respond.
    PARTIAL: ran and schema clean but a core probe failed or a later phase errored.
    FAIL: did not launch, timed out, crashed during the random episodes, or invalid obs."""
    reasons: list[str] = []
    ph = r.get("phases", {})
    val = r.get("validation", {})
    eps = r.get("episodes") or {}
    det = r.get("determinism") or {}
    probes = r.get("probes") or {}
    fail = False
    if ph.get("launch", {}).get("status") != "ok":
        fail = True
        reasons.append("launch failed")
    if r.get("timed_out"):
        fail = True
        reasons.append("global timeout")
    if ph.get("episodes", {}).get("status") != "ok":
        fail = True
        reasons.append("random-agent episodes did not complete")
    if val.get("obs_invalid", 0) > 0:
        fail = True
        reasons.append(f"{val['obs_invalid']} of {val.get('obs_checked')} observations violate the schema")
    if val.get("obs_checked", 0) == 0:
        fail = True
        reasons.append("no observation was produced")
    if r.get("capability_problems"):
        reasons.append("capabilities problems: " + "; ".join(r["capability_problems"]))
    partial = False
    for name in CORE_PROBES:
        st = probes.get(name, {}).get("status")
        if st != "pass":
            partial = True
            reasons.append(f"probe {name}: {st or 'not run'}")
    for name in ("determinism", "probes", "screenshot"):
        if ph.get(name, {}).get("status") == "error":
            partial = True
            reasons.append(f"phase {name} errored")
    status = "FAIL" if fail else ("PARTIAL" if partial or r.get("capability_problems") else "PASS")
    shot = r.get("screenshot") or {}
    caps = r.get("capabilities") or {}
    warnings: list[str] = []          # do not change the status, but must be addressed
    if not shot.get("path"):
        warnings.append("no screenshot.png: provide one (adapter.screenshot or a virtual-display capture)")
    cadence = (r.get("episodes") or {}).get("game_s_per_step")
    if isinstance(cadence, (int, float)) and abs(cadence - 4.0 / 30.0) > 4.0 / 30.0 * 0.05:
        warnings.append(f"cadence: {cadence} game seconds per step, the contract is 0.1333 (7.5 Hz)")
    if det and det.get("deterministic") is False:
        warnings.append(f"not deterministic over {det.get('steps')} steps "
                        f"(first divergence at step {det.get('first_divergence_step')}: "
                        f"{det.get('diverging_fields')})")
    for name, pr in probes.items():
        if name not in CORE_PROBES and pr.get("status") == "fail":
            warnings.append(f"probe {name}: declared supported but failed")
    seen = r.get("events_seen") or {}
    landed = int(seen.get("hit", 0) or 0) + int(seen.get("damage_dealt", 0) or 0)
    if int(seen.get("kill", 0) or 0) > landed:
        warnings.append(f"implausible events: {seen.get('kill')} kill events but only {landed} hit or "
                        "damage_dealt events; check for false kills (an emptied actor list, self or team kills)")
    if not ("hit" in seen or "damage_dealt" in seen):
        warnings.append("no hit or damage_dealt event: the fire probe only proves a shot was fired, "
                        "so confirm with a scripted aimer that shots can land, and record hit_verified "
                        "in STATUS.json")
    return {
        "status": status, "reasons": reasons, "warnings": warnings,
        "schema_valid": val.get("obs_invalid", 1) == 0 and val.get("obs_checked", 0) > 0,
        "obs_checked": val.get("obs_checked", 0), "obs_invalid": val.get("obs_invalid", 0),
        "steps_per_s": eps.get("steps_per_s"), "real_time_factor": eps.get("real_time_factor"),
        "deterministic": det.get("deterministic"),
        "probes": {k: probes.get(k, {}).get("status") for k in ALL_PROBES},
        "events_seen": sorted(k for k in r.get("events_seen", {}) if k in EVENT_TYPES),
        "events_missing": [k for k in EVENT_TYPES if k not in r.get("events_seen", {})],
        "humanlike_supported": (caps.get("humanlike") or {}).get("supported"),
        "speed_mode": (caps.get("speed") or {}).get("mode"),
        "screenshot": shot.get("path"),
        "wall_s_total": r.get("wall_s_total"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ufa.smoke", description="UFA common smoke harness.")
    ap.add_argument("adapter", help="module path, file path or slug, optionally :ClassName")
    ap.add_argument("--out", default="smoke.json")
    ap.add_argument("--episodes", type=int, default=3)
    ap.add_argument("--steps", type=int, default=600)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--det-steps", type=int, default=200)
    ap.add_argument("--det-relaunch", action="store_true",
                    help="close and relaunch the game between the two determinism runs")
    ap.add_argument("--config", default=None, help="JSON string or path to a JSON file for launch()")
    ap.add_argument("--screenshot", default=None,
                    help="PNG path (default: screenshot.png beside --out); 'none' disables")
    ap.add_argument("--humanlike", action="store_true", help="run through HumanLikeLayer")
    ap.add_argument("--timeout", type=float, default=1800.0, help="global timeout in seconds")
    a = ap.parse_args(argv)

    from .registry import load_adapter_class
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    config: dict[str, Any] = {}
    if a.config:
        p = Path(a.config)
        config = json.loads(p.read_text(encoding="utf-8") if p.exists() else a.config)
    shot: Path | None = None if (a.screenshot or "").lower() == "none" else \
        Path(a.screenshot).resolve() if a.screenshot else out.parent / "screenshot.png"
    try:
        cls = load_adapter_class(a.adapter)
    except Exception as e:
        rep = {"adapter_spec": a.adapter, "errors": [f"import: {type(e).__name__}: {e}"],
               "phases": {}, "verdict": {"status": "FAIL", "reasons": [f"cannot import adapter: {e}"]}}
        out.write_text(json.dumps(rep, indent=2), encoding="utf-8")
        print(f"FAIL: cannot import adapter: {e}")
        return 2
    rep = run_smoke(cls, episodes=a.episodes, steps=a.steps, seed=a.seed, det_steps=a.det_steps,
                    config=config, screenshot=shot, det_relaunch=a.det_relaunch,
                    humanlike=a.humanlike, timeout_s=a.timeout, spec=a.adapter)
    out.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    v = rep["verdict"]
    print(f"{v['status']}: obs {v['obs_checked']} (invalid {v['obs_invalid']}), "
          f"{v['steps_per_s']} steps/s, rtf {v['real_time_factor']}, deterministic={v['deterministic']}, "
          f"probes={v['probes']}, events={v['events_seen']}")
    for reason in v["reasons"]:
        print("  -", reason)
    for w in v.get("warnings", []):
        print("  warning:", w)
    print(f"report: {out}")
    return {"PASS": 0, "PARTIAL": 1}.get(v["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
