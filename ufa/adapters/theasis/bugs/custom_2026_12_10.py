"""Theasis (uid R00162) TH10 gates and oracle, 2026-12-10 (bugs-work/th10/DESIGN-TH10-2026-12-10.md).

Gate type TH10 (cfg ``pred``): the steps of a stream at which the TH10 predicate ``pred`` holds. The tracker (th10_track) and the
predicates (th10_gates) are a line by line port of the blocks TH10-TRACK and TH10-GATES that bugs-work/th10/prepare10.py writes
into the game's main.js (port proof bugs-work/th10/jscheck10.py). ``pred`` "PFX-<id>" is the P prefix of an RP cause (the chain
part of its gate at that step: the gun selected, and for RP09 and RP10 the refill condition); an RP gate is the chain
(PFX-<id>, <id>), same life, not strict, which equals the full predicate.
Oracle type TH10_BIT (cfg ``bit``): the steps whose extra.energy, less the clean value 20, carries the bit.

Row model: a life starts at row 0 and at every restart row (observation tick 0; every restart reloads the page).
Standard library only.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

from ufa.adapters.theasis.bugs import th10_track as T
from ufa.adapters.theasis.bugs.th10_gates import ALL as _ALL, _refill

ENERGY_CLEAN = 20

PFX = {
    "RP01": lambda F: F["alive"] and F["w"] == 1,
    "RP02": lambda F: F["alive"] and F["w"] == 2,
    "RP03": lambda F: F["alive"] and F["w"] == 3,
    "RP04": lambda F: F["alive"] and F["w"] == 1,
    "RP05": lambda F: F["alive"] and F["w"] == 1,
    "RP06": lambda F: F["alive"] and F["w"] >= 2,
    "RP07": lambda F: F["alive"] and F["w"] == 2,
    "RP08": lambda F: F["alive"] and F["w"] == 1,
    "RP09": lambda F: F["alive"] and F["w"] == 0 and _refill(F),
    "RP10": lambda F: F["alive"] and F["w"] == 2 and _refill(F),
    "RP11": lambda F: F["alive"] and F["w"] >= 1,
    "RP12": lambda F: F["alive"] and F["w"] >= 1,
    "RP13": lambda F: F["alive"] and F["w"] == 3,
    "RP14": lambda F: F["alive"] and F["w"] >= 1,
}
ALL = dict(_ALL)
ALL.update({"PFX-" + k: v for k, v in PFX.items()})


def _features(s: Stream) -> list:
    f = getattr(s, "_th10_features", None)
    if f is None:
        f = T.run_rows(s.records)
        s._th10_features = f
    return f


def gate_th10(s: Stream, P: Params, cfg: dict) -> list[int]:
    pred = ALL[str(cfg["pred"])]
    return [t for t, F in enumerate(_features(s)) if F is not None and pred(F)]


def code_at(s: Stream, t: int) -> int:
    e = (s.obs(t).get("extra") or {}).get("energy")
    if e is None:
        return 0
    return int(round(float(e))) - ENERGY_CLEAN


def oracle_th10_bit(s: Stream, P: Params, cfg: dict) -> list:
    bit = int(cfg["bit"])
    out = []
    for t in range(len(s)):
        c = code_at(s, t)
        if c > 0 and (c >> bit) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="TH10_BIT", detail={"bit": bit, "code": c}))
    return out


register_gate("TH10", gate_th10, replace=True)
register_oracle("TH10_BIT", oracle_th10_bit, replace=True)
