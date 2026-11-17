"""Contract 1.4 for Operation Ironhold (fix group ``contract_1_4``, off by default). Python only: every
value is already sent by the shipped hook (``hook/ufa_hook.js`` ``state()`` and its ``endGame``
wrapper), no page script.

Game source: D:/fps-slr/games/R00119-operation-ironhold/src/index.html (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``, two rows.
  - ``kill_goal``: ``count`` is the game's own ``G.kills`` (hook ``kills``; ``G`` at index.html:4421-4426,
    reset at 6320), ``goal`` the game's own target 10 (``if (G.kills>=10) endGame(true)``,
    index.html:5057; the debrief prints ``G.kills + '/10'``, 6356).
  - ``mission_clock`` (kind "match_clock"): ``timer_s`` is the game's own ``G.time``, the seconds left
    (hook ``time``; set to 180 at 6320, ``G.time -= dt`` at 6424, ``endGame(false)`` at 0, 6429).
    ``state`` is "over" when the game's own ``G.over`` is set, else "running" when ``G.running``, else
    "stopped" (hook ``over`` and ``running``).
* ``extra.move_state``: ``on_ground`` from the game's own ``player.onGround`` (hook ``player.onGround``;
  index.html:4407, 5766, 5849). No wall contact or ladder state in the game: null.
* ``episode.outcome``: from the ``win`` argument of the game's own ``endGame(win)`` (index.html:6339),
  carried by the hook's ``round_end`` event (``detail.win``), and only when the game's own ``G.over``
  is set (hook ``over``). ``endGame(true)``: "won" (the game shows "SECTOR CLEARED", "MISSION REPORT //
  SUCCESS", 6354-6355, after the tenth kill, 5057). ``endGame(false)``: "lost" ("KILLED IN ACTION" at
  ``player.hp<=0``, 5088-5092, or "TIME EXPIRED" when ``G.time`` reaches 0, 6429; both "MISSION REPORT
  // FAILURE"). The adapter's own ``max_steps`` end is "unknown". The adapter's ``episode.reason`` is
  NOT used: it calls both the game's expiry and the adapter's step cap "time_limit", and derives
  "victory" from ``kills >= 10`` in Python.

Not filled, and why:

* ``extra.zone``, ``extra.streak``, buys and ``dropped_by``: the game has none of them.
* zoom and drop are declared False in this batch. Needs the game batch: zoom. The game's aim down
  sights is the right mouse (``toggleADS()`` on ``e.button===2``, index.html:4761), and the live
  ``camera.fov`` (already ``self.fov_deg``, hook ``player.fov``) is lerped toward the weapon's
  ``adsFov`` (38, 60, 50 and the scoped 15, index.html:4026-4056) by ``player.adsEase``
  (6011-6013). It is a TOGGLE, so the game batch must latch it. The game has no drop.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: index.html:5057 ``if (G.kills>=10) endGame(true)``
KILLS_TO_WIN = 10
#: The game's own clock expiry is ``endGame(false)`` with the debrief "TIME EXPIRED" and "MISSION
#: REPORT // FAILURE" (index.html:6354-6355, 6429): the game itself declares the mission failed, so it
#: is "lost". A reviewer who reads ruling 2's "time out" as covering a game's own mission timer sets
#: this to False, which makes that end "unknown".
GAME_EXPIRY_IS_LOST = True

CLAIMS = {
    "extra.objective": ("kill_goal: count = the game's own G.kills, goal = 10 (index.html:5057); mission_clock: "
                        "timer_s = the game's own G.time (seconds left, 180 at the start), state from G.over and "
                        "G.running"),
    "extra.move_state": "on_ground from the game's own player.onGround; wall_contact and on_ladder null (not kept)",
    "episode.outcome": ("won or lost from the win argument of the game's own endGame(win) (index.html:6339, "
                        "SUCCESS or FAILURE debrief), including its own time expiry (FAILURE); unknown at the "
                        "adapter's max_steps"),
}
GAME_BATCH = ("zoom: right mouse toggles the game's own ADS, camera.fov lerps to the weapon's adsFov "
              "(38, 60, 50, scoped 15; index.html:4026-4056, 4761, 6011-6013); not implemented in this batch")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Operation Ironhold: kill goal, mission clock, ground flag and outcome. Game batch: "
                               + GAME_BATCH)


def reset_state(adapter: Any) -> None:
    adapter._c14_state = {"win": None, "reason": None}


def post_obs(adapter: Any, raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    st = getattr(adapter, "_c14_state", None)
    if st is None:
        reset_state(adapter)
        st = adapter._c14_state
    for e in obs["events"]:
        d = e.get("detail")
        if e["type"] == "round_end" and isinstance(d, dict) and "win" in d:
            st["win"] = bool(d["win"])
            st["reason"] = d.get("reason")
    over = bool(raw.get("over"))
    clock_state = "over" if over else ("running" if raw.get("running") else "stopped")
    obs["extra"]["objective"] = [
        {"id": "kill_goal", "kind": "kill_goal", "progress": None, "timer_s": None, "owner": None,
         "state": "won" if over and st["win"] else None, "count": int(raw["kills"]), "goal": KILLS_TO_WIN},
        {"id": "mission_clock", "kind": "match_clock", "progress": None,
         "timer_s": None if raw.get("time") is None else float(raw["time"]), "owner": None,
         "state": clock_state}]
    og = raw["player"].get("onGround")
    obs["extra"]["move_state"] = {"on_ground": None if og is None else bool(og),
                                  "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif over and st["win"] is True:
        ep["outcome"] = "won"
    elif over and st["win"] is False and (GAME_EXPIRY_IS_LOST or st["reason"] != "time_limit"):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
