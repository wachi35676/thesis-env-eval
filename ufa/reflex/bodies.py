"""Every body and arm of R-1, each an ``Arm``: a policy plus a ``KeyDebounce`` built from a spec.

Which bodies carry the debounce follows the judgement exactly (amended 2026-11-15, review P1-4,
see the comment above ``BODIES``): every network body, and the network half of the mix and of the
noise control, carry the ONE object ``DEBOUNCE``; the coach arms of the aim swap run as shipped.

``aim_version`` says which aim helper the layer must carry while the body plays
(``ufa.reflex.aim_v2``). The worker sets it before the body's episodes.

Bodies (``BODIES``):

  coach_helper       coach_v2 as shipped, aim helper 1.0 (the pinned helper)
  coach_lead3        coach_v2 as shipped, aim helper 2.0 (lead, the pinned 3 degree trigger)
  coach_lead_range   coach_v2 as shipped, aim helper 2.0-range (lead, range trigger)
  random             the contract's random arm (``ufa.coach.coach.RandomBody``)
  h8blind            the H8 action heads drawn uniformly (the H8 network before training)
  h8blind_raw        the same with the debounce OFF (the reference; the only OFF body)
  holdaim            ``aim`` on every step and nothing else (the ceiling of the helper)
  track_trained      the trained track network (``ckpt``)
  track_untrained    the SAME network before its first update (its own untrained self)
  track_rule_aim     the trained network, with view and trigger overridden by the hand lead
                     rule whenever an enemy is perceived: aim helper 2.0 (fixed 3 degree gate),
  track_rule_aim_range   the same with 2.0-range (range trigger), and
  track_rule_aim_open    the same with 2.0-open (fire on every perceived step), review P0-1
  mix                coach_v2 and the trained network, chosen per step with weight 0.5
  noise_control      the same mix with the untrained network (arm Z)

Mix and noise control are not run by R-1. They are here so that the wiring the mix test will
use is the wiring the debounce test checks.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

import numpy as np

from ..aim import perceivable_targets
from ..contract import Action
from .debounce import DEBOUNCE, OFF, DebounceSpec, KeyDebounce


class Arm:
    """``reset(seed)`` then ``obs -> Action``. The action is the policy's, through the debounce."""

    def __init__(self, name: str, policy: Any, spec: DebounceSpec, aim_version: str = "1.0") -> None:
        self.name = name
        self.policy = policy
        self.debounce = KeyDebounce(spec)
        self.aim_version = aim_version
        self.info: dict[str, Any] = {}

    def reset(self, seed: int) -> None:
        self.debounce.reset()
        self.policy.reset(seed)

    def __call__(self, obs: Mapping[str, Any]) -> Action:
        a = self.policy(obs)
        out = self.debounce.filter(a, obs)
        self.info = {"debounce": dict(self.debounce.last)}
        pi = getattr(self.policy, "info", None)
        if pi:
            self.info["body"] = pi
        return out


# ---------------------------------------------------------------- simple bodies
class HoldAim:
    def reset(self, seed: int) -> None:
        pass

    def __call__(self, obs: Mapping[str, Any]) -> Action:
        return Action(aim=1)


class H8Blind:
    """The H8 action heads drawn uniformly (``ufa.pilot.ppo_h8.to_action``)."""

    def __init__(self) -> None:
        from ..pilot import ppo_h8
        self._to_action, self._sizes = ppo_h8.to_action, list(ppo_h8.SIZES)
        self.reset(0)

    def reset(self, seed: int) -> None:
        self.rng = random.Random(f"r1-h8-blind-{int(seed)}")

    def __call__(self, obs: Mapping[str, Any]) -> Action:
        return self._to_action([self.rng.randrange(n) for n in self._sizes])


class _Seeded:
    """Adapts a body whose ``reset`` takes a seed keyword to the Arm interface."""

    def __init__(self, body: Any) -> None:
        self.body = body

    def reset(self, seed: int) -> None:
        self.body.reset(seed)

    def __call__(self, obs: Mapping[str, Any]) -> Action:
        return self.body(obs)


