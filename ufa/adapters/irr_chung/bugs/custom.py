"""Per-game gates and oracles for the irr chung rollout armed set (ufa/bugs plugin, 2026-11-09).

Every function reads the canonical observation stream only. The hook reads monster health
from the game's own `monstervie` array, the player's health and ammunition from the HUD
strings the game draws, and the weapon from the mesh file the game loads (ADAPTER.md
section 3). None reads the armed list, a guarded counter or a wall clock. Every rule value
comes from ``params.json`` (irr_chung.bas of the shipped release).

Attribution. Only the player damages monsters in this game (ADAPTER.md 3, event honesty),
and the adapter's `damage_dealt` amount is the monster's own health drop, so a damage
firing's trigger body is the agent. Start state firings are the agent's own start.

Oracles
  IRR_DMG_BAND    an agent `damage_dealt` amount, with weapon w held at both ends of the
                  step, outside the band the shipped damage roll can produce for w
                  (mode ``above_max``: above 2 x base x whit, the roll being (1 + Rnd) x base
                  x whit with Rnd below 1, irr_chung.bas 2384 to 2392; mode ``gap``: strictly
                  between the ground maximum 2 x ground x whit and the airborne minimum
                  air x whit, a band no shipped melee hit can produce)
  IRR_AMM_KEPT    a gun2 shot fired from the last round (ammunition 1 before the step)
                  leaves the ammunition at 1 with no pickup in the step (the shot spends
                  one round, irr_chung.bas 3660 to 3661)
  IRR_START       a start field at the reset observation differs from the game's start
                  rule (``field`` yaw_deg compared as an angle, or a number)
Gate
  IRR_AMM_LAST    the agent fires gun2 from its last round (ammunition 1 before the step),
                  having spent the rest by its own fire
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import num


def _wrap180(d: float) -> float:
    return (d + 180.0) % 360.0 - 180.0


def _tol(P, key: str) -> float:
    v = num(P.get("tolerances." + key))
    return 0.0 if v is None else float(v)


def oracle_dmg_band(s, P, cfg) -> list[Firing]:
    mode = cfg["mode"]
    weapons = {str(w) for w in cfg["weapons"]}
    roll = float(P.need("damage.roll_max"))          # (1 + Rnd) is below 2
    tol = _tol(P, "damage_tol")
    out: list[Firing] = []
    for t in range(1, len(s)):
        w0, w1 = s.me(t - 1).get("weapon"), s.me(t).get("weapon")
        if w0 is None or str(w0) != str(w1) or str(w1) not in weapons:
            continue
        whit = float(P.need(f"weapons.{w1}.whit"))
        if mode == "above_max":
            lo, hi = roll * float(P.need("damage.gun_base")) * whit + tol, None
        elif mode == "gap":
            lo = roll * float(P.need("damage.ground_base")) * whit + tol
            hi = float(P.need("damage.air_base")) * whit - tol
        else:
            raise ValueError("IRR_DMG_BAND mode must be above_max or gap")
        for e in s.events(t, "damage_dealt", source=AGENT):
            a = num(e.get("amount"))
            tid = e.get("target")
            prev = s.actor(t - 1, tid) if tid is not None else None
            now = s.actor(t, tid) if tid is not None else None
            if a is None or prev is None or not prev.get("alive"):
                continue
            # A killing hit is skipped: once a monster's health is below 0 the game takes
            # 1.5 x kfps more from it every frame (irr_chung.bas 2895 to 2897), in the same
            # frame and the rest of the step, so the step's drop is the hit plus that decay
            # (fix of 2026-11-09 after a clean suite firing, group 20765 step 408).
            if now is None or not now.get("alive") or s.events(t, "kill", target=tid):
                continue
            if a > lo and (hi is None or a < hi):
                out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="damage_" + mode,
                                  detail={"target": tid, "amount": a, "weapon": w1, "whit": whit,
                                          "above": lo, "below": hi, "damage_tol": tol}))
    return out


def _last_round_shots(s) -> list[int]:
    out = []
    for t in range(1, len(s)):
        m0 = s.me(t - 1)
        if str(m0.get("weapon")) != "gun2" or str(s.me(t).get("weapon")) != "gun2":
            continue
        if num(m0.get("ammo_mag")) != 1:
            continue
        shots = [e for e in s.events(t, "weapon_fired", source=AGENT) if str(e.get("detail")) == "gun2"]
        if shots:
            out.append(t)
    return out


def gate_amm_last(s, P, cfg) -> list[int]:
    return _last_round_shots(s)


def oracle_amm_kept(s, P, cfg) -> list[Firing]:
    out: list[Firing] = []
    for t in _last_round_shots(s):
        if s.events(t, "pickup"):
            continue
        if num(s.me(t).get("ammo_mag")) == 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="last_round_kept",
                              detail={"ammo_before": 1, "ammo_after": 1}))
    return out


def oracle_start(s, P, cfg) -> list[Firing]:
    if not len(s) or not s.alive(0):
        return []
    field = cfg["field"]
    want = num(P.need("start." + field))
    tol = float(P.need("start." + field + "_tol"))
    got = num(s.me(0).get(field))
    if got is None:
        bad = True
        diff = None
    else:
        diff = _wrap180(got - want) if field == "yaw_deg" else got - want
        bad = abs(diff) > tol
    if bad:
        return [Firing(step=0, time=round(s.time(0), 6), body=AGENT, check="start_" + field,
                       detail={"expected": want, "got": got, "diff": diff, "tol": tol})]
    return []


register_oracle("IRR_DMG_BAND", oracle_dmg_band, replace=True)
register_oracle("IRR_AMM_KEPT", oracle_amm_kept, replace=True)
register_oracle("IRR_START", oracle_start, replace=True)
register_gate("IRR_AMM_LAST", gate_amm_last, replace=True)


# ------------------------------------------------------------------ selftest bodies
# Used only by sabotage legs (never in an evaluation run), named in the spec.

class FireClicks:
    """Presses fire on every other step (the game fires once per key down, line 3649), so
    gun2 keeps firing (sabotage body of IRR-AMM-01)."""
    name = "fire_clicks"

    def __init__(self, caps: Any = None, **kw: Any) -> None:
        self.n = 0

    def reset(self, seed: int) -> None:
        self.n = 0

    def __call__(self, obs):
        from ufa.contract import Action
        self.n += 1
        return Action(fire=self.n % 2)


class MeleeRush:
    """Switches once from gun2 to the next weapon (the axe, X cycles from gun2 to axe,
    ADAPTER.md 2), turns toward the nearest live monster, walks to it and swings on every
    other step once within 300 units (sabotage body of IRR-DMG-02)."""
    name = "melee_rush"

    def __init__(self, caps: Any = None, **kw: Any) -> None:
        self.n = 0

    def reset(self, seed: int) -> None:
        self.n = 0

    def __call__(self, obs):
        import math
        from ufa.contract import Action
        self.n += 1
        if self.n == 1:
            return Action(next_weapon=1)
        me = obs.get("self") or {}
        p = me.get("pos")
        best = None
        for a in obs.get("actors") or []:
            if not a.get("alive") or a.get("pos") is None or p is None:
                continue
            d = math.hypot(a["pos"][0] - p[0], a["pos"][1] - p[1])
            if best is None or d < best[0]:
                best = (d, a)
        if best is None:
            return Action()
        d, a = best
        bearing = math.degrees(math.atan2(a["pos"][1] - p[1], a["pos"][0] - p[0]))
        dyaw = (bearing - float(me.get("yaw_deg") or 0.0) + 180.0) % 360.0 - 180.0
        tz = a["pos"][2] + float(a.get("aim_height") or 60.0)
        want_p = math.degrees(math.atan2(tz - p[2], max(d, 1.0)))
        dp = want_p - float(me.get("pitch_deg") or 0.0)
        look = (max(-20.0, min(20.0, dyaw)), max(-10.0, min(10.0, dp)))
        return Action(move=1 if d > 80.0 else 0, look=look, fire=(self.n % 2) if d < 300.0 else 0)
