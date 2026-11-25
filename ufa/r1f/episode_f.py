"""R-1e's episode player, R-1d's ``episode.py`` rebuilt for the harness (``harness.py``).

Every step is acted through the harness: the body is called on alive steps only, the harness alone acts on dead
steps (respawn presses), moves and reloads. The action log is written and flushed BEFORE every step
(``actionlog``), a stall watchdog kills OUR OWN game, and a heartbeat is called every ``HEARTBEAT_STEPS`` steps.

The episode reading keeps every field of R-1's reading and adds the R-1e counts:

* ``visible_hits`` the registered count of the episode: own hit events whose target id (as text) is among the ids
  of ``perceivable_targets`` of the observation BEFORE the step, or, with no target id, when that list is not empty.
  The ids are recorded per step in the stream row (``r1.vis``) so the count can be recomputed from the stream
  (``count_stream``).
* ``hits`` the R-1d style count (every credited hit event), printed beside it.
* ``invisible_hits`` credited hits that were not visible, ``corpse_hits`` of those whose target was a dead actor in
  the observation before, ``null_target_hits`` credited hits with no target id, ``spike_events`` credited damage events above 10 x ``hp_max``.
* ``aim_err_median`` the median angle (degrees) from the view to the nearest perceived target over the steps with
  one, ``toward_share`` the share of those steps after which the error to the same target was smaller.
* ``harness`` the harness counters of the episode (dead steps, dead fire presses, reload presses).
"""
from __future__ import annotations

import hashlib
import math
import statistics
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from ..aim import AimMacro, direction, perceivable_targets
from ..contract import wrap_deg
from . import plan_f as P
from .actionlog import RecordingEnv
from .crash_rule import classify
from .reward_f import health_max, is_visible, own_credited, visible_ids
from .streams import SafeStreamWriter


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class EpisodeCrashed(RuntimeError):
    def __init__(self, kind: str, step: int, error: str, stream: str | None, actions: str | None) -> None:
        super().__init__(f"{kind} at step {step}: {error}")
        self.kind, self.step, self.error, self.stream, self.actions = kind, step, error, stream, actions


class Watchdog:
    """Fires ``on_hang`` once if ``arm()`` is not called again within ``seconds``."""

    def __init__(self, seconds: float, on_hang: Callable[[], None]) -> None:
        self.seconds, self.on_hang = float(seconds), on_hang
        self.fired = False
        self._t: threading.Timer | None = None

    def _fire(self) -> None:
        self.fired = True
        try:
            self.on_hang()
        except Exception:                                                 # noqa: BLE001
            pass

    def arm(self) -> None:
        self.stop()
        self._t = threading.Timer(self.seconds, self._fire)
        self._t.daemon = True
        self._t.start()

    def stop(self) -> None:
        if self._t is not None:
            self._t.cancel()
            self._t = None


def _dead_counter() -> dict[str, Any]:
    return {"dead_steps": 0, "deaths": 0, "respawns": 0, "dead_fire_presses": 0, "dead_jump_presses": 0,
            "dead_other_presses": 0, "dead_no_press": 0, "longest_dead_run": 0, "return_step_shots": 0, "_run": 0}


def _count_dead(d: dict[str, Any], alive_before: Any, applied: Any, alive_after: Any, events: Any = None) -> None:
    if alive_before is False:
        d["dead_steps"] += 1
        d["_run"] += 1
        d["longest_dead_run"] = max(d["longest_dead_run"], d["_run"])
        a = applied.to_dict() if applied is not None else {}
        f, j = int(a.get("fire", 0)), int(a.get("jump", 0))
        other = any(int(v) for k, v in a.items() if k not in ("fire", "jump", "look") and isinstance(v, (int, float)))
        d["dead_fire_presses"] += f > 0
        d["dead_jump_presses"] += j > 0
        d["dead_other_presses"] += other
        d["dead_no_press"] += not (f or j or other)
        if alive_after is True:
            d["respawns"] += 1
            d["_run"] = 0
            d["return_step_shots"] += sum(1 for e in events or [] if isinstance(e, dict)
                                          and e.get("type") == "weapon_fired" and e.get("source") == "self")
    elif alive_before is True and alive_after is False:
        d["deaths"] += 1


