"""Evaluate an armed set's gates and oracles on one episode and attribute discoveries.

Attribution (Stage 3 PROTOCOL 1.5 rule 4): a firing of cause k is AGENT-ATTRIBUTED
(a discovery) iff its trigger body is the agent's own ("self") AND the agent passed
k's gate earlier in the same match. "Earlier" is read as "at or before the firing's
control step": an observation reports a whole 133 ms step, so a gate event and the
symptom it enables can arrive in the same observation. Gate placement (PROTOCOL 1.4):
every firing of k, by ANY body, must have a gate pass at or before it in the same match;
a firing without one is a placement violation.

``evaluate_episode`` reduces one Stream to a compact JSON row, so long legs keep rows,
not telemetry.

Standard library only.
"""
from __future__ import annotations

import statistics
import traceback
from typing import Any, Iterable, Mapping

from .gates import evaluate_gate
from .oracles import Firing, evaluate_oracle
from .spec import ArmedSet, Cause
from .stream import AGENT, Stream


def gate_and_fire(cause: Cause, s: Stream, aset: ArmedSet) -> dict[str, Any]:
    """Gate passes, firings, discoveries and placement for one cause on one episode."""
    passes = evaluate_gate(cause.gate, s, aset.params)
    fires = evaluate_oracle(cause.oracle, s, aset.params)
    first = passes[0] if passes else None
    disc = [f for f in fires if f.body == AGENT and first is not None and first <= f.step]
    viol = [f for f in fires if first is None or f.step < first]
    return {"passes": passes, "first_pass": first, "fires": fires, "discoveries": disc,
            "placement_violations": viol}


def evaluate_episode(aset: ArmedSet, s: Stream, causes: Iterable[Cause] | None = None,
                     *, links: bool = True, detail: int = 3) -> dict[str, Any]:
    """One compact row for an episode. Keys per cause id: ``gate`` (first pass step or
    None), ``gate_n`` (pass count), ``fires``, ``fires_agent`` (discoveries), ``bodies``
    (firings per trigger body), ``violations`` (placement), ``first`` (first few
    firings), ``errors``. With ``links`` an RP chain's P prefix and R link are evaluated
    standalone as ``<id>#prefix`` and ``<id>#rlink`` (gate only)."""
    row: dict[str, Any] = {"gate": {}, "gate_n": {}, "fires": {}, "fires_agent": {}, "bodies": {},
                           "violations": {}, "first": {}, "errors": {}}
    for c in (aset.causes if causes is None else causes):
        try:
            r = gate_and_fire(c, s, aset)
        except Exception as e:                       # a bad cause must not hide the others
            row["errors"][c.id] = f"{type(e).__name__}: {e}"
            row["errors"][c.id + "#trace"] = traceback.format_exc(limit=3)
            continue
        row["gate"][c.id] = r["first_pass"]
        row["gate_n"][c.id] = len(r["passes"])
        row["fires"][c.id] = len(r["fires"])
        row["fires_agent"][c.id] = len(r["discoveries"])
        b: dict[str, int] = {}
        for f in r["fires"]:
            b[str(f.body)] = b.get(str(f.body), 0) + 1
        row["bodies"][c.id] = b
        row["violations"][c.id] = len(r["placement_violations"])
        row["first"][c.id] = [f.to_dict() for f in r["fires"][:detail]]
        if links:
            pre, rl = c.gate_links()
            for tag, g in (("#prefix", pre), ("#rlink", rl)):
                if g is None:
                    continue
                try:
                    ps = evaluate_gate(g, s, aset.params)
                    row["gate"][c.id + tag] = ps[0] if ps else None
                    row["gate_n"][c.id + tag] = len(ps)
                except Exception as e:
                    row["errors"][c.id + tag] = f"{type(e).__name__}: {e}"
    row.update(perception(s))
    return row


def perception(s: Stream) -> dict[str, Any]:
    """The PROTOCOL 1.6 perception band inputs: fraction of steps with a hostile in line
    of sight, fraction of finite observations, and the median life length in steps."""
    n = len(s)
    los = sum(1 for t in range(n) if s.hostile_in_los(t))
    fin = 0
    for t in range(n):
        m = s.me(t)
        vals = list(m.get("pos") or []) + [m.get("yaw_deg"), m.get("hp")]
        if all(isinstance(v, (int, float)) and v == v and abs(v) < 1e12 for v in vals):
            fin += 1
    lives = [b - a + 1 for a, b in s.lives()]
    return {"los_frac": round(los / n, 5) if n else 0.0, "finite_frac": round(fin / n, 5) if n else 0.0,
            "median_life_steps": statistics.median(lives) if lives else 0, "steps_run": n - 1}


# ================================================================== summaries over rows

def agent_share(rows: Iterable[Mapping[str, Any]], cause_ids: Iterable[str]) -> dict[str, Any]:
    """Agent-attributed firings over all firings, per cause and pooled."""
    ids = list(cause_ids)
    per = {}
    tot_a = tot = 0
    for cid in ids:
        a = sum(int(r.get("fires_agent", {}).get(cid, 0)) for r in rows)
        f = sum(int(r.get("fires", {}).get(cid, 0)) for r in rows)
        per[cid] = {"agent": a, "all": f, "share": (a / f) if f else None}
        tot_a += a
        tot += f
    return {"per_cause": per, "agent": tot_a, "all": tot, "share": (tot_a / tot) if tot else None}


def gate_rate(rows: Iterable[Mapping[str, Any]], gid: str) -> float | None:
    rows = list(rows)
    if not rows:
        return None
    return sum(1 for r in rows if r.get("gate", {}).get(gid) is not None) / len(rows)


def firings_of(rows: Iterable[Mapping[str, Any]], cid: str) -> int:
    return sum(int(r.get("fires", {}).get(cid, 0)) for r in rows)


def f_dicts(fires: list[Firing]) -> list[dict[str, Any]]:
    return [f.to_dict() for f in fires]
