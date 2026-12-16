"""World of Padman refill set W9-RF (refill by adding, D164, D167(d), D169; brief BRIEF-NEWCAUSES-2026-12-14.md): eighteen NEW causes
(8 R, 10 RP) on top of the frozen W9 set (tag bugs-world_of_padman-freeze3, 65c2c8f2f). The frozen module custom_2026_12_09 is
imported and used unchanged; its gates (W9, W9_PART), its oracle (W9_BIT), its 40 causes and their bits 0..39 of the "#w9" word are
untouched. This module adds:

  - one tracker subclass, ``RFTracker``, that runs the frozen ``Tracker._eval`` first (so every frozen feature and every frozen state
    update is exactly as before) and then computes the refill features from the same inputs, in the same step;
  - eighteen causes W9-RF-R01..R08 and W9-RF-RP01..RP10 on bits 0..17 of a SECOND code word, printed by the hook as the name suffix
    "#wr" plus 5 hex digits, placed BEFORE the frozen "#w9" suffix (so "#w9..." stays last on every name and the frozen decoder and the
    frozen evaluator's regex read the frozen bits exactly as before);
  - gates W9RF (whole predicate) and W9RF_PART (the RP P prefix; the R link for analysis), oracle W9RF_BIT (the step's refill word,
    decoded from the actor names, holds the cause's bit).

The C evaluator in the refill patched module (guarded blocks W9RF-* in code/game/thesis_ctl.c, written by
bugs-work/w9rf/make_rf.py) is a line by line port of ``RFTracker._rf`` below, appended to the frozen C port; no frozen C line is
edited.

FEATURES (all on the values the state line prints, read back as the frozen tracker reads them). An evaluated step t is the frozen one
(agent alive at t-1 and t, no own death in the step). pos0 = own position at t-1; vel0, vel = own velocity at t-1 and t; the hit
target / kill victim position q is its printed position at t-1 (the frozen dh and dk use the same points). dx, dy = q - pos0
(horizontal), d2 = dx*dx + dy*dy. For a velocity v: cr = v.x*dy - v.y*dx (motion across the line), dot = v.x*dx + v.y*dy (motion
along it, toward the target when positive).
  lat(V)  = d2 > 0 and cr*cr >= V*V*d2 for BOTH vel0 and vel         (own lateral motion at V units/s or more, a strafe)
  clo(V)  = d2 > 0 and dot > 0 and dot*dot >= V*V*d2 for BOTH         (own motion toward the target at V units/s or more)
  up      = not on the ground at t, and own vertical velocity > 50 at t-1 and at t (rising: a jump)
  prior   = the kill victim carries at least one earlier own Nipper hit of its current life, within 40 steps (5.3 s) before t
Victim memory (prior): per bot client number a count and the step of the last own Nipper hit. Cleared at an episode start, on a step
that is not evaluated, and at the first step of a new own life. On every evaluated step, BEFORE the predicates, a bot not printed
alive at t-1 is forgotten; AFTER the predicates: the step's Nipper hit target (Hn) gets count + 1 (count restarts at 0 when its last
hit is more than 40 steps old), the step's kill victim (any kill) is forgotten, and a bot not printed alive at t is forgotten.
Frozen features reused: Hn, Kn (Nipper hit / kill, the step's last), dh, dk, vmh, vmk, hs, air, react, burstn.

Standard library only. Reads authoritative telemetry only (the same observation fields the frozen tracker reads).
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from ufa.adapters.world_of_padman.bugs import custom_2026_12_09 as B   # the frozen module, unchanged

MEM_W = 40        # steps (5.3 s) an own hit on a bot is remembered
UP_VZ = 50.0      # rising: vertical velocity above 50 at both ends of the step
NEVER = B.NEVER


def _lat(v: float, dx: float, dy: float, d2: float, vel0, vel) -> bool:
    if not d2 > 0.0:
        return False
    for u in (vel0, vel):
        cr = u[0] * dy - u[1] * dx
        if not cr * cr >= v * v * d2:
            return False
    return True


def _clo(v: float, dx: float, dy: float, d2: float, vel0, vel) -> bool:
    if not d2 > 0.0:
        return False
    for u in (vel0, vel):
        dot = u[0] * dx + u[1] * dy
        if not (dot > 0.0 and dot * dot >= v * v * d2):
            return False
    return True


# (id, kind, tier, predicate over the refill feature dict r). Bits 0.. of the "#wr" word in this order (fixed by this list).
SPEC_RF: list[tuple[str, str, str, Any]] = [
    ("W9-RF-R01", "R", "C", lambda r: r["Hn"] and r["hclo100"] and r["react"]),
    ("W9-RF-R02", "R", "C", lambda r: r["Hn"] and r["hlat250"] and r["react"]),
    ("W9-RF-R03", "R", "C", lambda r: r["Hn"] and r["hlat250"] and r["burstn"]),
    ("W9-RF-R04", "R", "C", lambda r: r["Hn"] and r["hclo150"] and r["burstn"]),
    ("W9-RF-R05", "R", "C", lambda r: r["Hn"] and r["up"] and r["hlat150"]),
    ("W9-RF-R06", "R", "C", lambda r: r["Hn"] and r["hlat250"] and r["air"]),
    ("W9-RF-R07", "R", "C", lambda r: r["Kn"] and (r["klat150"] or r["kclo150"])),
    ("W9-RF-R08", "R", "C", lambda r: r["Hn"] and r["hclo100"] and r["vmh"] >= 30.0 and r["react"]),
    ("W9-RF-RP01", "RP", "C", lambda r: r["PK"] and r["klat200"] and r["dk"] >= 300.0),
    ("W9-RF-RP02", "RP", "C", lambda r: r["PK"] and r["kclo100"] and r["dk"] >= 300.0),
    ("W9-RF-RP03", "RP", "C", lambda r: r["PK"] and r["air"] and r["dk"] >= 300.0),
    ("W9-RF-RP04", "RP", "C", lambda r: r["PK"] and r["klat100"] and r["react"]),
    ("W9-RF-RP05", "RP", "C", lambda r: r["PK"] and r["kclo100"] and r["react"]),
    ("W9-RF-RP06", "RP", "C", lambda r: r["PK"] and r["klat100"] and r["vmk"] >= 30.0),
    ("W9-RF-RP07", "RP", "C", lambda r: r["PK"] and r["air"] and r["klat100"]),
    ("W9-RF-RP08", "RP", "C", lambda r: r["PK"] and r["air"] and r["kclo100"]),
    ("W9-RF-RP09", "RP", "C", lambda r: r["PK"] and r["hs"] >= 250.0 and r["react"]),
    ("W9-RF-RP10", "RP", "C", lambda r: r["PK"] and r["klat150"] and r["hs"] >= 250.0),
]
CAUSES_RF: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC_RF]
BIT_RF = {c: n for n, (c, _k) in enumerate(CAUSES_RF)}
KIND_RF = dict(CAUSES_RF)
assert len(SPEC_RF) <= 20, "the #wr word carries 5 hex digits (20 bits)"
assert not set(BIT_RF) & set(B.BIT)

# The two parts of every RP gate (Addendum M). The P prefix is the predicate without its reflex terms: PK, an own Nipper kill of a
# bot that carries an earlier own Nipper hit of its current life (hit, then kill). The spec's chain gives the WHOLE gate as its last
# link (the frozen W9 RP form), so the R link of the chain equals the whole gate; "link" below is the R link measured without the
# prefix (any own Nipper kill with the same reflex terms), analysis only.
PARTS_RF: dict = {
    "W9-RF-RP01": (lambda r: r["PK"], lambda r: r["Kn"] and r["klat200"] and r["dk"] >= 300.0),
    "W9-RF-RP02": (lambda r: r["PK"], lambda r: r["Kn"] and r["kclo100"] and r["dk"] >= 300.0),
    "W9-RF-RP03": (lambda r: r["PK"], lambda r: r["Kn"] and r["air"] and r["dk"] >= 300.0),
    "W9-RF-RP04": (lambda r: r["PK"], lambda r: r["Kn"] and r["klat100"] and r["react"]),
    "W9-RF-RP05": (lambda r: r["PK"], lambda r: r["Kn"] and r["kclo100"] and r["react"]),
    "W9-RF-RP06": (lambda r: r["PK"], lambda r: r["Kn"] and r["klat100"] and r["vmk"] >= 30.0),
    "W9-RF-RP07": (lambda r: r["PK"], lambda r: r["Kn"] and r["air"] and r["klat100"]),
    "W9-RF-RP08": (lambda r: r["PK"], lambda r: r["Kn"] and r["air"] and r["kclo100"]),
    "W9-RF-RP09": (lambda r: r["PK"], lambda r: r["Kn"] and r["hs"] >= 250.0 and r["react"]),
    "W9-RF-RP10": (lambda r: r["PK"], lambda r: r["Kn"] and r["klat150"] and r["hs"] >= 250.0),
}
assert set(PARTS_RF) == {c for c, k in CAUSES_RF if k == "RP"}


class RFTracker(B.Tracker):
    """The frozen tracker plus the refill features. ``self.rf`` holds the refill feature dict of the last step ({} when the step is
    not evaluated)."""

    def __init__(self) -> None:
        super().__init__()
        self.mem: dict = {}            # bot client number -> (count, step of the last own Nipper hit)
        self.rf: dict = {}

    def _eval(self, t, p, c, bots, ev) -> set:
        # bots1 / bots2 still hold t-1 and t-2 here (step() rolls them after _eval), as in the frozen _eval
        out = super()._eval(t, p, c, bots, ev)
        self._rf(t, p, c, bots, ev)
        return out

    def _rf(self, t, p, c, bots, ev) -> None:
        f = self.feat
        if not f:                      # not evaluated (frozen _eval set feat = {})
            self.mem = {}
            self.rf = {}
            return
        if f["L"] == t:                # first step of a new own life
            self.mem = {}
        _A0, pos0, vel0 = p[0], p[1], p[2]
        vel = c[2]
        for i in sorted(self.mem):     # a bot not printed alive at t-1 is forgotten
            q = self.bots1.get(i)
            if q is None or not q[1]:
                del self.mem[i]
        r = {"Hn": f["Hn"], "Kn": f["Kn"], "dh": f["dh"], "dk": f["dk"], "vmh": f["vmh"], "vmk": f["vmk"], "hs": f["hs"],
             "air": f["air"], "react": f["react"], "burstn": f["burstn"], "t": t, "L": f["L"]}
        r["up"] = bool(f["air"] and vel0[2] > UP_VZ and vel[2] > UP_VZ)
        for k in ("hlat150", "hlat250", "hclo100", "hclo150", "klat100", "klat150", "klat200", "kclo100", "kclo150"):
            r[k] = False
        r["PK"] = False
        if f["Hn"]:                    # frozen Hn: the step's last hit, by the Nipper, on a bot printed alive at t-1
            q = self.bots1[ev["htgt"]][0]
            dx, dy = q[0] - pos0[0], q[1] - pos0[1]
            d2 = dx * dx + dy * dy
            r["hlat150"] = _lat(150.0, dx, dy, d2, vel0, vel)
            r["hlat250"] = _lat(250.0, dx, dy, d2, vel0, vel)
            r["hclo100"] = _clo(100.0, dx, dy, d2, vel0, vel)
            r["hclo150"] = _clo(150.0, dx, dy, d2, vel0, vel)
        if f["Kn"]:                    # frozen Kn: the step's last kill, by the Nipper
            q = self.bots1.get(ev["kvic"])
            if q is not None:
                dx, dy = q[0][0] - pos0[0], q[0][1] - pos0[1]
                d2 = dx * dx + dy * dy
                r["klat100"] = _lat(100.0, dx, dy, d2, vel0, vel)
                r["klat150"] = _lat(150.0, dx, dy, d2, vel0, vel)
                r["klat200"] = _lat(200.0, dx, dy, d2, vel0, vel)
                r["kclo100"] = _clo(100.0, dx, dy, d2, vel0, vel)
                r["kclo150"] = _clo(150.0, dx, dy, d2, vel0, vel)
            m = self.mem.get(ev["kvic"])
            r["PK"] = bool(m is not None and m[0] >= 1 and m[1] >= t - MEM_W)
        self.rf = r
        # state updates after the predicates (the C order is the same)
        if f["Hn"]:
            m = self.mem.get(ev["htgt"])
            n = m[0] if (m is not None and m[1] >= t - MEM_W) else 0
            self.mem[ev["htgt"]] = (n + 1, t)
        if ev["kills"] > 0 and ev["kvic"] in self.mem:
            del self.mem[ev["kvic"]]
        for i in sorted(self.mem):     # a bot not printed alive at t is forgotten
            q = bots.get(i)
            if q is None or not q[1]:
                del self.mem[i]


def _steps(observations: Sequence[Mapping[str, Any]], fn) -> None:
    tr = RFTracker()
    for t, o in enumerate(observations):
        tr.step(o)
        if t >= 1 and tr.rf:
            fn(t, tr.rf)


def gate_steps_rf(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{refill cause id: [steps where its predicate holds]} for one episode's observations (index = control step)."""
    out = {cid: [] for cid, _k in CAUSES_RF}

    def fn(t, r):
        for cid, _k, _t, pred in SPEC_RF:
            if pred(r):
                out[cid].append(t)
    _steps(observations, fn)
    return out


