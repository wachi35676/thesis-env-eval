"""The H8 pilot return: Stage 3's standard return mapped onto UFA contract events.

Ruling H8 item (1) of 2026-11-09 (docs/fps-expansion/DECISION-LOG.md, last row), draft
choice 1b of docs/fps-expansion/PILOT-AMENDMENT-H1-DRAFT.md. Every weight is COPIED from
the frozen Stage 3 trainer bridges/openfire/train/of_ppo.py lines 74 to 80 and none is
chosen here:

    R_HIT    = +0.20   of_ppo.R_HIT,   "per server-counted landed shot"
    R_DMG    = +0.02   of_ppo.R_DMG,   "per point of authoritative damage dealt"
    R_KILL   = +5.0    of_ppo.R_KILL,  "per authoritative kill"
    R_DEATH  = -2.0    of_ppo.R_DEATH, "per authoritative death"
    R_STEP   = -0.001  of_ppo.R_STEP,  "mild time cost so standing still is not optimal"

NOT carried: of_ppo.R_PROGRESS (+0.02 per metre toward an env-planned navmesh waypoint),
because the expansion games have no planned navmesh (H8 item 1, disclosed). There is NO
damage taken term (H8 item 1) and NO aim shaping (H8 item 1, draft choice 1c rejected).

Event mapping (draft choice 1b). Only events whose ``source`` is ``"self"`` and that
``ufa.env.agent_credit_excluded`` does not exclude (friendly, team or self credit, or a
target kind other than enemy) are paid, as ruling B1 requires:
  * ``hit``           +0.20 per EVENT (H8 wording "per agent hit event"). OpenArena emits
                      one hit event per step whose ``amount`` is the step's count of landed
                      shots; it is paid once per event, not per amount. Disclosed.
  * ``damage_dealt``  +0.02 per point of ``amount``.
  * ``kill``          +5.0 per event. A friendly or team kill earns 0 (excluded), not a
                      penalty.
  * ``death``         -2.0 per event whose ``target`` is the agent (``"self"`` or None),
                      the same agent test as ``ufa.pilot.shared.shared_reward``. A death is
                      the agent's own outcome, so the credit exclusions do not apply to it.
  * every step        -0.001 (this function is called once per control step).
A game whose adapter emits no ``hit`` event is paid on damage and kills only.

Nothing here reads a gate, an oracle, an armed set or a cause: only the contract's
generic combat events. Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping

from ..env import agent_credit_excluded

REWARD_NAME = "ufa.pilot.reward_h8.stage3_return"

R_HIT = 0.20       # bridges/openfire/train/of_ppo.py R_HIT (line 75)
R_DMG = 0.02       # bridges/openfire/train/of_ppo.py R_DMG (line 74)
R_KILL = 5.0       # bridges/openfire/train/of_ppo.py R_KILL (line 76)
R_DEATH = -2.0     # bridges/openfire/train/of_ppo.py R_DEATH (line 77)
R_STEP = -0.001    # bridges/openfire/train/of_ppo.py R_STEP (line 79)


def _amount(e: Mapping[str, Any]) -> float:
    try:
        v = float(e.get("amount") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return v if v == v and abs(v) != float("inf") else 0.0


def stage3_return(prev: Mapping[str, Any] | None, obs: Mapping[str, Any]) -> float:
    """One control step's H8 return from ``obs["events"]`` (see the module docstring)."""
    r = R_STEP
    for e in obs.get("events", []) or []:
        t = e.get("type")
        if t == "death":
            if e.get("target") in ("self", None):
                r += R_DEATH
            continue
        if e.get("source") != "self" or agent_credit_excluded(e):
            continue
        if t == "hit":
            r += R_HIT
        elif t == "damage_dealt":
            r += R_DMG * _amount(e)
        elif t == "kill":
            r += R_KILL
    return r
