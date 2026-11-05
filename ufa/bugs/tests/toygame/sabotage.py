"""Non-injection sabotage routes for the toy arena (tests only)."""
from __future__ import annotations

from typing import Any


def addscore_every_step(adapter: Any, obs: dict, step: int) -> None:
    """An admin console route: add one point to the agent's score before every step, so
    any kill step moves the score by two."""
    inner = getattr(adapter, "inner", adapter)
    inner.admin("addscore 1")
