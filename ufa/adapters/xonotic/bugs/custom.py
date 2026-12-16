"""Custom gates and oracles for the Xonotic bug set of 2026-12-03 (bug worker for xonotic).

Everything here reads the authoritative stream only (self fields, actors, events, extra), never the armed list and never a wall clock.
Registered on import. Written and committed before the first armed run of any cause it serves.

Gates
  XD_WPN_PICKUP        steps at which the agent's weapon set (extra.weapons_mask) gains a bit while alive on both sides of the step, in one life.
  XD_FIRE_AMMO         steps at which the agent fires a weapon that draws on an ammunition pool (self.ammo_reserve not null, no magazine).
  XD_KIL_AIR           steps with an agent kill while the agent's vertical velocity is not 0 at the step start or end.
  XD_ARMOR_THEN_RESPAWN  respawn steps whose previous life ended with armour above 0 on the last alive step.

Oracles
  XD_AMM_NODEC         the agent fires a weapon that draws on a pool, nothing else moves the pool in the step, and the pool does not fall.
  XD_ARM_KEPT          at a respawn step the armour is above 0 and at most the armour of the last alive step of the previous life,
                       which was above 0 (the shipped respawn armour is g_balance_armor_start 0, so any armour above 0 on the respawn step
                       can only be carried over, and a pickup inside the respawn step is the only clean way to meet it).
  XD_KIL_COND          like KIL_VICTIMS (the game's own frag counter must move by one per named kill), judged only on kills whose
                       cfg ``cond`` holds: ``third`` (the third kill of the agent in this life), ``crouched`` (self.crouched on the step
                       start or end), ``air`` (self vertical velocity not 0 at step start or end), ``air_armor`` (air and armour above 0
                       at the step start).
"""
from __future__ import annotations

from typing import Any

from ufa.bugs.gates import register_gate
from ufa.bugs.oracles import Firing, _score_path, register_oracle, tol
from ufa.bugs.params import Params
from ufa.bugs.stream import AGENT, Stream, get_path, num


def _mask(s: Stream, t: int) -> int | None:
    m = s.extra(t, "weapons_mask")
    if not isinstance(m, (list, tuple)) or not m:
        return None
    try:
        return int(m[0])
    except (TypeError, ValueError):
        return None


def gate_wpn_pickup(s: Stream, P: Params, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)) or s.life_id(t - 1) is None or s.life_id(t - 1) != s.life_id(t):
            continue
        a, b = _mask(s, t - 1), _mask(s, t)
        if a is None or b is None:
            continue
        if b & ~a:
            out.append(t)
    return out


def _fired_pool_weapon(s: Stream, t: int) -> bool:
    ev = [e for e in s.events(t, "weapon_fired", source=AGENT)]
    if not ev:
        return False
    m0 = s.me(t - 1)
    return m0.get("ammo_reserve") is not None and m0.get("ammo_mag") is None and bool(m0.get("alive"))


def gate_fire_ammo(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s)) if _fired_pool_weapon(s, t)]


def _air(s: Stream, t: int) -> bool:
    for u in (t - 1, t):
        v = s.me(u).get("vel")
        if isinstance(v, (list, tuple)) and len(v) >= 3 and v[2] is not None and abs(float(v[2])) > 1e-6:
            return True
    return False


def gate_kil_air(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s)) if s.events(t, "kill", source=AGENT) and _air(s, t)]


def _prev_life_last_alive(s: Stream, r: int) -> int | None:
    """Last alive step of the life before the one that starts at respawn step r."""
    t = r - 1
    while t >= 0 and not s.alive(t):
        t -= 1
    return t if t >= 0 else None


def gate_armor_then_respawn(s: Stream, P: Params, cfg: dict) -> list[int]:
    out = []
    for r in s.respawn_steps():
        if r < 1 or not s.alive(r) or s.alive(r - 1):
            continue
        t = _prev_life_last_alive(s, r)
        if t is None:
            continue
        a = num(s.me(t).get("armor"))
        if a is not None and a > 0:
            out.append(r)
    return out


register_gate("XD_WPN_PICKUP", gate_wpn_pickup, replace=True)
register_gate("XD_FIRE_AMMO", gate_fire_ammo, replace=True)
register_gate("XD_KIL_AIR", gate_kil_air, replace=True)
register_gate("XD_ARMOR_THEN_RESPAWN", gate_armor_then_respawn, replace=True)


