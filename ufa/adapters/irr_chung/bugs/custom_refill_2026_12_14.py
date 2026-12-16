"""irr chung REFILL causes IC-RF-* (irr_chung refill, 2026-12-15, BRIEF-NEWCAUSES-2026-12-14): the ufa.bugs plugin (gate ICRF, gate part
ICRF_PART, oracle ICRF_CHAN) over the Python gates of icrf_gate_2026_12_14.py, a byte copy of bugs-work/icrf/icrf_gate.py, the source
of truth of which the ICRF blocks of bugs-work/icrf/ic10_eval.c (linked into the refill proxy my_irr_wrapper.dll) are a line by line port.

The channel is the frozen IC10 channel (custom_2026_12_10): the patched hook adds "bc":[n,...] to the state reply of the same step when
some ARMED cause's gate passes, and "ba":[armed numbers] to every reply while armed. The 27 frozen causes keep numbers 1..27; the 17
refill causes take 28..44 (IDS order below). Nothing in the game or the bodies reads either key.

RP gates are chains, as in the frozen set: the prefix part (ICRF_PART, analysis only) is the RP's P state at the step, the last link
the whole gate; every whole gate step lies inside its prefix (each whole gate tests its own prefix condition at the same step).
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from . import icrf_gate_2026_12_14 as G

IDS = list(G.IDS)
FIRST = 28
NUM = {cid: FIRST + n for n, cid in enumerate(IDS)}
PREFIX_IDS = list(G.RP_IDS)


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    return G.gates([{"obs": o} for o in observations])


def prefix_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    return G.prefix([{"obs": o} for o in observations])


def chan_of(obs: Mapping[str, Any]):
    v = (obs.get("extra") or {}).get("ufa_chan")
    return None if v is None else [int(x) for x in v]


def _crash(o) -> bool:
    return any(e.get("type") == "error" for e in (o.get("events") or []))


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{cause id: [steps whose recorded channel names it]} for the refill numbers only (crash rows left out)."""
    name = {n: c for c, n in NUM.items()}
    out = {c: [] for c in IDS}
    for t, o in enumerate(observations):
        if _crash(o):
            continue
        for n in chan_of(o) or ():
            if n in name:
                out[name[n]].append(t)
    return out


def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_icrf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def gate_icrf_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(prefix_steps(obs)[cfg["id"]])

    def oracle_icrf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="icrf_chan", detail={"id": cfg["id"], "num": NUM[cfg["id"]]})
                for t in oracle_steps(obs).get(cfg["id"], [])]

    register_gate("ICRF", gate_icrf, replace=True)
    register_gate("ICRF_PART", gate_icrf_part, replace=True)
    register_oracle("ICRF_CHAN", oracle_icrf, replace=True)


_register()
