"""Arena bug view, plugin of 2026-11-24 (erratum, ruling H425). Bug side only. No policy reads it.

With the revised adapter (``adapter_bugobs_r20261124``) the bug observation fields no longer sit in the
agent's ``extra`` and ``events``. They sit under the one top level key ``ufa_bug_obs``. This plugin
registers ONE gate type and ONE oracle type, both named ``AR_BUGVIEW``, that wrap a single inner gate or
oracle spec, given as the one element list ``gates`` (the name ``ufa.bugs.loc`` already follows, so the
inner function is still counted as shared or per game code). The inner spec is evaluated, unchanged, on
a view of the episode in which, at every step,

    view["extra"]  = {**obs["extra"], **obs["ufa_bug_obs"]["extra"]}
    view["events"] = obs["ufa_bug_obs"]["events"]

and ``ufa_bug_obs`` itself is left out. That is the observation the frozen ``bugs_obs`` path of
``adapter.py`` gave the gates and oracles, so every gate and oracle reads the same values from the same
paths as before. A step without ``ufa_bug_obs`` (key off) is shown as it is.

Nothing in ``ufa/bugs`` is edited. The plugin is loaded by the spec's ``plugins`` list.
"""
from __future__ import annotations

import weakref
from typing import Any, Mapping

from ufa.bugs import register_gate, register_oracle
from ufa.bugs.gates import evaluate_gate
from ufa.bugs.oracles import evaluate_oracle
from ufa.bugs.stream import Stream

BUG_KEY = "ufa_bug_obs"     # equal to adapter_bugobs_r20261124.BUG_KEY, asserted by the tests

_VIEWS: "weakref.WeakKeyDictionary[Stream, Stream]" = weakref.WeakKeyDictionary()


def view_obs(obs: Mapping[str, Any]) -> dict[str, Any]:
    bug = obs.get(BUG_KEY)
    if not isinstance(bug, Mapping):
        return dict(obs)
    out = {k: v for k, v in obs.items() if k != BUG_KEY}
    out["extra"] = {**(obs.get("extra") or {}), **(bug.get("extra") or {})}
    out["events"] = list(bug.get("events") or [])
    return out


def bug_view(s: Stream) -> Stream:
    v = _VIEWS.get(s)
    if v is None:
        v = Stream([{"i": r["i"], "obs": view_obs(r["obs"]), "action": r.get("action")} for r in s.records],
                   meta=s.meta)
        _VIEWS[s] = v
    return v


def _inner(cfg: Mapping[str, Any]) -> Mapping[str, Any]:
    g = cfg.get("gates")
    if not isinstance(g, list) or len(g) != 1 or not isinstance(g[0], Mapping):
        raise ValueError("AR_BUGVIEW needs gates, a list of exactly one inner spec")
    return g[0]


def gate_bugview(s, P, cfg) -> list[int]:
    return evaluate_gate(_inner(cfg), bug_view(s), P)


def oracle_bugview(s, P, cfg) -> list:
    return evaluate_oracle(_inner(cfg), bug_view(s), P)


register_gate("AR_BUGVIEW", gate_bugview)
register_oracle("AR_BUGVIEW", oracle_bugview)
