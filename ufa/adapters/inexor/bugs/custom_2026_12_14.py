"""Inexor refill by adding, 2026-12-14 (D164, D167(d), D169 of DECISIONS-LOG-2026-12-08.md): the ONE gate type of the three new causes
IXN-RF-R01, IXN-RF-R02 and IXN-RF-R03. Loaded beside ``custom_2026_12`` and ``custom_2026_12_06`` (both unchanged, frozen at
bugs-inexor-freeze3); the oracle of the new causes is the frozen IXN6_FISTBIT of ``custom_2026_12_06`` with a new bit each.

IXN8_PHITX is the frozen IXN6_PHIT (own pistol hits, a count inside a window of game seconds, the agent alive and holding the pistol at
both ends of each step) with two optional per hit tests added, each written so that the IX8 evaluator of the hook
(bugs-work/refill/ix8_eval.cpp.txt) can test the SAME numbers operation for operation, as the IX7 port of the frozen gates does:

  * ``min_lat_speed``: the agent's motion ACROSS the line to the hit target. With p0, p1 the agent's feet positions at the two
    observations of the step, q the target's position at the start of the step (t-1) and dt the game time between the two
    observations: ux = q.x - p0.x, uy = q.y - p0.y, h = sqrt(ux * ux + uy * uy) (the hit is not counted when h is not over 0),
    dx = p1.x - p0.x, dy = p1.y - p0.y, lateral speed = abs(dx * uy - dy * ux) / h / dt, in that order. This is the horizontal
    component of the step's displacement perpendicular to the agent to target line, per game second: strafing while shooting.
  * ``min_target_speed``: the hit target's own displacement between the two observations of the step over dt, dist(q0, q1) / dt
    (stream.dist), the target at both observations: hitting a target that itself moves.

``min_self_speed`` is the frozen test (Stream.speed, the agent's displacement over dt). All other parts are the frozen IXN6_PHIT
line for line: a qualifying hit is appended once per own damage_dealt event with detail.gun 6 on an actor alive at t-1, and the
gate passes at the step of a hit that closes ``min_count`` hits within ``window_s`` game seconds.
Standard library only.
"""
from __future__ import annotations

import math

from ufa.bugs import AGENT, register_gate
from ufa.bugs.stream import dist, vec3

from .custom_2026_12_06 import PISTOL, _pistol_step


def gate_phitx(s, P, cfg):
    v = float(cfg.get("min_self_speed", 0))
    lat = cfg.get("min_lat_speed")
    tv = cfg.get("min_target_speed")
    n = int(cfg.get("min_count", 1))
    w = cfg.get("window_s")
    hits = []
    for t in range(1, len(s)):
        if not _pistol_step(s, t):
            continue
        sp = s.speed(t)
        if sp is None or sp < v:
            continue
        p0, p1 = s.pos(t - 1), s.pos(t)              # not None and dt > 0 here, since s.speed(t) is not None
        dt = s.time(t) - s.time(t - 1)
        for e in s.events(t, "damage_dealt", source=AGENT):
            d = e.get("detail") or {}
            if d.get("gun") != PISTOL:
                continue
            tgt = s.actor(t - 1, e.get("target"))
            if tgt is None or tgt.get("alive") is False:
                continue
            if lat is not None:
                q = vec3(tgt.get("pos"))
                if q is None:
                    continue
                ux = q[0] - p0[0]
                uy = q[1] - p0[1]
                h = math.sqrt(ux * ux + uy * uy)
                if not (h > 0):
                    continue
                dx = p1[0] - p0[0]
                dy = p1[1] - p0[1]
                ls = abs(dx * uy - dy * ux) / h / dt
                if ls < float(lat):
                    continue
            if tv is not None:
                q0 = vec3(tgt.get("pos"))
                a1 = s.actor(t, e.get("target"))
                q1 = None if a1 is None else vec3(a1.get("pos"))
                if q0 is None or q1 is None:
                    continue
                ts = dist(q0, q1) / dt
                if ts < float(tv):
                    continue
            hits.append(t)
    out = []
    for i, t in enumerate(hits):
        lo = i - n + 1
        if lo < 0:
            continue
        if w is not None and s.time(t) - s.time(hits[lo]) > float(w):
            continue
        if not out or out[-1] != t:
            out.append(t)
    return out


register_gate("IXN8_PHITX", gate_phitx)
