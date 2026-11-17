"""Contract 1.4 for LinkinLand (fix group ``contract_1_4``, off by default). Python only: every value
is already sent by the shipped hook (hook/Ufa.java), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``episode.outcome``:
    - "lost" when the hook reports ``dead`` (hook/Ufa.java:430). The hook sets it only in
      ``Ufa.onGameOver`` (hook/Ufa.java:178 to :183), which the hook's patch calls at the top of the
      game's own ``MainFrame.gameOver`` (hook/linkinland_ufa.patch:115 to :120). In the game source
      (D:/fps-slr/games/R62496-linkinland/src/src/com/main) ``gameOver`` is the game's own end of the
      run: it stops the engine and opens the "Game over" dialog (MainFrame.java:490 to :493,
      GameOver/GameOver.java:39). It is reached from ``Game.checkGameStatus`` when the player's
      ``life <= 0`` (Game.java:293, :297 to :300), and otherwise only from ``exitGame`` on the ESC
      key (MainFrame.java:274 to :275, :285). The hook never presses ESC (its only key presses are
      W, S, A, D, C, SPACE, R and 1, hook/Ufa.java:298 to :343), so under the hook ``dead`` is the
      game's own game over at death. The game has no victory (dead monsters resurrect and no level
      end exists), so there is no "won".
    - "unknown" at the adapter's own ``max_steps`` end (the only other end).
* Not claimed:
    - ``extra.move_state``: the game keeps a jump state, but the hook sends no ground, wall or ladder
      flag (crouch is already the 1.3 ``self.crouched``). It would need a hook change.
    - ``extra.objective``: the game has no goal or target; its kill counter is the 1.3 ``extra.kills``.
    - zone, streak, buys, dropped_by: not in the game.
* Zoom and drop: declared False. The game has no zoom (the field of view is the renderer's fixed
  projection) and no drop input.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "episode.outcome": ("lost at the game's own game over (MainFrame.gameOver from Game.checkGameStatus at "
                        "life <= 0, hook dead via Ufa.onGameOver); unknown at max_steps; the game has no win"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="LinkinLand: outcome only (lost at the game's game over). No zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif raw.get("dead"):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
