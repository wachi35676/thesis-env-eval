"""nQuake2 (R61989): blocker record in code form. No game was reached.

nQuake2 is a web installer. It holds no game. Everything it installs comes from
archives named by a mirror list, and that list is gone from both of the project's
own hosts. See ADAPTER.md section 1 for every attempt.

``launch`` therefore refuses, naming the blocker, unless a complete game tree exists
at GAME_DIR. Even then it refuses, because no hook has been written: nothing could be
tested without the data. It never pretends to run. The smoke harness records FAIL at
the launch phase, which is the honest result.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from ufa.base import Adapter, make_capabilities
from ufa.contract import Action

#: Where a working game copy would go. It does not exist. See ADAPTER.md section 8.
GAME_DIR = Path(r"D:\fps-slr\adapters\work\R61989\game")

BLOCKER = ("nQuake2 has no obtainable game content: nothing beyond installers and "
           "installer sources is published on its SourceForge or GitHub pages, and the "
           "mirror list is gone (nquake2.com does not resolve, "
           "nquake2.sourceforge.net/nquake2.ini returns 404)")


class NQuake2Adapter(Adapter):
    name = "nquake2"
    tier = "none"
    engine = "Quake 2"

    def launch(self, seed: int, config: Mapping[str, Any] | None = None) -> None:
        if not (GAME_DIR / "baseq2" / "pak0.pak").exists():
            raise RuntimeError(f"BLOCKED: {BLOCKER}")
        raise RuntimeError("game data is present but no hook exists; see ADAPTER.md section 8")

    def reset(self, seed: int) -> dict[str, Any]:
        raise RuntimeError(f"BLOCKED: {BLOCKER}")

    def step(self, action: Action) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        raise RuntimeError(f"BLOCKED: {BLOCKER}")

    def close(self) -> None:
        pass  # nothing is ever started

    def capabilities(self) -> dict[str, Any]:
        return make_capabilities(
            tier="T1", engine=self.engine, actions=[], obs={},
            speed="realtime", determinism="none", headless=False,
            units="game", units_per_m=None,
            notes="Blocked, nothing supported or measured. T1 is the planned tier only. "
                  + BLOCKER)


ADAPTER_CLASS = NQuake2Adapter
