"""blue_nebula v4 (2026-12-16): the gate of the causes that end on a shot, with the order of a shot and a death in one engine frame put right.

Fault in the frozen gate (custom_2026_12_07._alive_at), analysis/bn-death-order-2026-12-16/DIAGNOSIS.md: the hook writes a death inside the
engine frame (stamp T) and weapon_fired after the frame counter moved on (stamp T+1). A shot and the body's death in one frame were read as a
shot after death, although the server handles the body's own shot first, on a living body, and the patch acts on it.

Gate type BN7S = gate type BN7 with term "shot", one change: a shot stamped k happened in frame k-1, so the body counts as dead only if its
death is stamped BEFORE k-1. The rule "explosives count as dead on the same tick" is for blasts and is not applied to the throw itself.
Everything else (step table, life counters, shot test by falling magazine) is the frozen module, imported and not edited. No other gate and no
oracle is touched."""
from __future__ import annotations

from ufa.bugs import register_gate
from ufa.adapters.blue_nebula.bugs.custom_2026_12_07 import _common_ok, _need_ok, _tab


def alive_at_shot(T, t, tick):
    if t < 1 or not T["alive"][t - 1] or T["life"][t - 1] is None:
        return False
    return all(dt is not None and tick is not None and dt >= tick - 1 for (dt, _i) in T["ev"][t]["deaths"])


def gate_bn7s(s, P, cfg):
    assert cfg["term"] == "shot", cfg
    T, weaps, need, out = _tab(s), set(cfg.get("weap") or []), cfg.get("need") or {}, []
    for t in range(1, T["n"]):
        if (any(w in weaps and alive_at_shot(T, t, tk) for (w, tk, _i) in T["ev"][t]["shots"])
                and _need_ok(T["cnt"][t], need) and _common_ok(s, T, t, cfg, None)):
            out.append(t)
    return out


register_gate("BN7S", gate_bn7s, replace=True)
