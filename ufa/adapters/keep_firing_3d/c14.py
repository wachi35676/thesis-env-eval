"""Contract 1.4 for Keep Firing 3D (fix group ``contract_1_4``, off by default). Python only: every value
is already sent by the shipped hook (``hook/UfaHook.cs`` ObsJson), no hook change.

Game source: D:/fps-slr/games/R33297-keep-firing-3d/src/Keep Firing 3D/Assets/Scripts (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state``: ``on_ground`` from the game's own ``Movement_Basic.IsGrounded``
  (Movement/Movement_Basic.cs:13; hook field ``grounded``). The game keeps no wall contact, ladder or
  movement mode: null.
* ``extra.objective``, two rows of kind "other", the game's own endless progression (it has no win):
  - ``level``: ``count`` is the game's own ``ProgressionManager.level.CurrentLevel`` (an int,
    Player/Progresion/ProgressionManager.cs:9-10, raised in LevelManager.cs:101; hook ``extra.level``).
    ``goal`` null: the game has no level cap, and the experience left and the experience goal are not
    sent by the hook.
  - ``score``: ``count`` is the game's own ``ProgressionManager.score.CurrentScore`` (an int,
    ProgressionManager.cs:24-25, raised in ScoreManager.cs:193; hook ``extra.score``). ``goal`` null:
    no target. Beside it, under its own name, ``combo`` is the game's own score multiplier
    ``score.combo.CurrentCombo`` (ProgressionManager.cs:31-41; ScoreManager.cs:190 multiplies each gain
    by it; hook ``extra.combo``).
  No progress ratio and no timer: the game holds no remaining seconds.
* ``episode.outcome``: "lost" at the game's own player death. ``Health.Die`` invokes ``OnDie``
  (Combats/Health.cs:41-43, 70-72) when health reaches 0; the game's own ``GamerOverManager``
  subscribes ``GameOver`` to it (Player/GamerOverManager.cs:20) and shows the game over screen
  (GamerOverManager.cs:28-48). The hook ends the episode on the same event, ``done`` with reason
  "death" (UfaHook.cs:317, 351-356), and does not touch ``GamerOverManager``. The game has no win, so
  never "won". Any other end is "unknown".

Not filled, and why:

* ``extra.streak``: the game keeps no kills in a life and no death streak. Its "combo" is a score
  multiplier that grows with score gains and decays over time (Player/Progresion/ComboManager.cs), not a
  kill streak, so it is not claimed as one (it is carried on the score row instead).
* ``extra.zone``, buys and ``dropped_by``: none in the game (upgrades are automatic on level up).
* Would need a hook change (not claimed): the experience left ``level.CurrentExp`` and the goal
  ``level.ExperienceGoal`` (ProgressionManager.cs:13-18), and the combo record ``ComboRecord``.
* zoom and drop False, and no game batch item: the game has no aim down sights (``Camera.fieldOfView`` is
  a constant 70, FPSView.cs has no zoom) and no drop input (UserControl.cs:19-41: move, jump, fire, auto
  fire only).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from the game's own Movement_Basic.IsGrounded (hook grounded); wall_contact "
                         "and on_ladder null (not kept)"),
    "extra.objective": ("two rows of kind other, no goal (endless game): level = the game's own "
                        "ProgressionManager.level.CurrentLevel, score = score.CurrentScore with its multiplier "
                        "combo = score.combo.CurrentCombo beside it"),
    "episode.outcome": ("lost at the game's own player death (Health.OnDie, the event GamerOverManager.GameOver "
                        "subscribes to; hook done reason death); the game has no win; unknown otherwise"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Keep Firing 3D: ground flag, level and score rows and outcome. No zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    ex = raw["extra"]
    obs["extra"]["move_state"] = {"on_ground": bool(raw["grounded"]) if "grounded" in raw else None,
                                  "wall_contact": None, "on_ladder": None}
    obs["extra"]["objective"] = [
        {"id": "level", "kind": "other", "progress": None, "timer_s": None, "owner": None, "state": None,
         "count": int(ex["level"]), "goal": None},
        {"id": "score", "kind": "other", "progress": None, "timer_s": None, "owner": None, "state": None,
         "count": int(ex["score"]), "goal": None, "combo": int(ex["combo"])}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif raw.get("done") and raw.get("reason") == "death" and not raw.get("alive"):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
