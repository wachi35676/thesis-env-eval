"""Cube 2 Sauerbraten refill set SB-RF (refill by adding, D164, D167(d), D169; brief BRIEF-NEWCAUSES-2026-12-14.md), 2026-12-15:
the Python half of 17 NEW causes added to the frozen SB10 set (tag bugs-cube_2_sauerbraten-freeze1). The frozen plugin
custom_2026_12_10.py is imported read only and never changed; the frozen 51 causes keep their gates (SB10, SB10_PART), oracle
(SB10_CHAN), channel numbers 1 to 51 and C blocks byte for byte.

What is new (one definition, ported line by line to the C support blocks SBRF-* of the refill hook, bugs-work/rf/sbrf_eval.cpp.txt):

  1. VICTIM MEMORY of the agent's own pistol hits, per bot client number cn (0..255): n[cn] own pistol hit steps in a row with no gap
     of more than RF_W = 40 control steps (5.3 s) between two of them, last[cn] the step of the latest. Updated only on EVALUATED steps
     (the frozen rule: agent alive at both ends, no death or respawn in the step), AFTER the predicates of the step: (a) every distinct
     bot hit by an own pistol hit this step: if last is unset or t - last > RF_W, n = 0; then n += 1 and last = t; (b) every bot killed
     by an own kill this step (any gun) is forgotten; (c) every bot the step's actor list prints not alive is forgotten. The memory is
     empty at the episode start and at every new life of the agent (the frozen _life rule). So n counts own hits on the victim's
     CURRENT life, strictly before the step that reads it.
  2. Per evaluated step, the agent's own PISTOL KILLS that the quad did not assist (the kill record's quad flag false and no quad hit of
     the agent in the step, frozen feature hq = 0), on a victim printed in the step's actor list: for each, nprior = n[victim] if
     last[victim] is set and t - last <= RF_W, else 0; d2 = dx*dx + dy*dy with dx = victim x - eye x, dy = victim y - eye y (sauer
     coordinates, horizontal); dot = vx*dx + vys*dy (own velocity toward the victim, times |d|); cr = vx*dy - vys*dx (own velocity
     across the eye to victim line, times |d|). vys is the agent's sauer y velocity: the adapter prints self.vel y negated
     (adapter.py 223), so vys = -obs vel y, exactly the value the hook's sb_fill holds (sb_q4(p->vel.y)); the frozen tracker only ever
     squared it.
  3. The helper k(f, nh, fw2, pp2, dm2): some such kill with nprior >= nh, d2 >= dm2, (fw2 == 0 or (dot > 0 and dot*dot >= fw2*d2))
     and (pp2 == 0 or cr*cr >= pp2*d2). No division and no square root; the same double operations in the same order in C.

Every new gate is the first step in a life at which its predicate holds (the frozen latch). Channel numbers 52 to 68 (SB_N is 96 in
the frozen evaluator), printed in the same "sb" list by the frozen sb_print through the frozen sb_cause. Gates SBRF (whole gate) and
SBRF_PART (an RP's prefix: every evaluated step with a qualifying own pistol kill, nprior >= the RP's nh, no other term, no latch);
oracle SBRF_CHAN (the recorded channel names the cause's number). Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ufa.adapters.cube_2_sauerbraten.bugs import custom_2026_12_10 as C

PI = C.PI
RF_W = 40                       # victim memory window, control steps (5.3 s)
N0 = 52                         # first channel number of the refill causes (the frozen set uses 1..51)


def obs_in_rf(obs: Mapping[str, Any]) -> dict:
    """The frozen input record plus vys = the agent's sauer y velocity (= -obs vel y, exact)."""
    r = C.obs_in(obs)
    r["vys"] = -r["vy"]
    return r


def k(f: Mapping[str, Any], nh: int, fw2: float, pp2: float, dm2: float) -> bool:
    for np_, d2, dot, cr in f["rfk"]:
        if np_ < nh or d2 < dm2:
            continue
        if fw2 > 0.0 and not (dot > 0.0 and dot * dot >= fw2 * d2):
            continue
        if pp2 > 0.0 and not (cr * cr >= pp2 * d2):
            continue
        return True
    return False


