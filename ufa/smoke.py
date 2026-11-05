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
  5. responsiveness probes, each after the readiness wait (see "Probe rules"):
     move -> pos, turn -> yaw, pitch -> pitch, fire -> weapon_fired or ammo change,
     jump -> z, reload -> magazine or reserve change, next_weapon -> weapon;
     look (only when the adapter declares ``capabilities()["look"]``) -> a +5 deg
     look changes yaw by 5 deg within LOOK_TOL_DEG on each of 3 steps; aim -> ``Action(aim=1)`` resolves
     through the aim macro and steps without error (it does not require a hit);
  6. event-type coverage over everything above;
  7. a screenshot through the adapter's optional ``screenshot(path)``;
  8. writes a JSON report whose ``verdict`` block summarises it all.

It never hangs: the whole run has a global ``--timeout`` and ``close()`` is
always called (itself bounded). Exit code 0 = PASS, 1 = PARTIAL, 2 = FAIL.

Probe rules (phase 5)
---------------------
Readiness. Many shipped games do not let the player act at once: a buy freeze, a
level-start weapon raise, a spawn transport. Before the action probes the harness
therefore waits until the agent can act. It only waits: it issues no-op actions and
never skips, shortens or scripts any shipped behaviour. Every probe starts from
``reset``, a preamble of 3 no-ops plus up to 40 more until the body is alive, and then
the wait. The basis is chosen once, in this order, and written to ``smoke.json`` under
``readiness`` (``basis``, ``steps_waited``, ``preamble_steps``, ``per_probe``):

  1. ``obs_extra_can_act``: the observation carries ``extra.can_act`` (bool). Each probe
     waits until it is true, at most MAX_READY_STEPS (150) steps.
  2. ``declared_ready_after_steps``: ``capabilities()["ready_after_steps"]`` (int,
     control steps counted from ``reset``). Each probe waits that many steps less the
     preamble.
  3. ``generic_movement``: otherwise, the harness tests movement in cycles of 6 steps
     (2 no-op, 2 forward, 2 back) for at most 150 steps. The body counts as able to act
     when a move window's displacement differs from the no-op window's by more than
     max(1 mm, 3 x the change in no-op drift since the last cycle), so being carried
     by a transport or a fall is not taken for control. Ready in the first cycle means
     no wait; ready in cycle k means a wait of 6 x (k + 1) steps. If movement never
     responds (``generic_movement_not_seen``), or move is declared unsupported, the
     probes run with no wait, exactly as before this rule.

Weapon-dependent probes (fire, reload, next_weapon). When such a probe fails and the
state at probe time shows the agent is unarmed, the status is ``not_applicable`` with a
``reason`` and the observed state in ``state_at_probe``. Unarmed means
``extra.armed`` is false, or ``self.weapon`` is null while ``capabilities()["obs"]``
declares that the adapter reads ``self.weapon`` (an undeclared null only means
"unknown", and the probe still fails). For fire and reload, no ammunition (every
reported ammunition count is 0) also counts. ``not_applicable`` does not make the
verdict PARTIAL; for the core fire probe it adds a warning, because fire was not
demonstrated. A probe that passes is never rewritten. The harness never picks up
items for the agent.

Reload. The probe fires ONCE (press for one step, release for one step), records the
magazine and reserve just before the reload press, presses reload, and watches 40
no-op steps. It passes when the magazine rises above, or the reserve falls below, that
pre-reload state. It is ``not_applicable`` when the agent is unarmed (above), when the
reserve is 0, or when the magazine was not below its level at probe start just before
the reload ("magazine full": the shot did not lower it, or the game refilled it on its
own).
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
                       PITCH_UP, TURN_LEFT_SLOW, TURN_RIGHT_FAST, Action, declared_extra_keys,
                       validate_obs, wrap_deg)

