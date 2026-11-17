"""Contract 1.4 (docs/fps-expansion/CONTRACT-EXTENSION-PLAN-2026-11-17.md), as an EXTENSION module.

Standard library only. ``ufa/contract.py`` (1.3) is pinned and is not edited: every 1.3 name keeps
its exact meaning, and the 1.4 names live here.

Decisions of 2026-11-17 this module implements (student H138, H142, H160, H161; orchestrator rulings
1 to 6 on the plan's open questions):

* Ruling 1. A 1.4 field is filled only from what the game itself reports or holds (hook, log,
  state). Nothing is rebuilt in Python from positions, and no counter is counted in Python. Where the
  game has no such signal the field is null or the key is not claimed.
* Ruling 2. The new observation fields are telemetry for detectors and for the printed outcome. They
  do NOT enter the network input or the coach's observation in this version. ``strip_1_4`` removes
  them, and ``ufa.env_1_4`` hands the policy, the coach, the aim macro and the reward only the stripped
  (1.3) observation. Only the two actions, ``zoom`` and ``drop``, extend the action space.
* Ruling 3. The random body draws zoom and drop from a SEPARATE random stream at the same per step
  press probability as its other buttons (0.5), so its 1.3 draws reproduce by seed
  (``ufa.random_body_1_4``).
* Ruling 4. All 1.4 code is in new files. Adapter changes sit behind the fix group ``contract_1_4``
  of ``ufa/adapter_fixes.py`` (off by default, outside DEFAULT_GROUPS).
* Ruling 5. ``episode.outcome`` is "won" or "lost" only when the game itself says so (in a team game
  only when the winner the game names is the agent's side), and "unknown" otherwise (time out, step
  cap, crash, draw, or an end the adapter itself supplies).
* Ruling 6. A game may declare zoom only if its ``self.fov_deg`` changes live.

Observation additions (all optional, claimed per adapter in ``capabilities()["obs"]`` with an
OBS_SOURCES value, normally "authoritative"; a claimed key is present in every observation):

  extra.zone          {"inside": [ {id, kind, name} ] or null,
                       "regions": [ {id, kind, shape, center, radius, min, max, state,
                                     damage_per_s} ] or null}
                      (a region the game keeps as a ground plane rectangle with no height bound
                      gives min and max null and optional footprint_min_xy and footprint_max_xy)
  extra.move_state    {"on_ground": bool|null, "wall_contact": bool|null, "on_ladder": bool|null,
                       optional "mode": str|null}
  extra.objective     [ {id, kind, progress, timer_s, owner, state} ], optional count and goal (ints,
                      the game's own counter and target of a count goal; progress stays null rather
                      than a ratio computed here)
  extra.streak        {"life_kills": int|null, "death_streak": int|null, "announced": [str]}
  extra.items[*].dropped_by   (claim "extra.items.dropped_by", needs "extra.items" claimed too)
  pickup events with detail.via == "buy", detail.item (str), detail.price (number or null)
                      (claim "events.pickup.via_buy")
  episode.outcome     "won" | "lost" | "unknown", null while running, non null when done
                      (claim "episode.outcome")

Marking of 1.4 additions inside events. An adapter that adds a whole event under the group puts
``detail["c14"] = "event"``; one that adds keys to an existing event's detail puts
``detail["c14"] = [the added key names]``. ``strip_1_4`` uses the mark, so a 1.3 key that happens to
carry one of these names is never removed.

Actions. ``zoom`` (held, 0 or 1) and ``drop`` (pressed, 0 or 1) are the MOST significant digits of
the 1.4 index, ``index_1_4 = (zoom * 2 + drop) * 9600 + index_1_3``, so every 1.3 index 0..9599 means
the same action in 1.4 with zoom and drop at 0.

Capabilities. A 1.4 adapter keeps ``caps["actions"]`` in its 1.3 shape (``base.validate_capabilities``
is unchanged) and adds ``caps["contract"] = "1.4"``, ``caps["actions_1_4"] = {"zoom": bool,
"drop": bool}`` and ``caps["contract_1_4"] = {"version", "sources": {claim: note}, ...}``.
"""
from __future__ import annotations

