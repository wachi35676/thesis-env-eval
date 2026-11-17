"""Contract 1.4 for Potato Killer (fix group ``contract_1_4``, off by default). Python only: every
value is already sent by the shipped hook (hook/ufa_hook.py), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``episode.outcome``:
    - "lost" when the hook reports ``alive`` 0, the game's own ``Player.alive``
      (hook/ufa_hook.py:108). In the game source (D:/fps-slr/games/R63742-potato-killer/src) the game
      clears it only when an enemy's blow brings ``life`` to 0 (pkgame/objects.py:238 to :243), in the
      same place where it submits the run's score (``score.send``), and from then on draws its own end
      screen (the score message and "press ESC to go to the main menu", pkgame/game.py:210 to :225).
      That is the game's end of the run. The game has no victory (enemies keep coming), so there is
      no "won".
    - "unknown" at the adapter's own ``max_steps`` end (the only other end).
* Not claimed:
    - ``extra.move_state``: the game keeps ``canjump`` (pkgame/objects.py:56) and tests it with the
      height above the ground ``eh`` before a jump (:63 to :66), but the hook sends neither, so nothing is claimed. It would
      need a hook change.
    - ``extra.objective``: the game has no goal or target; its score is the 1.3 ``extra.score``.
    - zone, streak, buys, dropped_by: not in the game.
* Zoom and drop: declared False. The game has no zoom (its field of view changes only at death,
  pkgame/game.py:160) and one weapon, a thrown knife, with no drop input.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "episode.outcome": ("lost when the game's own Player.alive is cleared (hook alive, ufa_hook.py:108; "
                        "pkgame/objects.py:238-243, end screen game.py:210-225); unknown at max_steps; "
                        "the game has no win"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Potato Killer: outcome only (lost at the game's own death). No zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif not raw.get("alive"):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