CORE_PROBES = ("move", "turn", "fire")        # must pass for a PASS verdict
ALL_PROBES = ("move", "turn", "pitch", "fire", "jump", "look", "aim")
LOOK_PROBE_DEG = 5.0
LOOK_TOL_DEG = 0.5

# Probe readiness and weapon probes (see "Probe rules" in the module docstring).
MAX_READY_STEPS = 150          # longest generic or can_act wait, in control steps (20 s of game time)
DECLARED_READY_MAX = 1500      # sanity cap on a declared ready_after_steps
READY_CYCLE_STEPS = 6          # generic test cycle: 2 no-op, 2 forward, 2 back
RELOAD_WAIT_STEPS = 40         # no-op steps watched after the reload press
NOT_APPLICABLE = "not_applicable"
NA_NO_WEAPON = "no weapon held at probe time"
NA_NO_AMMO = "no ammunition at probe time"
NA_NO_RESERVE = "no reserve ammunition to reload from"
NA_MAG_FULL = "magazine full"
READ_SOURCES = ("authoritative", "derived", "pixel")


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
        #: contract 1.3 extra keys the adapter claims; checked on every observation
        self.extra_keys: tuple[str, ...] = ()

    def see(self, obs: Any) -> dict[str, Any]:
        self.checked += 1
        probs = validate_obs(obs, self.extra_keys)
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


def _horiz_vec(a: list[float], b: list[float]) -> tuple[float, float]:
    return (b[0] - a[0], b[1] - a[1])


def _weapon_state(obs: dict[str, Any], caps: dict[str, Any]) -> dict[str, Any]:
    """What the observation says about the held weapon at probe time (recorded as is)."""
    s = obs.get("self") or {}
    extra = obs.get("extra") or {}
    src = ((caps.get("obs") or {}) if isinstance(caps, dict) else {}).get("self.weapon")
    st = {"weapon": s.get("weapon"), "ammo_mag": s.get("ammo_mag"),
          "ammo_reserve": s.get("ammo_reserve"), "weapon_declared_read": src in READ_SOURCES}
    if isinstance(extra.get("armed"), bool):
        st["extra.armed"] = extra["armed"]
    return st


def _no_weapon_reason(st: dict[str, Any], *, ammo_matters: bool = True) -> str | None:
    """The not-applicable reason for a weapon probe, or None when the agent is armed.

    No weapon: ``extra.armed`` is False, or ``self.weapon`` is null while the adapter
    declares that it reads ``self.weapon`` (otherwise null only means "unknown").
    No ammunition: every ammunition count the adapter reports is 0.
    """
    if st.get("extra.armed") is False:
        return NA_NO_WEAPON
    if st.get("weapon") in (None, "") and st.get("weapon_declared_read"):
        return NA_NO_WEAPON
    if ammo_matters:
        known = [v for v in (st.get("ammo_mag"), st.get("ammo_reserve")) if v is not None]
        if known and all(v == 0 for v in known):
            return NA_NO_AMMO
    return None


