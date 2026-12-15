"""AssaultCube refill causes AC-RF (refill round, BRIEF-NEWCAUSES-2026-12-14, written 2026-12-15): ONE new oracle, nothing else.

The refill causes use the FROZEN gate types of custom_2026_12_07 (``ACM``, ``ACMS`` and the ``chain`` combinator) with new atom lists, so
the gate code is not touched. Eight refill causes use the frozen frag code oracle ``ACM_DIGIT`` on carrier 3, digits 12 to 19 (the
free part of the frozen code space). The other refill causes use a SECOND symptom channel, the agent's own death count:

* the guard adds +3^d, then -3^d at the next firing, to ``player1->deaths`` (support block RFSUP, ``ufa_rf_dact``), at most once per
  step per cause, exactly as ``ufa_m_act`` does on a frag score;
* the hook prints ``deaths`` and the adapter passes it through as ``extra.deaths`` (adapter.py line 248); no body, coach, reflex,
  meter or episode writer reads it (the episode death count comes from the alive flag, ufa/r1f/episode_f.py);
* the game counts a death only at ``pl->deaths++`` (clientgame.cpp line 978) and zeroes the count at map start (entity.h line 567,
  ``startmap``), so without the defect the change of ``extra.deaths`` over a step equals the number of the agent's own death events in
  that step (checked on 144 spent clean episodes, 193 changes, 0 exceptions, before this round: explore/chk_deaths.py).

``ACRF_DEATHS`` decodes the unexplained change (deaths change minus the step's ``death`` events with target the agent) in balanced
ternary and fires when digit d is not zero. The oracle does not read the gate.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.adapters.assaultcube.bugs.custom_2026_12_07 import _bt


def death_anomaly(s, t):
    """Unexplained change of the agent's death count at step t (int), or None."""
    o0, o1 = s.obs(t - 1), s.obs(t)
    d0, d1 = (o0.get("extra") or {}).get("deaths"), (o1.get("extra") or {}).get("deaths")
    if not isinstance(d0, int) or not isinstance(d1, int) or isinstance(d0, bool) or isinstance(d1, bool):
        return None
    n = sum(1 for e in (o1.get("events") or []) if e.get("type") == "death" and e.get("target") == AGENT)
    return d1 - d0 - n


def death_digit(s, t, d):
    a = death_anomaly(s, t)
    if a is None:
        return 0
    ds = _bt(a)
    return ds[d] if d < len(ds) else 0


def oracle_acrf_deaths(s, P, cfg):
    d = int(cfg["digit"])
    out = []
    for t in range(1, len(s)):
        v = death_digit(s, t, d)
        if v:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="death_code",
                              detail={"digit": d, "sign": v, "anomaly": death_anomaly(s, t)}))
    return out


register_oracle("ACRF_DEATHS", oracle_acrf_deaths, replace=True)
