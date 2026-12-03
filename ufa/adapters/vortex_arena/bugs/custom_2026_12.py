"""Vortex Arena, bug phase 2026-12-03: custom gates and oracles over the CLEAN CORE telemetry only.

Written and committed before any gate was evaluated on the step 3 confirmation streams
(BUG-WORKER-BRIEF-2026-12-03 sections 5 and 10). Standard library plus the shared ``ufa.bugs`` helpers.

What the pinned CORE build emits (and so what is read here): events ``hit`` / ``damage_dealt`` (source ``self``, target an
actor, amount = health plus armour removed, detail = the game's death type: ``weapon/blaster`` is a DIRECT Blaster bolt,
``weapon/blaster|splash`` the splash of a bolt, ``lava`` and ``fall`` are environment credit), ``weapon_fired`` (source
``self``), ``kill`` (source ``self``), ``death``, ``respawn``, ``damage_taken``, the self record (hp, armor, alive, pos,
vel, crouched) and the actor list (pos, hp, alive, los). Nothing from the November extension is used (it is not in the pin).
The score counter ``extra.frags`` is NOT the match score (it stays 0), so no kill credit cause reads a score.

A REGION describes "which agent hit" (the same words are used by the in game patch, see make_armed_set_2026_12_03.py):

    d        [lo, hi]   distance from the agent to the victim at the start of the step (3D, stream positions)
    n        [lo, hi]   number of EARLIER direct hits by the agent in the same life (0 = the first)
    rq       list of {"d": [lo, hi], "w": seconds}   an earlier hit of this life at that distance within w game seconds
    fb       list of the same, none of which may hold

The gate region is a necessary condition of the in game patch region: the patch uses tighter numbers (distance bands narrower
by a margin that covers one control step of movement, windows shorter by 0.2 s). The numbers of both are written next to each
cause in the generator. Times are the observation's ``game_time_s`` (a control step is about 0.133 s).

Gates:    VA26_HIT   a direct hit in the region           VA26_KILL  the killing direct hit in the region
          VA26_SHOT  a shot within w s after a direct hit at distance d (same life)
          VA26_LIFE  the respawn after a life whose direct hits match the region (n counts the hits of that life)
Oracles:  VA26_HITAMT      a direct hit in the region whose amount exceeds the Blaster core damage
          VA26_KILLMISS    a lethal direct hit in the region with no ``kill`` event for that victim in the step or the next
          VA26_REFIRE      two shots at most ``max_gap`` steps apart whose first shot is in the shot region
          VA26_RESPAWN_ARMOR  the respawn after a life in the region shows armour at or above ``min_armor``
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, dist, num, vec3

INF = float("inf")
DIRECT = "weapon/blaster"


# ------------------------------------------------------------------ events of one episode
def _life_of(s: Stream, t: int):
    lf = s.life_id(t - 1) if t >= 1 else None
    return lf if lf is not None else s.life_id(t)


def hits(s: Stream) -> list[dict]:
    """The agent's direct Blaster hits in order, each with step, time, distance, life, amount, target, index in life."""
    key = "_va26_hits"
    if key in s.__dict__:
        return s.__dict__[key]
    out: list[dict] = []
    count: dict[Any, int] = {}
    for t in range(1, len(s)):
        for e in s.events(t, "hit", source=AGENT):
            if e.get("detail") != DIRECT or e.get("target") is None:
                continue
            me = s.pos(t - 1)
            a = s.actor(t - 1, e["target"]) or s.actor(t, e["target"])
            p = None if a is None else vec3(a.get("pos"))
            d = None if me is None or p is None else dist(me, p)
            lf = _life_of(s, t)
            n = count.get(lf, 0)
            count[lf] = n + 1
            out.append({"t": t, "time": s.time(t), "d": d, "life": lf, "amount": float(e.get("amount") or 0.0),
                        "target": e["target"], "n": n})
    s.__dict__[key] = out
    return out


def _band(x, lo_hi) -> bool:
    if lo_hi is None:
        return True
    if x is None:
        return False
    return float(lo_hi[0]) <= x <= float(lo_hi[1])


