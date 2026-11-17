"""Contract 1.4 for Sandbox (Ursina) (fix group ``contract_1_4``, off by default). Python only: every value
is already sent by the shipped in-process driver (hook/driver.py), no game side change and no driver
change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own ``Player.grounded`` (set and cleared by the game's own
  ground raycast in ``Player.update``, player.py lines 138 to 154 of the pristine source), sent by the
  driver as ``extra.grounded`` (hook/driver.py line 315). The game keeps no wall contact or ladder
  state, so both are null. No ``mode`` is given (the grappling rope state is not sent).
* ``episode.outcome``: "lost" when the episode ends by the game's own death. The driver ends the episode
  with reason "death" on ``player.health <= 0`` (hook/driver.py line 313), the same predicate the game
  itself uses to raise its death screen ("Retry", ``player.dead = True``, mainmenu.py lines 79 to 85).
  The game has no win: it is endless survival with a score and a high score, no goal and no victory
  screen. Any other end (none exists in this adapter today, but an end a caller supplies) is "unknown".
* Not claimed: zone (no zones in the game), objective (no goal, the score has no target), streak (not
  kept by the game), buys, dropped_by (no buying or dropping in the game); zoom (no aim down sights,
  ``camera.fov`` never changes) and drop (no input). Both actions are declared False.
"""
from __future__ import annotations

from typing import Any

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from the game's Player.grounded (driver extra.grounded), "
                         "wall_contact and on_ladder null (not kept by the game)"),
    "episode.outcome": ("lost at the game's own death (health <= 0, the predicate of its death screen, "
                        "mainmenu.py update); the game has no win; any other end unknown"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Sandbox (Ursina): move_state and outcome. No zoom, no drop.")


def post_obs(obs: dict[str, Any]) -> dict[str, Any]:
    """Fill the 1.4 keys in place on the observation the driver produced (its own ``extra`` keys)."""
    ex = obs["extra"]
    g = ex.get("grounded")
    ex["move_state"] = {"on_ground": bool(g) if g is not None else None,
                        "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") == "death":
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
