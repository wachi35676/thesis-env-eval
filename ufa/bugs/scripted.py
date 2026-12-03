"""2026-11-25, H467. Tested (ufa/bugs/tests/test_scripted.py), reviewed (D:/wt/oq-poc/review/REVIEW-SCRIPTED.md, USE AFTER FIXES; P1 and the P2 items on deepcopy, bad values, path type, trace cap and script hash fixed). The scripted trigger policy for in-game bug tests (bug pilot, decision log row H457, 2026-11-25).

A SCRIPTED policy plays a fixed, written list of segments, the same for every arm and every seed. It is not an agent: it never
learns, never reads the armed list, never reads a reward, and is never the coach, the reflex network or the mixed agent. Its only
job is to drive the agent's own body through one bug's gate (for example "aim at the nearest enemy and fire until a hit lands,
then reload"), so a test can show that an armed bug fires and that a disarmed one does not. Because the script is written from the
bug's gate and the game's mechanics alone, nothing is chosen to suit how any agent plays.

A script is a list of segments, run in order, each one dict:

    {"do": {"move": 1, "fire": 1}, "for": 20}
        hold this action for exactly 20 control steps
    {"do": {"aim": 1, "fire": 1}, "until": {"path": "events", "has": "hit"}, "max": 300}
        hold it until the condition holds on the observation (checked BEFORE the action of each step), at most `max` steps
    {"do": {"reload": 1}, "for": 1, "then": {"reload": 0}, "then_for": 10}
        an edge press: one step with the action, then `then_for` steps of `then`
    {"repeat": [...segments...], "times": 3}
        run the inner list again, `times` times in all
    {"label": "text"}
        a no-op marker kept in `trace` for the test record

`do` holds the fields of `ufa.contract.Action` (move, turn, pitch, fire, jump, crouch, reload, use, next_weapon, aim, look).
A field left out is 0. When the script ends the policy idles (the all-zero action) unless `"loop": true` is set on the policy.

Conditions read the canonical observation only. `path` is a dot path ("self.hp", "self.weapon", "extra.reload_active", "events").
Exactly one test key:
    "has": NAME        the value is a list of events (dicts with "type") or strings, and one of them has that type or name
    "eq" / "ne" / "lt" / "le" / "gt" / "ge": V   a comparison with a number or a string
    "exists": true/false   the path resolves (or not)
    "changed": true    the value differs from its value at the first step of this segment
A condition may also be {"all": [...]} or {"any": [...]}. A path that does not resolve makes every test except exists false.

Construction:  ScriptedPolicy(caps=None, script=<list or path to a .json file>, loop=False)
Factory form:  "ufa.bugs.scripted:ScriptedPolicy@script=D:/wt/inject-x/scripts/X-DMG-01.json"

The policy keeps `trace`, a list of (step, segment index, label) for the record of each test. Standard library only.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Iterator, Mapping

from ..contract import Action

_MISSING = object()
_OPS = ("eq", "ne", "lt", "le", "gt", "ge", "has", "exists", "changed")


class ScriptError(ValueError):
    pass


def resolve(obs: Mapping[str, Any], path: str) -> Any:
    cur: Any = obs
    for part in path.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        elif isinstance(cur, (list, tuple)) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


def _has(v: Any, name: str) -> bool:
    if not isinstance(v, (list, tuple)):
        return False
    for x in v:
        if isinstance(x, Mapping) and x.get("type") == name:
            return True
        if isinstance(x, str) and x == name:
            return True
    return False


def check_condition(cond: Mapping[str, Any]) -> None:
    if not isinstance(cond, Mapping):
        raise ScriptError(f"a condition must be a dict, got {cond!r}")
    if "all" in cond or "any" in cond:
        key = "all" if "all" in cond else "any"
        if set(cond) != {key} or not isinstance(cond[key], list) or not cond[key]:
            raise ScriptError(f"{key} must be the only key and hold a non empty list")
        for c in cond[key]:
            check_condition(c)
        return
    ops = [k for k in cond if k in _OPS]
    if not isinstance(cond.get("path"), str) or not cond.get("path"):
        raise ScriptError(f"a condition path must be a non empty string: {cond!r}")
    if "path" not in cond or len(ops) != 1 or set(cond) - {"path", *ops}:
        raise ScriptError(f"a condition needs a path and exactly one of {_OPS}: {cond!r}")


def evaluate(cond: Mapping[str, Any], obs: Mapping[str, Any], start: Mapping[str, Any]) -> bool:
    if "all" in cond:
        return all(evaluate(c, obs, start) for c in cond["all"])
    if "any" in cond:
        return any(evaluate(c, obs, start) for c in cond["any"])
    v = resolve(obs, cond["path"])
    if "exists" in cond:
        return (v is not _MISSING) == bool(cond["exists"])
    if v is _MISSING:
        return False
    if "has" in cond:
        return _has(v, cond["has"])
    if "changed" in cond:
        return (v != start.get(cond["path"], _MISSING)) == bool(cond["changed"])
    op = next(k for k in cond if k in _OPS)
    want = cond[op]
    if op == "eq":
        return v == want
    if op == "ne":
        return v != want
    try:                                        # only the chosen ordering is evaluated (review P1)
        if op == "lt":
            return v < want
        if op == "le":
            return v <= want
        if op == "gt":
            return v > want
        return v >= want
    except TypeError:
        return False


def _paths(cond: Mapping[str, Any]) -> Iterator[str]:
    for key in ("all", "any"):
        for c in cond.get(key, ()):
            yield from _paths(c)
    if "path" in cond:
        yield cond["path"]


def _action(d: Mapping[str, Any] | None) -> Action:
    d = dict(d or {})
    if "look" in d and d["look"] is not None:
        d["look"] = tuple(d["look"])
    try:
        return Action(**d)
    except (TypeError, ValueError) as ex:
        raise ScriptError(f"bad action {d!r}: {ex}") from None


def check_script(script: Any, depth: int = 0) -> None:
    """Raise ScriptError for any malformed segment, before the policy is ever used."""
    if not isinstance(script, list):
        raise ScriptError("a script is a list of segments")
    if depth > 8:
        raise ScriptError("repeat nested deeper than 8")
    for i, seg in enumerate(script):
        if not isinstance(seg, Mapping):
            raise ScriptError(f"segment {i} is not a dict")
        keys = set(seg)
        if keys == {"label"}:
            continue
        if "repeat" in seg:
            if keys - {"repeat", "times", "label"} or not isinstance(seg.get("times", 1), int) or seg.get("times", 1) < 1:
                raise ScriptError(f"segment {i}: repeat takes repeat, times (an int of at least 1) and label")
            check_script(seg["repeat"], depth + 1)
            continue
        if "do" not in seg:
            raise ScriptError(f"segment {i} has no do, repeat or label")
        if keys - {"do", "for", "until", "max", "then", "then_for", "label"}:
            raise ScriptError(f"segment {i} has unknown keys {sorted(keys - {'do', 'for', 'until', 'max', 'then', 'then_for', 'label'})}")
        _action(seg["do"])
        if ("for" in seg) == ("until" in seg):
            raise ScriptError(f"segment {i} needs exactly one of for and until")
        if "for" in seg and (not isinstance(seg["for"], int) or seg["for"] < 1):
            raise ScriptError(f"segment {i}: for must be an int of at least 1")
        if "until" in seg:
            check_condition(seg["until"])
            if not isinstance(seg.get("max"), int) or seg["max"] < 1:
                raise ScriptError(f"segment {i}: until needs max, an int of at least 1")
        if ("then" in seg) != ("then_for" in seg):
            raise ScriptError(f"segment {i}: then and then_for go together")
        if "then" in seg:
            _action(seg["then"])
            if not isinstance(seg["then_for"], int) or seg["then_for"] < 1:
                raise ScriptError(f"segment {i}: then_for must be an int of at least 1")


def _flat(script: list, prefix: str = "") -> list[tuple[str, Mapping[str, Any]]]:
    out: list[tuple[str, Mapping[str, Any]]] = []
    for i, seg in enumerate(script):
        idx = f"{prefix}{i}"
        if "repeat" in seg:
            for r in range(seg.get("times", 1)):
                out += _flat(seg["repeat"], f"{idx}.{r}.")
        else:
            out.append((idx, seg))
    return out


class ScriptedPolicy:
    """See the module text. Deterministic: the same script and observations give the same actions, whatever the seed."""

    def __init__(self, caps: Mapping[str, Any] | None = None, script: Any = None, loop: bool = False) -> None:
        if isinstance(script, (str, Path)):
            self.source = str(script)
            script = json.loads(Path(script).read_text(encoding="utf-8"))
        else:
            self.source = "inline"
        if isinstance(script, Mapping) and "script" in script:
            script = script["script"]
        check_script(script)
        self.script = script
        self.script_sha256 = hashlib.sha256(json.dumps(script, sort_keys=True).encode()).hexdigest()   # for the test record
        self.loop = bool(loop)
        self.caps = dict(caps or {})
        self.name = "scripted"
        self._flat = _flat(script)
        self.reset(0)

    def reset(self, seed: int) -> None:
        self.i = 0                    # index into the flat segment list
        self.n = 0                    # steps already spent in the current segment
        self.phase = "do"             # "do" or "then"
        self.start: dict[str, Any] = {}
        self.step = 0
        self.trace: list[tuple[int, str, str]] = []

    def _enter(self, obs: Mapping[str, Any]) -> None:
        idx, seg = self._flat[self.i]
        self.n, self.phase = 0, "do"
        self.start = {p: copy.deepcopy(resolve(obs, p)) for p in (_paths(seg["until"]) if "until" in seg else ())}
        self.trace.append((self.step, idx, str(seg.get("label", ""))))

    def __call__(self, obs: dict[str, Any]) -> Action:
        act = self._next(obs)
        self.step += 1
        return act

    def _next(self, obs: Mapping[str, Any]) -> Action:
        wraps = 0
        while True:
            if self.i >= len(self._flat):
                wraps += 1
                if self.loop and self._flat and wraps < 2 and len(self.trace) < 100000:
                    self.i = 0
                    self._enter(obs)
                else:
                    return Action()             # the end, or a looping script that would give no action this step
            idx, seg = self._flat[self.i]
            if self.n == 0 and self.phase == "do" and (not self.trace or self.trace[-1][1] != idx or self.trace[-1][0] != self.step):
                self._enter(obs)
            if "do" not in seg:                     # a label
                self.i += 1; self.n = 0; self.phase = "do"
                continue
            if self.phase == "do":
                done = (self.n >= seg["for"]) if "for" in seg else (evaluate(seg["until"], obs, self.start) or self.n >= seg["max"])
                if not done:
                    self.n += 1
                    return _action(seg["do"])
                if "then" in seg:
                    self.phase, self.n = "then", 0
                else:
                    self.i += 1; self.n = 0
                    continue
            if self.phase == "then":
                if self.n < seg["then_for"]:
                    self.n += 1
                    return _action(seg["then"])
                self.i += 1; self.n = 0; self.phase = "do"