import copy
import math
import operator
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .contract import (ACTION_FIELDS, N_ACTIONS, Action, EVENT_TYPES, EXTRA_KEYS as EXTRA_KEYS_1_3,
                       validate_obs)

CONTRACT_VERSION_1_4 = "1.4"
C14_VERSION = "contract-1.4-2026-11-17"

# ----------------------------------------------------------------- actions

#: The two new fields, most significant first. Each has two values.
NEW_ACTION_FIELDS: dict[str, int] = {"zoom": 2, "drop": 2}
#: The 1.4 field order, first = most significant: the two new digits, then the 1.3 order.
ACTION_FIELDS_1_4: dict[str, int] = {**NEW_ACTION_FIELDS, **ACTION_FIELDS}
N_NEW = math.prod(NEW_ACTION_FIELDS.values())                 # 4
N_ACTIONS_1_4: int = N_NEW * N_ACTIONS                         # 38400
#: Held (like crouch) or pressed (like reload).
NEW_ACTION_STYLE: dict[str, str] = {"zoom": "held", "drop": "pressed"}


def encode_1_4(a13_index: int, zoom: int = 0, drop: int = 0) -> int:
    """The 1.4 index of a 1.3 index with the two new fields."""
    i = int(a13_index)
    if not 0 <= i < N_ACTIONS:
        raise ValueError(f"1.3 action index {i} outside 0..{N_ACTIONS - 1}")
    z, d = _bit("zoom", zoom), _bit("drop", drop)
    return (z * 2 + d) * N_ACTIONS + i


def split_1_4(idx: int) -> tuple[int, int, int]:
    """``(zoom, drop, index_1_3)`` of a 1.4 index."""
    i = int(idx)
    if not 0 <= i < N_ACTIONS_1_4:
        raise ValueError(f"action index {i} outside 0..{N_ACTIONS_1_4 - 1}")
    hi, lo = divmod(i, N_ACTIONS)
    zoom, drop = divmod(hi, 2)
    return zoom, drop, lo


def _bit(name: str, v: Any) -> int:
    try:
        iv = operator.index(v)
    except TypeError:
        raise ValueError(f"Action14.{name}={v!r} is not an integer") from None
    if iv not in (0, 1):
        raise ValueError(f"Action14.{name}={v!r} outside 0..1")
    return int(iv)


@dataclass(frozen=True)
class Action14:
    """A contract 1.4 action: the eleven 1.3 fields (``look`` included) plus ``zoom`` and ``drop``.

    zoom : the game's own zoom, scope or aim down sights input is HELD for the step (a toggle style
           game is latched by its adapter).
    drop : the game's own drop weapon or drop item input is PRESSED during the step.
    The 1.3 fields keep exactly the semantics of ``ufa.contract.Action``, which validates them.
    """

    move: int = 0
    turn: int = 0
    pitch: int = 0
    fire: int = 0
    jump: int = 0
    crouch: int = 0
    reload: int = 0
    use: int = 0
    next_weapon: int = 0
    aim: int = 0
    look: tuple[float, float] | None = None
    zoom: int = 0
    drop: int = 0

    def __post_init__(self) -> None:
        a = Action(**{k: getattr(self, k) for k in ACTION_FIELDS}, look=self.look)   # 1.3 checks
        for k in ACTION_FIELDS:
            object.__setattr__(self, k, getattr(a, k))
        object.__setattr__(self, "look", a.look)
        for k in NEW_ACTION_FIELDS:
            object.__setattr__(self, k, _bit(k, getattr(self, k)))

    # -- conversions
    def to_action_1_3(self) -> Action:
        """The 1.3 action: zoom and drop dropped."""
        return Action(**{k: getattr(self, k) for k in ACTION_FIELDS}, look=self.look)

    @classmethod
    def from_action_1_3(cls, a: Action, zoom: int = 0, drop: int = 0) -> "Action14":
        return cls(**{k: getattr(a, k) for k in ACTION_FIELDS}, look=a.look, zoom=zoom, drop=drop)

    def new_fields(self) -> dict[str, int]:
        return {k: int(getattr(self, k)) for k in NEW_ACTION_FIELDS}

    # -- dict form
    def to_dict(self) -> dict[str, Any]:
        """The 1.3 dict (``Action.to_dict``), plus ``zoom`` and ``drop`` only while they are 1, so a
        hook written against 1.0 to 1.3 receives exactly what it did when they are 0."""
        d = self.to_action_1_3().to_dict()
        for k in NEW_ACTION_FIELDS:
            if getattr(self, k):
                d[k] = 1
        return d

    @classmethod
    def from_dict(cls, d: Mapping[str, Any]) -> "Action14":
        unknown = set(d) - set(ACTION_FIELDS_1_4) - {"look"}
        if unknown:
            raise ValueError(f"unknown action fields: {sorted(unknown)}")
        kw: dict[str, Any] = {k: int(v) for k, v in d.items() if k != "look"}
        if d.get("look") is not None:
            kw["look"] = tuple(d["look"])
        return cls(**kw)

    # -- flat Discrete(N_ACTIONS_1_4) form
    def encode(self) -> int:
        return encode_1_4(self.to_action_1_3().encode(), self.zoom, self.drop)

    @classmethod
    def decode(cls, idx: int) -> "Action14":
        zoom, drop, lo = split_1_4(idx)
        return cls.from_action_1_3(Action.decode(lo), zoom=zoom, drop=drop)

    def replace(self, **kw: Any) -> "Action14":
        d: dict[str, Any] = {k: getattr(self, k) for k in ACTION_FIELDS_1_4}
        d["look"] = self.look
        d.update(kw)
        return Action14(**d)


