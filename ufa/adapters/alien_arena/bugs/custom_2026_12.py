"""Alien Arena gates and oracles of the 2026-12-03 bug phase (bug worker for alien_arena, rank 38).

Written from the game's design and the DEV groups 471001 to 471006 only, and committed before the step 3 confirmation episodes (groups
471040 to 471045) were read. Everything reads the authoritative stream only (self fields, actors, events, extra), never the armed
list and never a wall clock. Registered on import. Standard library only.

Words used below
  air2      the agent is off the ground at BOTH ends of the step (extra.onground false on step t-1 and step t), so the patch (which
            reads the agent's ground contact at the tick of the kill or hit) agrees with the gate whatever the tick.
  rising    air2 and the agent's vertical velocity is above 0 at both ends of the step (a patch reading velocity[2] > 0 at the tick).
  falling   air2 and the vertical velocity is below 0 at both ends of the step.
  held      the agent holds the weapon at the start and at the end of the step (weapon_at_start(t) and self.weapon at t).

Gates (a step list)
  AA_KILL_AIR       an agent kill event on a step that is air2 and has no agent death.
  AA_HBL_RISING     an agent hit event with detail.mod 1 (MOD_BLASTER, g_local.h line 585) on a rising step, alien blaster held.
  AA_HBL_FALLING    the same on a falling step.
  AA_FIRED          an agent weapon_fired event with a positive amount (any weapon).
  AA_DTAKEN         an agent damage_taken event of kind enemy with a positive amount.

Oracles (a Firing list, body self)
  AA_KIL_AIR_EXTRA  an agent kill on an air2 step, no death or respawn in the step, and the score counter rises by more than the
                    kills named (params score.per_kill, 1, game/p_client.c line 479).
  AA_HIT_ZERO       a rising step with only MOD_BLASTER agent hits, the blaster held, no damage taken (so detail.mod is the hit's own),
                    and damage_dealt of 0. In clean play T_Damage reaches the hook only for a target that is not spawn protected, and
                    the least take of a 30 damage bolt is 6 (body armour 0.8, g_items.c line 50) or 10 (alien force, take = damage/3),
                    so a hit with take 0 cannot happen without the defect.
  AA_AMM_NODEC      the agent fires a pooled weapon (params ammo_weapons), holds it at both ends, nothing else moves its pool in the
                    step (no pickup, no death or respawn), the pool was above 0 and does not fall.
  AA_KIL_LOST       like the 2026-11-08 AA_KIL_UNDER (the score counter must rise by at least the kills named, with the alien blaster held
                    at both ends of the step) but it also skips the step of the warmup reset, which zeroes the score and was found
                    to fire AA_KIL_UNDER once in clean play (DEV group 471002, reflex_v3 episode 5, step 219: score 1 before and 1 after
                    a kill because ResetLevel zeroed it in the same step).
  AA_HP_EXTRA_LOSS  agent health falls by more than the damage_taken amounts of the step plus the rot tolerance (params
                    health.rot_tol_per_step), no death or respawn in the step.
  AA_ARMOR_RISE     agent armour rises on a step with no pickup of any kind and no respawn.
  AA_HP_RISE        agent health rises on a step with no pickup of any kind, no respawn.
  AA_SCORE_NOKILL   the score counter rises on a step with no agent kill, no death and no respawn.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream, num


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def _alive2(s: Stream, t: int) -> bool:
    return bool(s.me(t - 1).get("alive")) and bool(s.me(t).get("alive"))


WARMUP_FRAME = 3000      # params warmup.end_frame, g_save.c line 250 (warmuptime 30 s) at the launch tick rate 100


def _warmup_reset(s: Stream, t: int) -> bool:
    """The step that holds, or follows by one step, the end of the warmup. ResetLevel (g_main.c line 991) puts every player back
    at a spawn point and zeroes the score without any respawn event, so health, armour, score and weapon jump."""
    a, b, c = (num(s.extra(u, "server_frame")) for u in (max(t - 2, 0), t - 1, t))
    return c is not None and a is not None and a < WARMUP_FRAME <= c


def _no_restart(s: Stream, t: int) -> bool:
    """No death, respawn, intermission, map change or warmup reset in the step, and the same life on both ends."""
    if s.events(t, ("death", "respawn", "round_end", "level_change")) or _warmup_reset(s, t):
        return False
    return _alive2(s, t) and s.life_id(t - 1) is not None and s.life_id(t - 1) == s.life_id(t)


def _air2(s: Stream, t: int) -> bool:
    return s.extra(t - 1, "onground") is False and s.extra(t, "onground") is False


def _vz(s: Stream, t: int) -> float | None:
    v = s.me(t).get("vel")
    if not isinstance(v, (list, tuple)) or len(v) < 3:
        return None
    return num(v[2])


def _rising(s: Stream, t: int) -> bool:
    a, b = _vz(s, t - 1), _vz(s, t)
    return _air2(s, t) and a is not None and b is not None and a > 0 and b > 0


def _falling(s: Stream, t: int) -> bool:
    a, b = _vz(s, t - 1), _vz(s, t)
    return _air2(s, t) and a is not None and b is not None and a < 0 and b < 0


def _held(s: Stream, t: int, w: str) -> bool:
    return s.weapon_at_start(t) == w and s.me(t).get("weapon") == w


def _n_kills(s: Stream, t: int) -> int:
    return sum(max(1, int(num(e.get("amount")) or 0)) for e in s.events(t, "kill", source=AGENT))


def _blaster_hits(s: Stream, t: int, w: str, mod: int) -> bool:
    hits = s.events(t, "hit", source=AGENT)
    return bool(hits) and all(int(num((e.get("detail") or {}).get("mod")) or -1) == mod for e in hits)


# ------------------------------------------------------------------ gates
def gate_kill_air(s: Stream, P, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s)) if _n_kills(s, t) and _no_restart(s, t) and _air2(s, t)]


def _gate_hbl(s: Stream, P, cfg: dict, pred) -> list[int]:
    w = str(P.need("weapons.weapon_alienblaster.name"))
    mod = int(P.need("weapons.weapon_alienblaster.mod"))
    return [t for t in range(1, len(s))
            if _no_restart(s, t) and pred(s, t) and _held(s, t, w) and _blaster_hits(s, t, w, mod)]


def gate_hbl_rising(s: Stream, P, cfg: dict) -> list[int]:
    return _gate_hbl(s, P, cfg, _rising)


def gate_hbl_falling(s: Stream, P, cfg: dict) -> list[int]:
    return _gate_hbl(s, P, cfg, _falling)


def gate_fired(s: Stream, P, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s)) if s.me(t - 1).get("alive") and
            any((num(e.get("amount")) or 0) > 0 for e in s.events(t, "weapon_fired", source=AGENT))]


def gate_dtaken(s: Stream, P, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        if not _alive2(s, t):
            continue
        for e in s.events(t, "damage_taken", target=AGENT):
            if (num(e.get("amount")) or 0) > 0 and (e.get("detail") or {}).get("kind") == "enemy":
                out.append(t)
                break
    return out


# ------------------------------------------------------------------ oracles
def oracle_kil_air_extra(s: Stream, P, cfg: dict) -> list[Firing]:
    per = float(P.need("score.per_kill"))
    out = []
    for t in range(1, len(s)):
        n = _n_kills(s, t)
        if not n or not _no_restart(s, t) or not _air2(s, t):
            continue
        c0, c1 = num(s.extra(t - 1, "score")), num(s.extra(t, "score"))
        if c0 is None or c1 is None:
            continue
        if c1 - c0 > n * per + 1e-9:
            out.append(_f(s, t, "air_kill_extra_frag", before=c0, after=c1, kills=n))
    return out


def oracle_kil_lost(s: Stream, P, cfg: dict) -> list[Firing]:
    per = float(P.need("score.per_kill"))
    w = str(cfg.get("weapon") or P.need("weapons.weapon_alienblaster.name"))
    out = []
    for t in range(1, len(s)):
        n = _n_kills(s, t)
        if not n or not _no_restart(s, t) or not _held(s, t, w):
            continue
        c0, c1 = num(s.extra(t - 1, "score")), num(s.extra(t, "score"))
        if c0 is None or c1 is None:
            continue
        if c1 - c0 < n * per - 1e-9:
            out.append(_f(s, t, "kill_not_counted", before=c0, after=c1, kills=n))
    return out


def oracle_hit_zero(s: Stream, P, cfg: dict) -> list[Firing]:
    w = str(P.need("weapons.weapon_alienblaster.name"))
    mod = int(P.need("weapons.weapon_alienblaster.mod"))
    out = []
    for t in range(1, len(s)):
        if not _no_restart(s, t) or not _rising(s, t) or not _held(s, t, w):
            continue
        if not _blaster_hits(s, t, w, mod) or s.events(t, "damage_taken"):
            continue
        dmg = sum(float(num(e.get("amount")) or 0) for e in s.events(t, "damage_dealt", source=AGENT))
        n = sum(float(num(e.get("amount")) or 0) for e in s.events(t, "hit", source=AGENT))
        if n > 0 and dmg <= 0:
            out.append(_f(s, t, "blaster_hit_zero_damage", hits=n, damage=dmg))
    return out


def oracle_amm_nodec(s: Stream, P, cfg: dict) -> list[Firing]:
    pooled = {str(x) for x in P.need("ammo_weapons.list")}
    out = []
    for t in range(1, len(s)):
        if not _no_restart(s, t) or s.events(t, "pickup"):
            continue
        for e in s.events(t, "weapon_fired", source=AGENT):
            w = e.get("detail")
            if w in pooled and (num(e.get("amount")) or 0) > 0 and _held(s, t, str(w)):
                a0, a1 = num(s.me(t - 1).get("ammo_reserve")), num(s.me(t).get("ammo_reserve"))
                if a0 is not None and a1 is not None and a0 > 0 and a1 >= a0:
                    out.append(_f(s, t, "pool_not_debited", weapon=w, before=a0, after=a1, shots=e.get("amount")))
                break
    return out


def oracle_hp_extra_loss(s: Stream, P, cfg: dict) -> list[Firing]:
    tolr = float(P.need("health.rot_tol_per_step"))
    out = []
    for t in range(1, len(s)):
        if not _no_restart(s, t):
            continue
        taken = sum(float(num(e.get("amount")) or 0) for e in s.events(t, "damage_taken", target=AGENT))
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is None or h1 is None:
            continue
        if h0 - h1 > taken + tolr + 1e-9 and taken > 0:
            out.append(_f(s, t, "health_extra_loss", before=h0, after=h1, damage_taken=taken))
    return out


def oracle_armor_rise(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    for t in range(1, len(s)):
        if not _no_restart(s, t):
            continue
        if s.events(t, "pickup"):
            continue
        a0, a1 = num(s.me(t - 1).get("armor")), num(s.me(t).get("armor"))
        if a0 is not None and a1 is not None and a1 > a0:
            out.append(_f(s, t, "armour_rise_without_pickup", before=a0, after=a1))
    return out


def oracle_hp_rise(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    for t in range(1, len(s)):
        if not _no_restart(s, t) or s.events(t, "pickup"):
            continue
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is not None and h1 is not None and h1 > h0:
            out.append(_f(s, t, "health_rise_without_pickup", before=h0, after=h1))
    return out


def oracle_score_nokill(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    for t in range(1, len(s)):
        if _n_kills(s, t) or not _no_restart(s, t):
            continue
        c0, c1 = num(s.extra(t - 1, "score")), num(s.extra(t, "score"))
        if c0 is not None and c1 is not None and c1 > c0:
            out.append(_f(s, t, "score_rise_without_kill", before=c0, after=c1))
    return out


register_gate("AA_KILL_AIR", gate_kill_air)
register_gate("AA_HBL_RISING", gate_hbl_rising)
register_gate("AA_HBL_FALLING", gate_hbl_falling)
register_gate("AA_FIRED", gate_fired)
register_gate("AA_DTAKEN", gate_dtaken)
register_oracle("AA_KIL_AIR_EXTRA", oracle_kil_air_extra)
register_oracle("AA_HIT_ZERO", oracle_hit_zero)
register_oracle("AA_KIL_LOST", oracle_kil_lost)
register_oracle("AA_AMM_NODEC", oracle_amm_nodec)
register_oracle("AA_HP_EXTRA_LOSS", oracle_hp_extra_loss)
register_oracle("AA_ARMOR_RISE", oracle_armor_rise)
register_oracle("AA_HP_RISE", oracle_hp_rise)
register_oracle("AA_SCORE_NOKILL", oracle_score_nokill)
