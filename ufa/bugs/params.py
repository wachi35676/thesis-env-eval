"""Per-game parameter files: the game's own values that the shared gates and oracles
compare against (damage table, refire window, magazine size, respawn intervals...).

Every value must be READ FROM THE GAME (its data files, its source constants) and the
file records where: each top-level section may carry a ``"_source"`` string, and any
value may be given as ``{"value": v, "source": "code/game/bg_misc.c line 120"}``.
Distances and speeds are in the units of the adapter's observation (metres, or game
units when ``capabilities()["units"]`` is ``"game_units"``); times are game seconds.

A parameter file is JSON (``.json``) or TOML (``.toml``). The recognised sections, all
optional, are documented in ufa/bugs/API.md section 2. Unknown sections are kept, so a
custom gate or oracle can read its own.

Standard library only.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping


class ParamError(KeyError):
    """A gate or oracle needs a parameter the game's file does not give."""

    def __str__(self) -> str:                      # KeyError quotes its arg; keep it readable
        return str(self.args[0]) if self.args else "missing parameter"


def load_data(path: str | Path) -> dict[str, Any]:
    """Load a JSON or TOML file into a dict."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".toml":
        import tomllib
        return tomllib.loads(text)
    return json.loads(text)


def _unwrap(v: Any) -> Any:
    """``{"value": v, "source": ...}`` -> v, recursively for dicts and lists."""
    if isinstance(v, Mapping):
        if "value" in v and set(v) <= {"value", "source", "note"}:
            return _unwrap(v["value"])
        return {k: _unwrap(x) for k, x in v.items() if k != "_source"}
    if isinstance(v, list):
        return [_unwrap(x) for x in v]
    return v


class Params:
    """A loaded parameter file. ``P.get("weapons.mg.damage")`` reads a dotted path,
    ``P.need(...)`` raises ParamError when it is missing."""

    def __init__(self, data: Mapping[str, Any] | None = None, *, path: str | Path | None = None) -> None:
        self.raw: dict[str, Any] = dict(data or {})
        self.data: dict[str, Any] = _unwrap(self.raw)
        self.path = None if path is None else str(path)

    @classmethod
    def load(cls, path: str | Path) -> "Params":
        return cls(load_data(path), path=path)

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in dotted.split("."):
            if isinstance(cur, Mapping) and part in cur:
                cur = cur[part]
            else:
                return default
        return cur

    def need(self, dotted: str) -> Any:
        v = self.get(dotted, None)
        if v is None:
            where = f" in {self.path}" if self.path else ""
            raise ParamError(f"parameter {dotted!r} is required{where}")
        return v

    # ----------------------------------------------------------- common accessors
    def weapon(self, w: Any) -> dict[str, Any]:
        """The weapon table row for the adapter's ``self.weapon`` value ``w`` (str form),
        or {} when the game's file lists no such weapon."""
        ws = self.get("weapons", {}) or {}
        return dict(ws.get(str(w), {})) if w is not None else {}

    def weapons(self) -> dict[str, dict[str, Any]]:
        return {str(k): dict(v) for k, v in (self.get("weapons", {}) or {}).items()}

    def item(self, kind: Any) -> dict[str, Any]:
        its = self.get("items", {}) or {}
        return dict(its.get(str(kind), {})) if kind is not None else {}

    def sources(self) -> dict[str, Any]:
        """Every ``_source`` and per-value ``source`` string, keyed by dotted path, so a
        reviewer can audit where each number came from."""
        out: dict[str, Any] = {}

        def walk(v: Any, prefix: str) -> None:
            if isinstance(v, Mapping):
                if "value" in v and "source" in v and set(v) <= {"value", "source", "note"}:
                    out[prefix] = v["source"]
                    return
                for k, x in v.items():
                    if k == "_source":
                        out[prefix or "."] = x
                    else:
                        walk(x, f"{prefix}.{k}" if prefix else str(k))
        walk(self.raw, "")
        return out