def as_action_1_4(a: Any) -> Action14:
    """An Action14 from an Action14, a 1.3 Action (zoom and drop 0) or a 1.4 index."""
    if isinstance(a, Action14):
        return a
    if isinstance(a, Action):
        return Action14.from_action_1_3(a)
    return Action14.decode(int(a))


def encode_action_1_4(a: Action14) -> int:
    return a.encode()


def decode_1_4(idx: int) -> Action14:
    return Action14.decode(idx)


# ----------------------------------------------------------------- observation

#: The new ``extra`` keys with fixed names and meaning.
EXTRA_KEYS_1_4: tuple[str, ...] = ("zone", "move_state", "objective", "streak")
#: Every claim name a 1.4 adapter may put in ``capabilities()["obs"]``.
CLAIMS_1_4: tuple[str, ...] = tuple("extra." + k for k in EXTRA_KEYS_1_4) + (
    "extra.items.dropped_by", "events.pickup.via_buy", "episode.outcome")

ZONE_KINDS: tuple[str, ...] = ("buy", "objective", "hazard", "safe", "spawn", "area", "other")
ZONE_SHAPES: tuple[str, ...] = ("circle", "box", "cells")
OBJECTIVE_KINDS: tuple[str, ...] = ("capture_point", "bomb", "flag", "wave", "kill_goal", "collect",
                                    "exit", "match_clock", "other")
OUTCOMES: tuple[str, ...] = ("won", "lost", "unknown")
MOVE_FLAGS: tuple[str, ...] = ("on_ground", "wall_contact", "on_ladder")


def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _is_int(x: Any) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _is_vec3(x: Any) -> bool:
    return isinstance(x, (list, tuple)) and len(x) == 3 and all(_is_num(v) for v in x)


def _is_id(x: Any) -> bool:
    return _is_int(x) or isinstance(x, str)


def claimed_1_4(caps: Mapping[str, Any] | None) -> tuple[str, ...]:
    """The 1.4 claims of a capabilities record. Empty unless ``caps["contract"] == "1.4"``, so a 1.3
    adapter that uses one of these names for its own purpose is never read as claiming it."""
    if not caps or caps.get("contract") != CONTRACT_VERSION_1_4:
        return ()
    obs = caps.get("obs") or {}
    if not isinstance(obs, Mapping):
        return ()
    return tuple(c for c in CLAIMS_1_4 if obs.get(c) is not None and obs.get(c) != "absent")


