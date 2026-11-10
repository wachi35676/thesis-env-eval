"""Per-game oracles and a sabotage policy for the Dungeon of Quake armed set (rollout 2026-11-08).

Every cause of this game is adapter side (a guarded block in the hook), see the spec. The
oracles read the canonical observation only, use game time only, never read the armed list,
and name the trigger body from the hook's own attribution.

Facts the code relies on (hook/ufahk.c diff_frame, ADAPTER.md 3).
* On a frame where a gun's ammunition fell (a shot), every enemy health drop is reported as
  ``hit`` and ``damage_dealt`` by "self" with the drop as amount. Enemy health changes only by
  the agent's shots, a fall (set to -1, reported as a kill by "world") and the world reset.
* ``weapon_fired`` by "self" has the gun name as detail, one event per frame whose ammunition
  for that gun fell. ``extra.ammo`` maps gun name to its count.
* ``_gun_update`` fires on every frame where the left button is held, the timer is below 0
  and the equipped gun has ammunition, then sets the timer to the gun's shoot time.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num


def _hp(s: Stream, t: int, aid: Any) -> float | None:
    a = s.actor(t, aid)
    return num(a.get("hp")) if a else None


def _reset_like(s: Stream, t: int) -> bool:
    return bool(s.events(t, ("respawn", "round_start", "death")))


def oracle_dmg_ratio(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """An enemy's health drop over a step against the step's ``damage_dealt`` amounts by the
    agent on it. Fires when the ratio is a whole number above 1 that cfg ``factor`` divides.
    Steps with a player death, return or reset are skipped (the world reset restores enemy
    health), as are steps where the enemy also fell (a ``kill`` by "world")."""
    f = int(cfg["factor"])
    out = []
    for t in range(1, len(s)):
        if _reset_like(s, t):
            continue
        fell = {e.get("target") for e in s.events(t, "kill") if e.get("source") != AGENT}
        dealt: dict[Any, float] = {}
        for e in s.events(t, "damage_dealt", source=AGENT):
            dealt[e.get("target")] = dealt.get(e.get("target"), 0.0) + (num(e.get("amount")) or 0.0)
        for aid, d in dealt.items():
            if aid in fell or d <= 0:
                continue
            h0, h1 = _hp(s, t - 1, aid), _hp(s, t, aid)
            if h0 is None or h1 is None:
                continue
            r = (h0 - h1) / d
            ri = round(r)
            if abs(r - ri) < 1e-3 and ri > 1 and ri % f == 0:
                out.append(Firing(step=t, time=s.time(t), body=AGENT, check="damage_factor",
                                  detail={"target": aid, "hp_before": h0, "hp_after": h1, "dealt": d,
                                          "ratio": ri, "factor": f}))
    return out


def oracle_ammo(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """For each gun, the step's ``weapon_fired`` count n by the agent must equal the fall of
    that gun's ammunition. Steps with a pickup, a player death, return or reset are skipped.
    Fires when the ammunition fell by less than n."""
    out = []
    for t in range(1, len(s)):
        if _reset_like(s, t) or s.events(t, "pickup"):
            continue
        a0, a1 = s.extra(t - 1, "ammo") or {}, s.extra(t, "ammo") or {}
        counts: dict[str, int] = {}
        for e in s.events(t, "weapon_fired", source=AGENT):
            counts[str(e.get("detail"))] = counts.get(str(e.get("detail")), 0) + 1
        for g, n in counts.items():
            x0, x1 = num(a0.get(g)), num(a1.get(g))
            if x0 is None or x1 is None:
                continue
            if x0 - x1 < n:
                out.append(Firing(step=t, time=s.time(t), body=AGENT, check="round_not_spent",
                                  detail={"gun": g, "ammo_before": x0, "ammo_after": x1, "shots": n}))
    return out


def oracle_fire_stuck(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Inside a run of steps where the agent holds fire, stays alive and unpaused, keeps one
    gun and has ammunition for it, the gap with no agent shot of that gun must not exceed the
    gun's shoot time (params guns.<gun>.shoot_s) plus step_grace_s. Once per run."""
    grace = float(P.get("tolerances.step_grace_s", 0.0) or 0.0)
    out = []
    run_start = None
    last_shot = None
    fired_in_run = False
    reported = False
    for t in range(1, len(s)):
        m = s.me(t)
        g = m.get("weapon")
        ammo = num((s.extra(t, "ammo") or {}).get(g)) if g else None
        ammo0 = num((s.extra(t - 1, "ammo") or {}).get(g)) if g else None
        held = bool((s.action(t) or {}).get("fire"))
        ok = held and m.get("alive") and not s.extra(t, "paused") and g is not None \
            and g == s.me(t - 1).get("weapon") and ammo is not None and ammo > 0 and ammo0 is not None \
            and ammo0 > 0 and not _reset_like(s, t) and not s.events(t, "pickup")
        if not ok:
            run_start, last_shot, reported = None, None, False
            continue
        shoot = num(P.get(f"guns.{g}.shoot_s"))
        if shoot is None:
            continue
        if run_start is None:
            run_start = s.time(t - 1)
            last_shot = run_start
        if any(str(e.get("detail")) == g for e in s.events(t, "weapon_fired", source=AGENT)):
            last_shot = s.time(t)
            continue
        if not reported and s.time(t) - last_shot > shoot + grace + 1e-9:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="held_fire_no_shot",
                              detail={"gun": g, "since_s": s.time(t) - last_shot, "shoot_s": shoot,
                                      "step_grace_s": grace}))
            reported = True
    return out


class HoldFire:
    """Sabotage-leg policy only, never a confirmation body: hold fire and stand still, so the
    FIR selftest has a held trigger to test."""

    name = "hold_fire"

    def __init__(self, caps=None) -> None:
        pass

    def reset(self, seed: int) -> None:
        pass

    def __call__(self, obs):
        from ufa.contract import Action
        return Action(fire=1)


register_oracle("DQ_DMG_RATIO", oracle_dmg_ratio)
register_oracle("DQ_AMMO", oracle_ammo)
register_oracle("DQ_FIRE_STUCK", oracle_fire_stuck)
