"""UN8-RF (2026-12-14): gate and oracle of the six refill causes of Unvanquished, for ufa.bugs, registered BESIDE the frozen UN8,
UN8_PREFIX and UN8_BIT (custom_2026_12_08, unchanged). Tracker: bugs-work/un8rf/gates_rf.RFTracker (the frozen un8.Tracker unchanged,
then four refill features). Channel: the same code word as the frozen set, refill bits 37..42."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

_RF = str(Path(__file__).resolve().parents[0] / "build" / "un8rf")
if _RF not in sys.path:
    sys.path.insert(0, _RF)
import gates_rf as RF  # noqa: E402

SHIFT = 20
HALF = 1 << (SHIFT - 1)


def _feats(observations):
    tr = RF.RFTracker()
    return [tr.step(o) for o in observations]


def gate_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {i: [] for i in RF.RF_IDS}
    for t, Fs in enumerate(_feats(observations)):
        for i in RF.gates_of(Fs):
            out[i].append(t)
    return out


def prefix_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {i: [] for i in RF.RF_IDS}
    for t, Fs in enumerate(_feats(observations)):
        for i in RF.prefix_of(Fs):
            out[i].append(t)
    return out


def decode(obs: Mapping[str, Any]) -> int:
    v = (obs.get("extra") or {}).get("score")
    if v is None:
        return 0
    return (int(v) + HALF) >> SHIFT


def oracle_steps(observations: Sequence[Mapping[str, Any]]) -> dict:
    out = {i: [] for i in RF.RF_IDS}
    for t, o in enumerate(observations):
        c = decode(o)
        if c > 0:
            for i in RF.RF_IDS:
                if c >> RF.BIT[i] & 1:
                    out[i].append(t)
    return out


def _register() -> None:
    try:
        from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    except Exception:                                   # noqa: BLE001  the module is also used stand alone
        return
    cache: dict = {}

    def _obs(s):
        return [s.obs(t) for t in range(len(s))]

    def _get(s, kind):
        k = (id(s), kind)
        if k not in cache:
            if len(cache) > 64:
                cache.clear()
            o = _obs(s)
            cache[k] = (s, gate_steps(o) if kind == "g" else prefix_steps(o) if kind == "p" else oracle_steps(o))
        return cache[k][1]

    def gate_rf(s, P, cfg):
        return sorted(_get(s, "g")[cfg["id"]])

    def gate_rf_prefix(s, P, cfg):
        return sorted(_get(s, "p")[cfg["id"]])

    def oracle_rf(s, P, cfg):
        return [Firing(step=t, time=s.time(t), body=AGENT, check="un8rf_bit", detail={"id": cfg["id"], "bit": RF.BIT[cfg["id"]]})
                for t in _get(s, "o")[cfg["id"]]]

    register_gate("UN8RF", gate_rf, replace=True)
    register_gate("UN8RF_PREFIX", gate_rf_prefix, replace=True)
    register_oracle("UN8RF_BIT", oracle_rf, replace=True)


_register()
