"""One episode (one match) of UFA telemetry, as the gates and oracles read it.

A stream is a list of step records, one per control step, index 0 being the reset
observation:

    {"i": 0, "obs": <canonical obs>, "action": None}
    {"i": 1, "obs": <obs after step 1>, "action": <Action.to_dict() delivered at step 1>}
    ...

``action`` is the action the adapter actually received (after the aim macro and the
human-like caps), so "the agent held fire" is a fact about the game's input, not about
the policy's wish. Everything else is read from the observation, which the contract
requires to be authoritative game state. Gates and oracles use game time only
(``obs["game_time_s"]``), never a wall clock (Stage 3 PROTOCOL 1.5 rule 6).

The agent's own body is ``AGENT`` ("self"), the value adapters put in an event's
``source`` or ``target`` for the agent. Other bodies are actor ids.

Standard library only.
"""
from __future__ import annotations

import gzip
import re
import json
import math
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

AGENT = "self"


class Stream:
    """Read-only view over one episode's step records with the helpers every gate and
    oracle needs. Construct with ``Stream(records)``; ``records`` as in the module
    docstring (plain obs dicts are accepted too and get ``action`` None)."""

    def __init__(self, records: Sequence[Mapping[str, Any]], *, meta: Mapping[str, Any] | None = None) -> None:
        recs: list[dict[str, Any]] = []
        for n, r in enumerate(records):
            if "obs" in r:
                recs.append({"i": int(r.get("i", n)), "obs": r["obs"], "action": r.get("action")})
            else:                                   # a bare observation
                recs.append({"i": n, "obs": r, "action": None})
        self.records = recs
        self.meta = dict(meta or {})
        self._lives: list[tuple[int, int]] | None = None

    # ----------------------------------------------------------- basics
    def __len__(self) -> int:
        return len(self.records)

    def obs(self, t: int) -> dict[str, Any]:
        return self.records[t]["obs"]

    def action(self, t: int) -> dict[str, Any]:
        return self.records[t].get("action") or {}

    def me(self, t: int) -> dict[str, Any]:
        return self.records[t]["obs"].get("self") or {}

    def time(self, t: int) -> float:
        """Game time in seconds at step t (falls back to t * STEP_S when the adapter
        sends no game time, which the contract does not allow)."""
        v = self.records[t]["obs"].get("game_time_s")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
        return t * (1.0 / 7.5)

    def tick(self, t: int) -> int | None:
        return self.records[t]["obs"].get("tick")

    def events(self, t: int, type: str | Iterable[str] | None = None, *,
               source: Any = None, target: Any = None) -> list[dict[str, Any]]:
        """Events delivered with step t's observation, filtered by type, source, target."""
        evs = self.records[t]["obs"].get("events") or []
        if isinstance(type, str):
            types = {type}
        elif type is None:
            types = None
        else:
            types = set(type)
        out = []
        for e in evs:
            if not isinstance(e, dict):
                continue
            if types is not None and e.get("type") not in types:
                continue
            if source is not None and e.get("source") != source:
                continue
            if target is not None and e.get("target") != target:
                continue
            out.append(e)
        return out

    def actor(self, t: int, actor_id: Any) -> dict[str, Any] | None:
        for a in self.records[t]["obs"].get("actors") or []:
            if isinstance(a, dict) and a.get("id") == actor_id:
                return a
        return None

    def extra(self, t: int, key: str, default: Any = None) -> Any:
        ex = self.records[t]["obs"].get("extra") or {}
        return ex.get(key, default) if isinstance(ex, dict) else default

    def get(self, t: int, path: str, default: Any = None) -> Any:
        """Dotted path into step t's observation, e.g. ``"self.hp"``,
        ``"extra.score.self"``. Integers index lists."""
        return get_path(self.records[t]["obs"], path, default)

    # ----------------------------------------------------------- derived, agent body
    def alive(self, t: int) -> bool:
        return bool(self.me(t).get("alive"))

    def weapon_at_start(self, t: int) -> Any:
        """The weapon the agent held when step t began (the previous observation's)."""
        return self.me(max(0, t - 1)).get("weapon")

    def lives(self) -> list[tuple[int, int]]:
        """(first_step, last_step) of every life of the agent: a life starts at a step
        where the agent is alive and was not alive before (or step 0), and ends at the
        last alive step before a death or the end of the stream."""
        if self._lives is not None:
            return list(self._lives)
        out: list[tuple[int, int]] = []
        start = None
        for t in range(len(self)):
            a = self.alive(t)
            if a and start is None:
                start = t
            if not a and start is not None:
                out.append((start, t - 1))
                start = None
        if start is not None:
            out.append((start, len(self) - 1))
        self._lives = out
        return list(out)

    def life_id(self, t: int) -> int | None:
        """Index of the life containing step t, or None while dead."""
        for n, (a, b) in enumerate(self.lives()):
            if a <= t <= b:
                return n
        return None

    def respawn_steps(self) -> list[int]:
        """Steps at which the agent is alive again after being dead (not step 0)."""
        return [a for (a, _b) in self.lives() if a > 0]

    def death_steps(self) -> list[int]:
        """Steps at which the agent is observed dead after being alive."""
        out = []
        for t in range(1, len(self)):
            if self.alive(t - 1) and not self.alive(t):
                out.append(t)
        return out

    def speed(self, t: int, body: Any = AGENT) -> float | None:
        """Horizontal-plus-vertical speed in units per game second between steps t-1 and
        t for ``body`` (the agent or an actor id), None at t=0 or when unknown."""
        if t <= 0:
            return None
        p0, p1 = self.pos(t - 1, body), self.pos(t, body)
        dt = self.time(t) - self.time(t - 1)
        if p0 is None or p1 is None or dt <= 0:
            return None
        return dist(p0, p1) / dt

    def pos(self, t: int, body: Any = AGENT) -> tuple[float, float, float] | None:
        if body == AGENT:
            return vec3(self.me(t).get("pos"))
        a = self.actor(t, body)
        return None if a is None else vec3(a.get("pos"))

    def hostile_in_los(self, t: int) -> bool:
        for a in self.obs(t).get("actors") or []:
            if isinstance(a, dict) and a.get("alive") and a.get("hostile") is not False and a.get("los") is True:
                return True
        return False

    def nearest_hostile_dist(self, t: int) -> float | None:
        me = self.pos(t)
        best = None
        if me is None:
            return None
        for a in self.obs(t).get("actors") or []:
            if not isinstance(a, dict) or not a.get("alive") or a.get("hostile") is False:
                continue
            p = vec3(a.get("pos"))
            if p is None:
                continue
            d = dist(me, p)
            best = d if best is None else min(best, d)
        return best


