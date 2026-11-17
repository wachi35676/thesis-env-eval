"""Contract 1.4 for Red Planet Rampage (fix group ``contract_1_4``, off by default). Python only:
every value below is already sent by the compiled hook (hook/UfaHook.cs), no rebuild.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own ground state of ``PlayerMovement``, a two value enum
  ``GroundState {InAir, Grounded}`` (Assets/Scripts/Control&Input/PlayerMovement.cs:8 to :12) held
  in ``state`` and exposed as ``StateIsAir`` (:111 to :112), switched by the game every update
  (:398 to :423). The hook sends it as ``extra.in_air`` (hook/UfaHook.cs:673), so on_ground is the
  game's ``Grounded`` value. After the agent's death (``alive`` false) the hook may no longer hold the
  body and then sends false, so on_ground is null there. The game keeps no wall contact and no ladder,
  so both are null.
* ``extra.objective``: one row "chips" of kind "collect". count is the game's own chip counter
  ``PlayerIdentity.Chips`` (Assets/Scripts/Gamestate/PlayerIdentity.cs:36, capped at the ruleset's
  MaxChips at :99), sent as ``extra.chips`` (hook/UfaHook.cs:657). goal is the match target of the
  shipped default ruleset ``FirstTo30Chips``: ``MatchWinCondition`` Chips, FirstToX,
  ``AmountForStopCondition: 30`` (Assets/ScriptableObjects/Rules/FirstTo30ChipsRules.asset:19 to
  :23, checked by Ruleset.cs:293). It is set only when the hook's ``extra.game_mode`` names that
  mode (hook/UfaHook.cs:663), else null. progress and state are null: the match win is decided after
  a round, outside the one round episode.
* ``episode.outcome``: from the game's own round winner, which the hook names in the detail of its
  ``round_end`` event (hook/UfaHook.cs:592 to :599, from ``MatchController.onOutcomeDecided``):
    - "won" when the detail is "won": the game's ``Round.Winner`` (set by ``CheckWinCondition`` and
      ``DetermineWinner``, Assets/Scripts/Gamestate/Round.cs:161 to :184, copied to every client by
      ``UpdateFromSummary`` :198 to :200 from ``EndActiveRoundRpc``, MatchController.cs:220 to :227)
      is the agent's own player id. The round is free for all, so only the agent as the named winner
      is a win.
    - "lost" when the detail is "lost": the game named another player as the round winner.
    - "unknown" for every other end: the round timer running out with no winner named (detail
      "timer"), and the agent's death (reason "death", hook/UfaHook.cs:566 to :571), which the hook
      ends on before the game decides the round (the game names a winner only when fewer than two
      players live, and a last frame shot can still name the dead agent, Round.cs:173 to :181).
  The verdict arrives in the events of the step that ends the episode only, so it is kept for the
  rest of the episode (a step after done only advances the game) and cleared at reset.
* Not claimed: zone (the game's death triggers, DeathTriggerScript, are not sent by the hook),
  streak, buys (the auction scene is never reached), dropped_by; no round timer row, because the game
  holds only the elapsed time (Timer.ElapsedTime) and the HUD subtracts it from the round length
  itself (MatchController.cs:265 to :268), so no remaining seconds are held. zoom: the game has a
  held zoom input (``onZoomPerformed``, PlayerMovement.cs:204 and :274 to :296) but the hook has no
  verb for it, so zoom is False. drop: the game has no weapon drop, False.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: Assets/ScriptableObjects/Rules/FirstTo30ChipsRules.asset:19 to :23 (gameMode 1, Chips, FirstToX, 30)
CHIP_MODE = "FirstTo30Chips"
CHIP_GOAL = 30

CLAIMS = {
    "extra.move_state": ("on_ground from PlayerMovement's own GroundState (hook extra.in_air, StateIsAir), "
                         "null after death; wall_contact and on_ladder null (not kept by the game)"),
    "extra.objective": ("chips: the game's own PlayerIdentity.Chips (hook extra.chips) against the shipped "
                        "FirstTo30Chips match target 30 (FirstTo30ChipsRules.asset), goal only in that mode"),
    "episode.outcome": ("won or lost from the game's own Round.Winner as named in the hook's round_end event; "
                        "unknown at the agent's death, a timer end with no winner and any other end"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Red Planet Rampage: move_state, the chip goal and the round outcome. "
                               "No zoom verb in the hook, no drop in the game.")


def post_obs(adapter: Any, raw: Mapping[str, Any], obs: dict[str, Any], *, first: bool) -> dict[str, Any]:
    if first:
        adapter._c14_verdict = None
    for e in raw.get("events") or []:
        if (isinstance(e, Mapping) and e.get("type") == "round_end"
                and getattr(adapter, "_c14_verdict", None) is None):
            adapter._c14_verdict = e.get("detail")
    ex = raw.get("extra") or {}
    air = ex.get("in_air")
    obs["extra"]["move_state"] = {"on_ground": None if (air is None or not raw.get("alive")) else not bool(air),
                                  "wall_contact": None, "on_ladder": None}
    chips = ex.get("chips")
    obs["extra"]["objective"] = [{"id": "chips", "kind": "collect", "progress": None, "timer_s": None,
                                  "owner": None, "state": None,
                                  "count": None if chips is None else int(chips),
                                  "goal": CHIP_GOAL if ex.get("game_mode") == CHIP_MODE else None}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    else:
        v = getattr(adapter, "_c14_verdict", None)
        ep["outcome"] = v if v in ("won", "lost") and raw.get("reason") == "round_end" else "unknown"
    return obs