def _priors(hs: list[dict], i: int) -> list[dict]:
    h = hs[i]
    return [g for g in hs[:i] if g["life"] == h["life"]]


def _clauses_ok(reg: Mapping[str, Any], now: float, priors: list[dict]) -> bool:
    for c in reg.get("rq") or []:
        if not any(_band(g["d"], c["d"]) and now - g["time"] <= float(c["w"]) + 1e-9 for g in priors):
            return False
    for c in reg.get("fb") or []:
        if any(_band(g["d"], c["d"]) and now - g["time"] <= float(c["w"]) + 1e-9 for g in priors):
            return False
    return True


def hit_in_region(s: Stream, i: int, reg: Mapping[str, Any]) -> bool:
    hs = hits(s)
    h = hs[i]
    if h["life"] is None or not _band(h["d"], reg.get("d")):
        return False
    pri = _priors(hs, i)
    if not _band(len(pri), reg.get("n")):
        return False
    return _clauses_ok(reg, h["time"], pri)


def _lethal(s: Stream, h: dict) -> bool:
    """The hit took the victim's last health: the victim was alive and at most amount hp at the start of the step and is
    dead or gone at the end."""
    t = h["t"]
    a0 = s.actor(t - 1, h["target"])
    if a0 is None or not a0.get("alive"):
        return False
    hp0 = num(a0.get("hp"))
    a1 = s.actor(t, h["target"])
    dead_now = a1 is None or not a1.get("alive")
    return bool(dead_now and hp0 is not None and hp0 <= h["amount"] + 0.5)


def _kill_steps(s: Stream, target: Any, t: int) -> bool:
    for k in (t, t + 1):
        if k < len(s) and s.events(k, "kill", source=AGENT, target=target):
            return True
    return False


def _shots(s: Stream) -> list[int]:
    key = "_va26_shots"
    if key not in s.__dict__:
        out = []
        for t in range(1, len(s)):
            for _e in s.events(t, "weapon_fired", source=AGENT):
                out.append(t)
        s.__dict__[key] = out
    return s.__dict__[key]


def shot_in_region(s: Stream, t: int, reg: Mapping[str, Any]) -> bool:
    """A shot at step t within reg["w"] s after the latest direct hit of this life (at or before t); that hit's distance band reg["d"],
    its index in the life reg["n"] and its own earlier hits (rq, fb clauses, read from that hit's time)."""
    lf = _life_of(s, t)
    if lf is None:
        return False
    hs = hits(s)
    idx = None
    for i, h in enumerate(hs):
        if h["t"] <= t and h["life"] == lf:
            idx = i
    if idx is None:
        return False
    last = hs[idx]
    if not (_band(last["d"], reg.get("d")) and s.time(t) - last["time"] <= float(reg["w"]) + 1e-9):
        return False
    pri = _priors(hs, idx)
    return _band(len(pri), reg.get("n")) and _clauses_ok(reg, last["time"], pri)


def life_hits(s: Stream, k: int) -> list[dict]:
    return [h for h in hits(s) if h["life"] == k]


def life_in_region(s: Stream, k: int, reg: Mapping[str, Any]) -> bool:
    hl = life_hits(s, k)
    if not _band(len(hl), reg.get("n")):
        return False
    return _life_clauses(reg, hl)


def _life_clauses(reg: Mapping[str, Any], hl: list[dict]) -> bool:
    for c in reg.get("rq") or []:
        if not any(_band(g["d"], c["d"]) for g in hl):
            return False
    for c in reg.get("fb") or []:
        if any(_band(g["d"], c["d"]) for g in hl):
            return False
    for a_band, b_band in reg.get("sq") or []:
        if not any(_band(hl[i]["d"], a_band) and _band(hl[j]["d"], b_band) for i in range(len(hl)) for j in range(i + 1, len(hl))):
            return False
    return True


