"""ET: Legacy refill gates and oracle (ETM-RF-*, 2026-12-14/15). Standard library only.

Gates read the canonical observation of the CLEAN hook only, reusing custom_20261207.ctx and row_passes UNCHANGED for the event and
its reflex terms; this file adds one reading, the VICTIM MEMORY, mirrored one for one by the C support block RF-TRACK of the refill
spec (make_armed_set_refill_20261214.py).

Victim memory (one episode = one stream, empty at its start). It is read and updated ONLY at steps t >= 1 where the agent is printed
alive (self.alive), in this order:
  1. read: for the step's MP40 hit (ctx "hit", target v not None) hprior = the number of remembered own hit steps on v with
     time(t) - time(u) <= W_S; for the step's MP40 kill (ctx "kill", target v not None) kprior likewise for the kill target;
  2. forget every remembered victim that the step's actor list prints with alive false (down, gibbed or in limbo);
  3. remember the step's hit (append time(t) to v's list);
  4. forget the kill target.
Row passes at t: the frozen row_passes of (ev, cond, pre []) at t, and hprior (HIT rows) or kprior (KILL rows) >= vchain.
Part "prefix" (RP rows): the same without cond (the P chain alone).
Oracle ETRF_BIT: custom_20261207.decode unchanged, the row's channel and bit.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.gates import register_gate
from ufa.bugs.stream import Stream

from ufa.adapters.et_legacy.bugs import custom_20261207 as C
from ufa.adapters.et_legacy.bugs.design_refill_20261214 import BY_ID_RF, W_S

_VC: dict[int, tuple[int, list, list]] = {}


def vctx(s: Stream) -> tuple[list, list]:
    """(hprior, kprior) per step: None where the step has no hit (kill) or the agent is not alive."""
    key = id(s)
    v = _VC.get(key)
    if v is not None and v[0] == len(s):
        return v[1], v[2]
    c = C.ctx(s)
    n = c["n"]; tm = c["tm"]; st = c["st"]
    hp = [None] * n; kp = [None] * n
    mem: dict = {}
    for t in range(1, n):
        if not s.alive(t):
            continue
        d = st[t]
        hv = d.get("hit") if "hit" in d else None
        kv = d.get("kill") if "kill" in d else None

        def prior(x):
            return sum(1 for u in mem.get(x, ()) if tm[t] - u <= W_S + 1e-9)
        if hv is not None:
            hp[t] = prior(hv)
        if kv is not None:
            kp[t] = prior(kv)
        for x in list(mem):
            a = s.actor(t, x)
            if a is not None and not a.get("alive"):
                del mem[x]
        if hv is not None:
            mem.setdefault(hv, []).append(tm[t])
        if kv is not None:
            mem.pop(kv, None)
    _VC.clear(); _VC[key] = (n, hp, kp)
    return hp, kp


def row_passes_rf(s: Stream, c: dict, hp: list, kp: list, row: dict, t: int, prefix: bool = False) -> bool:
    pr = hp[t] if row["ev"] == "HIT" else kp[t]
    if pr is None or pr < row["vchain"]:
        return False
    frow = {"ev": row["ev"], "pre": [], "cond": {} if prefix else dict(row["cond"])}
    return C.row_passes(s, c, frow, t)


def gate_etrf(s: Stream, P, cfg: dict) -> list[int]:
    """cfg: id, optional part "prefix" (an RP row's P chain alone, without its reflex terms)."""
    row = BY_ID_RF[cfg["id"]]
    c = C.ctx(s); hp, kp = vctx(s)
    pre = cfg.get("part") == "prefix"
    return [t for t in range(1, len(s)) if row_passes_rf(s, c, hp, kp, row, t, pre)]


def oracle_etrf(s: Stream, P, cfg: dict) -> list[Firing]:
    row = BY_ID_RF[cfg["id"]]
    out = []
    for t in range(1, len(s)):
        v = C.decode(s, t, row["ch"])
        if v and (v >> row["bit"]) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="counter_bit", detail={"ch": row["ch"], "bit": row["bit"], "delta": v}))
    return out


register_gate("ETRF_GATE", gate_etrf)
register_oracle("ETRF_BIT", oracle_etrf)
