"""Gate for the refill round of Xo Beta (new ids XO2-RF-*, brief BRIEF-NEWCAUSES-2026-12-14 + addendum LEAD3, 2026-12-15).

Every refill cause is one predicate over one NEW step evaluator (xorf_eval.py, predicates in xorf_causes.py), beside the
frozen XO2 evaluator (xo2_eval.py, xo2_causes.py, custom_2026_12_08.py: none edited). The same evaluator runs inside the
game as the support block XORF-CORE (bugs-work/refill/xorf_core.js, a plain JS port checked equal on recorded streams),
called once per bridge reply by the support block XORF-REPLY; a cause's guarded block is its predicate registered with
that evaluator. When a refill cause is armed, the in game evaluator adds 1 to reply.stats.ufa_marks[<id>] at the end of
every control step on which the predicate is true, beside the frozen XO2 keys.

  gate XORF       cfg {"pred": "<id>"}: the steps where the Python predicate is true on the recorded stream.
  oracle          XO2_MARK of custom_2026_12_08 (unchanged): a rise of extra.stats.ufa_marks[<id>] against the previous
                  step of the same Match (a step carrying round_start starts a Match and is never a rise).
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import register_gate
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

from . import custom_2026_12_08  # noqa: F401  the XO2_MARK oracle (registered there, unchanged)
from .xorf_causes import PREDS
from .xorf_eval import run_stream

_BY_ID = dict(PREDS)


def _rows(s: Stream) -> list[dict[str, Any]]:
    return [{"obs": r["obs"]} for r in s.records]


def gate_xorf(s: Stream, P: Params, cfg: dict) -> list[int]:
    cid = str(cfg["pred"])
    fn = _BY_ID[cid]
    return [i for i, ids in run_stream(_rows(s), [(cid, fn)]) if cid in ids]


register_gate("XORF", gate_xorf, replace=True)