# ----------------------------------------------------------------- small helpers

def vec3(v: Any) -> tuple[float, float, float] | None:
    if isinstance(v, (list, tuple)) and len(v) == 3:
        try:
            x = (float(v[0]), float(v[1]), float(v[2]))
        except (TypeError, ValueError):
            return None
        return x if all(math.isfinite(c) for c in x) else None
    return None


def dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a, b)))


def get_path(obj: Any, path: str, default: Any = None) -> Any:
    cur = obj
    for part in str(path).split("."):
        if isinstance(cur, Mapping):
            if part not in cur:
                return default
            cur = cur[part]
        elif isinstance(cur, (list, tuple)):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return default
        else:
            return default
    return cur


def num(x: Any) -> float | None:
    if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x):
        return float(x)
    return None


# ----------------------------------------------------------------- storage

_BAD_FILENAME_CHARS = re.compile(r'[:*?"<>|\\/%\x00-\x1f]')


def safe_filename(name: str) -> str:
    """Make one filename component safe on Windows NTFS (a colon would create an alternate data stream).

    Illegal characters (: * ? " < > | backslash / control chars) and the escape char % become %XX. Deterministic and
    reversible with ``unsafe_filename``. Trailing dots and spaces (also illegal on Windows) are escaped too.
    The ledger row holding the path actually written is the source of truth, not the name."""
    out = _BAD_FILENAME_CHARS.sub(lambda m: "%%%02X" % ord(m.group(0)), str(name))
    if out and out[-1] in ". ":
        out = out[:-1] + "%%%02X" % ord(out[-1])
    return out


def unsafe_filename(name: str) -> str:
    return re.sub(r"%([0-9A-F]{2})", lambda m: chr(int(m.group(1), 16)), name)


def safe_path(path: str | Path) -> Path:
    """Sanitise only the final component of a path (directories are chosen by the caller)."""
    p = Path(path)
    return p.with_name(safe_filename(p.name))


def save_stream(path: str | Path, stream: Stream | Sequence[Mapping[str, Any]],
                meta: Mapping[str, Any] | None = None) -> Path:
    """Write one episode as gzip JSONL: a meta line, then one record per step.

    The final filename component is passed through ``safe_filename``. The returned path is the real one."""
    path = safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    recs = stream.records if isinstance(stream, Stream) else list(stream)
    m = dict(stream.meta) if isinstance(stream, Stream) else {}
    m.update(meta or {})
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(json.dumps({"meta": m}, default=str) + "\n")
        for r in recs:
            f.write(json.dumps(r, default=str, separators=(",", ":")) + "\n")
    return path


def load_stream(path: str | Path) -> Stream:
    opener = gzip.open if str(path).endswith(".gz") else open
    meta: dict[str, Any] = {}
    recs = []
    with opener(path, "rt", encoding="utf-8") as f:     # type: ignore[operator]
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            if "meta" in d and "obs" not in d:
                meta = d["meta"]
            else:
                recs.append(d)
    return Stream(recs, meta=meta)


def iter_streams(paths: Iterable[str | Path]) -> Iterator[Stream]:
    for p in paths:
        yield load_stream(p)