def _validate_zone(v: Any) -> list[str]:
    p: list[str] = []
    if not isinstance(v, dict):
        return ["extra.zone must be a dict with inside and regions"]
    for k in ("inside", "regions"):
        if k not in v:
            p.append(f"extra.zone.{k} missing (use null when unknown)")
    ins = v.get("inside")
    if ins is not None:
        if not isinstance(ins, list):
            p.append("extra.zone.inside must be a list or null")
        else:
            seen: set[Any] = set()
            for i, r in enumerate(ins):
                if not isinstance(r, dict):
                    p.append(f"extra.zone.inside[{i}] is not a dict")
                    continue
                for k in ("id", "kind", "name"):
                    if k not in r:
                        p.append(f"extra.zone.inside[{i}].{k} missing")
                if not _is_id(r.get("id")):
                    p.append(f"extra.zone.inside[{i}].id must be int or str")
                elif r["id"] in seen:
                    p.append(f"extra.zone.inside[{i}].id {r['id']!r} is not unique")
                else:
                    seen.add(r["id"])
                if r.get("kind") not in ZONE_KINDS:
                    p.append(f"extra.zone.inside[{i}].kind {r.get('kind')!r} not in {ZONE_KINDS}")
                if r.get("name") is not None and not isinstance(r["name"], str):
                    p.append(f"extra.zone.inside[{i}].name must be str or null")
    regs = v.get("regions")
    if regs is not None:
        if not isinstance(regs, list):
            p.append("extra.zone.regions must be a list or null")
        else:
            seen = set()
            for i, r in enumerate(regs):
                if not isinstance(r, dict):
                    p.append(f"extra.zone.regions[{i}] is not a dict")
                    continue
                for k in ("id", "kind", "shape", "center", "radius", "min", "max", "state", "damage_per_s"):
                    if k not in r:
                        p.append(f"extra.zone.regions[{i}].{k} missing (use null)")
                if not _is_id(r.get("id")):
                    p.append(f"extra.zone.regions[{i}].id must be int or str")
                elif r["id"] in seen:
                    p.append(f"extra.zone.regions[{i}].id {r['id']!r} is not unique")
                else:
                    seen.add(r["id"])
                if r.get("kind") not in ZONE_KINDS:
                    p.append(f"extra.zone.regions[{i}].kind {r.get('kind')!r} not in {ZONE_KINDS}")
                if r.get("shape") is not None and r["shape"] not in ZONE_SHAPES:
                    p.append(f"extra.zone.regions[{i}].shape {r['shape']!r} not in {ZONE_SHAPES}")
                for k in ("center", "min", "max"):
                    if r.get(k) is not None and not _is_vec3(r[k]):
                        p.append(f"extra.zone.regions[{i}].{k} must be [x, y, z] or null")
                for k in ("radius", "damage_per_s"):
                    if r.get(k) is not None and not _is_num(r[k]):
                        p.append(f"extra.zone.regions[{i}].{k} must be a number or null")
                if r.get("state") is not None and not isinstance(r["state"], str):
                    p.append(f"extra.zone.regions[{i}].state must be str or null")
                for k in ("footprint_min_xy", "footprint_max_xy"):
                    f = r.get(k)
                    if f is not None and not (isinstance(f, (list, tuple)) and len(f) == 2
                                              and all(_is_num(x) for x in f)):
                        p.append(f"extra.zone.regions[{i}].{k} must be [x, y] or null")
    return p


def _validate_move_state(v: Any) -> list[str]:
    if not isinstance(v, dict):
        return ["extra.move_state must be a dict with on_ground, wall_contact and on_ladder"]
    p: list[str] = []
    for k in MOVE_FLAGS:
        if k not in v:
            p.append(f"extra.move_state.{k} missing (use null when the game does not keep it)")
        elif v[k] is not None and not isinstance(v[k], bool):
            p.append(f"extra.move_state.{k} must be bool or null")
    if v.get("mode") is not None and not isinstance(v["mode"], str):
        p.append("extra.move_state.mode must be str or null")
    return p


