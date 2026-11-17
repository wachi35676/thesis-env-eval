"""Contract 1.4 for bSerene (fix group ``contract_1_4``, off by default). Python only: every value is
already sent by the shipped hook (hook/ufa_hook.inc, ``UfaState`` and ``UfaCheckEnd``), no game side
change. Game source lines below are src/Winmain.cpp of the game, counted by newline (the file
mixes CRLF and LF line ends, so an editor may number them differently).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``: one row ``arena`` of kind "kill_goal". The game's win rule is
  ``deadMonsters > floor(numberMonsters * VICTORYCONDITION)`` with VICTORYCONDITION 0.75
  (Winmain.cpp:1365, 41293-41295). ``count`` is the game's own ``deadMonsters`` counter
  (``World::ShowDeadMonsters``, Winmain.cpp:7169; hook ``deadm``, ufa_hook.inc:196-199). ``goal`` is
  null: the game's threshold moves with every monster born and the hook does not send it (computing
  it here would be a ratio computed in Python). Beside them, the game's own counters ``live``
  (``ShowLiveMonsters``, Winmain.cpp:7167, hook ``live``) and ``at_start`` (hook ``mstart``, the
  hook's one read of the game's ``ShowLiveMonsters`` right after ``World::Load``, ufa_hook.inc:240;
  Load ends with ``numberMonstersAtStart = numberMonsters`` with ``deadMonsters`` reset to 0,
  Winmain.cpp:39059, 44201, so the two agree at that read, while the game's outnumbered rule at
  41333-41339 reads its own ``numberMonstersAtStart``). Both are also in the 1.3 extra as
  ``monsters_live`` and ``monsters_at_start``. progress is null. state is "won" once the
  episode has ended on the game's own win flag (see the outcome), else null.
* ``episode.outcome`` (null while running), from the hook's end reason, which reads the game's own
  flags in ``UfaCheckEnd`` (ufa_hook.inc:265-278):

  - ``arena_won``: the game's own ``bPlayerHasWon`` (set by the win rule, Winmain.cpp:41293-41295,
    or at the end of the document sequel, Winmain.cpp:19868). "won" only while the hook's ``dead``
    (the game's own ``Player::IsDead``, Winmain.cpp:6277) is false. If the game also counts the
    player dead on that pass the source does not say clearly which end it shows (the death trailer
    and message 2 at Winmain.cpp:41347-41353, then message 3 for a win at 41539-41541, while the
    score and difficulty paths at 11207 and 11579 read only bPlayerHasWon), so it is "unknown".
  - ``player_dead`` (health < 0, the game's own test that sets ``bPlayerHasLost``, 41309-41315),
    ``fell_off_world`` (the game's own ``isFalling`` after leaving the playground, 36031-36035, which
    sets ``bPlayerHasFallen``, 41321-41327) and ``outnumbered`` (the game's own
    ``bPlayerIsOutnumbered``, 41333-41339): "lost". All three are the game's own ``Player::IsDead``
    (Winmain.cpp:6277).
  - ``step_limit`` (a cap the caller supplies) and anything else: "unknown".

* Not claimed: ``extra.move_state``. The hook sends no ground, wall or ladder flag; it sends the
  game's own ``isLevitating`` and ``isFalling`` (already in the 1.3 extra as ``levitating`` and
  ``falling``), and an ``on_ground`` from them would be rebuilt in Python. Also not claimed: zone,
  streak, buys and dropped_by (not in the game or not sent). zoom is False (the field of view is
  fixed). drop is False: the game's bomb crystal drop (F6, reached through the contract's ``use``
  when a crystal is carried, ufa_hook.inc:249-252) is not the 1.4 drop weapon or drop item action,
  so it stays on ``use`` and drop is not declared.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.objective": ("arena kill goal: count from the game's deadMonsters (hook deadm), goal null "
                        "(the moving 0.75 threshold is not sent), live and at_start from the game's own "
                        "monster counters (hook live and mstart)"),
    "episode.outcome": ("won at the game's bPlayerHasWon with the player not dead, lost at the game's "
                        "own death, fall and outnumbered ends (Player::IsDead), unknown at a step "
                        "limit and when win and death coincide"),
}

_LOST = ("player_dead", "fell_off_world", "outnumbered")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="bSerene: the arena kill goal and outcome. No move_state, no zoom; the "
                               "bomb crystal drop stays on use, so drop is not declared.")


def _outcome(r: Mapping[str, Any]) -> str:
    reason = r.get("reason") or None
    if reason == "arena_won":
        return "unknown" if r.get("dead") else "won"
    if reason in _LOST:
        return "lost"
    return "unknown"


def post_obs(r: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    ep = obs["episode"]
    outcome = _outcome(r) if ep.get("done") else None
    obs["extra"]["objective"] = [{"id": "arena", "kind": "kill_goal", "progress": None, "timer_s": None,
                                  "owner": None, "state": "won" if outcome == "won" else None,
                                  "count": int(r["deadm"]), "goal": None,
                                  "live": int(r["live"]), "at_start": int(r["mstart"])}]
    ep["outcome"] = outcome
    return obs