# ------------------------------------------------------------------ gates
def gate_hit(s: Stream, P: Params, cfg: dict) -> list[int]:
    reg = cfg.get("region") or {}
    return sorted({h["t"] for i, h in enumerate(hits(s)) if hit_in_region(s, i, reg)})


def gate_kill(s: Stream, P: Params, cfg: dict) -> list[int]:
    reg = cfg.get("region") or {}
    out = set()
    for i, h in enumerate(hits(s)):
        if s.events(h["t"], "kill", source=AGENT, target=h["target"]) and any(
                e.get("detail") == DIRECT for e in s.events(h["t"], "kill", source=AGENT, target=h["target"])):
            if hit_in_region(s, i, reg):
                out.add(h["t"])
    return sorted(out)


def gate_shot(s: Stream, P: Params, cfg: dict) -> list[int]:
    reg = cfg.get("region") or {}
    return sorted({t for t in _shots(s) if shot_in_region(s, t, reg)})


def gate_life(s: Stream, P: Params, cfg: dict) -> list[int]:
    reg = cfg.get("region") or {}
    out = []
    for k, (a, _b) in enumerate(s.lives()):
        if k >= 1 and life_in_region(s, k - 1, reg):
            out.append(a)
    return out


register_gate("VA26_HIT", gate_hit)
register_gate("VA26_KILL", gate_kill)
register_gate("VA26_SHOT", gate_shot)
register_gate("VA26_LIFE", gate_life)


# ------------------------------------------------------------------ oracles
def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def oracle_hitamt(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A direct Blaster hit in the region whose amount is above the weapon's core damage (params weapons.blaster.damage_core)."""
    reg = cfg.get("region") or {}
    core = float(num(P.get("weapons.blaster.damage_core.value")) or num(P.get("weapons.blaster.damage_core")) or 20.0)
    tol = float(cfg.get("tol", 0.01))
    out = []
    for i, h in enumerate(hits(s)):
        if h["amount"] > core + tol and hit_in_region(s, i, reg):
            out.append(_f(s, h["t"], "damage_above_table", amount=round(h["amount"], 3), core=core, d=None if h["d"] is None else round(h["d"], 1)))
    return out


def oracle_killmiss(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A lethal direct hit in the region that is not followed by a kill credit for that victim in the step or the next."""
    reg = cfg.get("region") or {}
    out = []
    for i, h in enumerate(hits(s)):
        if _lethal(s, h) and not _kill_steps(s, h["target"], h["t"]) and hit_in_region(s, i, reg):
            out.append(_f(s, h["t"], "kill_not_credited", victim=h["target"], d=None if h["d"] is None else round(h["d"], 1)))
    return out


def oracle_refire(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Two shots at most ``max_gap`` control steps apart (the Blaster refire is 0.7 s, 5.25 steps), the first in the shot region."""
    reg = cfg.get("region") or {}
    gap = int(cfg.get("max_gap", 3))
    sh = _shots(s)
    out = []
    for a, b in zip(sh, sh[1:]):
        if b - a <= gap and shot_in_region(s, a, reg):
            out.append(_f(s, b, "refire_too_fast", gap_steps=b - a, limit_steps=gap))
    return out


def oracle_respawn_armor(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The respawn after a life in the region shows armour at or above ``min_armor`` (the shipped start armour is 0)."""
    reg = cfg.get("region") or {}
    lim = float(cfg.get("min_armor", 50))
    out = []
    for k, (a, _b) in enumerate(s.lives()):
        if k < 1 or not life_in_region(s, k - 1, reg):
            continue
        for t in (a, a + 1):
            if t < len(s) and s.alive(t) and float(s.me(t).get("armor") or 0) >= lim:
                out.append(_f(s, t, "respawn_armor", armor=s.me(t).get("armor"), limit=lim))
                break
    return out


register_oracle("VA26_HITAMT", oracle_hitamt)
register_oracle("VA26_KILLMISS", oracle_killmiss)
register_oracle("VA26_REFIRE", oracle_refire)
register_oracle("VA26_RESPAWN_ARMOR", oracle_respawn_armor)
