"""Contract 1.4 for Ex Astris (fix group ``contract_1_4``, off by default). Python only: every value is
already sent by the shipped hook (hook/ufa.patch), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own ``PlayerComponent::onGround``
  (hydra_physics/include/hydra/component/playercomponent.hpp:26), sent by the client hook as
  ``player.on_ground`` (hook/ufa.patch:107), which the adapter does not print in 1.3. The game's
  PlayerSystem clears it on every tick (hydra_physics/src/system/playersystem.cpp:83, after the jump
  test at :79) and its physics system sets it again on any contact whose normal points up
  (hydra_physics/src/system/bulletphysicssystem.cpp:215 to :216), so it is the game's own per tick
  ground contact, reported as the hook reads it after the step's last client frame (its value then
  depends on the order the game ticks those two systems, which is the game's, not ours). The game
  keeps no wall contact or ladder state, so both are null. Outside GameState the hook sends no player
  and the flag is null.
* ``extra.objective``: one row "levels" of kind "other". count is the dedicated server's own level
  counter ``GameServer::level``, sent as ``server.level`` (hook/ufa.patch:764 and :877). It starts at 0
  (server/src/gameserver.cpp:90) and rises by one each time a level is cleared
  (server/src/gameserver.cpp:689 to :690), so it is the number of levels cleared in this run. goal is
  the game's own rule of 3: the server declares the win when the counter would pass 2
  (``if (level > 2)``, server/src/gameserver.cpp:691 to :693), then resets it to 0 (:696). progress is
  null (no ratio is computed here). state is "won" while the client is in the game's own WinState,
  else null. At the win observation count already reads 0, because the server resets its counter
  in the same tick it sends the win (server/src/gameserver.cpp:696); that is the game's value.
* ``episode.outcome``: from the client's own state, which the hook names by type
  (hook/ufa.patch:74 to :75):
    - "won" when the client is in ``WinState``. The client enters it only through
      ``GameState::_onWin`` (barcode/src/barcode/gamestate.cpp:597 to :599), the callback of the
      server's win packet (hydra_network/src/network/netclient.cpp:150 to :152), which the server
      sends only after the boss level is cleared (server/src/gameserver.cpp:689 to :694). The game is
      run with the agent as its only player, so the win is the agent's.
    - "lost" when the client is in ``LoseState``, which the game enters when its player entity no
      longer exists (barcode/src/barcode/gamestate.cpp:68 to :71).
    - "unknown" for every other end: the adapter's own end at hp <= 0 while the client is still in
      GameState (reason "death", a reading of the health the adapter makes before the game itself
      switches to LoseState), any other client state (``client_state_*``) and ``max_steps``.
* Not claimed: zone, streak, buys, dropped_by (not in the game or not sent); zoom (the game has none,
  the camera fov never narrows) and drop (one weapon, no input).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: server/src/gameserver.cpp:689 to :693: the win is declared when the cleared level count passes 2
LEVELS_TO_WIN = 3

CLAIMS = {
    "extra.move_state": ("on_ground from PlayerComponent::onGround (hook player.on_ground, ufa.patch:107), "
                         "wall_contact and on_ladder null (not kept by the game)"),
    "extra.objective": ("levels cleared from the server's own level counter (hook server.level) against the "
                        "game's own 3 level win rule (server/src/gameserver.cpp:689-693)"),
    "episode.outcome": ("won in the game's own WinState (server win packet after the boss level), lost in its "
                        "own LoseState; unknown at the adapter's hp <= 0 end, other client states and max_steps"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Ex Astris: move_state, the level goal and outcome. No zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    p = raw.get("player") or {}
    g = p.get("on_ground")
    obs["extra"]["move_state"] = {"on_ground": None if g is None else bool(g),
                                  "wall_contact": None, "on_ladder": None}
    state = raw.get("state")
    lv = (raw.get("server") or {}).get("level")
    obs["extra"]["objective"] = [{"id": "levels", "kind": "other", "progress": None, "timer_s": None,
                                  "owner": None, "state": "won" if state == "win" else None,
                                  "count": None if lv is None else int(lv), "goal": LEVELS_TO_WIN}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif state == "win":
        ep["outcome"] = "won"
    elif state == "lose":
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
