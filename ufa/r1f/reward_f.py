"""The R-1e reward (design section 5), exactly.

    r_t = 0.2 x H_t + 2.0 x sum over own visible damage events of min(amount / M, 1) + 5.0 x K_t - 0.001 + F_t

    H_t, K_t   own hit and kill events this step (source self, credit exclusions of ``ufa.env.agent_credit_excluded``),
               counted only if VISIBLE: the event's target id, as text, is among the ids of ``perceivable_targets(o_t)``
               (the observation BEFORE the step), or, when the event has no target id, that list is not empty
    spike      a damage event with amount above 10 x M pays nothing, and the hit and kill events on the same target in
               the same step pay nothing. Counted
    amount     clipped to 0..1 health bars, a null amount pays no damage term
    M          ``self.hp_max``, 100 when null
    F_t        gamma x Phi(o_t+1) - Phi(o_t), gamma 0.99
    Phi(o)     0 when no enemy is in view, the agent is dead or o is terminal, else
               0.05 x (1 - e/180) + 0.10 x max(0, 1 - e/15), e = min(hypot(yaw error, pitch error), 180),
               to the aim point of the same target the input uses

The reward stores the previous potential and the previous visible ids and CLEARS both at every episode reset,
after every terminal step, after any dead step and at every resume (``clear``). After a clear the first step reads
them from the observation before the step. Survival neutral: no death cost, no alive pay, no health term.
Counters: spikes, invisible credited events, null target credited events, dead step events.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from ..aim import AimMacro, perceivable_targets
from ..contract import wrap_deg
from ..env import agent_credit_excluded

W_HIT, W_DMG, W_KILL, STEP_COST, GAMMA = 0.2, 2.0, 5.0, -0.001, 0.99
SPIKE_FACTOR = 10.0


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def health_max(obs: Mapping[str, Any]) -> float:
    m = (obs.get("self") or {}).get("hp_max")
    return float(m) if _num(m) and math.isfinite(float(m)) and float(m) > 0 else 100.0


def visible_ids(obs: Mapping[str, Any] | None) -> list[str]:
    """Ids of ``perceivable_targets`` of ``obs``, as text."""
    return [str(a.get("id")) for a in perceivable_targets(obs if (obs and obs.get("perceived") is not None) else {})]


def own_credited(events: Sequence[Mapping[str, Any]] | None) -> list[Mapping[str, Any]]:
    return [e for e in events or [] if isinstance(e, dict) and e.get("source") == "self"
            and not agent_credit_excluded(e)]


def is_visible(e: Mapping[str, Any], ids: Sequence[str]) -> bool:
    t = e.get("target")
    return (str(t) in ids) if t is not None else bool(ids)


class RewardE:
    def __init__(self, geo: AimMacro, gamma: float = GAMMA) -> None:
        self.geo = geo                       # an AimMacro used for target choice and eye / point geometry only
        self.gamma = float(gamma)
        self.counters = {"spikes": 0, "invisible_credited": 0, "null_target_credited": 0, "dead_step_events": 0,
                         "steps": 0, "visible_hits": 0, "visible_kills": 0, "visible_damage": 0.0}
        self.clear()

    def clear(self) -> None:
        self.prev_phi: float | None = None
        self.prev_ids: list[str] | None = None

    # ------------------------------------------------------------------ potential
    def phi(self, obs: Mapping[str, Any] | None) -> float:
        if not obs or (obs.get("self") or {}).get("alive") is not True or (obs.get("episode") or {}).get("done"):
            return 0.0
        if obs.get("perceived") is None:
            return 0.0
        t = self.geo.select(obs)
        if t is None:
            return 0.0
        s = obs["self"]
        ye = wrap_deg(t["yaw_deg"] - float(s["yaw_deg"]))
        pe = t["pitch_deg"] - float(s["pitch_deg"])
        e = min(math.hypot(ye, pe), 180.0)
        return 0.05 * (1.0 - e / 180.0) + 0.10 * max(0.0, 1.0 - e / 15.0)

    # ------------------------------------------------------------------ one step
    def step(self, before: Mapping[str, Any], after: Mapping[str, Any],
             events: Sequence[Mapping[str, Any]] | None = None) -> float:
        """The reward of one STORED (alive) step. ``before`` is the observation the body acted on."""
        self.counters["steps"] += 1
        ids = self.prev_ids if self.prev_ids is not None else visible_ids(before)
        phi0 = self.prev_phi if self.prev_phi is not None else self.phi(before)
        evs = own_credited(events if events is not None else after.get("events"))
        m = health_max(before)
        spike_targets = set()
        for e in evs:
            if e.get("type") == "damage_dealt" and _num(e.get("amount")) and float(e["amount"]) > SPIKE_FACTOR * m:
                spike_targets.add(None if e.get("target") is None else str(e["target"]))
        r = STEP_COST
        for e in evs:
            t = e.get("type")
            if t not in ("hit", "damage_dealt", "kill"):
                continue
            tk = None if e.get("target") is None else str(e["target"])
            if e.get("target") is None:
                self.counters["null_target_credited"] += 1
            if not is_visible(e, ids):
                self.counters["invisible_credited"] += 1
                continue
            if t == "damage_dealt":
                amt = e.get("amount")
                if _num(amt) and math.isfinite(float(amt)):
                    if float(amt) > SPIKE_FACTOR * m:
                        self.counters["spikes"] += 1
                        continue
                    a = min(max(float(amt) / m, 0.0), 1.0)
                    r += W_DMG * a
                    self.counters["visible_damage"] += a
            elif tk in spike_targets:
                self.counters["spikes"] += 1
            elif t == "hit":
                r += W_HIT
                self.counters["visible_hits"] += 1
            elif t == "kill":
                r += W_KILL
                self.counters["visible_kills"] += 1
        terminal = bool((after.get("episode") or {}).get("done"))
        phi1 = 0.0 if terminal else self.phi(after)
        r += self.gamma * phi1 - phi0
        if terminal:
            self.clear()
        else:
            self.prev_phi, self.prev_ids = phi1, visible_ids(after)
        return float(r)

    def dead_step(self, events: Sequence[Mapping[str, Any]] | None) -> None:
        """A step the harness took alone. Events reported on it pay nothing and are counted."""
        self.counters["dead_step_events"] += sum(1 for e in own_credited(events)
                                                 if e.get("type") in ("hit", "damage_dealt", "kill"))
        self.clear()
