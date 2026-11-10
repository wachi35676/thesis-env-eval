"""Per-game oracles for the Ashworth Station armed set (rollout 2026-11-08).

Registered with ``ufa.bugs`` (API.md section 6). Each oracle reads the canonical
observation only, uses game time only, never reads the armed list, and names the trigger
body from the game's own data. Every rule value comes from ``params.json``.

The game keeps its numbers as IEEE doubles and the hook passes them through
JSON.stringify, which round trips exactly, so each oracle recomputes the game's own
arithmetic in the same order and compares with zero tolerance.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num


def js_round(x: float) -> int:
    """JavaScript Math.round: floor(x + 0.5) (not Python's round half to even)."""
    return int(math.floor(x + 0.5))


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _agent_kills(s: Stream, t: int) -> list[Mapping[str, Any]]:
    return [e for e in s.events(t, "kill") if e.get("source") == AGENT]


# ---------------------------------------------------------------------- AS_DMG_HP

def oracle_dmg_hp(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A zombie that survives a step loses exactly the damage the game was asked to deal.

    damageEnemy (index.html 2574 to 2576) does ``e.hp -= amount`` once per hit, and the
    hook records ``amount`` as ``detail.raw`` of the agent's ``damage_dealt`` event. For a
    target alive at the start and the end of the step, the oracle replays the
    subtractions in event order from the start health and requires the end health to be
    equal, bit for bit. Zombie health changes nowhere else in the game."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        per: dict[Any, list[float]] = {}
        for e in s.events(t, "damage_dealt"):
            d = e.get("detail") if isinstance(e.get("detail"), Mapping) else {}
            raw = num(d.get("raw"))
            if e.get("target") is None or raw is None:
                continue
            per.setdefault(e["target"], []).append(raw)
        for tid, raws in per.items():
            a0, a1 = s.actor(t - 1, tid), s.actor(t, tid)
            if a0 is None or a1 is None or not a0.get("alive") or not a1.get("alive"):
                continue
            h0, h1 = num(a0.get("hp")), num(a1.get("hp"))
            if h0 is None or h1 is None:
                continue
            hp = h0
            for r in raws:
                hp = hp - r
            if hp != h1:
                srcs = {str(e.get("source")) for e in s.events(t, "damage_dealt") if e.get("target") == tid}
                body = AGENT if srcs == {AGENT} else None
                out.append(_f(s, t, body, "hp_drop_vs_raw", target=tid, hp_before=h0, hp_after=h1,
                              raw=raws, expected_after=hp))
    return out


# ---------------------------------------------------------------------- AS_RESTOCK

def oracle_restock(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The wave clear restock (index.html 3510 to 3513) raises the reserve of every weapon
    to min(maxReserve, reserve + Math.round(mag * 0.7)). At each step with the agent's
    ``wave_cleared`` objective, the weapon in hand must show exactly that change. Steps
    where something else may move the reserve in the same step are skipped: a weapon
    change, a reload in progress at either end of the step, or a pickup."""
    fac = float(P.need("restock.mag_factor"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        clears = [e for e in s.events(t, "objective") if e.get("source") == AGENT
                  and isinstance(e.get("detail"), Mapping) and e["detail"].get("kind") == "wave_cleared"]
        if not clears:
            continue
        m0, m1 = s.me(t - 1), s.me(t)
        w = m0.get("weapon")
        if w is None or m1.get("weapon") != w:
            continue
        if s.extra(t - 1, "reload_active") or s.extra(t, "reload_active") or s.events(t, "pickup"):
            continue
        row = P.weapon(w)
        mag, mx = num(row.get("mag_size")), num(row.get("max_reserve"))
        r0, r1 = num(m0.get("ammo_reserve")), num(m1.get("ammo_reserve"))
        if mag is None or mx is None or r0 is None or r1 is None:
            continue
        want = min(mx, r0 + js_round(mag * fac))
        if r1 != want:
            out.append(_f(s, t, AGENT, "restock", weapon=w, before=r0, after=r1, expected=want))
    return out


# ---------------------------------------------------------------------- AS_SCORE

def oracle_score(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The score rule of killEnemy (index.html 2586): each kill adds the zombie type's
    points times 1.5 for a head kill. On every step with a kill by the agent and on every
    step whose score moves, the change in ``extra.score.self`` must equal the sum over
    the step's kills. The agent is the only body that can kill in this game."""
    pts = P.need("zombie_points")
    hf = float(pts.get("head_factor", 1.5))
    out: list[Firing] = []
    for t in range(1, len(s)):
        c0 = num((s.extra(t - 1, "score") or {}).get("self"))
        c1 = num((s.extra(t, "score") or {}).get("self"))
        if c0 is None or c1 is None:
            continue
        kills = _agent_kills(s, t)
        if not kills and c1 == c0:
            continue
        want = c0
        ok_types = True
        for e in kills:
            d = e.get("detail") if isinstance(e.get("detail"), Mapping) else {}
            p = num(pts.get(str(d.get("enemy"))))
            if p is None:
                ok_types = False
                break
            want = want + p * (hf if d.get("head") else 1.0)
        if not ok_types:
            continue
        if c1 != want:
            out.append(_f(s, t, AGENT if kills else None, "score_rule", before=c0, after=c1, expected=want,
                          kills=len(kills)))
    return out


register_oracle("AS_DMG_HP", oracle_dmg_hp)
register_oracle("AS_RESTOCK", oracle_restock)
register_oracle("AS_SCORE", oracle_score)