def part_steps_rf(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{(refill RP id, "prefix"|"link"): [steps]} for one episode."""
    out = {(cid, part): [] for cid in PARTS_RF for part in ("prefix", "link")}

    def fn(t, r):
        for cid, (pre, lnk) in PARTS_RF.items():
            if pre(r):
                out[(cid, "prefix")].append(t)
            if lnk(r):
                out[(cid, "link")].append(t)
    _steps(observations, fn)
    return out


def features_rf(observations: Sequence[Mapping[str, Any]]) -> list:
    """per step refill feature dicts (analysis only)"""
    tr = RFTracker()
    out = []
    for o in observations:
        tr.step(o)
        out.append(dict(tr.rf))
    return out


# ---------------------------------------------------------------- the refill channel ("#wr" + 5 hex, before the frozen "#w9" suffix)
SUFFIX_RF = "#wr"
_RF = re.compile(r"#wr([0-9a-f]{5})(#w9[0-9a-f]{12})?$")


def decode_rf(obs: Mapping[str, Any]) -> int | None:
    """The step's refill word from the actor names: 0 when no listed actor carries "#wr", None when no actor is listed. Raises when
    two listed actors disagree or a name carries "#wr" in another form (a channel fault, never silent)."""
    acts = obs.get("actors") or []
    if not acts:
        return None
    codes = set()
    for a in acts:
        n = str(a.get("name") or "")
        m = _RF.search(n)
        if m:
            codes.add(int(m.group(1), 16))
        elif "#wr" in n:
            raise ValueError(f"malformed refill suffix in {n!r}")
        else:
            codes.add(0)
    if len(codes) != 1:
        raise ValueError(f"actors disagree on the refill code: {sorted(codes)}")
    return codes.pop()


def oracle_steps_rf(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {cid: [] for cid, _k in CAUSES_RF}
    for t, o in enumerate(observations):
        c = decode_rf(o)
        if not c:
            continue
        for cid, _k in CAUSES_RF:
            if c >> BIT_RF[cid] & 1:
                out[cid].append(t)
    return out


# ---------------------------------------------------------------- ufa.bugs registration (gate W9RF, W9RF_PART, oracle W9RF_BIT)
def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_rf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(gate_steps_rf(obs)[cfg["id"]])

    def gate_rf_part(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return sorted(part_steps_rf(obs)[(cfg["id"], cfg["part"])])

    def oracle_rf(s, P, cfg):
        obs = [s.obs(t) for t in range(len(s))]
        return [Firing(step=t, time=s.time(t), body=AGENT, check="w9rf_bit", detail={"id": cfg["id"], "bit": BIT_RF[cfg["id"]]})
                for t in oracle_steps_rf(obs)[cfg["id"]]]

    register_gate("W9RF", gate_rf, replace=True)
    register_gate("W9RF_PART", gate_rf_part, replace=True)
    register_oracle("W9RF_BIT", oracle_rf, replace=True)


_register()
