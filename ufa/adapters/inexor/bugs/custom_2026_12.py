"""Inexor bug set 2026-12-03 (worker bugs-inexor): oracles that read only the CLEAN contract 1.4 telemetry of the CORE clean build
(no instrument patch). Every oracle names its trigger body the agent (``self``) because every symptom is on the agent's own
state (health, armour, ammunition, weapon, counters) or on its own damage events. Each compares the game's own rule with what is
observed and never names an injected value.

Pickup item types (src/inexor/shared/ents.hpp enum, checked against the streams): 8 to 13 ammunition (shells, bullets, rockets, rounds,
grenades, cartridges, gun index = type - 8 + 1 in ``extra.ammo_all``), 17 health (+25), 18 boost (+10), 19 green armour, 20 yellow armour, 21 quad.
Standard library only.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.stream import num

HEALTH, BOOST, GREEN, YELLOW = 17, 18, 19, 20
AMMO_TYPES = {8, 9, 10, 11, 12, 13}


def _pk(s, t) -> set:
    return {int((e.get("detail") or {}).get("item_type", -1)) for e in s.events(t, "pickup", source=AGENT)}


def _live(s, t) -> bool:
    """alive at both ends of step t and no respawn in it (the respawn state is set by the game's own spawn rule)."""
    return s.alive(t - 1) and s.alive(t) and not s.events(t, "respawn")


def _f(s, t, check, **d) -> Firing:
    return Firing(step=t, time=s.time(t), body=AGENT, check=check, detail=d)


def _series(s, t, getter):
    a, b = getter(s, t - 1), getter(s, t)
    return (None, None) if a is None or b is None else (a, b)


def _hp(s, t): return num(s.me(t).get("hp"))
def _armor(s, t): return num(s.me(t).get("armor"))
def _hpmax(s, t): return num(s.me(t).get("hp_max"))
def _frags(s, t): return num(s.extra(t, "frags"))
def _deaths(s, t): return num(s.extra(t, "deaths"))
def _shots(s, t): return num(s.extra(t, "totalshots"))
def _armt(s, t): return num(s.extra(t, "armourtype"))


def oracle_hp(s, P, cfg):
    """Own health must not rise without a health or boost pickup (``dir`` up) and must not fall without a damage event (``dir`` down)."""
    up = cfg.get("dir", "up") == "up"
    out = []
    for t in range(1, len(s)):
        if not _live(s, t):
            continue
        a, b = _series(s, t, _hp)
        if a is None:
            continue
        if up and b > a and not (_pk(s, t) & {HEALTH, BOOST}):
            out.append(_f(s, t, "hp_up_without_pickup", before=a, after=b))
        if not up and b < a and not s.events(t, "damage_taken", target=AGENT):
            out.append(_f(s, t, "hp_down_without_damage", before=a, after=b))
    return out


def oracle_armor(s, P, cfg):
    up = cfg.get("dir", "up") == "up"
    out = []
    for t in range(1, len(s)):
        if not _live(s, t):
            continue
        a, b = _series(s, t, _armor)
        if a is None:
            continue
        if up and b > a and not (_pk(s, t) & {GREEN, YELLOW}):
            out.append(_f(s, t, "armour_up_without_pickup", before=a, after=b))
        if not up and b < a and not s.events(t, "damage_taken", target=AGENT):
            out.append(_f(s, t, "armour_down_without_damage", before=a, after=b))
    return out


def oracle_ammo(s, P, cfg):
    """Own ammunition of any gun must not rise without an ammunition pickup (``dir`` up), nor fall without an own shot (``dir`` down)."""
    up = cfg.get("dir", "up") == "up"
    out = []
    for t in range(1, len(s)):
        if not _live(s, t):
            continue
        a, b = s.extra(t - 1, "ammo_all"), s.extra(t, "ammo_all")
        if not isinstance(a, list) or not isinstance(b, list) or len(a) != len(b):
            continue
        fired = bool(s.events(t, "weapon_fired", source=AGENT))
        for i in range(len(a)):
            if up and b[i] > a[i] and not (_pk(s, t) & AMMO_TYPES):
                out.append(_f(s, t, "ammo_up_without_pickup", gun=i, before=a[i], after=b[i]))
                break
            if not up and b[i] < a[i] and not fired:
                out.append(_f(s, t, "ammo_down_without_shot", gun=i, before=a[i], after=b[i]))
                break
    return out


def oracle_wsw(s, P, cfg):
    """Own weapon must not change without a next_weapon action, unless the old gun was empty (the game's own switch away from an empty gun)."""
    out = []
    for t in range(1, len(s)):
        if not _live(s, t):
            continue
        w0, w1 = s.me(t - 1).get("weapon"), s.me(t).get("weapon")
        if w0 is None or w1 is None or w0 == w1:
            continue
        if (s.action(t) or {}).get("next_weapon"):
            continue
        if num(s.me(t - 1).get("ammo_mag")) in (0, 0.0) or num(s.me(t).get("ammo_mag")) in (0, 0.0):
            continue
        if any((e.get("detail") or {}).get("weapon") == w0 for e in s.events(t, "weapon_fired", source=AGENT)):
            continue                    # the game's own switch away from a gun the agent just ran empty in this step
        out.append(_f(s, t, "weapon_changed_unasked", before=w0, after=w1))
    return out


def oracle_counter(s, P, cfg):
    """Own score counters. ``counter`` frags: rises without an own kill event. deaths: rises without a death event of the agent.
    shots: total shots rises by other than the number of own weapon_fired events. maxhp: hp_max rises without a boost pickup.
    armtype: armour type changes without an armour pickup."""
    c = cfg["counter"]
    out = []
    for t in range(1, len(s)):
        if not _live(s, t):
            continue
        if c == "frags":
            a, b = _series(s, t, _frags)
            if a is not None and b > a and not s.events(t, "kill", source=AGENT):
                out.append(_f(s, t, "frags_up_without_kill", before=a, after=b))
        elif c == "deaths":
            a, b = _series(s, t, _deaths)
            if a is not None and b > a and not s.events(t, "death", target=AGENT):
                out.append(_f(s, t, "deaths_up_without_death", before=a, after=b))
        elif c == "shots":
            a, b = _series(s, t, _shots)
            n = len(s.events(t, "weapon_fired", source=AGENT))
            if a is not None and b - a != n and b - a > n:
                out.append(_f(s, t, "shots_counter_mismatch", before=a, after=b, fired_events=n))
        elif c == "fragsdown":
            a, b = _series(s, t, _frags)
            if a is not None and b < a and not s.events(t, "death", target=AGENT):
                out.append(_f(s, t, "frags_down_without_death", before=a, after=b))
        elif c == "deathsdown":
            a, b = _series(s, t, _deaths)
            if a is not None and b < a:
                out.append(_f(s, t, "deaths_down", before=a, after=b))
        elif c == "maxhpdown":
            a, b = _series(s, t, _hpmax)
            if a is not None and b < a:
                out.append(_f(s, t, "maxhp_down", before=a, after=b))
        elif c == "maxhp":
            a, b = _series(s, t, _hpmax)
            if a is not None and b > a and BOOST not in _pk(s, t):
                out.append(_f(s, t, "maxhp_up_without_boost", before=a, after=b))
        elif c == "armtype":
            a, b = _series(s, t, _armt)
            if a is not None and b != a and not (_pk(s, t) & {GREEN, YELLOW}) and not (num(s.me(t).get("armor")) in (0, 0.0)):
                out.append(_f(s, t, "armour_type_changed", before=a, after=b))
    return out


def oracle_dmg(s, P, cfg):
    """Own damage_dealt amount of a single ray gun must equal the game's rule (guns[] damage, times the quad factor 4 while the quad timer runs).
    The hook reports the gun held when the server's damage message arrived, so only steps on which the agent held the same gun at both ends
    (``self.weapon`` at t-1 and t, named as the shipped guns[] table names it) are judged."""
    table = {str(k): float(v) for k, v in cfg["table"].items()}
    names = list(cfg["names"])
    qf = float(cfg.get("quad_factor", 4))
    quiet = int(cfg.get("quiet_steps", 12))
    out = []
    for t in range(1, len(s)):
        w0, w1 = s.me(t - 1).get("weapon"), s.me(t).get("weapon")
        if w0 != w1 or w0 not in table:
            continue
        q = (num(s.extra(t - 1, "quad_ms")) or 0) > 0 or (num(s.extra(t, "quad_ms")) or 0) > 0
        if any((e.get("detail") or {}).get("weapon") != w0
               for u in range(max(1, t - quiet), t + 1) for e in s.events(u, "weapon_fired", source=AGENT)):
            continue                    # an explosive or another gun of the agent may still be in flight (a rocket or grenade lives up to 1.5 s)
        for e in s.events(t, "damage_dealt", source=AGENT):
            g = (e.get("detail") or {}).get("gun")
            amt = num(e.get("amount"))
            if g is None or amt is None or not (0 <= int(g) < len(names)) or names[int(g)] != w0:
                continue
            base = table[w0]
            ok = amt in (base, base * qf) if q else abs(amt - base) < 1e-9
            if not ok:
                out.append(_f(s, t, "amount_vs_rule", weapon=w0, amount=amt, expected=base * (qf if q else 1.0), quad=q))
    return out


def oracle_firefast(s, P, cfg):
    """Own consecutive shots of one gun must be at least ``min_gap_frames`` engine frames apart (the shipped attack delay, ``frame_ms`` per frame)."""
    gap = float(cfg["min_gap_frames"])
    last = {}
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "weapon_fired", source=AGENT):
            w = (e.get("detail") or {}).get("weapon")
            tk = e.get("tick")
            if w is None or tk is None:
                continue
            if w in last and last[w] is not None and tk - last[w] < gap and tk >= last[w]:
                out.append(_f(s, t, "fire_interval_short", weapon=w, frames=tk - last[w]))
            last[w] = tk
        if not s.alive(t):
            last = {}
    return out


register_oracle("IXN_HP", oracle_hp)
register_oracle("IXN_ARMOR", oracle_armor)
register_oracle("IXN_AMMO", oracle_ammo)
register_oracle("IXN_WSW", oracle_wsw)
register_oracle("IXN_COUNTER", oracle_counter)
register_oracle("IXN_DMG", oracle_dmg)
register_oracle("IXN_FIREFAST", oracle_firefast)