def oracle_amm_nodec(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The pool of the weapon in hand does not fall on a step on which the agent fired it. Skipped when anything else may move the pool:
    a pickup event, a weapon change, a respawn, a death, or a pool that rose (a pickup the hook did not name)."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not s.events(t, "weapon_fired", source=AGENT):
            continue
        m0, m1 = s.me(t - 1), s.me(t)
        if not (m0.get("alive") and m1.get("alive")) or m0.get("weapon") != m1.get("weapon"):
            continue
        r0, r1 = m0.get("ammo_reserve"), m1.get("ammo_reserve")
        if r0 is None or r1 is None or m0.get("ammo_mag") is not None:
            continue
        if s.events(t, "pickup") or s.events(t, "respawn") or s.events(t, "death", target=AGENT):
            continue
        a0, a1 = s.extra(t - 1, "ammo"), s.extra(t, "ammo")
        if isinstance(a0, list) and isinstance(a1, list) and any(float(y) > float(x) for x, y in zip(a0, a1)):
            continue
        if r0 > 0 and r1 >= r0:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="pool_did_not_fall",
                              detail={"weapon": m0.get("weapon"), "reserve_before": r0, "reserve_after": r1}))
    return out


def oracle_arm_kept(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    out: list[Firing] = []
    for r in s.respawn_steps():
        if r < 1 or not s.alive(r) or s.alive(r - 1):
            continue
        t = _prev_life_last_alive(s, r)
        if t is None:
            continue
        a_old, a_new = num(s.me(t).get("armor")), num(s.me(r).get("armor"))
        if a_old is None or a_new is None or a_old <= 0:
            continue
        if 0 < a_new <= a_old + float(cfg.get("armor_tol", 0.5)):
            out.append(Firing(step=r, time=round(s.time(r), 6), body=AGENT, check="armor_kept_across_respawn",
                              detail={"armor_before_death": a_old, "armor_at_respawn": a_new}))
    return out


def _kill_cond(s: Stream, t: int, cond: str, life_kills: dict) -> bool:
    if cond == "third":
        return life_kills.get("n") == 3
    if cond == "crouched":
        return bool(s.me(t - 1).get("crouched")) or bool(s.me(t).get("crouched"))
    if cond == "air":
        return _air(s, t)
    if cond == "air_armor":
        a = num(s.me(t - 1).get("armor"))
        return _air(s, t) and a is not None and a > 0
    raise ValueError(f"XD_KIL_COND: unknown cond {cond!r}")


def oracle_kil_cond(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    cond = str(cfg["cond"])
    path = _score_path(P, cfg)
    per = float(cfg.get("per_kill") if cfg.get("per_kill") is not None else P.need("score.per_kill"))
    lag = int(tol(P, cfg, "event_lag_steps", 0))
    out: list[Firing] = []
    life = None
    nkill = 0
    for t in range(1, len(s)):
        lid = s.life_id(t - 1)
        if lid != life:
            life, nkill = lid, 0
        n = sum(1 for e in s.events(t, "kill", source=AGENT) if e.get("target") is not None)
        if n == 0:
            continue
        before = nkill
        nkill += n
        # the third kill of the life is judged when its count reaches 3 inside this step
        lk = {"n": 3 if before < 3 <= nkill else nkill}
        if not _kill_cond(s, t, cond, lk):
            continue
        c0 = num(get_path(s.obs(t - 1), path))
        if c0 is None:
            continue
        lo, hi = max(0, t - lag), min(len(s), t + lag + 1)
        if any(s.events(u, "death", target=AGENT) or any(e.get("target") == AGENT for e in s.events(u, "kill"))
               for u in range(lo, hi)):
            continue
        want = c0 + n * per
        seen = [num(get_path(s.obs(u), path)) for u in range(t, hi)]
        if any(c is not None for c in seen) and not any(c is not None and abs(c - want) <= 1e-9 for c in seen):
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="kill_credit",
                              detail={"cond": cond, "counter": path, "before": c0, "after": seen, "victims": n,
                                      "expected": want}))
    return out


register_oracle("XD_AMM_NODEC", oracle_amm_nodec, replace=True)
register_oracle("XD_ARM_KEPT", oracle_arm_kept, replace=True)
register_oracle("XD_KIL_COND", oracle_kil_cond, replace=True)