def _validate_objective(v: Any) -> list[str]:
    if not isinstance(v, list):
        return ["extra.objective must be a list"]
    p: list[str] = []
    seen: set[Any] = set()
    for i, r in enumerate(v):
        if not isinstance(r, dict):
            p.append(f"extra.objective[{i}] is not a dict")
            continue
        for k in ("id", "kind", "progress", "timer_s", "owner", "state"):
            if k not in r:
                p.append(f"extra.objective[{i}].{k} missing (use null)")
        if not _is_id(r.get("id")):
            p.append(f"extra.objective[{i}].id must be int or str")
        elif r["id"] in seen:
            p.append(f"extra.objective[{i}].id {r['id']!r} is not unique")
        else:
            seen.add(r["id"])
        if r.get("kind") not in OBJECTIVE_KINDS:
            p.append(f"extra.objective[{i}].kind {r.get('kind')!r} not in {OBJECTIVE_KINDS}")
        pr = r.get("progress")
        if pr is not None and not (_is_num(pr) and 0.0 <= pr <= 1.0):
            p.append(f"extra.objective[{i}].progress must be a number in [0, 1] or null")
        ts = r.get("timer_s")
        if ts is not None and not _is_num(ts):
            p.append(f"extra.objective[{i}].timer_s must be a number or null")
        if r.get("owner") is not None and not _is_id(r["owner"]):
            p.append(f"extra.objective[{i}].owner must be an actor id, a team name or null")
        if r.get("state") is not None and not isinstance(r["state"], str):
            p.append(f"extra.objective[{i}].state must be str or null")
        for k in ("count", "goal"):
            # optional: the game's own counter and target for a count goal (kills, waves, items)
            if r.get(k) is not None and not (_is_int(r[k]) and r[k] >= 0):
                p.append(f"extra.objective[{i}].{k} must be a non negative int or null")
    return p


def _validate_streak(v: Any) -> list[str]:
    if not isinstance(v, dict):
        return ["extra.streak must be a dict with life_kills, death_streak and announced"]
    p: list[str] = []
    for k in ("life_kills", "death_streak", "announced"):
        if k not in v:
            p.append(f"extra.streak.{k} missing")
    for k in ("life_kills", "death_streak"):
        x = v.get(k)
        if x is not None and not (_is_int(x) and x >= 0):
            p.append(f"extra.streak.{k} must be a non negative int or null")
    an = v.get("announced")
    if not (isinstance(an, list) and all(isinstance(s, str) for s in an)):
        p.append("extra.streak.announced must be a list of strings")
    return p


_EXTRA_VALIDATORS = {"zone": _validate_zone, "move_state": _validate_move_state,
                     "objective": _validate_objective, "streak": _validate_streak}


def validate_extra_1_4(obs: Any, keys: Iterable[str] = EXTRA_KEYS_1_4, *, require: bool = False) -> list[str]:
    """Check the 1.4 extra keys named in ``keys``. Absent is fine unless ``require``."""
    if not isinstance(obs, dict) or not isinstance(obs.get("extra"), dict):
        return ["extra must be a dict"]
    p: list[str] = []
    ex = obs["extra"]
    for k in keys:
        if k not in EXTRA_KEYS_1_4:
            p.append(f"extra.{k} is not a contract 1.4 extra key")
            continue
        if k not in ex:
            if require:
                p.append(f"extra.{k} declared but missing")
            continue
        p.extend(_EXTRA_VALIDATORS[k](ex[k]))
    return p


def validate_buy_events(obs: Any) -> list[str]:
    """``pickup`` events with ``detail.via == "buy"`` carry ``item`` (str) and ``price`` (number or
    null). ``amount`` keeps its 1.3 pickup meaning and is never the price."""
    p: list[str] = []
    for i, e in enumerate(obs.get("events") or []):
        d = e.get("detail") if isinstance(e, dict) else None
        if not (isinstance(d, dict) and d.get("via") == "buy"):
            continue
        if e.get("type") != "pickup":
            p.append(f"events[{i}] has detail.via buy but type {e.get('type')!r}, not pickup")
        if not isinstance(d.get("item"), str):
            p.append(f"events[{i}].detail.item must be str for a buy")
        if "price" not in d:
            p.append(f"events[{i}].detail.price missing for a buy (use null)")
        elif d["price"] is not None and not _is_num(d["price"]):
            p.append(f"events[{i}].detail.price must be a number or null")
    return p