class TrackPolicy:
    """A track network as a body. ``rule_aim`` overrides view and trigger whenever an enemy is
    perceived: the action becomes ``aim`` 1 with turn, pitch and look cleared, and the layer carries
    the helper version of the body (2.0 fixed gate, 2.0-range or 2.0-open), so that rule aims and
    fires. The override is the same for all three copies; only the layer's trigger differs. Movement and keys stay the
    network's. Samples (never greedy) with a per episode seeded generator."""

    def __init__(self, ckpt: str | Path, caps: Mapping[str, Any], deb: KeyDebounce, *, untrained: bool = False,
                 rule_aim: bool = False) -> None:
        from ..pilot.shared import scales_from_caps
        from .track import TrackBody, load_net
        self.net, st = load_net(Path(ckpt), untrained=untrained)
        sc = scales_from_caps(caps)
        self.body = TrackBody(caps, deb, sc["pos_scale"], sc["vel_scale"])
        self.ckpt, self.untrained, self.rule_aim = str(ckpt), untrained, rule_aim
        self.steps_trained = 0 if untrained else int(st["steps"])
        self.info: dict[str, Any] = {}
        self.reset(0)

    def reset(self, seed: int) -> None:
        self.body.reset(int(seed))
        self.rng = np.random.default_rng([int(seed), 77])

    def __call__(self, obs: Mapping[str, Any]) -> Action:
        from .track import sample
        heads, _, _ = sample(self.net, self.body.vec(obs), self.rng)
        a = self.body.act(heads, obs)
        self.info = {"heads": heads}
        if self.rule_aim:
            a, used = rule_aim_override(a, obs)
            if used:
                self.info["rule_aim"] = True
        return a


def rule_aim_override(a: Action, obs: Mapping[str, Any]) -> tuple[Action, bool]:
    """The override of every rule aimed copy: with a perceived enemy, view and trigger go to the
    layer's aim helper (``aim`` 1, turn, pitch and look cleared, fire left to the helper); movement
    and keys stay the body's own. Without one, the body's action unchanged."""
    if perceivable_targets(obs if obs.get("perceived") is not None else {}):
        return a.replace(aim=1, turn=0, pitch=0, look=None, fire=0), True
    return a, False


class Mix:
    """Coach and network chosen per step with probability ``w`` for the coach (Stage 3 mixture in
    probability space, one component per step). Both components see every observation."""

    def __init__(self, coach: Any, net: Any, w: float = 0.5, seed: int = 0) -> None:
        if not 0.0 <= w <= 1.0:
            raise ValueError(w)
        self.coach, self.net, self.w = coach, net, float(w)
        self.reset(seed)

    def reset(self, seed: int) -> None:
        self.coach.reset(seed)
        self.net.reset(seed)
        self.rng = random.Random(f"r1-mix-{int(seed)}")
        self.info: dict[str, Any] = {}

    def __call__(self, obs: Mapping[str, Any]) -> Action:
        ca, na = self.coach(obs), self.net(obs)
        pick = "coach" if self.rng.random() < self.w else "network"
        self.info = {"component": pick}
        return ca if pick == "coach" else na


# ---------------------------------------------------------------- the registry
@dataclass(frozen=True)
class BodySpec:
    name: str
    aim_version: str
    debounce: DebounceSpec
    needs_ckpt: bool
    role: str


