"""Per step streams, episode readings and the exact permutation test of R-1. No game.

Stream format: the format ``ufa/bugs/stream.py`` documents and the H8 go check streams use, so
``ufa.bugs.stream.load_stream`` and explorer D's ``forensics_streams`` read R-1 streams as they
are. Line 1 is ``{"meta": {...}}``, then one row per control step,
``{"i": t, "obs": <obs after step t>, "action": <action the adapter received at step t>}``, row 0
holding the reset observation and action None. R-1 adds one key, ``"r1"``, with the body's own
record of the step (debounce suppressions, the helper's last resolution, the network's heads).

Readings per episode (agent's own events only: ``source`` "self" and not excluded by
``ufa.env.agent_credit_excluded``, the rule every reward and return of the expansion uses):
hits (hit EVENTS, the unit of the pass rule; in OpenArena one event per control step with at least one
hit), hit_amount (the events' ``amount`` summed, printed only), damage dealt, kills, shots
(``weapon_fired`` events), deaths, steps, perceived steps, and
FAST CROSSING HITS: hits on a step at whose start the nearest perceived enemy had moved more than
FAST_DEG degrees across the view since the step before, its bearing seen from the eye on each of
the two observations (explorer D's definition, ``forensics_streams.analyse`` ``omega``, and the
judgement's bar (b)).
"""
from __future__ import annotations

import gzip
import itertools
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..aim import direction, perceivable_targets
from ..contract import wrap_deg
from ..env import agent_credit_excluded

FAST_DEG: float = 3.0       # the helper's fire tolerance per step (D's FAST_DEG, judgement bar (b))


