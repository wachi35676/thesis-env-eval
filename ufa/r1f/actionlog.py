"""The R-1b action log: plain text JSON lines written and flushed BEFORE every step.

Why it exists (plan section 3.4, last sentence, and 3.7). R-1's stream writer (``ufa/reflex/
measure.py``, frozen) writes a row only after ``layer.step`` returns, into a buffered gzip that is
renamed into place at the end. So the action in flight when a game crashes is never on disk, and
a hard kill of the worker loses the buffered tail. The action log fixes both without touching R-1:

* line 1 ``{"meta": {...}}`` (game, seed, launch seed, layer and helper versions, body, unit);
* row 0 ``{"i": 0, "obs_sha": ...}`` for the reset observation;
* for every step t, BEFORE the step: ``{"i": t, "a": <the action handed to the layer>}``, flushed;
* AFTER the step: ``{"i": t, "applied": <the action the adapter received>, "obs_sha": ...}``;
* at the end ``{"end": "complete" | "<reason>", "steps": n}``.

``a`` is the action BEFORE the layer's aim macro and caps. Replaying ``a`` through the same layer
version, helper and seed reproduces ``applied`` exactly (the macro reseeds on every episode
reset), and the replay checks that it does, step by step. ``obs_sha`` is the SHA-256 of the
observation the policy saw, in canonical JSON, so an episode with no stream can still be matched.

The file is flushed to the operating system after every line, so it survives the worker being
killed (taskkill /F) as well as a game crash. It is not fsynced: a power loss may lose the tail.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import zlib
from pathlib import Path
from typing import Any, Iterator, Mapping

from ..contract import Action


def canon(obj: Any) -> Any:
    """The JSON form a stream stores (``json.dumps(..., default=str)``), parsed back."""
    return json.loads(json.dumps(obj, default=str))


#: The per step fields of the layer's ``obs["humanlike"]`` block. Every other key of that block is
#: one of the layer's COUNTERS (``HumanLikeLayer.counters``: steps, turns capped, yaw and look
#: violations, largest realised turn ...), which run from the start of the LAUNCH and are never
#: reset at an episode reset (``ufa/humanlike.py`` lines 258 to 270). They are not game state, and
#: they necessarily differ between the same episode played late in a launch and first in a fresh
#: one (found by the Cube 2 Sauerbraten proof of 2026-11-17). Identity comparisons leave them out.
HUMANLIKE_PER_STEP = ("supported", "reason", "visible_now", "perceived")


def comparable(obs: Any) -> Any:
    """The observation as the identity checks compare it: its stored JSON form, with the layer's
    launch long counters removed from ``humanlike``. Everything else is compared, every field."""
    o = canon(obs)
    if isinstance(o, dict) and isinstance(o.get("humanlike"), dict):
        o["humanlike"] = {k: v for k, v in o["humanlike"].items() if k in HUMANLIKE_PER_STEP}
    return o


def obs_sha(obs: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(comparable(obs), sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


class ActionLog:
    def __init__(self, path: str | Path, meta: Mapping[str, Any]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            raise FileExistsError(f"an action log is never overwritten: {self.path}")
        self.fh = open(self.path, "w", encoding="utf-8", newline="\n")
        self._line({"meta": dict(meta)})

    def _line(self, d: Mapping[str, Any]) -> None:
        self.fh.write(json.dumps(d, default=str) + "\n")
        self.fh.flush()

    def reset_row(self, obs: Mapping[str, Any]) -> None:
        self._line({"i": 0, "obs_sha": obs_sha(obs)})

    def before(self, t: int, action: Action) -> None:
        self._line({"i": int(t), "a": action.to_dict()})

    def after(self, t: int, applied: Action | None, obs: Mapping[str, Any]) -> None:
        self._line({"i": int(t), "applied": applied.to_dict() if applied is not None else None, "obs_sha": obs_sha(obs)})

    def end(self, reason: str, steps: int) -> None:
        if self.fh is None:
            return
        self._line({"end": reason, "steps": int(steps)})
        self.fh.close()
        self.fh = None

    def close(self) -> None:
        if self.fh is not None:
            self.fh.close()
            self.fh = None


def read_action_log(path: str | Path) -> dict[str, Any]:
    """Meta, the intended actions by step, the applied actions and observation hashes by step,
    the end line if any. Tolerates a torn last line (the writer was killed mid line)."""
    meta: dict[str, Any] = {}
    intended: dict[int, dict[str, Any]] = {}
    applied: dict[int, dict[str, Any] | None] = {}
    sha: dict[int, str] = {}
    end = None
    torn = False
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                torn = True
                break
            if "meta" in d:
                meta = d["meta"]
            elif "end" in d:
                end = d
            elif "a" in d:
                intended[int(d["i"])] = d["a"]
            else:
                if "applied" in d:
                    applied[int(d["i"])] = d["applied"]
                if "obs_sha" in d:
                    sha[int(d["i"])] = d["obs_sha"]
    done = max(sha) if sha else -1                       # the last step whose observation came back
    return {"meta": meta, "intended": intended, "applied": applied, "obs_sha": sha, "end": end, "torn": torn,
            "last_obs_step": done, "in_flight": [t for t in sorted(intended) if t > done]}


def read_stream_tolerant(path: str | Path) -> Iterator[dict[str, Any]]:
    """Rows of a gzip stream, including a cut ``.part`` or ``.crashed-N`` file, up to the last
    complete line that can be decompressed."""
    raw = Path(path).read_bytes()
    try:
        text = gzip.decompress(raw).decode("utf-8")
    except (OSError, EOFError, zlib.error):
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            text = d.decompress(raw).decode("utf-8", errors="ignore")
        except zlib.error:
            text = ""
    for line in text.splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            return


class RecordingEnv:
    """Wraps a launched layer. ``begin(path, meta)`` opens the action log of the next episode.
    ``steps_done`` is the step number of the last observation received, the crash step of the
    plan's section 3.3 ("the step number of the last observation received")."""

    def __init__(self, layer: Any) -> None:
        self.layer = layer
        self.log: ActionLog | None = None
        self.steps_done = -1

    def __getattr__(self, k: str) -> Any:
        return getattr(self.layer, k)

    def begin(self, path: str | Path, meta: Mapping[str, Any]) -> None:
        if self.log is not None:
            self.log.close()
        self.log = ActionLog(path, meta)
        self.steps_done = -1

    def reset(self, seed: int) -> dict[str, Any]:
        obs = self.layer.reset(seed)
        self.steps_done = 0
        if self.log:
            self.log.reset_row(obs)
        return obs

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        t = self.steps_done + 1
        if self.log:
            self.log.before(t, action)
        obs, events = self.layer.step(action)
        self.steps_done = t
        if self.log:
            self.log.after(t, getattr(self.layer, "last_applied", None), obs)
        return obs, events

    def end(self, reason: str) -> None:
        if self.log:
            self.log.end(reason, max(self.steps_done, 0))
            self.log = None
