"""Nazi Zombies: Portable, REFILL round of 2026-12-14 (brief BRIEF-NEWCAUSES-2026-12-14.md, D164, D167(d), D169), set NZRF.

Written BEFORE any build or game run of the refill causes. The frozen set NZE (custom_2026_12_08.py, spec armed_set_2026-12-08.json,
tag bugs-nazi_zombies_portable-freeze4) is not edited; this module only ADDS a gate and oracle type "NZRF".

NZRF is the frozen NZE step evaluator with seven more atoms. Every one is computed from quantities the frozen evaluator already computes
at the evaluating call of step t (the globals of ufa_nze_begin, the counters it keeps) or from three short history fields the refill
support block NZRF-HIST keeps on the agent (whether each of the last two evaluated steps was a running step). Nothing else changes:
the channel (the 12 bit code in the fraction of the display score), the read back (code_at), the firing rule (bit set at t+1 AND the
predicate at t) and the decoding are the frozen ones. Bits are shared only between predicates that cannot hold on the same step.

New atoms (QuakeC in the refill spec, mirrored here):
  off     every landing outside the three frozen distance bands: at least one landing, and NOT (all near), NOT (all mid), NOT (all far)
          (QC: ufa_gnl >= 1 && !ufa_gbn && !ufa_gbm && !ufa_gbf). Mutually exclusive with near, mid and far.
  rev0    no self revive since the evaluator's counters were last reset (QC: self.ufa_rev == 0). Exclusive with rev1.
  prun    the previous step (t-1) was evaluated and was a running step (own horizontal displacement over it at least 24 units)
  pstill  the previous step was evaluated and was NOT a running step. Exclusive with prun.
  prun2   prun, and the step before it (t-2) was evaluated and was a running step too
  wounded own health at t below 100 (QC: self.health < 100)
  unhurt  own health at t 100 or more (QC: self.health >= 100). Exclusive with wounded.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream

from . import custom_2026_12_08 as C

NEW_ATOMS = ("off", "rev0", "prun", "pstill", "prun2", "wounded", "unhurt")


def features(s: Stream) -> list:
    """The frozen features per step plus the refill history: e["p1"] / e["p2"] = run flags of the evaluated steps t-1 / t-2 when they
    were evaluated and consecutive, else None. A step the frozen evaluator does not evaluate (None) clears the history."""
    c = getattr(s, "_nzrf_f", None)
    if c is not None:
        return c
    fs = C.features(s)
    out = []
    h1 = h2 = None              # (t, run) of the last two evaluated steps, consecutive only
    for f in fs:
        if f is None:
            out.append(None)
            h1 = h2 = None
            continue
        e = dict(f)
        t = f["t"]
        e["p1"] = h1[1] if (h1 is not None and h1[0] == t - 1) else None
        e["p2"] = h2[1] if (e["p1"] is not None and h2 is not None and h2[0] == t - 2) else None
        run = bool(f["mv"] >= C.RUN2)
        h2, h1 = h1, (t, run)
        out.append(e)
    s._nzrf_f = out
    return out


def atom(e: dict, a: str) -> bool:
    if a == "off":
        return bool(e["lands"]) and not C._band(e, "near") and not C._band(e, "mid") and not C._band(e, "far")
    if a == "rev0":
        return e["rev"] == 0
    if a == "prun":
        return e["p1"] is True
    if a == "pstill":
        return e["p1"] is False
    if a == "prun2":
        return e["p1"] is True and e["p2"] is True
    if a == "wounded":
        return e["b"]["hp"] < C.F32(100.0)
    if a == "unhurt":
        return e["b"]["hp"] >= C.F32(100.0)
    return C.atom(e, a)


def passes(e: dict | None, atoms: list) -> bool:
    return e is not None and e["g_ok"] and all(atom(e, a) for a in atoms)


def gate_nzrf(s: Stream, P, cfg: dict) -> list[int]:
    fs = features(s)
    return [t for t in range(1, len(s)) if passes(fs[t], cfg["atoms"])]


def oracle_nzrf(s: Stream, P, cfg: dict) -> list:
    fs = features(s)
    bit = 1 << int(cfg["bit"])
    out = []
    for t in range(1, len(s) - 1):
        if passes(fs[t], cfg["atoms"]):
            k = C.code_at(s, t + 1)
            if k is not None and k & bit:
                out.append(Firing(step=t + 1, time=s.time(t + 1), body=AGENT, check=f"score_fraction_bit_{cfg['bit']}",
                                  detail={"gate_step": t, "code": k}))
    return out


register_gate("NZRF", gate_nzrf, replace=True)
register_oracle("NZRF", oracle_nzrf, replace=True)