def _turn_cap(tc: dict[str, Any], before: Any, after: Any) -> None:
    hb, ha = before.get("humanlike") or {}, after.get("humanlike") or {}
    v = (ha.get("yaw_violations", 0) - hb.get("yaw_violations", 0)) + (ha.get("look_violations", 0)
                                                                       - hb.get("look_violations", 0))
    if v <= 0:
        return
    tc["violations"] += 1
    sb, sa = before.get("self") or {}, after.get("self") or {}
    if sb.get("alive") is False and sa.get("alive") is False:
        tc["violations_dead_both"] = tc.get("violations_dead_both", 0) + 1


# ---------------------------------------------------------------- the visible hit reading, shared with the analysis
def classify_hits(events: Any, before: Mapping[str, Any]) -> dict[str, int]:
    """The R-1e count of one step: credited hits, visible hits, invisible, corpse, null target, spike events."""
    ids = visible_ids(before)
    dead_ids = {str(a.get("id")) for a in (before.get("actors") or before.get("perceived") or [])
                if isinstance(a, dict) and a.get("alive") is False}
    m = health_max(before)
    out = {"hits": 0, "visible_hits": 0, "invisible_hits": 0, "corpse_hits": 0, "null_target_hits": 0, "spike_events": 0}
    for e in own_credited(events):
        t = e.get("type")
        if t == "damage_dealt":
            amt = e.get("amount")
            if isinstance(amt, (int, float)) and not isinstance(amt, bool) and float(amt) > 10.0 * m:
                out["spike_events"] += 1
        if t != "hit":
            continue
        out["hits"] += 1
        if e.get("target") is None:
            out["null_target_hits"] += 1
        if is_visible(e, ids):
            out["visible_hits"] += 1
        else:
            out["invisible_hits"] += 1
            if e.get("target") is not None and str(e["target"]) in dead_ids:
                out["corpse_hits"] += 1
    return out


def aim_error(geo: AimMacro, obs: Mapping[str, Any], tid: str | None = None) -> tuple[str, float] | None:
    """(id, degrees from the view to the aim point) of the nearest perceivable target, or of ``tid``."""
    s = obs.get("self") or {}
    if s.get("pos") is None or s.get("alive") is False or obs.get("perceived") is None:
        return None
    eye = geo.eye(obs)
    best = None
    for a in perceivable_targets(obs):
        if tid is not None and str(a.get("id")) != tid:
            continue
        y, p, d = direction(eye, geo.point(a))
        k = (d, str(a.get("id")))
        if best is None or k < best[0]:
            best = (k, (str(a.get("id")), math.hypot(wrap_deg(y - float(s["yaw_deg"])), p - float(s["pitch_deg"]))))
    return best[1] if best else None


def count_stream(path: str | Path) -> dict[str, Any]:
    """Recompute the visible hit count of one kept stream from its own rows. The ids of the observation before
    step i are in row i's ``r1.vis``. Row 0 is the reset observation and is not a control step."""
    from .actionlog import read_stream_tolerant
    p = Path(path)
    if not p.exists():
        return {"ok": False, "why": "stream missing", "steps": 0, "visible_hits": 0, "hits": 0}
    steps = vis = hits = 0
    for row in read_stream_tolerant(p):
        if "meta" in row or int(row.get("i", 0)) < 1:
            continue
        steps += 1
        ids = ((row.get("r1") or {}).get("vis")) or []
        for e in own_credited((row.get("obs") or {}).get("events")):
            if e.get("type") != "hit":
                continue
            hits += 1
            vis += int(is_visible(e, ids))
    return {"ok": True, "why": None, "steps": steps, "visible_hits": vis, "hits": hits}


