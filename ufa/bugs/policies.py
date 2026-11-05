"""The policy interface the bug tools drive, and the two built-in bodies.

A POLICY is any object with

    reset(seed: int) -> None            called before every episode with its seed
    __call__(obs: dict) -> Action       one action per control step from the canonical obs

A POLICY FACTORY is a callable ``factory(caps) -> Policy`` that receives the adapter's
``capabilities()`` once per launch (the coach and the neural pilot need units, look
support and so on). The three bodies of the Addendum M class confirmation (random,
coach, neural pilot) are three factories. The coach (``ufa/coach/``) and the pilot
(``ufa/pilot/``) are built elsewhere; they plug in through ``load_factory("pkg.mod:attr")``
where ``attr`` is a factory, or a class whose constructor takes ``caps``.

Policies may set ``aim`` = 1; the core aim macro (or the human-like layer) resolves it,
exactly as in every other UFA run.

Standard library only.
"""
from __future__ import annotations

import inspect
import random
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from ..contract import Action


@runtime_checkable
class Policy(Protocol):
    def reset(self, seed: int) -> None: ...

    def __call__(self, obs: dict[str, Any]) -> Action: ...


PolicyFactory = Callable[[Mapping[str, Any]], Policy]


class RandomPolicy:
    """The random arm: ``Action.random`` (uniform over every discrete field of the
    contract, independently), from a stream seeded by the episode seed."""

    name = "random"

    def __init__(self, caps: Mapping[str, Any] | None = None) -> None:
        self.rng = random.Random(0)

    def reset(self, seed: int) -> None:
        self.rng = random.Random(int(seed))

    def __call__(self, obs: dict[str, Any]) -> Action:
        return Action.random(self.rng)


class ReplayPolicy:
    """The ``ufa.replay`` combat policy (v5 by default), deterministic in seed and
    observations. Used for the disarmed replay proof; it is not one of the three
    bodies."""

    def __init__(self, caps: Mapping[str, Any] | None = None, version: str = "v5") -> None:
        self.caps = dict(caps or {})
        self.version = version
        self.name = "replay_" + version
        self._p: Any = None

    def reset(self, seed: int) -> None:
        from ..replay import make_policy
        self._p = make_policy(self.version, int(seed), self.caps)

    def __call__(self, obs: dict[str, Any]) -> Action:
        return self._p(obs)


BUILTIN: dict[str, PolicyFactory] = {
    "random": lambda caps: RandomPolicy(caps),
    "replay_v5": lambda caps: ReplayPolicy(caps, "v5"),
    "replay_v4": lambda caps: ReplayPolicy(caps, "v4"),
}


def _parse_kw(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for part in filter(None, text.split(",")):
        k, _, v = part.partition("=")
        low = v.strip().lower()
        if low in ("true", "false"):
            out[k.strip()] = low == "true"
        else:
            try:
                out[k.strip()] = int(v)
            except ValueError:
                try:
                    out[k.strip()] = float(v)
                except ValueError:
                    out[k.strip()] = v
    return out


def load_factory(ref: str | PolicyFactory, **kw: Any) -> PolicyFactory:
    """A factory from a built-in name ("random", "replay_v5"), a "module:attr"
    reference, or a callable.

    ``"module:attr@k=v,k2=v2"`` passes keyword arguments (ints, floats and true/false
    are converted). A CLASS is built per launch as ``cls(caps=caps, **kw)`` when its
    constructor takes ``caps``, else ``cls(**kw)``; so ``ufa.coach.coach:GenericCoach``
    and ``ufa.pilot.policy:PilotPolicy@ckpt=D:/x/pilot.pt`` both work. A plain function
    is called as ``fn(caps, **kw)``."""
    if isinstance(ref, str) and "@" in ref:
        ref, _, extra = ref.partition("@")
        kw = {**_parse_kw(extra), **kw}
    if callable(ref) and not isinstance(ref, str):
        obj: Any = ref
    elif ref in BUILTIN and not kw:
        return BUILTIN[ref]
    else:
        from .spec import resolve_callable
        obj = resolve_callable(str(ref))
    if inspect.isclass(obj):
        cls = obj
        try:
            takes_caps = "caps" in inspect.signature(cls).parameters
        except (TypeError, ValueError):
            takes_caps = True
        if takes_caps:
            return lambda caps: cls(caps=caps, **kw)
        return lambda caps: cls(**kw)
    if kw:
        fn = obj
        return lambda caps: fn(caps, **kw)
    return obj


def check_policy(p: Any) -> list[str]:
    """Problems with an object claimed to be a Policy."""
    out = []
    if not callable(getattr(p, "reset", None)):
        out.append("policy has no reset(seed)")
    if not callable(p):
        out.append("policy is not callable as policy(obs) -> Action")
    return out