# Debounce per body, AMENDED 2026-11-15 by the R-1 review (P1-4) and the coordinator's ruling:
# follow the judgement exactly. The judgement puts the debounce in front of the NETWORK half (in M
# and Z, and in D's recipe the network trains through it), names "the H8 heads drawn blindly" and
# "the same behind the debounce wrapper" as two separate bodies, and runs the aim swap with
# coach_v2 AS SHIPPED. So: every network body and the network half of the mix and the noise control
# carry DEBOUNCE; h8blind carries it; the coach arms, random, holdaim and h8blind_raw do not. Where
# the judgement is silent (coach_lead_range, the go check's random and holdaim) the option that
# changes fewer things at once was taken: no debounce. The debounced coach pair runs as printed
# extras only (coach_helper_db, coach_lead3_db) so the effect of the debounce on the coach is seen.
BODIES: dict[str, BodySpec] = {b.name: b for b in (
    BodySpec("coach_helper", "1.0", OFF, False, "aim swap: coach_v2 as shipped, the shipped helper (P1-a)"),
    BodySpec("coach_lead3", "2.0", OFF, False, "aim swap: coach_v2 as shipped, lead, the 3 degree trigger (P1-a)"),
    BodySpec("coach_lead_range", "2.0-range", OFF, False, "aim swap: lead, range trigger (printed)"),
    BodySpec("coach_helper_db", "1.0", DEBOUNCE, False, "printed extra: coach_helper behind the debounce"),
    BodySpec("coach_lead3_db", "2.0", DEBOUNCE, False, "printed extra: coach_lead3 behind the debounce"),
    BodySpec("random", "1.0", OFF, False, "the rules file's random body (ufa.coach.coach.RandomBody), no debounce"),
    BodySpec("h8blind", "1.0", DEBOUNCE, False, "H8 heads drawn blindly, behind the debounce (P1-b)"),
    BodySpec("h8blind_raw", "1.0", OFF, False, "H8 heads drawn blindly, no debounce (P1-b reference)"),
    BodySpec("holdaim", "1.0", OFF, False, "aim held on every step (presses no key)"),
    BodySpec("track_trained", "1.0", DEBOUNCE, True, "the trained network"),
    BodySpec("track_untrained", "1.0", DEBOUNCE, True, "the trained network's own untrained self"),
    BodySpec("track_rule_aim", "2.0", DEBOUNCE, True, "trained, rule aim: lead and the fixed 3 degree gate"),
    BodySpec("track_rule_aim_range", "2.0-range", DEBOUNCE, True, "trained, rule aim: lead and the range trigger"),
    BodySpec("track_rule_aim_open", "2.0-open", DEBOUNCE, True, "trained, rule aim: lead and an open trigger"),
    BodySpec("mix", "1.0", OFF, True, "coach and trained network, w 0.5; debounce on the network half (not run)"),
    BodySpec("noise_control", "1.0", OFF, True, "coach and untrained network, w 0.5; debounce on the network half"),
)}
#: Bodies whose OWN filter is off although a network or blind body is inside: the mix and the noise
#: control, whose network half carries its own DEBOUNCE (``Mix.net`` is an ``Arm``).
NETWORK_HALF_DEBOUNCED = ("mix", "noise_control")
#: Kept for the tests and the record: the bodies that act with no debounce at all.
DEBOUNCE_OFF_BODIES: dict[str, str] = {n: b.role for n, b in BODIES.items()
                                       if b.debounce is OFF and n not in NETWORK_HALF_DEBOUNCED}
RULE_AIM = {"track_rule_aim": "2.0", "track_rule_aim_range": "2.0-range", "track_rule_aim_open": "2.0-open"}


def make_arm(name: str, caps: Mapping[str, Any], seed: int = 0, *, ckpt: str | Path | None = None,
             spec_override: DebounceSpec | None = None) -> Arm:
    """Build one body. ``spec_override`` exists only for the byte identity test (debounce off)."""
    bs = BODIES[name]
    spec = spec_override if spec_override is not None else bs.debounce
    if bs.needs_ckpt and ckpt is None:
        raise ValueError(f"{name} needs a checkpoint")
    holder = Arm(name, None, spec, bs.aim_version)
    deb = holder.debounce
    if name.startswith("coach_"):
        from ..coach.coach_v2 import GenericCoachV2
        pol: Any = _Seeded(GenericCoachV2(caps, seed=seed))
    elif name == "random":
        from ..coach.coach import RandomBody
        pol = _Seeded(RandomBody(caps, seed=seed))
    elif name in ("h8blind", "h8blind_raw"):
        pol = H8Blind()
    elif name == "holdaim":
        pol = HoldAim()
    elif name == "track_trained":
        pol = TrackPolicy(ckpt, caps, deb)                      # type: ignore[arg-type]
    elif name == "track_untrained":
        pol = TrackPolicy(ckpt, caps, deb, untrained=True)      # type: ignore[arg-type]
    elif name in RULE_AIM:
        pol = TrackPolicy(ckpt, caps, deb, rule_aim=True)       # type: ignore[arg-type]
    elif name in ("mix", "noise_control"):
        from ..coach.coach_v2 import GenericCoachV2
        half = Arm("network_half", None, DEBOUNCE)
        half.policy = TrackPolicy(ckpt, caps, half.debounce, untrained=(name == "noise_control"))  # type: ignore[arg-type]
        pol = Mix(_Seeded(GenericCoachV2(caps, seed=seed)), half, 0.5, seed)
    else:
        raise ValueError(name)
    holder.policy = pol
    return holder
