"""Cube 2 family pickup gate, rollout 2026-11-08, team C.

``CUBE2_PICKUP`` gate. The agent takes an item, an own ``pickup`` event whose ``detail.kind``
(the shipped item name) is in cfg ``kinds`` (any kind when omitted). ``min_count``, ``window_s``
and ``same_life`` work as in the shared gates. Used as the P prefix of a pickup then reflex chain.
"""
from __future__ import annotations

from ufa.bugs import AGENT, register_gate
from ufa.bugs.gates import _count_passes


def gate_pickup(s, P, cfg: dict) -> list[int]:
    kinds = cfg.get("kinds")
    ks = None if kinds is None else {str(k) for k in kinds}
    hits = []
    for t in range(1, len(s)):
        for e in s.events(t, "pickup", source=AGENT):
            d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
            if ks is None or str(d.get("kind")) in ks:
                hits.append(t)
    return _count_passes(s, hits, cfg)


register_gate("CUBE2_PICKUP", gate_pickup)


# ``CUBE2_PKR_AGENT`` oracle (added 2026-11-08 after the Cube k only leg, groups 13860 and 13861, named
# two firings of the shared PKR oracle whose trigger body was a monster walking past an item the
# agent had taken, before the agent itself came back to it). The shared oracle names whichever body
# the game refuses. Its PKR gate is on the agent's own return, so a refusal of another body cannot
# be placed after that gate. This wrapper keeps only the firings whose body is the agent and whose
# item the agent took (the gate's own take). It only removes firings, never adds one.
from ufa.bugs import register_oracle  # noqa: E402
from ufa.bugs.oracles import evaluate_oracle  # noqa: E402


def oracle_pkr_agent(s, P, cfg: dict):
    # Second fix (2026-11-08, Blue Nebula k only groups 13230 and 13231, one firing before a gate pass):
    # the agent must also be in the life in which it took the item, as the PKR gate requires.
    return [f for f in evaluate_oracle({**cfg, "type": "PKR"}, s, P)
            if f.body == AGENT and f.detail.get("taker") == AGENT
            and s.life_id(f.step) is not None and s.life_id(f.step) == s.life_id(f.detail.get("taken_step"))]


register_oracle("CUBE2_PKR_AGENT", oracle_pkr_agent)
