"""Contract 1.4 for TUER (fix group ``contract_1_4``, off by default). Python only: every value is
already sent by the shipped hook (hook/java/engine/ufa/UfaHook.java, ``state()``), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``, two rows.

  - ``kill_all_enemies``, kind "kill_goal". The level's one objective is the game's own
    ``KillAllEnemiesObjective`` (GameState.java:1514, 1533, 2000-2013: completed when
    ``getEnemiesCount() == getKilledEnemiesCount()``). ``count`` is the game's own
    ``GameStatistics.getKilledEnemiesCount()``, sent by the hook as ``killed`` (UfaHook.java:723).
    ``goal`` is null: the game's target ``getEnemiesCount()`` is not in the hook's state (counting
    the actor list here would be counting in Python). progress and state are null (no ratio is
    computed, and the hook's one shot ``objective`` event is not latched across steps).
  - ``mission``, kind "exit". The mission ends when the player walks onto the teleporter that
    leaves the level (GameState.java:741-753). ``state`` is the game's own ``MissionStatus`` name
    sent by the hook as ``status`` (UfaHook.java:707, 722): null while running, then COMPLETED,
    FAILED, DECEASED or ABORTED (MissionStatus.java:26-46).

* ``episode.outcome`` (null while running):

  - "won" when the game's own mission status is COMPLETED (adapter reason ``mission_completed``):
    "the objectives of the mission have been achieved and the player is still alive"
    (MissionStatus.java:28-32), set by GameState.java:743-753 only for a living player with every
    objective completed, with the victory sound (GameState.java:758-765).
  - "lost" when the game's own mission status is FAILED (reason ``mission_failed``): the player
    reached the end with an objective not achieved (MissionStatus.java:33-37, GameState.java:747-753),
    and the game plays its game over sound (GameState.java:766-768).
  - "lost" at the player's death (reason ``death``): the hook's ``hp`` is the game's own
    ``PlayerData.getHealth()`` and the game's own ``isAlive()`` is ``health > 0``
    (PlayerData.java:202-204); on that state the game sets DECEASED (GameState.java:1049).
  - "unknown" for every other end (none is produced by this adapter today; the adapter enforces no
    step cap of its own).

* Not claimed: ``extra.move_state`` (the hook sends no ground, wall or ladder state, and the game
  has no jump), zone, streak, buys and dropped_by (not in the game or not sent). zoom and drop are
  False (ruling 3, no new input). The game source only calls ``setFrustumPerspective`` with the
  camera's existing ``getFovY()`` (ScenegraphStateWithCustomCameraParameters.java:85, 98,
  Ardor3DGameServiceProvider.java:359), so no field of view change on an input was found. The only
  "drop" in the player code is ``unselectWeaponInUse`` putting a weapon back into the hand container
  (PlayerData.java:765-778), not a drop into the world; no drop input was found in the game's input
  or state machine code.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.objective": ("kill_all_enemies: count from the game's GameStatistics.getKilledEnemiesCount() "
                        "(hook killed), goal null (getEnemiesCount not sent); mission: state from the "
                        "game's MissionStatus (hook status)"),
    "episode.outcome": ("won at MissionStatus COMPLETED, lost at MissionStatus FAILED and at the "
                        "player's death (PlayerData.isAlive is health > 0, the game sets DECEASED), "
                        "unknown otherwise"),
}

_OUTCOME = {"mission_completed": "won", "mission_failed": "lost", "death": "lost"}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="TUER: the kill all enemies objective, the mission status and outcome. "
                               "No move_state, no zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    killed = raw.get("killed")
    status = raw.get("status")
    obs["extra"]["objective"] = [
        {"id": "kill_all_enemies", "kind": "kill_goal", "progress": None, "timer_s": None,
         "owner": None, "state": None, "count": int(killed) if killed is not None else None, "goal": None},
        {"id": "mission", "kind": "exit", "progress": None, "timer_s": None, "owner": None,
         "state": str(status) if status is not None else None},
    ]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    else:
        ep["outcome"] = _OUTCOME.get(ep.get("reason"), "unknown")
    return obs