def validate_outcome(obs: Any) -> list[str]:
    ep = obs.get("episode") if isinstance(obs, dict) else None
    if not isinstance(ep, dict):
        return ["episode must be a dict"]
    if "outcome" not in ep:
        return ["episode.outcome declared but missing"]
    o = ep["outcome"]
    if ep.get("done") is True:
        if o not in OUTCOMES:
            return [f"episode.outcome must be one of {OUTCOMES} when done, got {o!r}"]
    elif o is not None:
        return [f"episode.outcome must be null while the episode runs, got {o!r}"]
    return []


def validate_dropped_by(obs: Any, seen_ids: set[Any] | None = None) -> list[str]:
    """``extra.items[*].dropped_by`` is "self", an actor id seen in this episode, or null. With
    ``seen_ids`` None only the type is checked."""
    p: list[str] = []
    items = (obs.get("extra") or {}).get("items") if isinstance(obs, dict) else None
    if not isinstance(items, list):
        return ["extra.items.dropped_by declared but extra.items is missing"]
    for i, r in enumerate(items):
        if not isinstance(r, dict):
            continue
        if "dropped_by" not in r:
            p.append(f"extra.items[{i}].dropped_by missing (use null)")
            continue
        v = r["dropped_by"]
        if v is None:
            continue
        if not _is_id(v):
            p.append(f"extra.items[{i}].dropped_by must be a string, an actor id or null")
        elif v != "self" and seen_ids is not None and v not in seen_ids:
            p.append(f"extra.items[{i}].dropped_by {v!r} is not self or an actor seen this episode")
    return p


def unclaimed_1_4(obs: Any, caps: Mapping[str, Any] | None) -> list[str]:
    """For a 1.4 record: a 1.4 key present in the observation but NOT claimed would pass stripping
    into the 1.3 observation the policy and coach see. Each one is a problem."""
    if not caps or caps.get("contract") != CONTRACT_VERSION_1_4 or not isinstance(obs, dict):
        return []
    claims = set(claimed_1_4(caps))
    p: list[str] = []
    ex = obs.get("extra") if isinstance(obs.get("extra"), dict) else {}
    for k in EXTRA_KEYS_1_4:
        if k in ex and "extra." + k not in claims:
            p.append(f"extra.{k} is present but not claimed, so stripping would leave it in the 1.3 observation")
    ep = obs.get("episode")
    if isinstance(ep, dict) and "outcome" in ep and "episode.outcome" not in claims:
        p.append("episode.outcome is present but not claimed")
    if "extra.items.dropped_by" not in claims and isinstance(ex.get("items"), list) and any(
            isinstance(r, dict) and "dropped_by" in r for r in ex["items"]):
        p.append("extra.items[*].dropped_by is present but not claimed")
    for i, e in enumerate(obs.get("events") or []):
        d = e.get("detail") if isinstance(e, dict) else None
        if isinstance(d, dict) and d.get("via") == "buy" and "c14" not in d and "events.pickup.via_buy" not in claims:
            p.append(f"events[{i}] is a buy pickup but via_buy is not claimed and the event is not marked")
    return p


def validate_obs_1_4(obs: Any, caps: Mapping[str, Any] | None,
                     seen_ids: set[Any] | None = None) -> list[str]:
    """Full 1.4 check of one observation: the 1.3 schema (with the 1.3 extra keys the adapter
    claims) on the STRIPPED observation, then every 1.4 claim of ``caps`` on the full one."""
    from .contract import declared_extra_keys
    p = validate_obs(strip_1_4(obs, caps), declared_extra_keys(caps))
    claims = claimed_1_4(caps)
    p.extend(unclaimed_1_4(obs, caps))
    ex_keys = [c[len("extra."):] for c in claims if c[len("extra."):] in EXTRA_KEYS_1_4]
    p.extend(validate_extra_1_4(obs, ex_keys, require=True))
    p.extend(validate_buy_events(obs))       # any buy event must be well formed, claimed or not
    if "episode.outcome" in claims:
        p.extend(validate_outcome(obs))
    if "extra.items.dropped_by" in claims:
        p.extend(validate_dropped_by(obs, seen_ids))
    return p