def _probes(ad: Adapter, rec: _Recorder, seed: int, caps: dict[str, Any],
            res: ActionResolver | None = None,
            readiness: dict[str, Any] | None = None) -> dict[str, Any]:
    supported = dict(caps.get("actions", {})) if isinstance(caps, dict) else {}
    supported["look"] = bool(caps.get("look")) if isinstance(caps, dict) else False
    res = res or ActionResolver(ad).configure(caps)
    noop = Action.noop()
    ready: dict[str, Any] = readiness if readiness is not None else {}

    def run(a: Action, k: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        seq, evs = [], []
        for _ in range(k):
            obs, ev = ad.step(a)
            rec.see(obs)
            seq.append(obs)
            evs.extend(obs.get("events", []) or [])
        return seq, evs

    def preamble() -> tuple[dict[str, Any], int]:
        """Reset, three no-ops, then wait (up to 40 no-ops) for a live body."""
        obs = rec.see(ad.reset(seed))
        n = 0
        for _ in range(3):
            obs, _ = ad.step(noop)
            rec.see(obs)
            n += 1
        for _ in range(40):                     # wait for a live body
            if (obs.get("self") or {}).get("alive"):
                break
            obs, _ = ad.step(noop)
            rec.see(obs)
            n += 1
        return obs, n

    def can_act(obs: dict[str, Any]) -> bool | None:
        v = (obs.get("extra") or {}).get("can_act")
        return v if isinstance(v, bool) else None

    def pos(obs: dict[str, Any]) -> list[float]:
        return (obs.get("self") or {}).get("pos") or [0.0, 0.0, 0.0]

    # -- readiness: decided ONCE, before the first probe. Every probe then starts from
    #    reset + preamble + that wait, and the wait issues no-op actions only.
    def detect() -> None:
        obs, pre = preamble()
        declared = caps.get("ready_after_steps") if isinstance(caps, dict) else None
        ready.update(preamble_steps=pre, max_wait_steps=MAX_READY_STEPS)
        if can_act(obs) is not None:
            ready.update(basis="obs_extra_can_act", steps_waited=None,
                         note="each probe waits (no-ops) until extra.can_act is true")
            return
        if isinstance(declared, int) and not isinstance(declared, bool) and declared >= 0:
            w = min(max(0, declared - pre), DECLARED_READY_MAX)
            ready.update(basis="declared_ready_after_steps", declared=declared, steps_waited=w)
            return
        if not supported.get("move"):
            ready.update(basis="no_wait_move_unsupported", steps_waited=0,
                         note="move is declared unsupported, so the generic movement test cannot run")
            return
        cycles: list[dict[str, Any]] = []
        prev_drift: tuple[float, float] | None = None
        k = 0
        while (k + 1) * READY_CYCLE_STEPS <= MAX_READY_STEPS:
            p0 = pos(obs)
            seq, _ = run(noop, 2)
            p1 = pos(seq[-1])
            seq, _ = run(Action(move=MOVE_FORWARD), 2)
            p2 = pos(seq[-1])
            seq, _ = run(Action(move=MOVE_BACK), 2)
            p3 = pos(seq[-1])
            obs = seq[-1]
            drift = _horiz_vec(p0, p1)
            fwd, back = _horiz_vec(p1, p2), _horiz_vec(p2, p3)
            change = 0.0 if prev_drift is None else math.hypot(drift[0] - prev_drift[0],
                                                               drift[1] - prev_drift[1])
            thr = max(1e-3, 3 * change)
            resp = max(math.hypot(fwd[0] - drift[0], fwd[1] - drift[1]),
                       math.hypot(back[0] - drift[0], back[1] - drift[1]))
            cycles.append({"cycle": k, "response": round(resp, 4), "threshold": round(thr, 4)})
            if resp > thr:
                w = 0 if k == 0 else (k + 1) * READY_CYCLE_STEPS
                ready.update(basis="generic_movement", steps_waited=w, detected_in_cycle=k,
                             cycles_tried=k + 1, last_cycles=cycles[-3:])
                return
            prev_drift = drift
            k += 1
        ready.update(basis="generic_movement_not_seen", steps_waited=0, cycles_tried=k,
                     last_cycles=cycles[-3:],
                     note=f"no movement response within {MAX_READY_STEPS} steps, "
                          "so the probes ran without a wait, as before")

    per_probe: dict[str, Any] = {}
    ready["per_probe"] = per_probe

    def fresh(name: str) -> dict[str, Any]:
        if "basis" not in ready:
            detect()
        obs, _pre = preamble()
        waited = 0
        if ready["basis"] == "obs_extra_can_act":
            while can_act(obs) is False and waited < MAX_READY_STEPS:
                obs, _ = ad.step(noop)
                rec.see(obs)
                waited += 1
            per_probe[name] = {"waited": waited, "can_act": can_act(obs)}
            return obs
        for _ in range(int(ready.get("steps_waited") or 0)):
            obs, _ = ad.step(noop)
            rec.see(obs)
            waited += 1
        per_probe[name] = {"waited": waited}
        return obs

    out: dict[str, Any] = {}

    def record(name: str, passed: bool, measure: dict[str, Any], na_reason: str | None = None) -> None:
        sup = bool(supported.get(name, False))
        status = "pass" if passed else ("fail" if sup else "unsupported")
        if passed and not sup:
            measure["note"] = "declared unsupported but the game responded"
        if status == "fail" and na_reason:
            status = NOT_APPLICABLE
            measure["reason"] = f"not applicable: {na_reason}"
        out[name] = {"status": status, "declared_supported": sup, **measure}

    # move: baseline drift with noops, then each direction until one moves the body
    o0 = fresh("move")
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
    o0 = fresh("turn")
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
    o0 = fresh("pitch")
    up, _ = run(Action(pitch=PITCH_UP), 3)
    dn, _ = run(Action(pitch=PITCH_DOWN), 3)
    d_up = up[-1]["self"]["pitch_deg"] - o0["self"]["pitch_deg"]
    d_dn = dn[-1]["self"]["pitch_deg"] - up[-1]["self"]["pitch_deg"]
    record("pitch", abs(d_up) > 0.5 or abs(d_dn) > 0.5,
           {"delta_up_deg": round(d_up, 3), "delta_down_deg": round(d_dn, 3)})

    # fire: alternate press/release so semi-automatic weapons fire too. A failure while
    # the agent holds no weapon or no ammunition is "not_applicable", not "fail".
    o0 = fresh("fire")
    st_fire = _weapon_state(o0, caps)
    fired = 0
    ammo_changed = False
    last_mag = o0["self"].get("ammo_mag")
    for i in range(12):
        seq, evs = run(Action(fire=1 if i % 2 == 0 else 0), 1)
        fired += sum(1 for e in evs if e.get("type") == "weapon_fired")
        mag = seq[-1]["self"].get("ammo_mag")
        ammo_changed |= mag is not None and last_mag is not None and mag != last_mag
        last_mag = mag
    record("fire", fired > 0 or ammo_changed,
           {"weapon_fired_events": fired, "ammo_changed": ammo_changed, "state_at_probe": st_fire},
           _no_weapon_reason(st_fire))

    # jump
    o0 = fresh("jump")
    z0 = o0["self"]["pos"][2]
    seq, _ = run(Action(jump=1), 1)
    seq2, _ = run(noop, 6)
    zmax = max(o["self"]["pos"][2] for o in seq + seq2)
    record("jump", zmax - z0 > 0.05, {"max_rise": round(zmax - z0, 4)})

    # stance and inventory verbs: a failure is a warning, never a status change
    o0 = fresh("crouch")
    seq, _ = run(Action(crouch=1), 4)
    crouched = any(o["self"].get("crouched") for o in seq)
    eyes = [(o.get("extra") or {}).get("eye_height_now") for o in [o0] + seq]
    eye_moved = len({e for e in eyes if isinstance(e, (int, float))}) > 1
    record("crouch", bool(crouched or eye_moved), {"crouched_seen": bool(crouched), "eye_height_moved": eye_moved})

    o0 = fresh("next_weapon")
    st_nw = _weapon_state(o0, caps)
    w0 = o0["self"].get("weapon")
    seq, _ = run(Action(next_weapon=1), 1)
    seq2, _ = run(noop, 6)
    weapons = {o["self"].get("weapon") for o in seq + seq2} - {None}
    record("next_weapon", any(w != w0 for w in weapons),
           {"weapon_before": w0, "weapons_after": sorted(map(str, weapons)), "state_at_probe": st_nw},
           _no_weapon_reason(st_nw, ammo_matters=False))

    # reload: fire ONCE (press, then release), then reload, and compare the magazine and
    # the reserve with their values just before the reload press.
    o0 = fresh("reload")
    st_rl = _weapon_state(o0, caps)
    m_start = o0["self"].get("ammo_mag")
    seq, evs = run(Action(fire=1), 1)
    seq1, evs1 = run(noop, 1)
    shots = sum(1 for e in evs + evs1 if e.get("type") == "weapon_fired")
    pre = seq1[-1]["self"]
    m_pre, r_pre = pre.get("ammo_mag"), pre.get("ammo_reserve")
    seq, _ = run(Action(reload=1), 1)
    seq2, _ = run(noop, RELOAD_WAIT_STEPS)
    mags = [o["self"].get("ammo_mag") for o in seq + seq2]
    resv = [o["self"].get("ammo_reserve") for o in seq + seq2]
    mag_up = m_pre is not None and any(m is not None and m > m_pre for m in mags)
    resv_down = r_pre is not None and any(r is not None and r < r_pre for r in resv)
    na = _no_weapon_reason(st_rl)
    if na is None and r_pre == 0:
        na = NA_NO_RESERVE
    if na is None and m_pre is not None and m_start is not None and m_pre >= m_start:
        na = NA_MAG_FULL
    record("reload", mag_up or resv_down,
           {"sequence": f"fire 1 step, release 1 step, reload 1 step, wait {RELOAD_WAIT_STEPS} no-op steps",
            "shots_fired": shots, "mag_at_probe": m_start, "mag_before": m_pre, "reserve_before": r_pre,
            "mag_max_after": max([m for m in mags if m is not None], default=None),
            "reserve_min_after": min([r for r in resv if r is not None], default=None),
            "state_at_probe": st_rl}, na)

    # look: only for adapters that declare it; one that does not is never sent a look
    if supported["look"]:
        # A game whose own turn limit is below the probe size (bSerene caps turning at 2.29 deg
        # per step, declared in humanlike.turn_deg) is probed inside that limit.
        tdeg = ((caps.get("humanlike") or {}).get("turn_deg") or {}) if isinstance(caps, dict) else {}
        cap_deg = min([float(v) for v in tdeg.values() if isinstance(v, (int, float)) and v > 0] or [LOOK_PROBE_DEG * 2])
        probe = LOOK_PROBE_DEG if cap_deg >= LOOK_PROBE_DEG else round(0.8 * cap_deg, 4)
        tol = LOOK_TOL_DEG * probe / LOOK_PROBE_DEG
        o0 = fresh("look")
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
    o0 = fresh("aim")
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
        rec.extra_keys = declared_extra_keys(caps)
        report["extra_keys_claimed"] = list(rec.extra_keys)
        res = ActionResolver(ad).configure(caps)
        report["episodes"] = _phase(report, "episodes", lambda: _episodes(ad, rec, episodes, steps, seed, res))

        def relaunch() -> None:
            ad.close()
            ad.launch(seed, config or {})
        report["determinism"] = _phase(report, "determinism", lambda: _determinism(
            ad, rec, seed, det_steps, relaunch if det_relaunch else None, res))
        readiness: dict[str, Any] = {}
        report["readiness"] = readiness
        report["probes"] = _phase(report, "probes", lambda: _probes(ad, rec, seed, caps, res, readiness))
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
        if st not in ("pass", NOT_APPLICABLE):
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
        if name in CORE_PROBES and pr.get("status") == NOT_APPLICABLE:
            warnings.append(f"probe {name}: {pr.get('reason')}, so it was not demonstrated; "
                            "confirm it once the agent is armed")
    rd = r.get("readiness") or {}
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
        "not_applicable": {k: pr.get("reason") for k, pr in probes.items()
                           if isinstance(pr, dict) and pr.get("status") == NOT_APPLICABLE},
        "readiness": {"basis": rd.get("basis"), "steps_waited": rd.get("steps_waited")},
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
