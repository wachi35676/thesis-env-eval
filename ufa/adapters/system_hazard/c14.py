"""Contract 1.4 for System Hazard (fix group ``contract_1_4``, off by default). Python only: every
value below is already sent by the compiled hook (hook/UfaHook.cs), no rebuild.

Source references are to the game's scripts (sparse clone of the game's repository,
Assets/Scripts/...) and to the hook.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the player's ``CharacterController.isGrounded``, the flag the game
  itself reads to allow a jump and to settle its own ground state (Player/PlayerBehaviour.cs:149,
  :286 and :302), sent by the hook as ``grounded`` (hook/UfaHook.cs:562). wall_contact is null: the
  controller's side contact (``collisionFlags``) is not sent by the hook. The game has no ladder, so
  on_ladder is null.
* ``extra.objective``: one row "level_exit" of kind "exit". The level has one exit, the
  ``FinishLevel`` trigger, which calls ``LevelManager.LoadNext`` when the player enters it
  (Environment/FinishLevel.cs:27 to :33); that sets the game's own ``LevelManager.isLoading``
  (GameManager/LevelManager.cs:78 to :93). The hook ends the episode with reason "level_complete" when
  it reads ``isLoading`` true while the player is not dead (hook/UfaHook.cs:524 to :529). state is
  "reached" then, else null. No counter, goal, progress or timer exists, so all are null.
* ``episode.outcome``: from the game's own end screen verdict. Both ways out of the level load the
  next scene, which is EndScreen (ProjectSettings/EditorBuildSettings.asset, GamePlay then EndScreen,
  LevelManager.cs:47 to :48), and EndScreen shows its win text or its die text by the game's own
  ``PlayerPrefs`` key "Death" (Menu/EndScreen.cs:15 to :17):
    - "won" at reason "level_complete": the exit was reached alive, so "Death" is still the 0 the
      player set at its start (Player/PlayerBehaviour.cs:113) and the game is loading its win screen.
    - "lost" at reason "death": the game sets ``death``, sets "Death" to 1 and loads the end screen in
      one step when energy reaches 0 (Player/PlayerBehaviour.cs:214 to :219); the hook ends on that
      same ``player.death`` (hook/UfaHook.cs:518 to :522).
    - "unknown" for every other end (the step cap, any end without a reason).
  The hook ignores every later change once done (hook/UfaHook.cs:517), so the reason stays.
* Not claimed: zone (the game keeps no named regions the hook sends), streak, buys, dropped_by.
  zoom: the game has a held "Aim" button that narrows the camera to ``fieldOfViewAim``
  (Player/inputManeger.cs:65 to :69, PlayerBehaviour.cs:385 to :418), and the hook does send the live
  ``fov``, but the hook's input shim maps no "Aim" button (hook/UfaHook.cs:78 to :82), so zoom is
  False. drop: one gun, no drop, False.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from the player's CharacterController.isGrounded (hook grounded), the flag "
                         "the game reads for its jump; wall_contact null (not sent), on_ladder null (no ladder)"),
    "extra.objective": ("level_exit: reached when the game's own LevelManager.isLoading turns true with the "
                        "player alive (FinishLevel trigger, hook reason level_complete)"),
    "episode.outcome": ("won at the exit (EndScreen win text, Death pref 0), lost at the game's own death "
                        "(Death pref 1, die text); unknown at the step cap and any other end"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="System Hazard: move_state, the level exit and outcome. The game's Aim zoom "
                               "is not mapped by the hook; no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    g = raw.get("grounded")
    obs["extra"]["move_state"] = {"on_ground": None if g is None else bool(g),
                                  "wall_contact": None, "on_ladder": None}
    reason = raw.get("reason")
    obs["extra"]["objective"] = [{"id": "level_exit", "kind": "exit", "progress": None, "timer_s": None,
                                  "owner": None, "state": "reached" if reason == "level_complete" else None}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif reason == "level_complete":
        ep["outcome"] = "won"
    elif reason == "death":
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
