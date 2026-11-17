"""Contract 1.4 for Enemy Lines 3 (fix group ``contract_1_4``, off by default). Python only: every value
is already sent by the shipped hook (hook/ufa_hook.cc ``state_json``), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``: one row, the current level's goal. ``kind`` follows the game's own level type
  ``Game::type`` (hook ``ltype``, ufa_hook.cc:121 and 185; enum ``E_LevelType`` game.h:74-80, goals set
  in game.cc:180-217): LT_KILLS is "kill_goal", LT_KEYS is "collect", LT_TIME ("Survive for:") and
  LT_DEFEND ("Defend for:") are "other". ``state`` is the game's own ``Game::state`` (hook ``state``,
  ufa_hook.cc:186; ``E_GameState`` game.h:57-62). Beside them, under their own names, the game's level
  number (hook ``level``), the level type name and the level's own elapsed clock ``Game::ticks_`` in ms
  (hook ``gticks``, ufa_hook.cc:192).
* ``episode.outcome``: "lost" when the game's own ``Game::isactive()`` is false (hook ``alive``,
  ufa_hook.cc:187), which is ``!life_energy_.empty()`` (game.cc:260-262). That is the game's own end:
  ``Game::draw`` shows ``Help::gameover()`` ("Game over", help.cc:143-152) exactly when it is false
  (game.cc:601-604), and ``Game::end_game()`` (game.cc:452-458) ends the game by emptying life. The
  adapter ends the episode there with reason "death". Every other end (``max_steps``, supplied by the
  adapter) is "unknown". There is no "won": ``Game::cap()`` (game.cc:389-407) only clears a level
  (GS_FINISHED, ``Help::fin()`` "Level cleared." help.cc:87-95), the level number only grows
  (game.cc:58-65) with no last level, and the hook advances to the next level at once
  (ufa_hook.cc:290-302), so the game never declares a win of the whole game.

Not filled, and why:

* ``count``, ``goal``, ``timer_s`` and ``progress`` of the objective stay null. The game keeps the
  counters (``goal_kills``, ``goal_keys``, ``goal_time``, ``goal_defend``, game.cc:184-215) but the hook
  does not send them, and ruling 1 forbids counting ``kill`` events or recomputing the targets from the
  Tweak formulas here (the kills goal also counts robots that explode on contact, game.cc:358, so a
  count of ``kill`` events would not even be the game's number). ``gticks`` is elapsed time, not the
  remaining seconds, so ``timer_s`` stays null.
* ``extra.move_state``: the hook sends no ground, wall or ladder flag. Not claimed.
* zone, streak, buys and dropped_by: not in the game or not sent. Not claimed.
* zoom and drop: the game has neither (``fov_deg`` is the constant 60, one weapon only).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

#: E_LevelType (game.h:74-80) to the 1.4 objective kind
LEVEL_KIND = {1: "kill_goal", 2: "other", 3: "collect", 4: "other"}
LEVEL_NAME = {0: "none", 1: "kills", 2: "time", 3: "keys", 4: "defend"}
#: E_GameState (game.h:57-62)
GAME_STATE = {0: "none", 1: "playing", 2: "finished", 3: "next_level", 4: "quit"}

CLAIMS = {
    "extra.objective": ("the current level's goal: kind from the game's own level type Game::type (hook ltype), "
                        "state from Game::state, the level number and the level's elapsed Game::ticks_ beside "
                        "them; count, goal and timer_s null because the hook does not send the goal counters"),
    "episode.outcome": ("lost when the game's own Game::isactive() is false (life empty, the game's game over); "
                        "unknown at every adapter end; the game has no won end (levels never run out)"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Enemy Lines 3: the level goal row and the outcome. No zoom, no drop, no move state.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    lt = int(raw["ltype"])
    gs = int(raw["state"])
    obs["extra"]["objective"] = [{"id": "level_goal", "kind": LEVEL_KIND.get(lt, "other"), "progress": None,
                                  "timer_s": None, "owner": None, "state": GAME_STATE.get(gs, str(gs)),
                                  "count": None, "goal": None, "level": int(raw["level"]),
                                  "level_type": LEVEL_NAME.get(lt, str(lt)),
                                  "level_clock_ms": int(raw["gticks"])}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") == "death" and not raw.get("alive"):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
