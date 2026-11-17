"""Contract 1.4 for Monster Smash (fix group ``contract_1_4``, off by default). Python only: every value
is already sent by the shipped hook (hook/ufa_hook.cpp), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own ``g_Level.IsOnGround()`` (hook ``ground``). The game
  keeps no wall contact or ladder state, so both are null.
* ``extra.objective``: one row of kind "kill_goal": count is the game's own ``player_frags``, goal the
  game's own victory threshold of 36 frags (the source's victory rule, also printed by the adapter as
  ``frags_to_win``). progress is null (no ratio is computed here). state "won" once the game's own
  ``victoryactive`` is set.
* ``episode.outcome``: "won" when the game's own ``victoryactive`` is set, "lost" when its own
  ``deadactive`` is set. The game has no other end. An end a caller imposes (a step cap) is "unknown".
* Not claimed: zone, streak, buys, dropped_by (not in the game); zoom and drop (no input).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
FRAGS_TO_WIN = 36

CLAIMS = {
    "extra.move_state": "on_ground from g_Level.IsOnGround() (hook ground), wall_contact and on_ladder null",
    "extra.objective": "kill goal from the game's player_frags against its own 36 frag victory rule",
    "episode.outcome": "won from victoryactive, lost from deadactive (the game's own flags)",
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Monster Smash: move_state, the frag goal and outcome. No zoom, no drop.")


def post_obs(st: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    obs["extra"]["move_state"] = {"on_ground": bool(st["ground"]) if "ground" in st else None,
                                  "wall_contact": None, "on_ladder": None}
    obs["extra"]["objective"] = [{"id": "frags", "kind": "kill_goal", "progress": None, "timer_s": None,
                                  "owner": None, "state": "won" if st.get("victory") else None,
                                  "count": int(st["frags"]), "goal": FRAGS_TO_WIN}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif st.get("victory"):
        ep["outcome"] = "won"
    elif st.get("dead"):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
