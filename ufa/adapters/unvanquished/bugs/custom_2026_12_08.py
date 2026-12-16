"""UN8 (2026-12-08): gate and oracle of the rebuilt Unvanquished bug set, for ufa.bugs. The tracker (un8.Tracker) and the gate
table (gates8.CAUSES) live in bugs-work/more8 and are the source of truth; the patched game's evaluator is a port of the tracker
and each cause's patch line is generated from the same gate string. Channel: on a step with an armed gate the score the server
reports is the true score plus code * 2^20 (one bit per cause)."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

_M8 = str(Path(__file__).resolve().parents[0] / "build" / "more8")
if _M8 not in sys.path:
    sys.path.insert(0, _M8)
import gates8 as G  # noqa: E402
from un8 import Tracker  # noqa: E402

SHIFT = 20
HALF = 1 << (SHIFT - 1)
PREFIX_DROP = ("far", "mid", "run", "jog", "air", "burst", "react", "tmove", "fresh")


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{cause id: [steps where its gate holds]} for one episode (index = control step, 0 = the reset observation)."""
    tr = Tracker()
    out = {i: [] for i in G.IDS}
    for t, o in enumerate(observations):
        for i in G.gates_of(tr.step(o)):
            out[i].append(t)
    return out


def prefix_expr(cid: str) -> str:
    """The gate without its reflex terms (analysis only; the patch evaluates the whole gate)."""
    terms = [x.strip() for x in G.GATE[cid].split("&&")]
    return " && ".join(x for x in terms if x not in PREFIX_DROP)


def prefix_steps(observations, cid):
    code = compile(G.py_expr(prefix_expr(cid)), cid, "eval")
    tr = Tracker()
    return [t for t, o in enumerate(observations) if eval(code, {}, tr.step(o))]


def decode(obs: Mapping[str, Any]) -> int:
    """The step's code word from the reported score (0 when the score is the true one)."""
    v = (obs.get("extra") or {}).get("score")
    if v is None:
        return 0
    return (int(v) + HALF) >> SHIFT


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {i: [] for i in G.IDS}
    for t, o in enumerate(observations):
        c = decode(o)
        if c:
            for i in G.IDS:
                if c >> G.BIT[i] & 1:
                    out[i].append(t)
    return out


def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def _obs(s):
        return [s.obs(t) for t in range(len(s))]

    def gate_un8(s, P, cfg):
        return sorted(gate_steps(_obs(s))[cfg["id"]])

    def gate_un8_prefix(s, P, cfg):
        return sorted(prefix_steps(_obs(s), cfg["id"]))

    def oracle_un8(s, P, cfg):
        return [Firing(step=t, time=s.time(t), body=AGENT, check="un8_bit", detail={"id": cfg["id"], "bit": G.BIT[cfg["id"]]})
                for t in oracle_steps(_obs(s))[cfg["id"]]]

    register_gate("UN8", gate_un8, replace=True)
    register_gate("UN8_PREFIX", gate_un8_prefix, replace=True)
    register_oracle("UN8_BIT", oracle_un8, replace=True)


_register()
