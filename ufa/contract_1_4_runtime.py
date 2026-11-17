"""Contract 1.4 runtime: carrying zoom and drop to the adapter, and keeping 1.4 fields out of the
policy's and the coach's observation (ruling 2). Standard library only.

Why the two bits travel OUTSIDE the Action. ``ufa.aim.ActionResolver``, ``ufa.humanlike.HumanLikeLayer``
and every adapter's ``step`` take and rebuild a 1.3 ``Action``, and those files are pinned. So zoom and
drop are set as ``c14_buttons`` on the INNERMOST adapter (found by following ``.inner``) just before the
step and cleared right after it. An adapter reads them only when its fix group ``contract_1_4`` is on
and it declares the field in ``capabilities()["actions_1_4"]``. A field the adapter does not declare is
never set: the press is zeroed and counted (``C14Adapter.zeroed``), so the adapter receives exactly what
it receives with zoom and drop at 0.

``C14Adapter`` wraps an adapter (raw or inside the human-like layer) and returns the STRIPPED (1.3)
observation from ``reset`` and ``step``. The full observation is kept as ``last_full`` for detectors
and run records. With the adapter's group off, nothing is claimed, so stripping is the identity and the
wrapper is a pass-through.
"""
from __future__ import annotations

from typing import Any, Mapping

from .contract import Action
from .contract_1_4 import (CONTRACT_VERSION_1_4, NEW_ACTION_FIELDS, Action14, EpisodeValidator14,
                           as_action_1_4, strip_1_4)


class C14ValidationError(ValueError):
    """A 1.4 observation failed ``EpisodeValidator14`` (raised by a strict ``C14Adapter``)."""


def innermost(adapter: Any) -> Any:
    """Follow ``.inner`` (the human-like layer and other wrappers) to the game adapter."""
    seen = set()
    a = adapter
    while getattr(a, "inner", None) is not None and id(a) not in seen:
        seen.add(id(a))
        a = a.inner
    return a


def supported_1_4(caps: Mapping[str, Any] | None) -> dict[str, bool]:
    """``{"zoom": bool, "drop": bool}``: False for every field unless the record is a 1.4 record."""
    if not caps or caps.get("contract") != CONTRACT_VERSION_1_4:
        return {k: False for k in NEW_ACTION_FIELDS}
    a = caps.get("actions_1_4") or {}
    return {k: bool(a.get(k)) for k in NEW_ACTION_FIELDS}


def take_buttons(adapter: Any) -> dict[str, int]:
    """Adapter side: the zoom and drop values set for THIS step (0 when unset). Never raises."""
    b = getattr(adapter, "c14_buttons", None)
    if not isinstance(b, dict):
        return {k: 0 for k in NEW_ACTION_FIELDS}
    return {k: 1 if b.get(k) else 0 for k in NEW_ACTION_FIELDS}


class C14Adapter:
    """Wraps an adapter for a contract 1.4 caller. See the module note."""

    def __init__(self, adapter: Any, *, strict: bool = True) -> None:
        self.wrapped = adapter
        #: Every observation of a 1.4 record is validated (mandatory). Strict raises on the first
        #: problem; non strict keeps them in ``validator.problems``.
        self.strict = bool(strict)
        self.validator: EpisodeValidator14 | None = None
        self._pending: dict[str, int] | None = None
        self.last_full: dict[str, Any] | None = None
        self.last_zeroed: list[str] = []
        self.last_delivered: dict[str, int] = {k: 0 for k in NEW_ACTION_FIELDS}
        self.zeroed: dict[str, int] = {k: 0 for k in NEW_ACTION_FIELDS}
        self.pressed: dict[str, int] = {k: 0 for k in NEW_ACTION_FIELDS}

    # attribute pass-through (resolves_aim, last_applied, macro, inner, name, ...)
    def __getattr__(self, name: str) -> Any:
        if name == "wrapped":
            raise AttributeError(name)
        return getattr(self.wrapped, name)

    @property
    def inner(self) -> Any:
        return self.wrapped

    def capabilities(self) -> dict[str, Any]:
        return self.wrapped.capabilities()

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        self.wrapped.launch(seed, config)

    def close(self) -> None:
        self.wrapped.close()

    def screenshot(self, path: Any) -> bool:
        return self.wrapped.screenshot(path)

    def set_pending(self, zoom: int = 0, drop: int = 0) -> None:
        """The new fields for the NEXT ``step`` call (a 1.3 caller's step then carries them)."""
        self._pending = {"zoom": 1 if zoom else 0, "drop": 1 if drop else 0}

    def reset(self, seed: int) -> dict[str, Any]:
        self.zeroed = {k: 0 for k in NEW_ACTION_FIELDS}
        self.pressed = {k: 0 for k in NEW_ACTION_FIELDS}
        self._pending = None
        obs = self.wrapped.reset(seed)
        self.last_full = obs
        caps = self.capabilities()
        self.validator = EpisodeValidator14(caps) if caps.get("contract") == CONTRACT_VERSION_1_4 else None
        self._check(obs)
        return strip_1_4(obs, caps)

    def _check(self, obs: Any) -> None:
        if self.validator is None:
            return
        p = self.validator(obs)
        if p and self.strict:
            raise C14ValidationError(f"contract 1.4 observation {self.validator.steps - 1}: " + "; ".join(p[:5]))

    def step(self, action: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if isinstance(action, Action14):
            want = action.new_fields()
            a13 = action.to_action_1_3()
        else:
            a13 = action if isinstance(action, Action) else as_action_1_4(action).to_action_1_3()
            want = self._pending or {k: 0 for k in NEW_ACTION_FIELDS}
        self._pending = None
        caps = self.capabilities()
        sup = supported_1_4(caps)
        deliver = {k: (want[k] if sup[k] else 0) for k in NEW_ACTION_FIELDS}
        self.last_zeroed = [k for k in NEW_ACTION_FIELDS if want[k] and not sup[k]]
        for k in NEW_ACTION_FIELDS:
            self.pressed[k] += want[k]
        for k in self.last_zeroed:
            self.zeroed[k] += 1
        self.last_delivered = deliver
        target = innermost(self.wrapped)
        if any(sup.values()):
            target.c14_buttons = deliver
        try:
            obs, _events = self.wrapped.step(a13)
        finally:
            if any(sup.values()):
                target.c14_buttons = None
        self.last_full = obs
        if self.validator is None and caps.get("contract") == CONTRACT_VERSION_1_4:
            self.validator = EpisodeValidator14(caps)
        self._check(obs)
        s = strip_1_4(obs, caps)
        return s, s.get("events", [])
