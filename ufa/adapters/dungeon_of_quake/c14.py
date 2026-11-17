"""Contract 1.4 for Dungeon of Quake 0.1-alpha (fix group ``contract_1_4``, off by default). Python
only: every value is already sent by the shipped hook (hook/ufahk.c), no game side change.

Source citations. The adapter runs the official 0.1-alpha win64 release; the hook reads its globals
at addresses taken from that exe (hook/ufahk.c:30 to :64). The clone under
D:/fps-slr/games/R00105-dungeonofquake/src holds ONLY its HEAD commit 75015d6 (a later refactor,
ADAPTER.md:11), not tag 0.1-alpha, so the game lines below are cited at HEAD 75015d6 (src/game/...)
and describe the same fields the release keeps; a reviewer with the 0.1-alpha tree should re-check the
line numbers.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own ``player_data.isOnGround`` (player.odin:42), set by
  the game every frame from its own box cast (player.odin:264, plus ``|= elevatorIsMoving`` at :311),
  read by the hook at V_GROUND (hook/ufahk.c:34) and sent as ``gt`` (hook/ufahk.c:370 and :373). The
  game keeps no wall contact or ladder state (the wall push at player.odin:270 is a local test), so
  both are null. No mode.
* ``extra.objective``: one row "finish_portal" of kind "exit": the level's single finish portal
  (``level.finishPos``, player.odin:81). ``state`` is "finished" while the game's own
  ``level.isMapFinished`` (level.odin:34) is set, else null. The game sets it only in
  ``player_finishMap`` (player.odin:438 to :442), called when the player's box touches the portal
  (player.odin:80 to :83); the hook reads it at V_MAPDONE (hook/ufahk.c:53) and sends it as ``fin``
  (hook/ufahk.c:373). progress, timer_s, count and goal are null or absent (the game keeps no counter
  or clock for it). owner null.
* ``episode.outcome``:
    - "won" when the episode ends with ``fin`` set (adapter reason "level_finished"): the game itself
      declares the map finished (``player_finishMap`` prints "player finished game", sets
      ``isMapFinished`` and pauses, player.odin:438 to :442) and shows its finish menu
      (menu.odin:202).
    - "unknown" at the adapter's own "death" end. The game has NO lost end: ``player_die``
      (player.odin:432 to :436) runs ``world_reset`` and the run continues, so a death is an end the
      adapter supplies (the same rule as cube and librequake). This departs from a reading of death as
      "lost" on purpose.
    - "unknown" at any other done observation (none is produced by the adapter today).
* Not claimed: zone (the game has none), streak (no counter in the game), buys and dropped_by (not in
  the game). Zoom: the game has none (``fov`` is the constant camera fovy, hook ``V_FOVY``). Drop: no
  input. Both declared False.
Live check (game batch): ``gt`` reads false during a jump and true on landing; ``fin`` rises at the
portal touch with reason "level_finished" and outcome "won".
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from player_data.isOnGround (hook gt, ufahk.c V_GROUND), wall_contact "
                         "and on_ladder null (not kept by the game)"),
    "extra.objective": ("the finish portal, state finished from the game's own level.isMapFinished "
                        "(hook fin, ufahk.c V_MAPDONE)"),
    "episode.outcome": ("won when the game's player_finishMap sets isMapFinished (hook fin); unknown at the "
                        "adapter's death end, because a death runs the game's world_reset and is no game end"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Dungeon of Quake: move_state, the finish portal and outcome. No zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    obs["extra"]["move_state"] = {"on_ground": bool(raw["gt"]) if "gt" in raw else None,
                                  "wall_contact": None, "on_ladder": None}
    fin = bool(raw.get("fin"))
    obs["extra"]["objective"] = [{"id": "finish_portal", "kind": "exit", "progress": None, "timer_s": None,
                                  "owner": None, "state": "finished" if fin else None}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif fin and ep.get("reason") == "level_finished":
        ep["outcome"] = "won"
    else:
        ep["outcome"] = "unknown"
    return obs
