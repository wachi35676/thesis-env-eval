"""Contract 1.4 for Unvanquished (fix group ``contract_1_4``, off by default). Python only: every
value is already sent by the shipped hook (hook/thesis_ctl.cpp), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: ``ps->groundEntityNum != ENTITYNUM_NONE``, sent as ``agent.ground``
  (thesis_ctl.cpp TB_BuildState). Null while the agent has no body (spectating, not spawned).
* ``extra.move_state.wall_contact`` and ``on_ladder``: null. Wall walking is an alien ability and the
  agent plays a human, and the hook sends no ladder or wall state.
* ``episode.outcome``: at intermission the game's own ``level.lastWin`` (sent as ``lastwin``) names
  the winning team. "won" when it is the agent's team, "lost" when it is the other team, "unknown"
  when it names no team (a time out or a draw leaves it at TEAM_NONE). Every end the adapter itself
  supplies (``max_steps``) is "unknown" (ruling 5).
* Not claimed. Buys: the game has an armoury and credits (``extra.credits``), but the agent has no buy
  action and the hook sends no purchase event, so a buy could only be guessed from a credits change,
  which ruling 1 forbids. Objective: the hook sends the elapsed ``level.matchTime`` and the base, but no
  remaining time and no objective state, and a remaining time from an assumed time limit would be a
  reconstruction. Zone, streak, dropped_by: not in the hook. Zoom: humans have no zoom input and the
  fov is the class constant. Drop: no drop input mapped or reported.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from ps->groundEntityNum != ENTITYNUM_NONE (hook agent.ground), "
                         "wall_contact and on_ladder null (not kept for a human, not sent)"),
    "episode.outcome": ("won or lost from level.lastWin at intermission (hook lastwin) against the "
                        "agent's team, unknown when lastWin names no team or the adapter ends the episode"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Unvanquished: move_state.on_ground and outcome. No zoom, no drop.")


def post_obs(st: Mapping[str, Any], obs: dict[str, Any], teams: Mapping[int, str]) -> dict[str, Any]:
    ag = st.get("agent") or {}
    has_body = bool(ag.get("spawned")) and "ground" in ag
    obs["extra"]["move_state"] = {"on_ground": bool(ag["ground"]) if has_body else None,
                                  "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") == "intermission" and st.get("intermission"):
        # the game's own end only: an end the adapter supplies (max_steps) reads unknown even
        # when it falls during the intermission (ruling 5)
        winner = teams.get(st.get("lastwin"))
        mine = obs["extra"].get("team")
        if winner is None or mine is None:
            ep["outcome"] = "unknown"
        else:
            ep["outcome"] = "won" if winner == mine else "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
