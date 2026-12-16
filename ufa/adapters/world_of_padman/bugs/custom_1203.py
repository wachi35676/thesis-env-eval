"""World of Padman per-game gates and oracles for the bug phase of 2026-12-03 (bug worker, brief 2026-12-03).

New file, dated. The November module ``custom.py`` is not edited and is imported only for the gates it registers
(WOP_KILLS_WINDOW, WOP_PICKUP_N). Every check reads the authoritative stream the CORE clean build emits (the
hook as CORE plays it carries no observation additions), never the armed list, only game time.

Gates
  WOP_EVT   (``exact``: pass only at the event that is exactly the min_count-th in the window) an agent event (kill, damage_dealt, damage_taken, hit, weapon_fired, death) with the shared placement filters
            of ufa/bugs/gates.py (weapons, min_dist, max_dist, min_self_speed, crouched, min_count, window_s, same_life)
            plus ``airborne`` (extra.onground False at the step), ``max_self_speed`` and ``min_hp`` / ``max_hp`` (the
            agent's health at the start of the step).
  WOP_GAIN  the agent gains something inside one life: ``kind`` armor (armour rises on a step with a pickup event),
            weapon (a bit of extra.weapons_mask appears), health (health rises by at least ``min_rise`` with a pickup
            event), powerup (extra.powerups_mask gains a bit), with min_count / window_s / same_life as the shared gates.
Oracles
  WOP_KIL_COND   kill credit, judged only at the steps where the cause's own gate (cfg ``gate``) passes: the score counter
                 must move by kills times params score.per_kill
  WOP_ACC_COND   accuracy counter: acc_hits must rise by the agent's hit events of the step
  WOP_AMM_COND   ammunition: ammo_reserve must fall by the shots fired on the step (no pickup, no weapon change, no death)

Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _count_passes, _passes_filters
from ufa.bugs.stream import Stream, num

import ufa.adapters.world_of_padman.bugs.custom  # noqa: F401  (registers the November gates this file may chain)


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _extra_ok(s: Stream, t: int, cfg: Mapping[str, Any]) -> bool:
    if cfg.get("airborne") is not None:
        og = s.extra(t, "onground")
        if og is None or (not og) != bool(cfg["airborne"]):
            return False
    if cfg.get("max_self_speed") is not None:
        v = s.speed(t)
        if v is None or v > float(cfg["max_self_speed"]):
            return False
    hp0 = num(s.me(max(0, t - 1)).get("hp"))
    if cfg.get("min_hp") is not None and (hp0 is None or hp0 < float(cfg["min_hp"])):
        return False
    if cfg.get("max_hp") is not None and (hp0 is None or hp0 > float(cfg["max_hp"])):
        return False
    am0 = num(s.me(max(0, t - 1)).get("ammo_reserve"))
    if cfg.get("max_ammo") is not None and (am0 is None or am0 > float(cfg["max_ammo"])):
        return False
    if cfg.get("min_ammo") is not None and (am0 is None or am0 < float(cfg["min_ammo"])):
        return False
    return True


def _evt_filter(s: Stream, t: int, e: Mapping[str, Any], cfg: Mapping[str, Any]) -> bool:
    return _passes_filters(s, t, e, cfg) and _extra_ok(s, t, cfg)


def evt_steps(s: Stream, cfg: Mapping[str, Any]) -> list[int]:
    """One entry per qualifying agent event (before the count rule)."""
    out = []
    ev = cfg["event"]
    for t in range(1, len(s)):
        if not s.alive(t) and ev != "death":
            continue
        for e in s.events(t, ev, source=AGENT):
            if ev in ("damage_dealt", "hit") and e.get("target") is not None:
                a = s.actor(t - 1, e.get("target"))
                if a is not None and a.get("alive") is False:
                    continue                       # a hit on a body already dead (the game does not count it)
            if _evt_filter(s, t, e, cfg):
                out.append(t)
    return out


def gate_evt(s: Stream, P, cfg: dict) -> list[int]:
    hits = evt_steps(s, cfg)
    if not cfg.get("exact"):
        return _count_passes(s, hits, cfg)
    # ``exact``: pass only at the qualifying event that is exactly the min_count-th inside the sliding window
    # ``window_s`` (the one a guard that counts the burst acts on), not at every later event of the burst
    k, win = int(cfg["min_count"]), float(cfg["window_s"])
    out = []
    for n, t in enumerate(hits):
        inside = sum(1 for u in hits[: n + 1] if s.time(t) - s.time(u) <= win)
        if inside == k:
            out.append(t)
    return out


def _gains(s: Stream, kind: str, min_rise: float) -> list[int]:
    out = []
    for t in range(1, len(s)):
        if not (s.alive(t) and s.alive(t - 1)):
            continue
        if s.life_id(t) is None or s.life_id(t) != s.life_id(t - 1):
            continue
        picked = bool(s.events(t, "pickup"))
        a, b = s.me(t - 1), s.me(t)
        if kind == "armor":
            x0, x1 = num(a.get("armor")), num(b.get("armor"))
            ok = picked and x0 is not None and x1 is not None and x1 - x0 >= min_rise
        elif kind == "health":
            x0, x1 = num(a.get("hp")), num(b.get("hp"))
            ok = picked and x0 is not None and x1 is not None and x1 - x0 >= min_rise
        elif kind == "weapon":
            m0, m1 = s.extra(t - 1, "weapons_mask"), s.extra(t, "weapons_mask")
            ok = isinstance(m0, int) and isinstance(m1, int) and (m1 & ~m0) != 0
        elif kind == "powerup":
            m0, m1 = s.extra(t - 1, "powerups_mask"), s.extra(t, "powerups_mask")
            ok = isinstance(m0, int) and isinstance(m1, int) and (m1 & ~m0) != 0
        else:
            raise ValueError(kind)
        if ok:
            out.append(t)
    return out


def gate_gain(s: Stream, P, cfg: dict) -> list[int]:
    return _count_passes(s, _gains(s, str(cfg["kind"]), float(cfg.get("min_rise", 1))), cfg)


register_gate("WOP_EVT", gate_evt)
register_gate("WOP_GAIN", gate_gain)


# ================================================================== oracles
# Each oracle is judged on the steps at which the cause's own gate passes (cfg ``gate``), so a cause is judged only where
# its own defect can act. Steps with a confound (death of the agent, pickup, weapon change) are skipped.

def _judged(s: Stream, P, cfg: dict) -> list[int]:
    from ufa.bugs.gates import evaluate_gate
    return evaluate_gate(cfg["gate"], s, P)


def oracle_kil_cond(s: Stream, P, cfg: dict) -> list[Firing]:
    per = float(P.need("score.per_kill"))
    out = []
    for t in _judged(s, P, cfg):
        if t < 1 or s.events(t, "death", target=AGENT):
            continue
        total = len(s.events(t, "kill", source=AGENT))
        c0, c1 = num(s.extra(t - 1, "score")), num(s.extra(t, "score"))
        if not total or c0 is None or c1 is None:
            continue
        if abs((c1 - c0) - total * per) > 1e-9:
            out.append(_f(s, t, AGENT, "kill_credit", before=c0, after=c1, kills=total, expected=c0 + total * per))
    return out


def oracle_acc_cond(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    for t in _judged(s, P, cfg):
        if t < 1 or not (s.alive(t) and s.alive(t - 1)):
            continue
        hits = len(s.events(t, "hit", source=AGENT))
        a0, a1 = num(s.extra(t - 1, "acc_hits")), num(s.extra(t, "acc_hits"))
        if not hits or a0 is None or a1 is None:
            continue
        if abs((a1 - a0) - hits) > 1e-9:
            out.append(_f(s, t, AGENT, "accuracy_hit_not_counted", before=a0, after=a1, hits=hits))
    return out


def oracle_amm_cond(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    for t in _judged(s, P, cfg):
        if t < 1 or not (s.alive(t) and s.alive(t - 1)):
            continue
        if s.events(t, "pickup") or s.events(t - 1, "pickup") or s.events(t, "death", target=AGENT):
            continue
        a, b = s.me(t - 1), s.me(t)
        if a.get("weapon") != b.get("weapon"):
            continue
        r0, r1 = num(a.get("ammo_reserve")), num(b.get("ammo_reserve"))
        tot = sum(float(e.get("amount") or 1.0) for e in s.events(t, "weapon_fired", source=AGENT))
        if r0 is None or r1 is None or not tot:
            continue
        if abs((r1 - r0) + tot) > 1e-9:
            out.append(_f(s, t, AGENT, "ammo_not_spent", before=r0, after=r1, shots=tot))
    return out


register_oracle("WOP_KIL_COND", oracle_kil_cond)
register_oracle("WOP_ACC_COND", oracle_acc_cond)
register_oracle("WOP_AMM_COND", oracle_amm_cond)
