"""ChaosEsque Anthology refill set CE8-RF (refill engineer, 2026-12-15): the Python gate tracker, the per cause gates and the channel
oracle of the NEW causes added by refill (BRIEF-NEWCAUSES-2026-12-14, D164, D167(d), D169). Design:
bugs-work/rf/DESIGN-CE8-RF-2026-12-14.md. Form of the Rexuiz and Xonotic refill modules custom_refill_2026_12_14 (same engine family).

The frozen module custom_2026_12_08 (set CE8, tag bugs-chaosesque_anthology-freeze1) is imported UNCHANGED and is the source of every
feature but two. ``RFTracker`` runs the frozen ``Tracker`` step for step and adds:
  fr0   the agent's kill counter (obs extra.frags, the game's totalfrags, which the frozen evaluator reads in its slot 36) at the step
        BEFORE (the previous observation; the QuakeC reads the frozen evaluator's slot 14, "frags of the step before", which the
        frozen POST block writes only after the cause blocks ran). A counter as of the step before, so a gate on it needs a kill
        credit EARLIER than the gated event (the counter of the step itself already counts a kill made on it). The counter can
        fall (a suicide costs a frag in this game), so fr0 >= n needs at least n earlier credits;
  lk0   the kills of this life BEFORE this step: the frozen lifekills (steps of this life on which the kill counter rose, this step
        included) minus Kany (the counter rose on this step). QuakeC: CE8A(53) - CE8A(38).
No new threshold: the counts 1 and 2 are the smallest that make one or two earlier credits; every other number is a frozen constant
(RUN_HS2 250, AIR_VZ 30, HIT_RANGE 400, TARGET_MOVE 30, REACT_W 7, BURST_W 11).

ONE definition of every refill gate. The QuakeC in the refill patched progs (one cause block per id in qcsrc/server/g_world.qc,
written by bugs-work/rf/make_rf.py, after the frozen cause anchor, inside the frozen evaluator's step) is a term for term port of
``SPEC`` below over the frozen evaluator's buffer slots; it ORs the refill bits into the frozen step code word ce8_c2 (bits 24..47).
No new global, field, function, string or numeric literal (the shipped progs use 65530 of 65535 globals; the frozen patched build
65534). The bit of a cause is fixed by its id, as in the frozen set: bit n - 1 for the id ending in the two digit number n; the
refill ids use the numbers 32..48 (the frozen ids 01..31). The channel, its print format and its decode are the frozen ones.
Gate of a cause = the steps t at which its predicate holds; oracle = the steps whose decoded code holds its bit. Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from . import custom_2026_12_08 as XC

LAT = XC.RUN_HS2                # 250 units/s (frozen constant)
AIR_VZ = XC.AIR_VZ              # 30 (frozen constant)
HIT_RANGE = XC.HIT_RANGE        # 400 (frozen constant)
TARGET_MOVE = XC.TARGET_MOVE    # 30 (frozen constant)


# ---- the P prefixes (each is also a P cause)
def HL1(f) -> bool:
    """a hit with a kill credit EARLIER in this life (the kills of this life before this step at 1 or more)"""
    return bool(f["H"]) and f["lk0"] >= 1


def KL2(f) -> bool:
    """a direct kill with a kill credit EARLIER in this life (the second or later kill credit of one life)"""
    return bool(f["K"]) and f["lk0"] >= 1


def HML1(f) -> bool:
    """a hit with a magazine refilled by a reload of this life held (frozen magR) and a kill credit earlier in this life"""
    return bool(f["H"]) and bool(f["magR"]) and f["lk0"] >= 1


def FR1H(f) -> bool:
    """a hit with the kill counter of the match at 1 or more at the step before (an earlier kill credit)"""
    return bool(f["H"]) and f["fr0"] >= 1


def FR2H(f) -> bool:
    """a hit with the kill counter of the match at 2 or more at the step before (two earlier kill credits)"""
    return bool(f["H"]) and f["fr0"] >= 2


def FR1K(f) -> bool:
    """a direct kill with the kill counter of the match at 1 or more at the step before (an earlier kill credit)"""
    return bool(f["K"]) and f["fr0"] >= 1


def hs(f) -> bool:
    return f["hs"] >= LAT


def vz(f) -> bool:
    return f["vz"] >= AIR_VZ


def far(f) -> bool:
    return f["hdmin"] >= HIT_RANGE


def vm(f) -> bool:
    return f["vmove"] >= TARGET_MOVE


# (id, tier, prefix, reflex terms) for RP and (id, tier, predicate) for P. Bit = number in the id - 1 (frozen rule). Tier by the
# frozen label rule (make_spec8.label): P complex with 3 or more chain steps, RP complex with a P prefix of 2 or more steps.
_RP = [
    ("CE8-RF-RP32", "S", HL1, lambda f: f["burst"] and hs(f) and far(f)),
    ("CE8-RF-RP33", "S", HL1, lambda f: f["burst"] and hs(f) and f["react"]),
    ("CE8-RF-RP34", "S", HL1, lambda f: hs(f) and vz(f) and f["react"]),
    ("CE8-RF-RP35", "S", HL1, lambda f: f["react"] and vz(f)),
    ("CE8-RF-RP36", "C", HML1, lambda f: hs(f) and f["react"]),
    ("CE8-RF-RP37", "C", HML1, lambda f: hs(f) and vz(f)),
    ("CE8-RF-RP38", "C", HML1, lambda f: vz(f) and far(f)),
    ("CE8-RF-RP39", "C", HML1, lambda f: hs(f) and far(f)),
    ("CE8-RF-RP40", "S", KL2, lambda f: hs(f) and f["react"]),
    ("CE8-RF-RP41", "S", FR1H, lambda f: f["burst"] and hs(f) and f["react"]),
    ("CE8-RF-RP42", "S", FR1K, lambda f: hs(f) and vm(f)),
]
_P = [
    ("CE8-RF-P43", "C", FR2H),
    ("CE8-RF-P44", "S", KL2),
    ("CE8-RF-P45", "S", FR1K),
    ("CE8-RF-P46", "C", HML1),
    ("CE8-RF-P47", "S", FR1H),
    ("CE8-RF-P48", "S", HL1),
]


def _whole(pre, lnk):
    return lambda f: bool(pre(f) and lnk(f))


def _ev(base):
    return "K" if base in (KL2, FR1K) else "H"


SPEC: list[tuple[str, str, str, Any]] = (
    [(c, "RP", t, _whole(pre, lnk)) for c, t, pre, lnk in _RP] + [(c, "P", t, pre) for c, t, pre in _P])
CAUSES: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC]
TIER = {c: t for c, _k, t, _p in SPEC}
KIND = dict(CAUSES)


def _bitno(cid: str) -> int:
    return int(cid[-2:]) - 1


BIT = {cid: _bitno(cid) for cid, _k in CAUSES}
assert len(set(BIT.values())) == len(BIT) and min(BIT.values()) == 31 and max(BIT.values()) == 47
assert not set(BIT.values()) & set(XC.BIT.values())

# The two parts of every RP gate, measured standalone (Addendum M), as the frozen PARTS: the P prefix is the gate without its reflex
# terms; the R link is the last event with its reflex terms and without the prefix terms. The spec's chain uses the prefix and the WHOLE
# gate as its two links (the frozen house style), so the evaluated R link equals the whole gate; "link" is analysis only.
PARTS: dict = {c: (pre, (lambda e, l: (lambda f: bool(f[e]) and bool(l(f))))(_ev(pre), lnk)) for c, _t, pre, lnk in _RP}


class RFTracker:
    """The frozen Tracker, unchanged, plus fr0 and lk0. ``step(obs)`` returns the set of REFILL cause ids whose predicate holds at step t
    (the frozen ids are not returned). ``feat`` = the frozen features of the step plus the two (empty when the frozen tracker did not
    evaluate the step: reset step, or the agent dead)."""

    def __init__(self) -> None:
        self.tr = XC.Tracker()
        self.feat: dict = {}
        self.fr_prev = 0.0        # extra.frags of the previous observation (QuakeC: frozen slot 14)

    def step(self, obs: Mapping[str, Any]) -> set:
        self.tr.step(obs)
        x = obs.get("extra") or {}
        fr_prev, self.fr_prev = self.fr_prev, XC._num(x.get("frags"))
        f = self.tr.feat
        self.feat = {}
        if not f:
            return set()
        f = dict(f)
        f["fr0"] = fr_prev
        f["lk0"] = f["lifekills"] - (1 if f["Kany"] else 0)
        self.feat = f
        return rf_eval(f)


def rf_eval(f) -> set:
    return {cid for cid, _k, _t, pred in SPEC if pred(f)}


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    tr = RFTracker()
    out = {cid: [] for cid, _k in CAUSES}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


def feature_trace(observations: Sequence[Mapping[str, Any]]) -> list:
    tr = RFTracker()
    out = []
    for o in observations:
        tr.step(o)
        out.append(dict(tr.feat))
    return out


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    tr = RFTracker()
    out = {(cid, part): [] for cid in PARTS for part in ("prefix", "link")}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f:
            continue
        for cid, (pre, lnk) in PARTS.items():
            if pre(f):
                out[(cid, "prefix")].append(t)
            if lnk(f):
                out[(cid, "link")].append(t)
    return out


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {cid: [] for cid, _k in CAUSES}
    for t, o in enumerate(observations):
        c = XC.decode(o)                 # the frozen channel decode (raises when listed actors disagree)
        if not c:
            continue
        for cid, _k in CAUSES:
            if c >> BIT[cid] & 1:
                out[cid].append(t)
    return out


# ---------------------------------------------------------------- ufa.bugs registration (gate CE8RF, CE8RF_PART, oracle CE8RF_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_rf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def oracle_rf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="ce8rf_bit", detail={"id": cfg["id"], "bit": BIT[cfg["id"]]})
                for t in oracle_steps(obs)[cfg["id"]]]

    def gate_rf_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    register_gate("CE8RF", gate_rf, replace=True)
    register_gate("CE8RF_PART", gate_rf_part, replace=True)
    register_oracle("CE8RF_BIT", oracle_rf, replace=True)


_register()