def play_episode(env: RecordingEnv, arm: Any, harness: Any, game: str, unit: str, group: int, k: int, seed: int,
                 steps: int, stream_path: Path | None, actions_path: Path, label: str, *, guard: Any = None,
                 kill_own_game: Callable[[], None] | None = None, hang_s: float | None = None,
                 meta_extra: dict[str, Any] | None = None, beat: Callable[[int], None] | None = None) -> dict[str, Any]:
    from ..reflex.measure import EpisodeMeter
    from ..reflex.obs_guard import ObsKeyViolation
    t0 = time.time()
    meta = {"label": label, "experiment": P.EXPERIMENT, "unit": unit, "game": game, "policy": arm.name,
            "group": group, "episode": k, "seed": seed, "aim_helper": arm.aim_version, **(meta_extra or {})}
    env.begin(actions_path, meta)
    wd = Watchdog(hang_s if hang_s is not None else P.STALL_S, kill_own_game or (lambda: None))
    w = None
    dead = _dead_counter()
    turn_cap = {"violations": 0, "violations_dead_both": 0}
    tot = {"hits": 0, "visible_hits": 0, "invisible_hits": 0, "corpse_hits": 0, "null_target_hits": 0, "spike_events": 0}
    errs: list[float] = []
    toward = [0, 0]
    try:
        arm.reset(seed)
        harness.reset(seed)
        h0 = dict(harness.counters)
        wd.arm()
        obs = env.reset(seed)
        wd.stop()
        if guard is not None:
            guard.check(obs)
        mc0 = dict(getattr(env.macro, "counters", {}) or {})
        geo = AimMacro(0, sigma_deg=0.0).configure(env.capabilities())
        meter = EpisodeMeter(geo)
        meter._alive = (obs.get("self") or {}).get("alive")
        w = SafeStreamWriter(stream_path, meta, steps) if stream_path else None
        done_reason = None
        if w:
            w.row(0, obs, None)
        for t in range(1, steps + 1):
            alive_before = (obs.get("self") or {}).get("alive")
            vis = visible_ids(obs)
            ae = aim_error(geo, obs) if alive_before is not False else None
            if alive_before is False:
                arm.dead_step()
            a = harness.act(obs, arm)
            meter.before(obs)
            wd.arm()
            nobs, events = env.step(a)
            wd.stop()
            if guard is not None:
                guard.check(nobs)
            applied = env.last_applied
            _count_dead(dead, alive_before, applied, (nobs.get("self") or {}).get("alive"), events)
            _turn_cap(turn_cap, obs, nobs)
            meter.after(nobs, events)
            for kk, v in classify_hits(events, obs).items():
                tot[kk] += v
            if ae is not None:
                errs.append(ae[1])
                after = aim_error(geo, nobs, ae[0])
                if after is not None:
                    toward[1] += 1
                    toward[0] += int(after[1] < ae[1])
            if w:
                w.row(t, nobs, applied.to_dict() if applied is not None else None,
                      {**arm.info, "vis": vis, "harness": dict(harness.last),
                       "macro": dict(getattr(env.macro, "last", {}) or {})})
            obs = nobs
            if beat is not None and t % P.HEARTBEAT_STEPS == 0:
                beat(t)
            ep = obs.get("episode") or {}
            if ep.get("done"):
                done_reason = ep.get("reason") or "done"
                break
    except BaseException as e:
        wd.stop()
        kept = w.abort("refused" if isinstance(e, ObsKeyViolation) else "crashed") if w else None
        env.end(f"stopped {type(e).__name__}")
        if isinstance(e, ObsKeyViolation):
            raise
        kind = classify(e, first_obs=True, stall=wd.fired)
        step = 0 if env.steps_done < 0 else env.steps_done + 1
        raise EpisodeCrashed(kind, step, repr(e)[:300], str(kept) if kept else None, str(actions_path)) from e
    wd.stop()
    kept = w.close() if w else None
    env.end("complete")
    r = meter.result()
    dead.pop("_run")
    r.update(body=arm.name, group=group, episode=k, seed=seed, done_reason=done_reason,
             wall_s=round(time.time() - t0, 2), dead=dead, turn_cap=turn_cap, **tot,
             aim_err_median=round(statistics.median(errs), 4) if errs else None,
             toward_share=round(toward[0] / toward[1], 4) if toward[1] else None, toward_n=toward[1],
             harness={kk: v - h0.get(kk, 0) for kk, v in harness.counters.items()},
             macro={kk: v - mc0.get(kk, 0) for kk, v in (getattr(env.macro, "counters", {}) or {}).items()
                    if isinstance(v, (int, float))},
             stream=str(kept.name) if kept else None, stream_sha256=_sha(kept) if kept else None,
             stream_complete=bool(kept and kept == stream_path), actions=str(actions_path))
    return r