class EpisodeValidator14:
    """Validates every observation of one episode, tracking the actor ids seen (for dropped_by) and
    the step at which ``episode.outcome`` became non null."""

    def __init__(self, caps: Mapping[str, Any] | None) -> None:
        self.caps = caps
        self.seen: set[Any] = set()
        self.steps = 0
        self.outcome: str | None = None
        self.outcome_step: int | None = None
        self.problems: list[tuple[int, str]] = []

    def __call__(self, obs: Mapping[str, Any]) -> list[str]:
        for a in obs.get("actors") or []:
            if isinstance(a, dict) and "id" in a:
                self.seen.add(a["id"])
        p = validate_obs_1_4(obs, self.caps, self.seen)
        o = (obs.get("episode") or {}).get("outcome")
        if o is not None and self.outcome_step is None:
            self.outcome, self.outcome_step = o, self.steps
        self.problems.extend((self.steps, x) for x in p)
        self.steps += 1
        return p


# ----------------------------------------------------------------- stripping (ruling 2)

#: An adapter may add unclaimed DIAGNOSTIC keys under the group, named ``extra.c14_<name>`` (for
#: example the state of a zoom latch). They are telemetry only, never claimed, and stripped.
DIAG_PREFIX = "c14_"

def strip_1_4(obs: Any, caps: Mapping[str, Any] | None = None) -> Any:
    """The exact 1.3 observation: a deep copy with every 1.4 addition removed.

    Removed: the 1.4 ``extra`` keys and ``episode.outcome`` when ``caps`` claims them (all of them
    when ``caps`` is None), ``dropped_by`` from ``extra.items`` rows when claimed, and inside events
    every addition carrying the ``detail["c14"]`` mark (a whole event, or the listed detail keys and
    the mark). A 1.3 observation comes back equal to itself.
    """
    if not isinstance(obs, dict):
        return obs
    out = copy.deepcopy(obs)
    if caps is None:
        claims = set(CLAIMS_1_4)
    else:
        claims = set(claimed_1_4(caps))
    ex = out.get("extra")
    if isinstance(ex, dict):
        if caps is None or caps.get("contract") == CONTRACT_VERSION_1_4:
            for k in [k for k in ex if isinstance(k, str) and k.startswith(DIAG_PREFIX)]:
                ex.pop(k)
        for k in EXTRA_KEYS_1_4:
            if "extra." + k in claims:
                ex.pop(k, None)
        if "extra.items.dropped_by" in claims and isinstance(ex.get("items"), list):
            for r in ex["items"]:
                if isinstance(r, dict):
                    r.pop("dropped_by", None)
    ep = out.get("episode")
    if "episode.outcome" in claims and isinstance(ep, dict):
        ep.pop("outcome", None)
    evs = out.get("events")
    if isinstance(evs, list):
        kept = []
        for e in evs:
            d = e.get("detail") if isinstance(e, dict) else None
            if isinstance(d, dict) and "c14" in d:
                mark = d["c14"]
                if mark == "event":
                    continue
                for k in (mark if isinstance(mark, list) else []):
                    d.pop(k, None)
                d.pop("c14", None)
            kept.append(e)
        out["events"] = kept
    return out