class StreamWriter:
    """Writes one episode stream as gzip json lines, row by row, then renames into place."""

    def __init__(self, path: Path, meta: Mapping[str, Any]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.tmp = self.path.with_name(self.path.name + ".part")
        self.fh = gzip.open(self.tmp, "wt", encoding="utf-8", compresslevel=5)     # 9 is slow per row
        self.fh.write(json.dumps({"meta": dict(meta)}, default=str) + "\n")
        self.rows = 0

    def row(self, i: int, obs: Mapping[str, Any], action: Mapping[str, Any] | None,
            extra: Mapping[str, Any] | None = None) -> None:
        r: dict[str, Any] = {"i": int(i), "obs": obs, "action": action}
        if extra:
            r["r1"] = extra
        self.fh.write(json.dumps(r, default=str) + "\n")
        self.rows += 1

    def close(self) -> None:
        if self.fh is None:
            return
        self.fh.close()
        self.fh = None
        os.replace(self.tmp, self.path)

    def abort(self, suffix: str) -> Path | None:
        """Keep a cut stream under ``<name>.<suffix>-N`` instead of renaming it into place, so a
        failed attempt is kept and never overwritten by its replay (review P2-4)."""
        if self.fh is None:
            return None
        self.fh.close()
        self.fh = None
        n = 1
        while True:
            dst = self.path.with_name(f"{self.path.name}.{suffix}-{n}")
            if not dst.exists():
                os.replace(self.tmp, dst)
                return dst
            n += 1


def own_events(events: Sequence[Mapping[str, Any]] | None) -> list[Mapping[str, Any]]:
    return [e for e in events or [] if isinstance(e, dict) and e.get("source") == "self"
            and not agent_credit_excluded(e)]


class EpisodeMeter:
    """Feed ``before(obs_acted_on)`` then ``after(obs_result, events)`` every step."""

    def __init__(self, geo: Any) -> None:
        self.geo = geo                       # an AimMacro used for eye and aim point geometry only
        self.n = {"steps": 0, "hits": 0, "hit_amount": 0.0, "damage": 0.0, "kills": 0, "shots": 0, "deaths": 0,
                  "perceived_steps": 0, "fast_steps": 0, "fast_hits": 0, "slow_hits": 0}
        self._prev: dict[Any, tuple[float, float]] = {}
        self._fast = False
        self._alive: bool | None = None

    def nearest(self, obs: Mapping[str, Any]) -> tuple[Any, float, float] | None:
        s = obs.get("self") or {}
        if s.get("pos") is None or s.get("alive") is False or obs.get("perceived") is None:
            return None
        eye = self.geo.eye(obs)
        best = None
        for a in perceivable_targets({"perceived": obs.get("perceived"), "self": s}):
            y, p, d = direction(eye, self.geo.point(a))
            k = (d, str(a.get("id")))
            if best is None or k < best[0]:
                best = (k, (a.get("id"), y, p))
        return best[1] if best else None

    def before(self, obs: Mapping[str, Any]) -> None:
        cur = self.nearest(obs)
        bearings: dict[Any, tuple[float, float]] = {}
        if cur is not None:
            eye = self.geo.eye(obs)
            for a in perceivable_targets({"perceived": obs.get("perceived"), "self": obs.get("self")}):
                y, p, _ = direction(eye, self.geo.point(a))
                bearings[a.get("id")] = (y, p)
        self._fast = False
        if cur is not None:
            self.n["perceived_steps"] += 1
            prev = self._prev.get(cur[0])
            if prev is not None:
                omega = math.hypot(wrap_deg(cur[1] - prev[0]), cur[2] - prev[1])
                self._fast = omega > FAST_DEG
                self.n["fast_steps"] += int(self._fast)
        self._prev = bearings

    def after(self, obs: Mapping[str, Any], events: Sequence[Mapping[str, Any]] | None) -> None:
        self.n["steps"] += 1
        for e in own_events(events):
            t = e.get("type")
            if t == "hit":
                self.n["hits"] += 1                  # the unit of the pass rule: hit EVENTS (plan HIT_UNIT)
                self.n["fast_hits" if self._fast else "slow_hits"] += 1
                try:
                    amt = float(e.get("amount") if e.get("amount") is not None else 1.0)
                except (TypeError, ValueError):
                    amt = 1.0
                self.n["hit_amount"] += amt if math.isfinite(amt) else 0.0
            elif t == "kill":
                self.n["kills"] += 1
            elif t == "weapon_fired":
                self.n["shots"] += 1
            elif t == "damage_dealt":
                try:
                    v = float(e.get("amount") or 0.0)
                except (TypeError, ValueError):
                    v = 0.0
                self.n["damage"] += v if math.isfinite(v) else 0.0
        alive = (obs.get("self") or {}).get("alive")
        if self._alive is True and alive is False:
            self.n["deaths"] += 1
        self._alive = alive

    def result(self) -> dict[str, Any]:
        r = dict(self.n)
        r["hits_per_shot"] = (r["hits"] / r["shots"]) if r["shots"] else None
        r["damage"] = round(r["damage"], 4)
        r["hit_amount"] = round(r["hit_amount"], 4)
        return r


# ---------------------------------------------------------------- the test
def exact_perm_one_sided(a: Sequence[float], b: Sequence[float]) -> dict[str, Any]:
    """Exact one sided permutation test of mean(a) > mean(b) over every assignment of the pooled
    values to two groups of the original sizes (C(12, 6) = 924 for six groups each), unpaired,
    the convention of PILOT-H8-RECIPE.md and PILOT-H9-RECIPE.md. p counts assignments whose
    difference is at least the observed one (ties count, with a 1e-12 tolerance)."""
    a, b = [float(x) for x in a], [float(x) for x in b]
    if not a or not b:
        raise ValueError("both samples need at least one value")
    pool = a + b
    na = len(a)
    obs = sum(a) / na - sum(b) / len(b)
    tot = sum(pool)
    n_ge = n = 0
    for idx in itertools.combinations(range(len(pool)), na):
        sa = sum(pool[i] for i in idx)
        d = sa / na - (tot - sa) / len(b)
        n += 1
        n_ge += d >= obs - 1e-12
    return {"diff": obs, "p": n_ge / n, "n_assignments": n, "mean_a": sum(a) / na, "mean_b": sum(b) / len(b)}


def group_means(episodes: Sequence[Mapping[str, Any]], key: str, groups: Sequence[int]) -> list[float]:
    """Mean of ``key`` per seed group, in the order of ``groups``. A group with no episode is an
    error: a missing cell must be reported, never silently dropped."""
    out = []
    for g in groups:
        vals = [float(e[key]) for e in episodes if int(e["group"]) == int(g)]
        if not vals:
            raise ValueError(f"no episode for group {g} and key {key}")
        out.append(sum(vals) / len(vals))
    return out


def per_body_table(episodes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Hits, damage, kills, shots, hits per shot and fast crossing hits per episode, per body."""
    out: dict[str, Any] = {}
    for body in sorted({e["body"] for e in episodes}):
        es = [e for e in episodes if e["body"] == body]
        n = len(es)
        shots = sum(e["shots"] for e in es)
        hits = sum(e["hits"] for e in es)
        steps = sum(e["steps"] for e in es)
        out[body] = {"episodes": n, "steps": steps,
                     **{f"{k}_per_episode": round(sum(e[k] for e in es) / n, 4)
                        for k in ("hits", "hit_amount", "damage", "kills", "shots", "fast_hits", "deaths",
                                  "perceived_steps")},
                     "hits_per_shot": round(hits / shots, 4) if shots else None,
                     "view_modes": _view_modes(es),
                     "hits_per_4096_steps": round(4096.0 * hits / steps, 4) if steps else None}
    return out


def _view_modes(es: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Share of steps and hit events per track view mode (free, track, macro), for network bodies
    (review P2-3). None for bodies without view heads."""
    tot: dict[str, list[float]] = {}
    for e in es:
        for k, v in (e.get("view_modes") or {}).items():
            t = tot.setdefault(k, [0.0, 0.0])
            t[0] += v["steps"]
            t[1] += v["hits"]
    if not tot:
        return None
    n = sum(v[0] for v in tot.values()) or 1.0
    return {k: {"share": round(v[0] / n, 4), "hits": v[1]} for k, v in sorted(tot.items())}
