"""The one key debounce of experiment R-1. Standard library only.

Why (JUDGEMENT-2026-11-15.md section 1.4). ``Action.random`` and an untrained network with
independent on or off heads press ``next_weapon`` and ``reload`` on about half of all steps.
On OpenArena, with the machinegun in hand and the trigger pressed, no shot leaves on the step
of a ``next_weapon`` press or the step after, 0.23 two steps after, 0.57 at three, 0.85 at four,
0.97 at five. In a mix at weight 0.5 that frees the coach's gun on a third of steps or fewer,
so a trained network that merely learned to leave the switch key alone would make the mix beat
the noise control for a trivial reason. The judgement's rule: the SAME debounce must sit in
front of every arm. R-1 applies it to every body and arm (coach, random, the untrained bodies,
the network, the mix, the noise control), as the last step before the human-like layer.

What it does, and the source of each number (explorer D, ``ufa/reflex_explore/D/recipe.py``):

  SWITCH_STEPS = 8    after a ``next_weapon`` press that is let through, no further press for
                      the next 7 steps (let through again on the 8th, 1.07 s). D: "the slowest
                      weapon draw read so far is 1.0 s (Sandstorm)". The OpenArena table above
                      reaches 0.97 at five steps
  RELOAD_STEPS = 16   after a ``reload`` press that is let through, none for the next 15 steps
                      (2.13 s). D: "the USP reload in Sandstorm is 2.2 s"
  full magazine       a ``reload`` press is dropped when the weapon in hand shows a magazine at
                      the largest value seen for that weapon in this episode (D's rule. D kept one
                      running maximum over all weapons; R-1 keeps one per weapon name, an
                      ASSUMPTION that is stricter only after a switch to a smaller magazine)

Nothing else is touched. Fire, look, aim and movement pass unchanged. D's wrapper also releases
a one shot per press trigger after a shot; R-1 keeps that inside the track mode interface
(``ufa.reflex.track``) and inside the pinned aim macro, where it already lives, because it is
about how a click weapon is used and not about a key that jams the gun.

Identity. ``DEBOUNCE`` is the one specification every arm uses (a frozen object, compared with
``is`` by the tests). ``OFF`` turns it off: ``KeyDebounce(OFF).filter(a, obs) is a`` for every
action, so a run with the debounce off is byte for byte the run without the wrapper.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from ..contract import Action

SWITCH_STEPS: int = 8
RELOAD_STEPS: int = 16


@dataclass(frozen=True)
class DebounceSpec:
    enabled: bool = True
    switch_steps: int = SWITCH_STEPS
    reload_steps: int = RELOAD_STEPS
    drop_reload_on_full: bool = True
    label: str = "r1-debounce-v1"


#: THE debounce of R-1. Every arm is built with this very object.
DEBOUNCE: DebounceSpec = DebounceSpec()
#: The debounce switched off: the identity on actions.
OFF: DebounceSpec = DebounceSpec(enabled=False, label="off")


class KeyDebounce:
    """Stateful per body and per episode. ``reset()`` at every episode start."""

    def __init__(self, spec: DebounceSpec = DEBOUNCE) -> None:
        self.spec = spec
        self.counters = {"steps": 0, "switch_pressed": 0, "switch_suppressed": 0, "reload_pressed": 0,
                         "reload_suppressed": 0, "reload_full_suppressed": 0}
        self.reset()

    def reset(self) -> None:
        self.since_switch = 10 ** 6
        self.since_reload = 10 ** 6
        self.mag_max: dict[str, float] = {}
        self.last: dict[str, Any] = {}

    def filter(self, action: Action, obs: Mapping[str, Any] | None) -> Action:
        """The action as the layer will receive it. With the spec off: ``action`` itself."""
        if not self.spec.enabled:
            return action
        self.counters["steps"] += 1
        nw, rl = int(action.next_weapon), int(action.reload)
        s = (obs or {}).get("self") or {}
        mag = s.get("ammo_mag")
        wpn = str(s.get("weapon"))
        full = False
        if isinstance(mag, (int, float)) and not isinstance(mag, bool):
            prev = self.mag_max.get(wpn)
            self.mag_max[wpn] = max(float(mag), prev if prev is not None else float(mag))
            full = prev is not None and float(mag) >= self.mag_max[wpn]
        sup = {}
        if nw:
            self.counters["switch_pressed"] += 1
            if self.since_switch < self.spec.switch_steps:
                nw = 0
                self.counters["switch_suppressed"] += 1
                sup["next_weapon"] = "debounce"
        if rl:
            self.counters["reload_pressed"] += 1
            if self.since_reload < self.spec.reload_steps:
                rl = 0
                self.counters["reload_suppressed"] += 1
                sup["reload"] = "debounce"
            elif self.spec.drop_reload_on_full and full:
                rl = 0
                self.counters["reload_full_suppressed"] += 1
                sup["reload"] = "full"
        self.since_switch = 1 if nw else self.since_switch + 1
        self.since_reload = 1 if rl else self.since_reload + 1
        self.last = sup
        if nw == action.next_weapon and rl == action.reload:
            return action
        return action.replace(next_weapon=nw, reload=rl)