class TrackerRF(C.Tracker):
    """The frozen Tracker plus the victim memory and the per step pistol kill records (rfk). ``spec`` defaults to the 17 refill
    causes only: a cause's latch is its own, so the frozen causes' first passes are those of the frozen Tracker."""

    def __init__(self, spec=None) -> None:
        super().__init__(spec if spec is not None else SPEC_RF)
        self._evald = False

    def _life(self) -> None:
        super()._life()
        self.vn: dict = {}           # cn -> own pistol hit steps in a row (window RF_W)
        self.vl: dict = {}           # cn -> last such step

    def step(self, obs: Mapping[str, Any]) -> list:
        return self.step_in(obs_in_rf(obs))

    def step_in(self, cur: dict) -> list:
        self._evald = False
        out = super().step_in(cur)
        if self._evald:                                  # after the predicates: the memory update (C: sbrf_tail)
            t = self.t
            seen = []
            for e in cur["evs"]:
                if e[0] == 2 and e[3] == PI and 0 <= e[2] < 256 and e[2] not in seen:
                    seen.append(e[2])
                    cn = e[2]
                    if cn not in self.vl or t - self.vl[cn] > RF_W:
                        self.vn[cn] = 0
                    self.vn[cn] = self.vn.get(cn, 0) + 1
                    self.vl[cn] = t
            for e in cur["evs"]:
                if e[0] == 3 and 0 <= e[2] < 256:
                    self.vn.pop(e[2], None)
                    self.vl.pop(e[2], None)
            for cn, al, _x, _y in cur["acts"]:
                if not al and 0 <= cn < 256:
                    self.vn.pop(cn, None)
                    self.vl.pop(cn, None)
        return out

    def _feat(self, t, p, c, evs) -> dict:
        f = super()._feat(t, p, c, evs)
        self._evald = True
        pos = {}
        for cn, _al, x, y in c["acts"]:
            if cn not in pos:
                pos[cn] = (x, y)
        rfk = []
        if f["hq"] == 0:
            for e in evs:
                if e[0] == 3 and e[3] == PI and e[2] >= 0 and e[4] == 0 and e[2] in pos:
                    cn = e[2]
                    tx, ty = pos[cn]
                    dx = tx - c["ex"]
                    dy = ty - c["ey"]
                    d2 = dx * dx + dy * dy
                    dot = c["vx"] * dx + c["vys"] * dy
                    cr = c["vx"] * dy - c["vys"] * dx
                    np_ = self.vn[cn] if (cn < 256 and cn in self.vl and t - self.vl[cn] <= RF_W) else 0
                    rfk.append((np_, d2, dot, cr))
        f["rfk"] = rfk
        return f


# ------------------------------------------------------------------ the 17 new causes: (id, kind, tier, family, C predicate, Python)
def _c(cid, kind, tier, fam, cexpr, py, nh=None):
    return (cid, kind, tier, fam, cexpr, py, nh)


def _kc(nh, fw2, pp2, dm2):
    return f"sbrf_k({nh}, {fw2!r}, {pp2!r}, {dm2!r})"