def new_event(type: str, tick: int, source: Any = None, target: Any = None,
              amount: float | None = None, detail: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """An event added WHOLE by a 1.4 adapter (marked so ``strip_1_4`` removes it)."""
    if type not in EVENT_TYPES:
        raise ValueError(f"event type {type!r} not in EVENT_TYPES")
    d = dict(detail or {})
    d["c14"] = "event"
    return {"type": type, "tick": int(tick), "source": source, "target": target,
            "amount": amount, "detail": d}


# ----------------------------------------------------------------- capabilities

def mark_caps_1_4(caps: dict[str, Any], *, claims: Mapping[str, str], zoom: bool = False,
                  drop: bool = False, zoom_fov_live: str | None = None,
                  notes: str = "") -> dict[str, Any]:
    """Stamp a 1.4 capabilities record (fix group ``contract_1_4`` on). ``claims`` maps a claim name of
    CLAIMS_1_4 to its source note (the game's own signal). Each claim is entered in ``caps["obs"]`` as
    "authoritative". ``zoom`` may be True only with ``zoom_fov_live``, the evidence that
    ``self.fov_deg`` follows the live camera field of view (ruling 6)."""
    bad = [c for c in claims if c not in CLAIMS_1_4]
    if bad:
        raise ValueError(f"not contract 1.4 claims: {bad}")
    if zoom and not zoom_fov_live:
        raise ValueError("zoom may be declared only with evidence that self.fov_deg is live (ruling 6)")
    caps["contract"] = CONTRACT_VERSION_1_4
    caps["actions_1_4"] = {"zoom": bool(zoom), "drop": bool(drop)}
    for c in claims:
        caps["obs"][c] = "authoritative"
    caps["contract_1_4"] = {"version": C14_VERSION, "sources": dict(claims),
                            "zoom_fov_live": zoom_fov_live, "notes": notes}
    return caps


def validate_capabilities_1_4(caps: Any) -> list[str]:
    """``base.validate_capabilities`` plus the 1.4 keys. A record without ``contract`` "1.4" is a
    1.3 record and only the base check applies."""
    from .base import validate_capabilities
    p = validate_capabilities(caps)
    if not isinstance(caps, dict) or caps.get("contract") is None:
        return p
    if caps.get("contract") != CONTRACT_VERSION_1_4:
        return p + [f"contract {caps.get('contract')!r} is not {CONTRACT_VERSION_1_4!r}"]
    a = caps.get("actions_1_4")
    if not isinstance(a, dict) or set(a) != set(NEW_ACTION_FIELDS) or not all(
            isinstance(v, bool) for v in a.values()):
        p.append("actions_1_4 must map exactly zoom and drop to bool")
    if set(caps.get("actions") or {}) != set(ACTION_FIELDS):
        p.append("actions must keep its 1.3 shape (zoom and drop go in actions_1_4)")
    meta = caps.get("contract_1_4")
    if not isinstance(meta, dict) or not isinstance(meta.get("sources"), dict):
        p.append("contract_1_4 must carry the sources of every claim")
    else:
        for c in claimed_1_4(caps):
            if not meta["sources"].get(c):
                p.append(f"claim {c} has no source note")
    obs = caps.get("obs") or {}
    if (obs.get("extra.items.dropped_by") not in (None, "absent")
            and obs.get("extra.items") in (None, "absent")):
        p.append("extra.items.dropped_by is claimed without extra.items")
    if isinstance(a, dict) and a.get("zoom") is True:
        hl = caps.get("humanlike") or {}
        if not hl.get("fov_deg") or obs.get("self.fov_deg") in (None, "absent"):
            p.append("zoom declared but the adapter does not report self.fov_deg (ruling 6)")
        if not (isinstance(meta, dict) and meta.get("zoom_fov_live")):
            p.append("zoom declared without evidence that self.fov_deg is live (ruling 6)")
    return p


def zoom_fov_check(stream: Iterable[tuple[Mapping[str, Any], Mapping[str, Any]]]) -> dict[str, Any]:
    """Ruling 6 runtime test over ``(action_dict, next_obs)`` pairs of one run: the field of view seen
    while zoom is held must at some step be smaller than the smallest field of view seen with zoom
    released. Returns the verdict and the numbers."""
    held, free = [], []
    for a, o in stream:
        f = ((o or {}).get("self") or {}).get("fov_deg")
        if not _is_num(f):
            continue
        (held if (a or {}).get("zoom") else free).append(float(f))
    ok = bool(held and free and min(held) < min(free) - 1e-6)
    return {"ok": ok, "held_min": min(held) if held else None, "free_min": min(free) if free else None,
            "held_n": len(held), "free_n": len(free)}
