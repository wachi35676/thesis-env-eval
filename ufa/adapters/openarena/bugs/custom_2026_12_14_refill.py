"""OpenArena refill set OA8-RF (refill by adding, D164, D167(d), D169; brief BRIEF-NEWCAUSES-2026-12-14.md): six NEW RP causes on top
of the frozen OA8 set (tag bugs-openarena-freeze1). The frozen module custom_2026_12_08 is imported and used unchanged; its gates
(OA8, OA8_PART), its oracle (OA8_BIT), its 41 causes and their bits 0..40 are untouched. This module adds:

  - one tracker subclass, ``RFTracker``, that runs the frozen ``Tracker._eval`` first (so every frozen feature and every frozen state
    update is exactly as before) and then computes the refill features from the same inputs, in the same step;
  - six causes OA8-RF-RP01..RP06 on bits 41..46 of the same 48 bit code word (bit 47 stays the probe marker of the development build);
  - gates OA8RF (whole predicate) and OA8RF_PART (P prefix, and the R link for analysis), oracle OA8RF_BIT (the step's decoded code
    holds the cause's bit; the frozen ``decode`` is used).

The C evaluator in the refill patched module (guarded blocks OA8RF-* in code/game/thesis_ctl.c, written by bugs-work/oa8rf/make_rf.py)
is a line by line port of ``RFTracker._rf`` below, appended to the frozen C port; the frozen C lines are not edited.

THE PREFIX (all six causes): ``holdP`` = the agent has held the same weapon picked up in this life for at least HOLD_N = 15 consecutive
control steps (2.0 s) of this life, this step included. Game enforced chain behind it: (1) a pickup of the weapon's listed item
(Pickup_Weapon sets the STAT_WEAPONS bit, g_items.c:238-283; ClientSpawn gives only the machinegun and the gauntlet), (2) a switch to it
(pickup does not switch; next_weapon cycles carried weapons, pmove refuses a weapon not in STAT_WEAPONS). The hold is the coach's
REVIEW_WEAPON / preferred weapon rule ladder outcome (coach_v3 W4: a pickup review selects a newly seen loaded weapon and makes it the
preferred weapon, which R6S_RESTORE_WEAPON keeps in hand); the random body presses next_weapon with probability 0.5 on every step
(ufa.coach.coach.RandomBody, Action.random randrange(2)) and the press is held as a pending switch until it lands (thesis_ctl.c
tb_wwant), so a run of 15 steps on one weapon needs a long run of steps without a press. The reflex never presses next_weapon.

THE R LINKS (the last event, a reflex competence, at the same step as a prefix pass), on events of the HELD picked weapon only
(the event's means of death belongs to the weapon in hand, which is a picked weapon of this life):
  RF-RP01  kill with the held weapon while running (own horizontal speed >= 250)
  RF-RP02  kill with the held weapon within 0.93 s of damage from an enemy (reaction window, REACT_W = 7 steps)
  RF-RP03  hit with the held weapon while airborne, nearest such victim at 400 units or more
  RF-RP04  hit with the held weapon while running, with two earlier hit steps of the held weapon in the 11 steps before (burst)
  RF-RP05  hit with the held weapon while running, within 0.93 s of damage from an enemy
  RF-RP06  hit with the held weapon on a victim that moved 30 units or more in the step before, nearest such victim at 600 or more

Standard library only. Reads authoritative telemetry only (the same observation fields the frozen tracker reads).
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from ufa.adapters.openarena.bugs import custom_2026_12_08 as B   # the frozen module, unchanged

HOLD_N = 15            # consecutive steps of this life on the same picked weapon (2.0 s)
RUN = B.RUN_HS2        # 250.0
RANGE_A = B.HIT_RANGE  # 400.0
RANGE_L = B.P_RANGE    # 600.0
MOVE = B.TARGET_MOVE   # 30.0
BURST_W = B.BURST_W    # 11
NEVER = B.NEVER

# (id, kind, tier, predicate over the refill feature dict r). Bits 41.. in this order (fixed by this list).
SPEC_RF: list[tuple[str, str, str, Any]] = [
    ("OA8-RF-RP01", "RP", "C", lambda r: r["holdP"] and r["Kh"] and r["hs"] >= RUN),
    ("OA8-RF-RP02", "RP", "C", lambda r: r["holdP"] and r["Kh"] and r["react"]),
    ("OA8-RF-RP03", "RP", "C", lambda r: r["holdP"] and r["Hh"] and r["air"] and r["hdh"] >= RANGE_A),
    ("OA8-RF-RP04", "RP", "C", lambda r: r["holdP"] and r["Hh"] and r["bursth"] and r["hs"] >= RUN),
    ("OA8-RF-RP05", "RP", "C", lambda r: r["holdP"] and r["Hh"] and r["react"] and r["hs"] >= RUN),
    ("OA8-RF-RP06", "RP", "C", lambda r: r["holdP"] and r["Hh"] and r["vtgh"] >= MOVE and r["hdvh"] >= RANGE_L),
]
FIRST_BIT = len(B.CAUSES)      # 41
CAUSES_RF: list[tuple[str, str]] = [(c, k) for c, k, _t, _p in SPEC_RF]
BIT_RF = {c: FIRST_BIT + n for n, (c, _k) in enumerate(CAUSES_RF)}
assert max(BIT_RF.values()) <= 46, "bit 47 is the probe marker of the development build"
assert not set(BIT_RF) & set(B.BIT)

# The two parts of every refill gate, measured standalone (Addendum M). The P prefix is the predicate without its reflex terms
# (holdP, which carries the pickup and switch chain). The R link for analysis is the last event with its reflex terms and
# without the prefix (any weapon's event): the spec's chain gives the WHOLE gate as its last link, as the frozen set does.
PARTS_RF: dict = {
    "OA8-RF-RP01": (lambda r: r["holdP"], lambda r: r["K"] and r["hs"] >= RUN),
    "OA8-RF-RP02": (lambda r: r["holdP"], lambda r: r["K"] and r["react"]),
    "OA8-RF-RP03": (lambda r: r["holdP"], lambda r: r["Hany"] and r["air"] and r["hdany"] >= RANGE_A),
    "OA8-RF-RP04": (lambda r: r["holdP"], lambda r: r["Hany"] and r["burstany"] and r["hs"] >= RUN),
    "OA8-RF-RP05": (lambda r: r["holdP"], lambda r: r["Hany"] and r["react"] and r["hs"] >= RUN),
    "OA8-RF-RP06": (lambda r: r["holdP"], lambda r: r["Hany"] and r["vtgany"] >= MOVE and r["hdvany"] >= RANGE_L),
}


class RFTracker(B.Tracker):
    """The frozen tracker plus the refill features. ``self.rf`` holds the refill feature dict of the last step ({} when not alive)."""

    def __init__(self) -> None:
        super().__init__()
        self.hold = 0                  # consecutive steps of this life on the same picked weapon, this step included
        self.h1 = self.h2 = NEVER      # last two hit steps of the held picked weapon before t
        self.rf: dict = {}

    def _eval(self, t, p, c, bots, ev) -> set:
        # bots1 / bots2 still hold t-1 and t-2 here (step() rolls them after _eval), as in the frozen _eval
        out = super()._eval(t, p, c, bots, ev)
        self._rf(t, p, c, bots, ev)
        return out

    def _rf(self, t, p, c, bots, ev) -> None:
        A0, _pos0, _vel0, _gr0, wid0, _am0, _wm0, _ar0, _hp0 = p
        A, pos, _vel, _gr, wid, _am, wm, _ar, _hp = c
        if not A:                      # frozen _eval returned with feat = {}
            self.hold = 0
            self.rf = {}
            return
        f = self.feat                  # the frozen features of this step (react, hs, air, L computed before its state updates)
        L = f["L"]
        heldP = B._isP(wid, wm)
        if heldP and A0 and wid == wid0 and t - 1 >= L:
            self.hold += 1
        else:
            self.hold = 1 if heldP else 0
        holdP = self.hold >= HOLD_N
        Kh = Hh = False
        hdh = hdvh = vtgh = -1.0
        for (vid, mod) in ev["kills"]:
            w = B.mod_weapon(mod)
            if heldP and w == wid:
                Kh = True
        for (vid, mod) in ev["dmg"]:
            w = B.mod_weapon(mod)
            if not (heldP and w == wid):
                continue
            Hh = True
            b = bots.get(vid)
            d = B._d3(pos, b[0]) if b is not None else -1.0
            if b is not None:
                hdh = d if hdh < 0 or d < hdh else hdh
            q = self.bots1.get(vid)
            r = self.bots2.get(vid)
            if t >= 2 and q is not None and r is not None:
                v = B._d2(q[0], r[0])
                if v >= MOVE and b is not None:
                    vtgh = max(vtgh, v)
                    hdvh = d if hdvh < 0 or d < hdvh else hdvh
        # analysis only (R links standalone, any weapon), never part of a gate and not ported to C
        hdvany = vtgany = -1.0
        for (vid, _m) in ev["dmg"]:
            b = bots.get(vid)
            q = self.bots1.get(vid)
            r = self.bots2.get(vid)
            if b is not None and t >= 2 and q is not None and r is not None:
                v = B._d2(q[0], r[0])
                if v >= MOVE:
                    d = B._d3(pos, b[0])
                    vtgany = max(vtgany, v)
                    hdvany = d if hdvany < 0 or d < hdvany else hdvany
        bursth = self.h2 >= max(L, t - BURST_W)
        self.rf = {"holdP": holdP, "hold": self.hold, "Kh": Kh, "Hh": Hh, "hdh": hdh, "hdvh": hdvh, "vtgh": vtgh,
                   "bursth": bursth, "hs": f["hs"], "air": f["air"], "react": f["react"], "K": f["K"],
                   "Hany": f["Hany"], "hdany": f["hdany"], "burstany": f["burstany"], "hdvany": hdvany, "vtgany": vtgany,
                   "t": t, "L": L, "wid": wid}
        # state update after the predicates (C order is the same)
        if Hh:
            self.h2, self.h1 = self.h1, t


def _steps(observations: Sequence[Mapping[str, Any]], fn) -> None:
    tr = RFTracker()
    for t, o in enumerate(observations):
        tr.step(o)
        if tr.prev is not None and t >= 1 and tr.rf:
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
    """{(refill id, "prefix"|"link"): [steps]} for one episode."""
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


def oracle_steps_rf(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {cid: [] for cid, _k in CAUSES_RF}
    for t, o in enumerate(observations):
        c = B.decode(o)
        if not c:
            continue
        for cid, _k in CAUSES_RF:
            if c >> BIT_RF[cid] & 1:
                out[cid].append(t)
    return out


# ---------------------------------------------------------------- ufa.bugs registration (gate OA8RF, OA8RF_PART, oracle OA8RF_BIT)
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
        return [Firing(step=t, time=s.time(t), body=AGENT, check="oa8rf_bit", detail={"id": cfg["id"], "bit": BIT_RF[cfg["id"]]})
                for t in oracle_steps_rf(obs)[cfg["id"]]]

    register_gate("OA8RF", gate_rf, replace=True)
    register_gate("OA8RF_PART", gate_rf_part, replace=True)
    register_oracle("OA8RF_BIT", oracle_rf, replace=True)


_register()
