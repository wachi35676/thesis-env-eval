"""A counting only body for coach v3, and the common counting code it shares with the
general fighter (FIGHTER spec section 9, revision R4).

``CountingCoachV3`` has the constructor arguments and the interface of ``GenericCoachV3``.
It holds an inner ``GenericCoachV3`` (composition, not a subclass), passes every call
straight through and returns the inner coach's action object itself. It counts beside the
inner coach and never writes to it: the counters only read the observation it is handed,
the action the inner coach returned, the inner coach's beliefs (``b``), its rule name
(``last_trace["rule"]``), its own cell function and its visit map. They draw nothing from
the coach's random generator and call no method with side effects. ``last_trace``, ``trace``
and every other attribute are the inner coach's. This file does not import the fighter.

Still ONE generic coach. No game name and no per game branch appears below.

READINGS.  ``readings(final_obs=None)`` returns a JSON serialisable dict with exactly the
keys in ``READINGS_KEYS``, here only ``common``. Counts only, never a position, an enemy id,
an event detail or any text taken from the game. Reset by ``reset``.

  common                   the block both bodies carry, built by ``CommonCounter``:
    alive_steps            steps the coach believed itself alive (``b["alive"]``)
    dead_steps             the other steps
    enemy_perceived_steps  alive steps with a perceived enemy (``b["enemy"]`` not None)
    aim_offered_steps      alive steps whose returned action had aim 1 with an enemy perceived
                           and ``b["weapon_state"] == "ok"``
    move_commanded_steps   alive steps whose returned action had a move (not MOVE_NONE)
    still_steps            alive steps with an enemy perceived and no move commanded
    own_hurts              damage_taken events in the observation of an alive step
    own_deaths             own deaths seen: the alive flag going false after an alive step,
                           or a death event with target self, once per death. With
                           ``final_obs`` a death shown only by the last observation of the
                           episode is added, once, without changing the counters
    new_cells              alive steps that entered a cell of the coach's own cell function
                           that had no entry in its visit map before the step
    steps_by_rule          alive steps by the rule id in ``last_trace["rule"]``, one of the
                           coach's own rule ids (anything else would read "other")
    own_hit_steps          alive steps whose observation carries at least one event of type
                           damage_dealt, hit or kill with source "self", the same test the
                           fighter's fire window uses for own hits (``own_hit``). Several
                           such events on one step count once (revision R7-2)
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..contract import MOVE_NONE, Action
from . import coach_v2 as V2
from . import coach_v3 as V3
from .coach_v2 import _xyz
from .coach_v3 import GenericCoachV3, NavHint

COUNTING_VERSION = "counting-coach-v3-r7-2"

#: The keys of the common block, a closed list (R4-5).
COMMON_KEYS: tuple[str, ...] = (
    "alive_steps", "dead_steps", "enemy_perceived_steps", "aim_offered_steps", "move_commanded_steps",
    "still_steps", "own_hurts", "own_deaths", "new_cells", "steps_by_rule", "own_hit_steps")
#: The event types that are an own hit when their source is "self" (R7-2). The fighter's
#: fire window tests the same tuple and the same source word, and a test holds the two equal.
OWN_HIT_TYPES: tuple[str, ...] = ("damage_dealt", "hit", "kill")
#: The keys of ``CountingCoachV3.readings()``, a closed list.
READINGS_KEYS: tuple[str, ...] = ("common",)
#: The word for a rule id or reason that is not on the coach's own list.
OTHER = "other"


def coach_fingerprint() -> str:
    """sha256 of this file, ``coach_v3.py`` and ``coach_v2.py``."""
    h = hashlib.sha256(Path(__file__).read_bytes())
    h.update(Path(V3.__file__).read_bytes())
    h.update(Path(V2.__file__).read_bytes())
    return h.hexdigest()


# ---------------------------------------------------------------------- pure readers
def obs_alive(obs: Mapping[str, Any] | None) -> bool:
    """The alive flag as the coaches read it: anything but an explicit False is alive."""
    obs = obs or {}
    s = obs.get("self") if isinstance(obs.get("self"), Mapping) else {}
    return s.get("alive") is not False


def obs_events(obs: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    """The dict events of an observation, as the fighter reads them."""
    obs = obs or {}
    ev = obs.get("events")
    return [e for e in ev if isinstance(e, dict)] if isinstance(ev, (list, tuple)) else []


def death_event(evs: Iterable[Mapping[str, Any]]) -> bool:
    return any(e.get("type") == "death" and e.get("target") == "self" for e in evs)


def respawn_self(evs: Iterable[Mapping[str, Any]]) -> bool:
    return any(e.get("type") == "respawn" and e.get("target") == "self" for e in evs)


def own_hit(evs: Iterable[Mapping[str, Any]]) -> bool:
    """True when at least one event is an own hit: type in ``OWN_HIT_TYPES`` and source
    exactly "self" (R7-2)."""
    return any(e.get("type") in OWN_HIT_TYPES and e.get("source") == "self" for e in evs)


def hurts(evs: Iterable[Mapping[str, Any]]) -> int:
    """The number of damage_taken events (any source)."""
    return sum(1 for e in evs if e.get("type") == "damage_taken")


def cell_probe(coach: Any, obs: Mapping[str, Any] | None) -> tuple[Any, Any]:
    """Before the coach perceives: (cell, its visit entry) of the reported position on an
    alive step with a position, else (None, None). Reads the coach's cell function and
    visit map only."""
    obs = obs or {}
    s = obs.get("self") if isinstance(obs.get("self"), Mapping) else {}
    pos = _xyz(s.get("pos"))
    if s.get("alive") is False or pos is None:
        return None, None
    c = coach.cell(pos)
    return c, coach.visits.get(c)


def entered_new(coach: Any, probe: tuple[Any, Any] | None) -> bool:
    """After the coach perceived: the probed cell had no visit entry before and has one now."""
    if probe is None or probe[0] is None:
        return False
    return not probe[1] and coach.visits.get(probe[0], 0) > 0


# ---------------------------------------------------------------------- the common block
class CommonCounter:
    """The common block of R4-5, the same code for both bodies. ``step`` is called once
    per control step after the coach acted. It writes only to its own counters."""

    def __init__(self, rules: Iterable[str]) -> None:
        self.rules = frozenset(rules)
        self.reset()

    def reset(self) -> None:
        self.c: dict[str, Any] = {k: 0 for k in COMMON_KEYS}
        self.c["steps_by_rule"] = {}
        self.prev_alive: bool | None = None          # the coach's alive belief of the step before
        self.dead = False                            # an own death seen, not yet alive again

    def step(self, coach: Any, obs: Mapping[str, Any] | None, action: Action,
             probe: tuple[Any, Any] | None) -> None:
        c, b = self.c, coach.b
        alive = bool(b.get("alive"))
        evs = obs_events(obs)
        if alive and (self.dead or respawn_self(evs)):
            self.dead = False                        # a new life
        dev = death_event(evs)
        if not alive or dev:
            if not self.dead and (dev or self.prev_alive is True):
                c["own_deaths"] += 1
            self.dead = True
        self.prev_alive = alive
        if not alive:
            c["dead_steps"] += 1
            return
        c["alive_steps"] += 1
        enemy = b.get("enemy") is not None
        moved = action.move != MOVE_NONE
        c["enemy_perceived_steps"] += int(enemy)
        c["aim_offered_steps"] += int(action.aim == 1 and enemy and b.get("weapon_state") == "ok")
        c["move_commanded_steps"] += int(moved)
        c["still_steps"] += int(enemy and not moved)
        c["own_hurts"] += hurts(evs)
        c["new_cells"] += int(entered_new(coach, probe))
        c["own_hit_steps"] += int(own_hit(evs))      # R7-2: once per step
        rule = (getattr(coach, "last_trace", None) or {}).get("rule")
        key = rule if rule in self.rules else OTHER
        c["steps_by_rule"][key] = c["steps_by_rule"].get(key, 0) + 1

    def final_death(self, final_obs: Mapping[str, Any] | None) -> bool:
        """R4-3: the last observation shows a death the coach has not seen, while it last
        saw itself alive. A pure query."""
        if final_obs is None:
            return False
        shown = not obs_alive(final_obs) or death_event(obs_events(final_obs))
        return shown and not self.dead and self.prev_alive is True

    def readings(self, final_obs: Mapping[str, Any] | None = None) -> dict[str, Any]:
        out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in self.c.items()}
        if self.final_death(final_obs):
            out["own_deaths"] += 1
        return out


# ---------------------------------------------------------------------- the counting body
class CountingCoachV3:
    """``GenericCoachV3`` with counters beside it. Same constructor and interface."""

    name = "coach"
    _OWN = frozenset(("inner", "_counter", "_probe"))

    def __init__(self, caps: Mapping[str, Any] | None = None, seed: int = 0,
                 keep_trace: bool = False, nav_hint: NavHint | None = None) -> None:
        object.__setattr__(self, "inner", GenericCoachV3(caps, seed=seed, keep_trace=keep_trace,
                                                         nav_hint=nav_hint))
        object.__setattr__(self, "_counter", CommonCounter(V3.RULES))
        object.__setattr__(self, "_probe", None)

    # every attribute not defined here is the inner coach's, read and written
    def __getattr__(self, k: str) -> Any:
        if k in CountingCoachV3._OWN:
            raise AttributeError(k)
        return getattr(self.inner, k)

    def __setattr__(self, k: str, v: Any) -> None:
        if k in CountingCoachV3._OWN:
            object.__setattr__(self, k, v)
        else:
            setattr(self.inner, k, v)

    def configure(self, caps: Mapping[str, Any] | None) -> "CountingCoachV3":
        self.inner.configure(caps)
        return self

    def set_nav_hint(self, hint: NavHint | None) -> None:
        self.inner.set_nav_hint(hint)

    def reset(self, seed: int | None = None) -> None:
        self.inner.reset(seed)
        self._cnt_reset()

    def __call__(self, obs: Mapping[str, Any] | None) -> Action:
        return self.act(obs)

    def act(self, obs: Mapping[str, Any] | None) -> Action:
        self._cnt_before(obs)
        a = self.inner(obs)
        self._cnt_after(obs, a)
        return a

    # ------------------------------------------------------------------ counting only
    def _cnt_reset(self) -> None:
        self._counter.reset()
        object.__setattr__(self, "_probe", None)

    def _cnt_before(self, obs: Mapping[str, Any] | None) -> None:
        object.__setattr__(self, "_probe", cell_probe(self.inner, obs))

    def _cnt_after(self, obs: Mapping[str, Any] | None, a: Action) -> None:
        self._counter.step(self.inner, obs, a, self._probe)

    def readings(self, final_obs: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The counters of the episode so far (see READINGS above). Calling it changes
        nothing, so calling it twice never counts twice."""
        out = {"common": self._counter.readings(final_obs)}
        assert tuple(out) == READINGS_KEYS
        return out


__all__ = ["CountingCoachV3", "CommonCounter", "COMMON_KEYS", "READINGS_KEYS", "COUNTING_VERSION",
           "cell_probe", "entered_new", "obs_alive", "obs_events", "death_event", "respawn_self", "hurts",
           "own_hit", "OWN_HIT_TYPES",
           "coach_fingerprint"]
