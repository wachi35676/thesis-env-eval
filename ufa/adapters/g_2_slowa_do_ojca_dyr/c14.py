"""Contract 1.4 for "2 slowa do ojca dyr" (fix group ``contract_1_4``, off by default). Python only:
every value is already sent by the shipped hook (hook/UfaHook.cs), no game side change.

Source citations. D:/fps-slr/games/R62073-2-slowa-do-ojca-dyr holds only the release binaries. The
game source cited below is the pristine BASE text of the SVN r29 working copy the adapter builds
(hook/apply.sh:13, ``svn checkout -r 29 .../dwaslowadoojca/code/trunk``), read with ``svn cat -r BASE``
in WSL at /root/ufa_R62073/src/WindowsGame20110420/WindowsGame20110420 (GameMode.cs,
GameModeArcade.cs, GameModeSurvival.cs, Gift.cs). The hook adds its calls at the lines
hook/patch_source.py:18 to :19 names.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``: one row per gift of the round, in the game's own list order
  (``ComponentPlay.gifts``), id "gift<i>", kind "other" (a gift the thieves carry to a door). owner is
  the game's own ``Gift.owner`` (Gift.cs:17), the player carrying it, sent by the hook as the player's
  index in ``play.players`` (UfaHook.cs:68 to :71 and :315 to :322): index 0 is the agent and is
  written "self" (as in the events), another index is the enemy's actor id, -1 (nobody) is null.
  progress, timer_s and state are null (the game keeps no counter, clock or state per gift beyond its
  owner and position).
* ``episode.outcome``, from the hook's ``reason``, set only inside the game's own end calls (the hook's
  ``OnEnd`` is inserted at ``win = true`` and ``whyLost = why``, patch_source.py:18 to :19,
  UfaHook.cs:113 to :118):
    - "won" for reason "win": ``GameMode.endGameWin`` (GameMode.cs:99 to :107), whose only caller is
      ``GameModeArcade.Update`` when the player's score reaches the stage's ``max_score``
      (GameModeArcade.cs:25 to :28). So a win exists only in arcade mode, where it is the clear of
      that stage; the default survival launch (adapter config ``mode`` "survival") can only end lost.
    - "lost" for reason "death": ``endGameLost("You Die")`` when ``playerOne.life == 0``
      (GameMode.cs:52 to :55).
    - "lost" for reason "gift_stolen": ``endGameLost("Gift have been stolen")`` when any gift stands on
      a door block (GameMode.cs:58 to :65). These are the only two calls of ``endGameLost``.
    - "unknown" at any other done observation (none is produced by the adapter today; a step cap is
      the caller's).
* Not claimed: extra.move_state (the hook sends no ground or contact state, and the game has no
  jump), zone, streak, buys, dropped_by. Zoom: the game has none (fov fixed at PiOver4). Drop: no
  input. Both declared False.
Live check (game batch): an arcade stage cleared reaches reason "win" and "won"; a survival death
and a stolen gift give "lost"; a gift owner reads an enemy id while carried and null once dropped.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.objective": ("one row per gift with its owner from the game's own Gift.owner (hook gifts, "
                        "UfaHook.cs State), 0 the agent as self"),
    "episode.outcome": ("won at GameMode.endGameWin (arcade stage score reached), lost at endGameLost "
                        "(You Die, or a gift stolen to a door); from the hook's reason set in those calls"),
}

_OUTCOME = {"win": "won", "death": "lost", "gift_stolen": "lost"}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="2 slowa do ojca dyr: the gifts with their owners and outcome. No zoom, no drop.")


def _owner(o: Any) -> Any:
    o = int(o)
    # Ruling of 2026-11-17: owner 0 stays null until a source line confirms it means the agent.
    return None if o <= 0 else o


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    obs["extra"]["objective"] = [{"id": f"gift{i}", "kind": "other", "progress": None, "timer_s": None,
                                  "owner": _owner(g[3]), "state": None}
                                 for i, g in enumerate(raw.get("gifts") or [])]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    else:
        ep["outcome"] = _OUTCOME.get(raw.get("reason") or "", "unknown")
    return obs
