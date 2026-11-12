"""AssaultCube custom oracles for the rollout of 2026-11-08 (team C).

* ``AC_KIL_RULE``. The shipped frag rule (clientgame.cpp ``dokill`` line 969) adds 2 for a gib
  kill with a gun other than the grenade and the shotgun (a knife kill or a sniper headshot) and
  1 otherwise, so the shared KIL oracle's single per kill value would fire on a clean knife kill.
  On a step with own kills and no own death, the frag counter (cfg ``counter``, default
  ``extra.frags``) must move by the sum of the rule's values, read from each kill event's own
  ``detail.gib`` and ``detail.gun``. Values come from params ``score.per_kill`` and
  ``score.per_gib_kill`` and the list ``score.gib_excluded``.
* ``AC_LAT``. The shipped tiered armour rule (entity.h ``playerstate::dodamage`` lines 366 to
  400) takes ra = int(ad * damage / 100) off the armour, where ad depends on the armour tier. On
  a step where the agent is alive at both ends, takes no pickup and starts with armour above 0,
  if any ``damage_taken`` event naming it has ra of at least 1 by that rule, the armour must
  fall. This never fires on a hit the rule lets through without a loss.
* ``AC_LAT_GATE`` (gate, added 2026-11-12 under ruling H36 (1)). The shared ``LAT`` gate in mode
  ``armor_absorb`` with one addition. Armour above 0 on the first observed step of a life (step 0
  of the stream, or a step where the agent is alive and was dead at the step before) also counts
  as an armour gain at that step. The shipped spawn state is armour 0 (entity.h lines 325 to 362,
  params ``spawn``), so armour on the first step of a life can only come from a pickup in that
  life, landing in the spawn frame before the first observation. The shared ``LAT`` gate is left
  untouched. Premise, added 2026-11-12 after review g P2-8 (comment only, no logic change). The
  spawn state is armour 0 in mode 8, the mode the adapter plays (adapter.py line 76). The survivor
  modes (``m_lms``, modes 3, 4 and 20, protocol.h line 174) give armour 100 at spawn (entity.h
  line 361), and in those modes this gate would credit armour that no pickup gave.

Authoritative state only, game time only, the trigger body from the game's own events.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import get_path, num


def oracle_kil_rule(s, P, cfg: dict) -> list[Firing]:
    path = cfg.get("counter", "extra.frags")
    per = float(P.need("score.per_kill"))
    per_gib = float(P.need("score.per_gib_kill"))
    excl = {str(g) for g in (P.get("score.gib_excluded") or [])}
    out: list[Firing] = []
    for t in range(1, len(s)):
        kills = s.events(t, "kill", source=AGENT)
        if not kills or s.events(t, "death", target=AGENT):
            continue
        c0, c1 = num(get_path(s.obs(t - 1), path)), num(get_path(s.obs(t), path))
        if c0 is None or c1 is None:
            continue
        want = 0.0
        for e in kills:
            d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
            gib = bool(num(d.get("gib")))
            want += per_gib if gib and str(d.get("gun")) not in excl else per
        if abs((c1 - c0) - want) > 1e-9:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="kill_credit",
                              detail={"counter": path, "before": c0, "after": c1, "expected": c0 + want,
                                      "kills": len(kills)}))
    return out


def _ra(armour: float, damage: float) -> int:
    a = int(armour)
    if a > 75:
        ad = int(4.0 / 25.0 * a) + 25
    elif a > 50:
        ad = int(4.0 / 25.0 * a) + 25
    elif a > 25:
        ad = int(17.0 / 25.0 * a) - 1
    else:
        ad = int(16.0 / 25.0 * a)
    return int(ad * damage / 100.0)


def oracle_lat(s, P, cfg: dict) -> list[Firing]:
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        dmg = s.events(t, "damage_taken", target=AGENT)
        if not dmg or s.events(t, "pickup", source=AGENT):
            continue
        a0, a1 = num(s.me(t - 1).get("armor")), num(s.me(t).get("armor"))
        if a0 is None or a1 is None or a0 <= 0:
            continue
        if any(_ra(a0, num(e.get("amount")) or 0) >= 1 for e in dmg) and a1 >= a0:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="armor_not_absorbed",
                              detail={"armor_before": a0, "armor_after": a1,
                                      "amounts": [num(e.get("amount")) for e in dmg]}))
    return out


def gate_ac_lat(s, P, cfg: dict) -> list[int]:
    def arm(t):
        return num(s.me(t).get("armor"))

    gains = []
    for t in range(len(s)):
        a = arm(t)
        if a is None or not s.alive(t):
            continue
        if t == 0 or not s.alive(t - 1):
            if a > 0:
                gains.append(t)
            continue
        a0 = arm(t - 1)
        if a0 is not None and a > a0:
            gains.append(t)
    out = []
    for t in range(1, len(s)):
        a0 = arm(t - 1)
        if a0 is None or a0 <= 0 or not s.events(t, "damage_taken", target=AGENT):
            continue
        if any(g < t and s.life_id(g) == s.life_id(t - 1) for g in gains):
            out.append(t)
    return out


register_gate("AC_LAT_GATE", gate_ac_lat, replace=True)
register_oracle("AC_KIL_RULE", oracle_kil_rule, replace=True)
register_oracle("AC_LAT", oracle_lat, replace=True)
