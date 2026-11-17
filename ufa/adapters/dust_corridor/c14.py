"""Contract 1.4 for Dust Corridor (fix group ``contract_1_4``, off by default).

Python only. Every value below is already returned by the shipped hook (``hook/ufa_hook.js``
``obs()`` and its ``match.onEnd`` tap). The driver (``hook/driver.mjs``) answers a fixed set of
commands and has no way to evaluate a new page script, and the hook files are not edited in this
batch; what a later step would need is listed under GAME_BATCH.

Game source: D:/fps-slr/games/R26664-dust-corridor/src (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``, three rows.
  - ``match_clock`` (kind "match_clock"): ``timer_s`` is the game's own ``match.timeLeft``, the seconds
    left (hook ``extra.time_left_s``; ``timeLeft = timeLimit`` 600 at the start, src/game/Match.js 48 and
    Game.js 286; ``timeLeft -= dt`` each update, Match.js 54; clamped to 0 and the match ends, 56-59).
    ``state`` is the game's own ``game.state`` (loading, menu, playing, paused, ended; Game.js 146).
  - ``score_A`` and ``score_B`` (kind "kill_goal", ``owner`` the team): ``count`` is the game's own team
    score ``match.scores[team]`` (hook ``extra.scores``; ``this.scores[scoringTeam]++``, Match.js 90),
    ``goal`` is the game's own ``scoreLimit`` 30 (``new Match({ scoreLimit: 30, ... })``, Game.js 286;
    the match ends at ``scores[team] >= scoreLimit``, Match.js 104-105). The agent plays for team A
    (``player.team = 'A'``, Game.js 256; ``registerPlayer(0, { team: 'A', isLocal: true })``, 461).
* ``episode.outcome``: from the winner the game's own ``Match._end(winner, reason)`` names (Match.js
  117-122, called at the score limit, 104-105, and at time expiry with the leading team, 56-59),
  carried by the hook's ``round_end`` event ``detail.winner``. "won" when it is "A", the agent's team
  (Game.js 256, 461), "lost" when it is "B", "unknown" when the game names no winner (a tie at time
  expiry, Match.js 58) or when no verdict was seen. The game's verdict arrives only in the ending
  step's event, so it is latched on the adapter for the rest of the episode and cleared at reset.

Not filled, and why:

* ``extra.move_state``: the game's controller keeps its own ground state, but ``obs()`` does not
  return it and the driver cannot evaluate a new page script: later step.
* ``extra.zone``, ``extra.streak`` (the game keeps ``streak`` per player, Match.js 74 and 79, but the
  hook does not send it), ``dropped_by``, buys: not sent or not in the game.
* zoom and drop are declared False in this batch. Needs the game batch: zoom, the shipped aim down
  sights (``player.adsBlend``) narrows ``camera.fov`` to ``ADS_WORLD_ZOOM`` 0.82 of the base
  (Game.js 106, 674, 805), and ``self.fov_deg`` is already the live ``camera.fov``; the hook would have
  to hold the game's aim input. The game has no drop.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: src/game/Game.js:286 ``new Match({ scoreLimit: 30, timeLimit: 600 })``
SCORE_LIMIT = 30
#: src/game/Game.js:256 ``this.player.team = 'A'`` and 461 ``registerPlayer(0, { team: 'A', isLocal: true })``
AGENT_TEAM = "A"
OTHER_TEAM = "B"
#: attribute on the adapter that latches the game's verdict for the episode
LATCH = "_c14_result"

CLAIMS = {
    "extra.objective": ("match_clock: timer_s = the game's own match.timeLeft (seconds left, Match.js 54), state = "
                        "game.state; score_A and score_B: count = the game's own match.scores[team], goal = the "
                        "game's scoreLimit 30 (Game.js 286)"),
    "episode.outcome": ("won or lost from the winner the game's own Match._end(winner, reason) names (hook round_end "
                        "detail.winner) against the agent's team A (Game.js 256, 461); unknown for a tie (no winner)"),
}
GAME_BATCH = ("move_state.on_ground: the controller's ground state is not returned by obs() and the driver has no "
              "page script command; zoom: shipped ADS narrows camera.fov (Game.js 106, 805), fov_deg is already "
              "live, the hook never holds the aim input")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Dust Corridor: match clock, team scores against the limit and outcome. Game batch: "
                               + GAME_BATCH)


def reset(adapter: Any) -> None:
    setattr(adapter, LATCH, None)


def _int(x: Any) -> int | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return int(x)


def post_obs(adapter: Any, obs: dict[str, Any]) -> dict[str, Any]:
    ex = obs["extra"]
    tl = ex.get("time_left_s")
    st = ex.get("state")
    scores = ex.get("scores") if isinstance(ex.get("scores"), Mapping) else {}
    ex["objective"] = [
        {"id": "match_clock", "kind": "match_clock", "progress": None,
         "timer_s": None if _int(tl) is None else float(tl),
         "owner": None, "state": None if st is None else str(st)},
        *({"id": f"score_{t}", "kind": "kill_goal", "progress": None, "timer_s": None, "owner": t,
           "state": None, "count": _int(scores.get(t)), "goal": SCORE_LIMIT} for t in (AGENT_TEAM, OTHER_TEAM))]
    for e in obs.get("events") or []:
        if e.get("type") == "round_end" and isinstance(e.get("detail"), dict) and "winner" in e["detail"]:
            setattr(adapter, LATCH, {"winner": e["detail"]["winner"]})
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
        return obs
    w = (getattr(adapter, LATCH, None) or {}).get("winner")
    ep["outcome"] = "won" if w == AGENT_TEAM else "lost" if w == OTHER_TEAM else "unknown"
    return obs
