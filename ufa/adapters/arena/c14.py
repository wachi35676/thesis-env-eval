"""Contract 1.4 for Arena (fix group ``contract_1_4``, off by default).

Python only. Every value below is already returned by the shipped hook (``hook/arena_hook.mjs``
``observe()`` and its ``endRound`` wrapper). The hook is a Node process loaded at launch, so no game
side code is added in this batch; what it would need is listed under GAME_BATCH.

Game source: D:/fps-slr/games/R38791-arena/src (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state``: ``on_ground`` is the game's own ``localPlayer.onGround`` (hook
  ``extra.on_ground``), set by the shipped ``moveAndCollide`` from ``isGrounded`` (shared/collision.js
  127, 155, 162). The game keeps no wall contact or ladder state, so both are null.
* ``extra.objective``: a ``round`` row whose ``state`` is the game's own ``room.phase`` (lobby,
  countdown, live, scoreboard; shared/protocol.js 69-74, hook ``extra.phase``). ``timer_s`` is null:
  the game holds only a deadline ``phaseEndsAt`` (room.js 395), and the hook's ``round_ms_left`` is a
  subtraction the hook does against its own clock, not the game's own ``msLeft`` (room.js 378), which
  the hook does not return. In ``ffa`` only, a ``score_limit`` row: ``count`` is the agent's own
  ``player.score`` (hook ``extra.score``; ``killer.score += 1`` modes.js 154, ``- 1`` on a suicide 138),
  ``goal`` is ``SCORE_LIMIT.ffa`` 30 (shared/constants.js 152; ``checkWin`` ends the round at
  ``p.score >= limit``, modes.js 192-195). Other modes keep their score where the hook does not send it
  (tdm ``room.teamScores``, gungame ``ladderIndex``), so they have no count row.
* ``episode.outcome``: from the winner the game's own ``room.endRound(result)`` names (room.js 591;
  called by ``checkWin`` at room.js 1625 and ``resultAtTimeUp`` at 1676), carried by the hook's
  ``round_end`` event ``detail.result``. "won" when ``result.winnerId`` is the agent's room id
  ``agent`` (hook AGENT_ID), "lost" when it names another player (ffa score limit modes.js 194, ffa
  time up 236, gungame ladder 174). "unknown" for a draw (``reason`` draw, modes.js 220, 234-235), a
  team result (``winnerTeam``, modes.js 186 and 221: the hook does not send the agent's own team, so
  the side cannot be read from the game), any other result, and the adapter's ``max_steps`` end. The
  game's verdict arrives only in the ending step's event, so it is latched on the adapter for the rest
  of the episode and cleared at reset.

Not filled, and why:

* ``extra.zone``, ``extra.streak``, ``dropped_by``, buys: not in the modes this adapter runs (loot and
  drops are battle royale only, which is not wired).
* zoom and drop are declared False in this batch. Needs the game batch (hook side, later step): zoom,
  the shipped aim down sights (``input.ads``, localPlayer.js 378-380) narrows the camera to
  ``DEFAULT_FOV / lerp(1, adsZoom, adsProgress)`` (localPlayer.js 535), and ``self.fov_deg`` already
  follows ``adsProgress`` (hook ``observe``), but the hook never raises ``input.ads``. The game has no
  drop outside battle royale.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: shared/constants.js:152 ``SCORE_LIMIT = { tdm: 75, ffa: 30, gungame: null }``
FFA_SCORE_LIMIT = 30
#: the agent's room player id in the hook (``AGENT_ID``), the id ``endRound`` names as ``winnerId``
AGENT_ROOM_ID = "agent"
#: attribute on the adapter that latches the game's verdict for the episode
LATCH = "_c14_result"

CLAIMS = {
    "extra.move_state": ("on_ground from the game's own localPlayer.onGround (hook extra.on_ground, set by "
                         "shared/collision.js isGrounded); wall_contact and on_ladder null (not kept by the game)"),
    "extra.objective": ("round: state = the game's own room.phase, timer_s null (the game holds only the deadline "
                        "phaseEndsAt); ffa only, score_limit: count = the agent's own player.score, goal = "
                        "SCORE_LIMIT.ffa 30 (shared/constants.js:152)"),
    "episode.outcome": ("won or lost from the winnerId the game's own room.endRound(result) names (hook round_end "
                        "detail.result) against the agent's room id; unknown for a draw, a team result (the agent's "
                        "team is not sent), and the adapter's max_steps"),
}
GAME_BATCH = ("zoom: shipped aim down sights (input.ads, localPlayer.js 378-380, camera fov 535), fov_deg already "
              "follows adsProgress but the Node hook never raises ADS; round clock: send the game's own "
              "phasePayload().msLeft (room.js 378); tdm outcome: send the agent's own team")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Arena: ground flag, round phase, ffa score goal and outcome. Game batch: " + GAME_BATCH)


def reset(adapter: Any) -> None:
    setattr(adapter, LATCH, None)


def _score(ex: Mapping[str, Any]) -> int | None:
    s = ex.get("score")
    if isinstance(s, dict):          # the 1.3 score dict shape {"self": ...}; a bare int is kept as is
        s = s.get("self")
    if isinstance(s, bool) or not isinstance(s, (int, float)):
        return None
    return int(s)


def post_obs(adapter: Any, obs: dict[str, Any]) -> dict[str, Any]:
    ex = obs["extra"]
    og = ex.get("on_ground")
    obs["extra"]["move_state"] = {"on_ground": None if og is None else bool(og),
                                  "wall_contact": None, "on_ladder": None}
    phase = ex.get("phase")
    rows: list[dict[str, Any]] = [{"id": "round", "kind": "match_clock", "progress": None, "timer_s": None,
                                   "owner": None, "state": None if phase is None else str(phase)}]
    if ex.get("mode") == "ffa":
        rows.append({"id": "score_limit", "kind": "kill_goal", "progress": None, "timer_s": None,
                     "owner": "self", "state": None if phase is None else str(phase),
                     "count": _score(ex), "goal": FFA_SCORE_LIMIT})
    obs["extra"]["objective"] = rows
    for e in obs.get("events") or []:
        if e.get("type") == "round_end" and isinstance(e.get("detail"), dict) and "result" in e["detail"]:
            setattr(adapter, LATCH, {"result": e["detail"]["result"]})
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
        return obs
    latched = getattr(adapter, LATCH, None)
    res = (latched or {}).get("result")
    win = res.get("winnerId") if isinstance(res, dict) else None
    if not isinstance(res, dict) or res.get("winnerTeam") is not None or win is None:
        ep["outcome"] = "unknown"
    elif win == AGENT_ROOM_ID:
        ep["outcome"] = "won"
    else:
        ep["outcome"] = "lost"
    return obs
