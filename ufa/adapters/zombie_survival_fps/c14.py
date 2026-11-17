"""Contract 1.4 for Zombie Survival FPS (fix group ``contract_1_4``, off by default). Python only: every
value is already sent by the shipped hook (``hook/ufa_hook.js`` ``snapshot()``), no page script.

Game source: D:/fps-slr/games/R31169-zombie-survival-fps/src/script.js (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``: one row, the wave. ``count`` is the game's own wave counter ``currentWave``
  (script.js:166, raised in ``completeWave``, 2426-2429; hook ``game.wave``). ``goal`` null: the waves
  are endless (``startWave`` after ``timeBetweenWaves`` with no final wave, 2436-2444, and no victory
  anywhere in the game). ``state`` is "in_progress" while the game's own ``waveInProgress`` is set
  (2263, 2428), else "between_waves". ``timer_s`` null: the gap to the next wave is a bare
  ``setTimeout`` (2441-2443), so the game holds no remaining seconds. Beside them, under their own
  names, ``zombies_this_wave`` is the game's own ``zombiesThisWave`` (the wave's spawn target, 2265) and
  ``zombies_spawned`` its ``zombiesSpawnedThisWave`` (2266). The count is the game's own variable as
  held: the game over screen prints ``currentWave - 1`` (4347), which is not used here.
* ``episode.outcome``: "lost" when the game's own ``gameState`` is "gameOver", set only by the game's
  own ``gameOver()`` (script.js:4331-4333), which is called only from ``takeDamage`` when
  ``playerHealth <= 0`` (3840-3847) and shows the game over screen (4354-4355); hook ``state``. The game
  has no win. Every other end (the adapter's ``max_steps``, or any other non playing state such as
  "paused") is "unknown".

Not filled, and why:

* ``extra.move_state``: the game has no jump, no ground flag and no wall or ladder state (the keys are
  WASD and arrows only, script.js:3018-3035; the camera height is fixed), and the hook sends none.
* ``extra.zone``, ``extra.streak``, buys and ``dropped_by``: none in the game (health and ammo packs are
  floor pickups, not drops by a player; ``zombieKills`` is a run total, not a life streak).
* zoom and drop False, and no game batch item: the camera's fov is a constant 75 (script.js:375-380, never
  changed), the right mouse switches weapon (3258-3260), and there is no drop input.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.objective": ("the wave: count = the game's own currentWave (hook game.wave), goal null (endless), state "
                        "from waveInProgress, zombies_this_wave and zombies_spawned beside it; no timer (setTimeout)"),
    "episode.outcome": ("lost when the game's own gameState is 'gameOver' (gameOver(), script.js:4331, called only "
                        "at playerHealth <= 0, 3847); the game has no win; unknown at max_steps and any other end"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Zombie Survival FPS: the wave row and outcome. No move state, no zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    g = raw["game"]
    obs["extra"]["objective"] = [
        {"id": "wave", "kind": "wave", "progress": None, "timer_s": None, "owner": None,
         "state": "in_progress" if g["waveInProgress"] else "between_waves",
         "count": int(g["wave"]), "goal": None,
         "zombies_this_wave": int(g["zombiesThisWave"]), "zombies_spawned": int(g["spawned"])}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif raw.get("state") == "gameOver" and ep.get("reason") == "death":
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
