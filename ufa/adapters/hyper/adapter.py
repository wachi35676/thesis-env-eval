"""Blocker adapter for HYPER (R46043, Unity 2021.3.17f1).

No runnable build of this game exists on this machine or at any official source
found, and building one needs the Unity editor plus a Unity licence (see ADAPTER.md
and DOWNLOADS.md). So nothing here talks to the game. ``launch`` fails with the
blocker and never pretends otherwise; ``capabilities`` describes nothing as supported.
The planned tier T1 is recorded in ``notes`` and has not been reached.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, make_capabilities
from ufa.contract import Action

#: Where a batch build would go. Reported in the error, nothing is read from it yet.
BUILD_EXE = Path(r"D:\fps-slr\adapters\work\R46043\build\HYPER.exe")

BLOCKER = (
    "HYPER has no runnable build: the repository holds source only, no release exists, "
    "no Unity 2021.3.17f1 editor is installed, and using one needs a Unity licence that "
    "agents may not accept. See ufa/adapters/hyper/ADAPTER.md section 1."
)


class HyperAdapter(Adapter):
    name = "hyper"
    tier = "T1"       # planned only; STATUS.json records tier "none"
    engine = "unity-2021.3.17f1-mono"

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        found = "present, but no hook exists for it yet" if BUILD_EXE.exists() else "absent"
        raise RuntimeError(f"{BLOCKER} Build path {BUILD_EXE}: {found}.")

    def reset(self, seed: int) -> dict[str, Any]:
        raise RuntimeError(BLOCKER)

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raise RuntimeError(BLOCKER)

    def close(self) -> None:
        return None

    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier=self.tier, engine=self.engine, actions=[],
            obs={}, speed="realtime", determinism="none", headless=False,
            units="m", units_per_m=None, notes="Blocked. " + BLOCKER)


ADAPTER_CLASS = HyperAdapter
