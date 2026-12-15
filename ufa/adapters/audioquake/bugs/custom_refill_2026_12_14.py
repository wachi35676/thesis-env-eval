"""AudioQuake refill causes (refill-audioquake-2026-12-14, brief BRIEF-NEWCAUSES-2026-12-14.md, D164, D167(d), D169): seven NEW guarded
causes added to the frozen AQ8 set (tag bugs-audioquake-freeze1), the Python gate tracker that is their source of truth, the channel
simulation over all 31 causes and the channel oracle of the new ones.

The frozen module custom_2026_12_08 is imported UNCHANGED. Its 24 causes keep their ids, order, guard bits 0..23, channel slots 1..24,
predicates and registered gate and oracle types (AQ8, AQ8_PART, AQ8_CHAN), so a frozen cause scores exactly as before. The seven new
causes take guard bits 24..30 and channel slots 25..31 (the channel's slot field is 5 bits, slots 1..31, so 7 is the most that fit
without changing the frozen layout) and register their own types AQ8RF, AQ8RF_PART and AQ8RF_CHAN.

New step features (the QuakeC port is support block AQ8RF-FRAME of the refill spec):
  lat_h  sideways speed toward a hit target: the largest, over the step's hit targets, of |v x u| where v is the agent's horizontal
         velocity at the step end and u the unit horizontal vector from the agent to the target at the step end (-1 none)
  lat_k  the same over the step's kill victims (-1 none)
  hs0    the agent's horizontal speed at the previous step end
Thresholds (fixed from the game source and the coach's rule ladder before any run, never from a reach number):
  LAT  = 150 units/s: the side key gives cl_sidespeed 200 units/s (zquake cl_input.c 329, no +speed key), so a body that strafes
         past a target ahead moves sideways at about 200; the coach's engage rung moves only along the view (forward close_in, back,
         none), and with the view on the target that is radial, so its sideways speed is 200 sin(view error) and reaches 150 only with
         the view more than 48 degrees off the target.
  JUMP = 100 units/s vertical: a jump starts at 270 units/s (pmove.c jump) and stays above 100 for most of the air time; walking,
         stairs and the shotgun's knockback stay well under it.
Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from . import custom_2026_12_08 as F

SG, SSG = F.SG, F.SSG
LAT = 150.0
JUMP = 100.0
NEW_BASE_BIT = 24

# (id, kind, tier, python predicate, QuakeC predicate). Every one also needs no nail and no rocket in the 20 steps up to t (qnr, the
# frozen blind audit finding 7), as every frozen shotgun and super shotgun cause.
NEW: list[tuple[str, str, str, Any, str]] = [
    ("AQ8-RF-R01", "R", "simple", lambda f: f["held"] == SG and f["nH"] and f["lat_h"] >= LAT,
     "ufa_held == 1 && ufa_nh > 0 && ufa_rlh >= 150"),
    ("AQ8-RF-R02", "R", "simple", lambda f: f["held"] == SG and f["nK"] and f["lat_k"] >= LAT,
     "ufa_held == 1 && ufa_nk > 0 && ufa_rlk >= 150"),
    ("AQ8-RF-R03", "R", "complex", lambda f: f["held"] == SG and f["nH"] and f["lat_h"] >= LAT and f["hs0"] >= LAT,
     "ufa_held == 1 && ufa_nh > 0 && ufa_rlh >= 150 && ufa_shs0 >= 150"),
    ("AQ8-RF-R04", "R", "simple", lambda f: f["held"] == SG and f["nH"] and f["vz"] >= JUMP,
     "ufa_held == 1 && ufa_nh > 0 && ufa_vz >= 100"),
    ("AQ8-RF-R05", "R", "complex", lambda f: f["held"] == SG and f["nH"] and f["lat_h"] >= LAT and f["react"],
     "ufa_held == 1 && ufa_nh > 0 && ufa_rlh >= 150 && ufa_react"),
    ("AQ8-RF-R06", "R", "complex", lambda f: f["held"] == SG and f["nH"] and f["lat_h"] >= LAT and f["burst"],
     "ufa_held == 1 && ufa_nh > 0 && ufa_rlh >= 150 && ufa_burst"),
    ("AQ8-RF-RP01", "RP", "simple", lambda f: f["held"] == SSG and f["nH"] and f["lat_h"] >= LAT,
     "ufa_held == 2 && ufa_nh > 0 && ufa_rlh >= 150"),
]
QUIET_NEW = {cid: "qnr" for cid, *_r in NEW}


def _q(pred, q):
    return lambda f, _p=pred, _q=q: _p(f) and f[_q]


NEW_SPEC: list[tuple[str, str, str, Any]] = [(cid, kind, tier, _q(pred, QUIET_NEW[cid])) for cid, kind, tier, pred, _qc in NEW]
SPEC: list[tuple[str, str, str, Any]] = list(F.SPEC) + NEW_SPEC        # all 31 in guard bit order
CAUSES = [(cid, kind) for cid, kind, _t, _p in SPEC]
BIT = {cid: n for n, (cid, _k) in enumerate(CAUSES)}                    # guard bit; channel slot = bit + 1
NEW_IDS = [cid for cid, *_r in NEW]
KIND = dict(CAUSES)
assert [c for c, *_ in SPEC[:24]] == [c for c, *_ in F.SPEC] and all(BIT[c] == F.BIT[c] for c in F.BIT)
assert all(BIT[c] == NEW_BASE_BIT + i for i, c in enumerate(NEW_IDS)) and max(BIT.values()) + 1 <= 31


def qc_expr(cid: str) -> str:
    e = {c: q for c, _k, _t, _p, q in NEW}[cid]
    return f"{e} && ufa_qnr"


def _lat(pos, vel, q) -> float:
    ux, uy = q[0] - pos[0], q[1] - pos[1]
    d = math.hypot(ux, uy)
    if d <= 0.0:
        return -1.0
    return abs(vel[0] * uy - vel[1] * ux) / d


class Tracker(F.Tracker):
    """The frozen tracker with the three new step features; the predicates are those of ``spec`` (default: all 31)."""

    def __init__(self, spec=None) -> None:
        super().__init__(SPEC if spec is None else spec)

    def _feat(self, t, p, c, ev, acts) -> dict:
        f = super()._feat(t, p, c, ev, acts)
        pos, vel = c["pos"], c["vel"]
        lh = lk = -1.0
        for v in ev["hit"]:
            q = acts.get(int(v))
            if q is not None:
                lh = max(lh, _lat(pos, vel, q))
        for v in ev["kill"]:
            q = acts.get(int(v))
            if q is not None:
                lk = max(lk, _lat(pos, vel, q))
        f["lat_h"], f["lat_k"] = lh, lk
        f["hs0"] = math.hypot(p["vel"][0], p["vel"][1])
        return f


def gate_steps(observations: Sequence[Mapping[str, Any]], spec=None) -> dict:
    tr = Tracker(spec)
    out = {cid: [] for cid, *_ in tr.spec}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


# The two parts of the new RP gate measured standalone (Addendum M), as the frozen PARTS: the P prefix is the held picked weapon at the
# step, the R link the last event with its reflex term and any weapon. Analysis only.
PARTS: dict = {
    "AQ8-RF-RP01": (lambda f: f["held"] == SSG, lambda f: f["nH"] and f["lat_h"] >= LAT),
}


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    tr = Tracker()
    out = {(cid, part): [] for cid in PARTS for part in ("prefix", "link")}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f:
            continue
        for cid, (pre, lnk) in PARTS.items():
            q = QUIET_NEW.get(cid)
            if q and not f[q]:
                continue
            if pre(f):
                out[(cid, "prefix")].append(t)
            if lnk(f):
                out[(cid, "link")].append(t)
    return out


def channel_codes(observations: Sequence[Mapping[str, Any]], armed=None, spec=None) -> list:
    """Expected extra.ufa_chan at every step over all 31 causes (the QuakeC pops the frozen pending set first, lowest guard bit
    first, then the refill pending set, lowest bit first: one order, lowest guard bit first over all 31)."""
    sp = list(spec if spec is not None else SPEC)
    bit = {cid: n for n, (cid, *_r) in enumerate(sp)}
    arm = set(bit) if armed is None else set(armed)
    tr = Tracker(sp)
    pend: set = set()
    out: list = [None]
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            if cid in arm:
                pend.add(bit[cid])
        code = 0
        if pend:
            b = min(pend)
            pend.discard(b)
            code = b + 1
        out.append(code + 32 * (t % F.CHAN_STEP_MOD))
    return out[:len(observations)]


decode = F.decode


def oracle_steps(observations: Sequence[Mapping[str, Any]], spec=None) -> dict:
    sp = list(spec if spec is not None else SPEC)
    slot = {n + 1: cid for n, (cid, *_r) in enumerate(sp)}
    out = {cid: [] for cid, *_r in sp}
    for t, o in enumerate(observations):
        s, _m = decode((o.get("extra") or {}).get("ufa_chan"))
        if s:
            out.setdefault(slot.get(s, f"slot{s}"), []).append(t)
    return out


def mirror(observations: Sequence[Mapping[str, Any]], armed=None, spec=None) -> dict:
    exp = channel_codes(observations, armed, spec)
    sp = list(spec if spec is not None else SPEC)
    slot = {n + 1: cid for n, (cid, *_r) in enumerate(sp)}
    res = {"steps": 0, "align_bad": 0, "acts": 0, "off_gate": 0, "silent": 0, "missing": 0, "diffs": []}
    for t in range(1, len(observations)):
        rv = (observations[t].get("extra") or {}).get("ufa_chan")
        if rv is None:
            res["missing"] += 1
            continue
        res["steps"] += 1
        rs, rm = decode(rv)
        es, em = decode(exp[t])
        if rm != em:
            res["align_bad"] += 1
        if rs:
            res["acts"] += 1
        if rs != es:
            if rs:
                res["off_gate"] += 1
            if es:
                res["silent"] += 1
            if len(res["diffs"]) < 10:
                res["diffs"].append({"t": t, "recorded": slot.get(rs, rs), "expected": slot.get(es, es), "rec_step": rm, "exp_step": em})
    return res


def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_rf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps(obs)[cfg["id"]])

    def gate_rf_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps(obs)[(cfg["id"], cfg["part"])])

    def oracle_rf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="aq8rf_chan", detail={"id": cfg["id"], "slot": BIT[cfg["id"]] + 1})
                for t in oracle_steps(obs).get(cfg["id"], [])]

    register_gate("AQ8RF", gate_rf, replace=True)
    register_gate("AQ8RF_PART", gate_rf_part, replace=True)
    register_oracle("AQ8RF_CHAN", oracle_rf, replace=True)


_register()
