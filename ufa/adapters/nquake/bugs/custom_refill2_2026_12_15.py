"""nQuake refill round 2 (NQ9-RF2, 2026-12-15): new R and P causes on top of the frozen NQ9 set, with their own tracker, gate type,
oracle type and C support block. The frozen module custom_2026_12_09 is imported and never changed.

Same construction as NQ9: one gate definition (``Rf2Tracker.step`` below, the source of truth); the C block NQ9-RF2-EVAL in the patched
ktx/src/ufa_hook.c is a line by line port that runs once per control step inside the hook's boundary, after NQ9-BEGIN and before the
events are printed. It reads the evaluator variables of NQ9-EVAL plus the same "%.3f" positions and the same event records. A cause
marks its channel number (65 and up) in the list the frozen NQ9-CHAN block prints as "uc" on the step its gate first passes in a life.
No body sees the key and no game value is written. Disarmed the line printed is byte for byte the hook only line.

Every predicate holds only on a step the NQ9 tracker evaluates: alive at both ends, no respawn in the step. "Earlier" always means a
strictly earlier evaluated step of the same life. Shotgun hits are NQ9 hits: a damage event of the agent with deathtype sg on an
opponent alive in the observation before. Standard library only.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ufa.adapters.nquake.bugs import custom_2026_12_09 as C

MAPW = C.SNG | C.GL | C.RL | C.LG       # every weapon the map hands out
RUN2 = C.RUN2                           # 250 units/s squared, the frozen running bound (sv_maxspeed 320)
BODY = 56.0                             # height of a player's hull (VEC_HULL -24 to 32): a target one whole body above or below
FULL = 24.0                             # one shotgun shot is 6 pellets of 4 (W_FireShotgun, FireBullets weapons.c): all of them landed
C10SQ = 0.9698463103929542              # cos(10 degrees) squared: the bearing of the target turned 10 degrees or more in the step
JUMP2 = 200.0 * 200.0                   # 200 units in one step (2/15 s) is 1500 units/s, faster than any run or fall on aerowalk: a teleporter
TP_TOP, TP_MID = (-656.0, 56.0, 440.0), (-488.0, 424.0, 264.0)   # info_teleport_destination top and middle of aerowalk
PAIR_W = C.BURST_W                      # 11 steps, the frozen burst window


def _new_life() -> dict:
    return {"sgn": 0, "run": C.NEVER, "lg": 0, "wpn": 0, "tel": 0, "top": 0}


class Rf2Tracker:
    def __init__(self, spec=None) -> None:
        self.spec = list(spec if spec is not None else SPEC)
        self.base = C.Tracker([])
        self.prev = None
        self.S = _new_life()
        self.latched: set = set()
        self.x: dict = {}
        self.preds: set = set()

    def step(self, obs: Mapping[str, Any]) -> list:
        pv = self.prev
        a1 = self.base.act1
        self.base.step(obs)
        f = self.base.feat
        s = obs.get("self") or {}
        pos = tuple(C._num(v) for v in (s.get("pos") or [0, 0, 0])[:3])
        acts = C._actors(obs)
        if pv is not None and any(e.get("type") == "respawn" for e in obs.get("events") or ()):
            self.S, self.latched = _new_life(), set()
        self.x, self.preds = {}, set()
        out: list = []
        if f:
            x = self.x = self._feat(obs, f, pv, pos, a1, acts)
            for cid, _k, _t, pred in self.spec:
                if pred(x):
                    self.preds.add(cid)
                    if cid not in self.latched:
                        self.latched.add(cid)
                        out.append(cid)
            S = self.S
            if x["sg"]:
                S["sgn"] += 1
                if x["hs2"] >= RUN2:
                    S["run"] = x["t"]
            S["lg"] |= x["gainlg"]
            S["wpn"] |= x["gainw"]
            S["tel"] |= x["tel"]
            S["top"] |= x["top"]
        self.prev = pos
        return out

    def _feat(self, obs, f, p0, pos, a1, acts) -> dict:
        s = obs.get("self") or {}
        vel = tuple(C._num(v) for v in (s.get("vel") or [0, 0, 0])[:3])
        amt: dict = {}
        for e in obs.get("events") or ():
            if e.get("type") == "hit" and e.get("source") == "self" and C._dt(e.get("detail")) == "sg" \
                    and C._kind(e.get("detail")) == "player" and (f["own0"] & C.SG):
                tg = str(e.get("target"))
                if a1.get(tg, (None, False))[1] and tg in acts:
                    amt[tg] = amt.get(tg, 0.0) + C._num(e.get("amount"))
        S = self.S
        r = dict.fromkeys(("st", "st_sweep", "st_full", "st_level", "st_up_away"), 0)
        for tg, dmg in amt.items():
            q, q0 = acts[tg][0], a1[tg][0]
            dx, dy, dz = q[0] - pos[0], q[1] - pos[1], q[2] - pos[2]
            ex, ey = q0[0] - p0[0], q0[1] - p0[1]
            h2 = dx * dx + dy * dy
            d2 = C._d2(pos, q)
            cr = vel[0] * dy - vel[1] * dx
            st = h2 > 0.0 and cr * cr >= RUN2 * h2               # own speed across the line to the target 250 or more
            dot = dx * ex + dy * ey
            sweep = dot < 0.0 or dot * dot <= C10SQ * h2 * (ex * ex + ey * ey)
            full = dmg >= FULL
            away = d2 > C._d2(p0, q0)
            if st:
                r["st"] = 1
                if sweep:
                    r["st_sweep"] = 1
                if full and d2 >= C.D300:
                    r["st_full"] = 1
                if dz >= BODY or -dz >= BODY:
                    r["st_level"] = 1
                if dz >= BODY and away:
                    r["st_up_away"] = 1
        gain = f["own"] & ~f["own0"]
        tel = int(C._d2(p0, pos) > JUMP2)
        return {"t": f["t"], "sg": int(bool(amt)), "hs2": f["hs2"], "air": f["air"], **r,
                "gainlg": int(bool(gain & C.LG)), "gainw": int(bool(gain & MAPW)),
                "sellg": int(f["W"] == C.LG and f["W0"] != C.LG), "ownlg": int(bool(f["own0"] & f["own"] & C.LG)),
                "tel": tel, "top": int(tel and C._d2(pos, TP_TOP) < JUMP2), "mid": int(tel and C._d2(pos, TP_MID) < JUMP2),
                "arm": int(C._num(s.get("armor")) >= 100.0), "low": int(C._num(s.get("hp")) < 40.0),
                "cells": int(C._num(((obs.get("extra") or {}).get("ammo") or {}).get("cells"))),
                "see": int(any(a.get("alive") and a.get("los") for a in obs.get("actors") or ())),
                "lghold": int(f["W"] == C.LG and f["W0"] == C.LG),
                "dmg": int(any(e.get("type") == "damage_taken" and e.get("target") == "self" and C._kind(e.get("detail")) == "player"
                               for e in obs.get("events") or ())),
                "runrec": int(S["run"] >= f["t"] - PAIR_W), "runE": int(S["run"] > C.NEVER), **{k + "E": v for k, v in S.items() if k != "run"}}



# (id, class, tier, predicate, C port over the rf_* variables of block NQ9-RF2-EVAL, p_kind)
FINAL: list[tuple[str, str, str, Any, str, str]] = [
    ("NQ9-RF2-R01", "R", "complex", lambda x: x["st_sweep"], "rf_st_sweep", ""),
    ("NQ9-RF2-R02", "R", "complex", lambda x: x["st_full"], "rf_st_full", ""),
    ("NQ9-RF2-R03", "R", "complex", lambda x: x["st_level"], "rf_st_level", ""),
    ("NQ9-RF2-R04", "R", "complex", lambda x: x["st"] and x["runE"], "rf_st && rf_runE", ""),
    ("NQ9-RF2-R05", "R", "complex", lambda x: x["sg"] and x["air"] and x["runrec"], "rf_sg && nq_air && rf_runrec", ""),
    ("NQ9-RF2-R06", "R", "complex", lambda x: x["st_up_away"], "rf_st_up_away", ""),
    ("NQ9-RF2-P01", "P", "simple", lambda x: x["lgE"] and x["sellg"], "rf_lgE && rf_sellg", "other"),
    ("NQ9-RF2-P02", "P", "complex", lambda x: x["lghold"] and x["see"], "rf_lghold && rf_see", "other"),
    ("NQ9-RF2-P03", "P", "complex", lambda x: x["ownlg"] and x["cells"] >= 20 and x["see"], "rf_ownlg && nq9_ammo[3] >= 20 && rf_see", "other"),
    ("NQ9-RF2-P04", "P", "simple", lambda x: x["lgE"] and x["dmg"], "rf_lgE && nq9_dmgo", "other"),
    ("NQ9-RF2-P05", "P", "simple", lambda x: x["wpnE"] and x["sg"], "rf_wpnE && rf_sg", "item_then_kill"),
    ("NQ9-RF2-P06", "P", "simple", lambda x: x["sgnE"] and x["gainw"], "rf_sgnE && rf_gainw", "other"),
    ("NQ9-RF2-P07", "P", "simple", lambda x: x["sgnE"] and x["tel"], "rf_sgnE && rf_tel", "other"),
    ("NQ9-RF2-P08", "P", "simple", lambda x: x["telE"] and x["sg"], "rf_telE && rf_sg", "other"),
    ("NQ9-RF2-P09", "P", "simple", lambda x: x["topE"] and x["mid"], "rf_topE && rf_mid", "other"),
    ("NQ9-RF2-P10", "P", "simple", lambda x: x["sgnE"] and x["arm"], "rf_sgnE && rf_arm", "other"),
    ("NQ9-RF2-P11", "P", "complex", lambda x: x["sgnE"] >= 2 and x["sg"], "rf_sgnE >= 2 && rf_sg", "counter"),
    ("NQ9-RF2-P12", "P", "complex", lambda x: x["sgnE"] >= 2 and x["low"], "rf_sgnE >= 2 && rf_low", "counter"),
]
SPEC = [(cid, k, t, p) for cid, k, t, p, _c, _pk in FINAL]
KIND = {cid: k for cid, k, *_ in SPEC}
C_EXPR = {cid: c for cid, _k, _t, _p, c, _pk in FINAL}
P_KIND = {cid: pk for cid, _k, _t, _p, _c, pk in FINAL if pk}
BASE_N = len(C.CAUSES)                                                  # the frozen channel numbers 1..64
NUM = {cid: BASE_N + 1 + i for i, (cid, *_r) in enumerate(SPEC)}        # 65 and up
NAME = {**{v: k for k, v in C.NUM.items()}, **{v: k for k, v in NUM.items()}}


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{new cause id: [steps where its gate first passes in a life]} for one episode."""
    tr = Rf2Tracker()
    out = {cid: [] for cid, *_ in SPEC}
    for t, o in enumerate(observations):
        for cid in tr.step(o):
            out[cid].append(t)
    return out


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    """{new cause id: [steps whose recorded channel names it]}."""
    out = {cid: [] for cid, *_ in SPEC}
    for t, o in enumerate(observations):
        for n in C.chan_of(o) or ():
            if NAME.get(n) in out:
                out[NAME[n]].append(t)
    return out


def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return

    def gate(s, P, cfg):
        return sorted(gate_steps([s.obs(t) for t in range(len(s))])[cfg["id"]])

    def oracle(s, P, cfg):
        return [Firing(step=t, time=s.time(t), body=AGENT, check="nq9_rf2_chan", detail={"id": cfg["id"], "num": NUM[cfg["id"]]})
                for t in oracle_steps([s.obs(t) for t in range(len(s))]).get(cfg["id"], [])]

    register_gate("NQ9_RF2", gate, replace=True)
    register_oracle("NQ9_RF2_CHAN", oracle, replace=True)


_register()