CAUSES_RF: list = [
    _c("SB-RF-R01", "R", "simple", "kill closing", _kc(0, 6400.0, 0.0, 0.0), lambda f: k(f, 0, 6400.0, 0.0, 0.0)),
    _c("SB-RF-R02", "R", "complex", "kill closing", _kc(0, 3600.0, 0.0, 22500.0), lambda f: k(f, 0, 3600.0, 0.0, 22500.0)),
    _c("SB-RF-R03", "R", "simple", "kill strafing", _kc(0, 0.0, 4900.0, 0.0), lambda f: k(f, 0, 0.0, 4900.0, 0.0)),
    _c("SB-RF-R04", "R", "complex", "kill strafing", _kc(0, 0.0, 3600.0, 10000.0), lambda f: k(f, 0, 0.0, 3600.0, 10000.0)),
    _c("SB-RF-R05", "R", "simple", "kill strafing", _kc(0, 0.0, 8100.0, 0.0), lambda f: k(f, 0, 0.0, 8100.0, 0.0)),
    _c("SB-RF-R06", "R", "complex", "run under fire", "sb_hn[6] > 0 && sb_spd2 >= 12100.0 && sb_react",
       lambda f: f["hn"][PI] > 0 and f["spd2"] >= 12100.0 and f["react"] == 1),
    _c("SB-RF-R07", "R", "complex", "run in the air", "sb_hn[6] > 0 && sb_air && sb_spd2 >= 8100.0",
       lambda f: f["hn"][PI] > 0 and f["air"] == 1 and f["spd2"] >= 8100.0),
    _c("SB-RF-RP01", "RP", "complex", "H2K strafing", _kc(2, 0.0, 8100.0, 22500.0), lambda f: k(f, 2, 0.0, 8100.0, 22500.0), 2),
    _c("SB-RF-RP02", "RP", "complex", "H2K closing", _kc(2, 6400.0, 0.0, 40000.0), lambda f: k(f, 2, 6400.0, 0.0, 40000.0), 2),
    _c("SB-RF-RP03", "RP", "complex", "H2K run in the air", _kc(2, 0.0, 0.0, 0.0) + " && sb_air && sb_spd2 >= 8100.0",
       lambda f: k(f, 2, 0.0, 0.0, 0.0) and f["air"] == 1 and f["spd2"] >= 8100.0, 2),
    _c("SB-RF-RP04", "RP", "complex", "H2K run under fire", _kc(2, 0.0, 0.0, 0.0) + " && sb_spd2 >= 10000.0 && sb_react",
       lambda f: k(f, 2, 0.0, 0.0, 0.0) and f["spd2"] >= 10000.0 and f["react"] == 1, 2),
    _c("SB-RF-RP05", "RP", "complex", "H2K closing under fire", _kc(2, 3600.0, 0.0, 0.0) + " && sb_react",
       lambda f: k(f, 2, 3600.0, 0.0, 0.0) and f["react"] == 1, 2),
    _c("SB-RF-RP06", "RP", "complex", "H2K strafing under fire", _kc(2, 0.0, 4900.0, 0.0) + " && sb_react",
       lambda f: k(f, 2, 0.0, 4900.0, 0.0) and f["react"] == 1, 2),
    _c("SB-RF-RP07", "RP", "complex", "H2K double kill running", _kc(2, 0.0, 0.0, 0.0) + " && sb_mk && sb_spd2 >= 8100.0",
       lambda f: k(f, 2, 0.0, 0.0, 0.0) and f["mk"] == 1 and f["spd2"] >= 8100.0, 2),
    _c("SB-RF-RP08", "RP", "complex", "H3K strafing", _kc(3, 0.0, 6400.0, 22500.0), lambda f: k(f, 3, 0.0, 6400.0, 22500.0), 3),
    _c("SB-RF-RP09", "RP", "complex", "H3K closing in the air", _kc(3, 3600.0, 0.0, 0.0) + " && sb_air",
       lambda f: k(f, 3, 3600.0, 0.0, 0.0) and f["air"] == 1, 3),
    _c("SB-RF-RP10", "RP", "complex", "H3K strafing under fire", _kc(3, 0.0, 4900.0, 0.0) + " && sb_react",
       lambda f: k(f, 3, 0.0, 4900.0, 0.0) and f["react"] == 1, 3),
]
SPEC_RF: list = [(cid, kind, tier, py) for cid, kind, tier, _f, _c_, py, _nh in CAUSES_RF]
CAUSES = [(cid, kind) for cid, kind, *_r in CAUSES_RF]
NUM = {cid: N0 + i for i, (cid, _k) in enumerate(CAUSES)}
KIND = dict(CAUSES)
TIER = {cid: tier for cid, _k, tier, *_r in CAUSES_RF}
FAMILY = {cid: fam for cid, _k, _t, fam, *_r in CAUSES_RF}
C_EXPR = {cid: cx for cid, _k, _t, _f, cx, *_r in CAUSES_RF}
NH = {cid: nh for cid, *_r, nh in CAUSES_RF if nh is not None}
# the whole channel numbering of the refill spec: frozen 1..51, refill 52..68
NUM_ALL = {**C.NUM, **NUM}
assert len(C.NUM) == 51 and max(C.NUM.values()) == 51 and min(NUM.values()) == 52 and max(NUM_ALL.values()) <= 96


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    tr = TrackerRF()
    out = {cid: [] for cid in NUM}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


def part_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{(rp id, "prefix"): evaluated steps with an own non quad pistol kill whose victim carries nprior >= the RP's nh}."""
    tr = TrackerRF()
    out = {(cid, "prefix"): [] for cid in NH}
    for t, o in enumerate(observations):
        tr.step(o)
        f = tr.feat
        if not f:
            continue
        for cid, nh in NH.items():
            if k(f, nh, 0.0, 0.0, 0.0):
                out[(cid, "prefix")].append(t)
    return out


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{refill cause id: steps whose recorded channel names its number}"""
    name = {v: c for c, v in NUM.items()}
    out = {cid: [] for cid in NUM}
    for t, o in enumerate(observations):
        for n in C.chan_of(o) or ():
            if n in name:
                out[name[n]].append(t)
    return out


_CACHE: dict = {}


def _obs(s):
    key = id(s)
    hit = _CACHE.get("k")
    if hit is not None and hit[0] == key and hit[1] is s:
        return hit[2]
    obs = [s.obs(t) for t in range(len(s))]
    _CACHE["k"] = (key, s, obs, {})
    return obs


def _memo(s, name, fn):
    obs = _obs(s)
    m = _CACHE["k"][3]
    if name not in m:
        m[name] = fn(obs)
    return m[name]


def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate_sbrf(s, P, cfg):
        return sorted(_memo(s, "gate", gate_steps)[cfg["id"]])

    def gate_sbrf_part(s, P, cfg):
        return sorted(_memo(s, "part", part_steps)[(cfg["id"], cfg["part"])])

    def oracle_sbrf(s, P, cfg):
        steps = _memo(s, "oracle", oracle_steps).get(cfg["id"], [])
        return [Firing(step=t, time=s.time(t), body=AGENT, check="sbrf_chan", detail={"id": cfg["id"], "num": NUM[cfg["id"]]})
                for t in steps]

    register_gate("SBRF", gate_sbrf, replace=True)
    register_gate("SBRF_PART", gate_sbrf_part, replace=True)
    register_oracle("SBRF_CHAN", oracle_sbrf, replace=True)


_register()
