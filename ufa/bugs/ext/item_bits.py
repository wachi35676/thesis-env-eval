"""Ruling H20 (2), 2026-11-10: a stream view for the Quake games whose adapters used the name
``extra.items`` for the player's own item bit field (AudioQuake, nQuake) before contract 1.3.

When such an adapter runs with its observation only item list on, ``extra.items`` holds the 1.3
item entity list and the bit field moves to ``extra.item_bits``. The frozen per game checks
(the LibreQuake helpers ``_items``) read the bit field from ``extra.items``. ``with_bits(fn)``
wraps a gate or an oracle so that it sees ``extra.items`` = ``extra.item_bits`` on every step that
carries ``item_bits``. A stream without ``item_bits`` (every frozen leg) is passed through
untouched, so a wrapped check gives the frozen result on frozen data.

Standard library only.
"""
from __future__ import annotations

from typing import Any, Callable

from ufa.bugs.stream import Stream


def bits_view(s: Stream) -> Stream:
    recs, changed = [], False
    for r in s.records:
        ex = (r.get("obs") or {}).get("extra")
        if isinstance(ex, dict) and "item_bits" in ex:
            changed = True
            o = dict(r["obs"])
            o["extra"] = dict(ex, items=ex["item_bits"])
            recs.append({**r, "obs": o})
        else:
            recs.append(r)
    return Stream(recs, meta=getattr(s, "meta", None)) if changed else s


def with_bits(fn: Callable[..., Any]) -> Callable[..., Any]:
    def wrapped(s: Stream, P: Any, cfg: dict) -> Any:
        return fn(bits_view(s), P, cfg)
    wrapped.__name__ = getattr(fn, "__name__", "wrapped")
    wrapped.__doc__ = (fn.__doc__ or "") + "\n\n(H20 (2): reads extra.item_bits when present.)"
    return wrapped
