"""World of Padman gates and oracles of the bug rework of 2026-12-06 (bug worker, brief 2026-12-03 sections 10 and 11, task
D:/wt/core-reflex/gemini-night/task-world_of_padman.md). New dated file. The modules custom.py and custom_1203.py are not edited,
custom_1203 is imported for the oracles it registers (WOP_KIL_COND, WOP_ACC_COND, WOP_AMM_COND).

Design rule of this file: every gate is a bracket that the patch condition contains.
* Ammunition band. The nipper's ammunition only falls inside a control step unless the agent picks something up (the only
  writers in the unpatched game are the spawn value g_client.c:1265, the shot decrement bg_pmove.c:1714 and the pickup
  Add_Ammo g_items.c:219). A step with a pickup event is never passed. So the ammunition at the moment of the hit or kill lies
  between the value at the end of the step (t) and the value at its start (t-1). ``hi`` is tested on t-1, ``lo`` on t, both on
  the nipper (weapon nipper at t-1 and t), so every gate pass lies inside the patch's band.
* Armour. Armour likewise only falls inside a step without a pickup (writers: Pickup_Armor g_items.c:357, CheckArmor
  g_combat.c:672, the decay above max g_active.c:445), so ``armored`` tests armour >= 1 at t.
* Speed. Horizontal speed at the moment of the event cannot be bracketed from two samples 133 ms apart. The gate takes the
  smaller (``min_hspeed``) or larger (``max_hspeed``) of the two sampled horizontal speeds and the patch uses a looser
  threshold (30 units per second, by the spec). This is the only part that is not a subset by construction; the trigger
  tests count every gate pass that does not produce a firing and the results report that count.

Gates
  WOP6_EV     agent event ``kind``: hit (a hit event by the nipper, mod 3, on a target alive at t-1), kill (a kill by the
              nipper, mod 3), khit (a nipper hit whose target the agent kills with the nipper on the same step). Step
              filters: alive at t-1 and t, no death, respawn or pickup event at t, weapon nipper at t-1 and t, then the
              optional ``lo`` / ``hi`` ammunition bracket (``lo0``: lower bound also at t-1, second set), ``armored``, ``min_hspeed`` / ``max_hspeed``.
  WOP6_STATE  the plan state, passes at every step with the same step filters (no event needed) and the ``hi`` /
              ``armored`` bracket: the nipper has been fired at least 100 - hi times in this life (spawn 100, free for all),
              or armour taken in this life. Used as the first link of a chain with ``within_s`` 0, so the chain passes only
              at an event step at which the state holds.
Oracle
  WOP6_SHT_COND  accuracy shot counter: acc_shots must rise by the agent's tracked shots of the step (weapon_fired events of
                 every weapon except punchy and the spray pistol, g_weapon.c:502-507), judged only at the cause's own gate
                 steps (cfg ``gate``).
  WOP6_AMM_COND  ammunition balance, added 2026-12-06 after the trigger tests and before the fresh block: at the cause's own gate
                 steps the nipper's ammunition must change by minus the agent's shots of the step, steps without a shot included
                 (the nipper's hit can land on a later step than its shot, so a refund shows as a rise on a step with no shot,
                 which WOP_AMM_COND of custom_1203 skips). Clean check: 150,009 nipper steps of the DEV and old streams under the
                 gate's step filters, all balanced.
  WOP6_ACC_COND  accuracy hit counter, one sided, added 2026-12-06 for the third set (before its triggers and block): at the cause's
                 own gate steps acc_hits must rise by at least the agent's hit events of the step. The two sided WOP_ACC_COND fired
                 once on a clean coach step (old block 470642 e0 step 513, acc_hits rose by 2 for one hit event). Clean check over
                 3,821 nipper hit steps of DEV and old streams: the rise is never smaller than the hits.

Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream, num

import ufa.adapters.world_of_padman.bugs.custom_1203  # noqa: F401  (registers WOP_KIL_COND, WOP_ACC_COND, WOP_AMM_COND)

NIPPER_MOD = 3
UNTRACKED = ("punchy", "spraypistol")


def _hs(s: Stream, t: int) -> float | None:
    v = s.me(t).get("vel")
    if not isinstance(v, (list, tuple)) or len(v) < 2:
        return None
    return math.hypot(float(v[0]), float(v[1]))


def step_ok(s: Stream, t: int, cfg: Mapping[str, Any]) -> bool:
    """The step filters and brackets shared by WOP6_EV and WOP6_STATE."""
    if t < 1 or not (s.alive(t - 1) and s.alive(t)):
        return False
    if s.life_id(t) is None or s.life_id(t) != s.life_id(t - 1):
        return False
    if s.events(t, ("death", "respawn")) or s.events(t, "pickup"):
        return False
    a, b = s.me(t - 1), s.me(t)
    if a.get("weapon") != "nipper" or b.get("weapon") != "nipper":
        return False
    r0, r1 = num(a.get("ammo_reserve")), num(b.get("ammo_reserve"))
    if cfg.get("hi") is not None and (r0 is None or r0 > float(cfg["hi"])):
        return False
    if cfg.get("lo") is not None and (r1 is None or r1 < float(cfg["lo"])):
        return False
    if cfg.get("lo0") is not None and (r0 is None or r0 < float(cfg["lo0"])):   # added 2026-12-06 for the second set (WOP-AMM-11)
        return False
    if cfg.get("armored"):
        ar = num(b.get("armor"))
        if ar is None or ar < 1:
            return False
    if cfg.get("min_hspeed") is not None:
        h0, h1 = _hs(s, t - 1), _hs(s, t)
        if h0 is None or h1 is None or min(h0, h1) < float(cfg["min_hspeed"]):
            return False
    if cfg.get("max_hspeed") is not None:
        h0, h1 = _hs(s, t - 1), _hs(s, t)
        if h0 is None or h1 is None or max(h0, h1) > float(cfg["max_hspeed"]):
            return False
    return True


def _mod(e: Mapping[str, Any]) -> Any:
    d = e.get("detail")
    return d.get("mod") if isinstance(d, dict) else None


def _event_here(s: Stream, t: int, kind: str) -> bool:
    if kind == "kill":
        return any(_mod(e) == NIPPER_MOD for e in s.events(t, "kill", source=AGENT))
    hits = []
    for e in s.events(t, "hit", source=AGENT):
        if _mod(e) != NIPPER_MOD:
            continue
        a = s.actor(t - 1, e.get("target"))
        if a is not None and a.get("alive") is False:
            continue                                   # a hit on a body already dead
        hits.append(e)
    if kind == "hit":
        return bool(hits)
    if kind == "khit":
        killed = {e.get("target") for e in s.events(t, "kill", source=AGENT) if _mod(e) == NIPPER_MOD}
        return any(e.get("target") in killed for e in hits)
    raise ValueError(kind)


def gate_ev6(s: Stream, P, cfg: dict) -> list[int]:
    kind = str(cfg["kind"])
    return [t for t in range(1, len(s)) if step_ok(s, t, cfg) and _event_here(s, t, kind)]


def gate_state6(s: Stream, P, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s)) if step_ok(s, t, cfg)]


register_gate("WOP6_EV", gate_ev6)
register_gate("WOP6_STATE", gate_state6)


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def oracle_sht_cond(s: Stream, P, cfg: dict) -> list[Firing]:
    from ufa.bugs.gates import evaluate_gate
    out = []
    for t in evaluate_gate(cfg["gate"], s, P):
        if t < 1 or not (s.alive(t) and s.alive(t - 1)):
            continue
        shots = sum(1 for e in s.events(t, "weapon_fired", source=AGENT) if e.get("detail") not in UNTRACKED)
        a0, a1 = num(s.extra(t - 1, "acc_shots")), num(s.extra(t, "acc_shots"))
        if a0 is None or a1 is None:
            continue
        if abs((a1 - a0) - shots) > 1e-9:
            out.append(_f(s, t, AGENT, "accuracy_shots_wrong", before=a0, after=a1, shots=shots))
    return out


register_oracle("WOP6_SHT_COND", oracle_sht_cond)


def oracle_amm6_cond(s: Stream, P, cfg: dict) -> list[Firing]:
    from ufa.bugs.gates import evaluate_gate
    out = []
    for t in evaluate_gate(cfg["gate"], s, P):
        if not step_ok(s, t, {}):
            continue
        r0, r1 = num(s.me(t - 1).get("ammo_reserve")), num(s.me(t).get("ammo_reserve"))
        if r0 is None or r1 is None:
            continue
        shots = sum(float(e.get("amount") or 1.0) for e in s.events(t, "weapon_fired", source=AGENT))
        if abs((r1 - r0) + shots) > 1e-9:
            out.append(_f(s, t, AGENT, "ammo_not_spent", before=r0, after=r1, shots=shots))
    return out


register_oracle("WOP6_AMM_COND", oracle_amm6_cond)


def oracle_acc6_cond(s: Stream, P, cfg: dict) -> list[Firing]:
    from ufa.bugs.gates import evaluate_gate
    out = []
    for t in evaluate_gate(cfg["gate"], s, P):
        if t < 1 or not (s.alive(t) and s.alive(t - 1)):
            continue
        hits = len(s.events(t, "hit", source=AGENT))
        a0, a1 = num(s.extra(t - 1, "acc_hits")), num(s.extra(t, "acc_hits"))
        if not hits or a0 is None or a1 is None:
            continue
        if (a1 - a0) < hits - 1e-9:
            out.append(_f(s, t, AGENT, "accuracy_hit_not_counted", before=a0, after=a1, hits=hits))
    return out


register_oracle("WOP6_ACC_COND", oracle_acc6_cond)
