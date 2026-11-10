"""Alien Arena per-game gates and oracles for the rollout of 2026-11-08 (ufa/bugs/API.md 6).

The Alien Arena hook sums a step's hits and damage into one ``hit`` event (amount = number
of hits) and one ``damage_dealt`` event (amount = total health taken after armour), with
the step's last means of death in ``detail.mod`` and no target. So a damage cause cannot
be judged hit by hit against a table. What the shipped rules do fix is an upper bound: a
hit of a weapon whose damage is d takes at most d health (CheckArmor and the alien force
powerup only reduce it, g_combat.c T_Damage), unless the shooter holds double damage.

  AA_ARMOR_UP    gate   the agent's armour rises (it picks up armour)
  AA_DMG_UPPER   oracle on a step where every agent hit is of cfg ``mod``, the agent held
                        cfg ``weapon`` at the start, took no damage (so ``detail.mod`` is
                        the hit's own) and has no double damage running, the damage dealt
                        exceeds hits times params ``weapons.<w>.damage`` times cfg
                        ``factor_over`` (1 for an R cause, 2 for the RP cause)
  AA_KIL_UNDER   the LibreQuake kill counter check on ``extra.score``
  AA_SPAWN_YAW   the LibreQuake spawn yaw check on the nearest of params spawn.points

Standard library only.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream, num
from ufa.adapters.librequake.bugs.custom import oracle_kil_under, oracle_spawn_yaw


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def gate_armor_up(s: Stream, P, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        a0, a1 = num(s.me(t - 1).get("armor")), num(s.me(t).get("armor"))
        if a0 is None or a1 is None or not s.alive(t - 1) or not s.alive(t):
            continue
        if a1 > a0:
            out.append(t)
    return out


def _double_damage_running(s: Stream, t: int, kinds: set[str], dur: float) -> bool:
    """True when an agent pickup of a double damage item (cfg kinds) lies within its
    duration before step t, in the same life (instant items, dmflags 16)."""
    life = s.life_id(t)
    for u in range(t, 0, -1):
        if s.time(t) - s.time(u) > dur + 1e-9:
            break
        for e in s.events(u, "pickup"):
            if AGENT not in (e.get("source"), e.get("target")):
                continue
            d = e.get("detail")
            txt = d if isinstance(d, str) else (" ".join(str(v) for v in d.values()) if isinstance(d, dict) else "")
            if any(k in str(txt).split() or k == str(txt) for k in kinds) and s.life_id(u) == life:
                return True
    return False


def oracle_dmg_upper(s: Stream, P, cfg: dict) -> list[Firing]:
    w = str(cfg["weapon"])
    mod = int(cfg["mod"])
    over = float(cfg.get("factor_over", 1))
    per = float(P.need(f"weapons.{w}.damage"))
    kinds = {str(k) for k in P.need("double_damage.kinds")}
    dur = float(P.need("double_damage.duration_s"))
    out = []
    for t in range(1, len(s)):
        if s.weapon_at_start(t) != w or s.me(t).get("weapon") != w:
            continue                   # held through the step (LibreQuake amendment of 2026-11-08)
        hits = s.events(t, "hit", source=AGENT)
        dmg = s.events(t, "damage_dealt", source=AGENT)
        if not hits or not dmg or s.events(t, "damage_taken"):
            continue
        if any(int(num((e.get("detail") or {}).get("mod")) or -1) != mod for e in hits + dmg):
            continue
        if _double_damage_running(s, t, kinds, dur):
            continue
        n = sum(float(num(e.get("amount")) or 0) for e in hits)
        d = sum(float(num(e.get("amount")) or 0) for e in dmg)
        if n > 0 and d > n * per * over + 1e-9:
            out.append(_f(s, t, AGENT, "damage_above_bound", weapon=w, hits=n, damage=d, per_hit=per,
                          factor_over=over))
    return out


register_gate("AA_ARMOR_UP", gate_armor_up)
register_oracle("AA_DMG_UPPER", oracle_dmg_upper)
register_oracle("AA_KIL_UNDER", oracle_kil_under)
register_oracle("AA_SPAWN_YAW", oracle_spawn_yaw)
