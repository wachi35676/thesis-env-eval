"""Gate and oracle for the 2026-12-08 bug round of Xo Beta (more-bugs task, XO2 causes).

Every XO2 cause is one predicate over one step evaluator (xo2_eval.py, predicates in xo2_causes.py). The same
evaluator runs inside the game as a support block (bugs-work/more/xo2_core.js, a plain JS port, checked equal on
recorded streams), and a cause's guarded block is its predicate registered with that evaluator. When a cause is
armed, the in game evaluator adds 1 to reply.stats.ufa_marks[<id>] at the end of every control step on which the
predicate is true. That field is a private channel: no game system, no adapter rule and no body reads it.

  gate XO2       cfg {"pred": "<id>"}: the steps where the Python predicate is true on the recorded stream (a cause id,
                 or a prefix helper id XO2-PRE-* used as the first link of a chain gate).
  oracle XO2_MARK cfg {"id": "<id>"}:  the steps where extra.stats.ufa_marks[<id>] rose against the previous step of
                                       the same Match (a step carrying round_start starts a Match and is never a rise).

So the gate and the patch are the same condition on the same state, evaluated at the same point (the end of the
step). The oracle never reads the gate. Earlier modules (custom.py, custom_2026_12_03.py) are not edited.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

from .xo2_causes import HELPERS, PREDS
from .xo2_eval import run_stream

_BY_ID = {**dict(PREDS), **HELPERS}


def _rows(s: Stream) -> list[dict[str, Any]]:
    return [{"obs": r["obs"]} for r in s.records]


def gate_xo2(s: Stream, P: Params, cfg: dict) -> list[int]:
    cid = str(cfg["pred"])
    fn = _BY_ID[cid]
    return [i for i, ids in run_stream(_rows(s), [(cid, fn)]) if cid in ids]


def _marks(s: Stream, t: int) -> dict | None:
    st = (s.obs(t).get("extra") or {}).get("stats")
    m = st.get("ufa_marks") if isinstance(st, dict) else None
    return m if isinstance(m, dict) else None


def _match_start(s: Stream, t: int) -> bool:
    return any(e.get("type") == "round_start" for e in s.obs(t).get("events") or [])


def oracle_xo2_mark(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    cid = str(cfg["id"])
    out: list[Firing] = []
    for t in range(1, len(s)):
        if _match_start(s, t):
            continue
        a, b = _marks(s, t - 1), _marks(s, t)
        if a is None or b is None:
            continue
        x0, x1 = a.get(cid), b.get(cid)
        if isinstance(x0, (int, float)) and isinstance(x1, (int, float)) and x1 > x0:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="xo2_mark",
                              detail={"id": cid, "before": x0, "after": x1}))
    return out


register_gate("XO2", gate_xo2, replace=True)
register_oracle("XO2_MARK", oracle_xo2_mark, replace=True)
