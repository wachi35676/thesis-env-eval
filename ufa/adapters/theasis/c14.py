"""Contract 1.4 for Theasis (fix group ``contract_1_4``, off by default). Python only: every value is
already sent by the shipped hook (``hook/ufa_hook.js`` ``observe()``), no page script.

Game source: D:/fps-slr/games/R00162-theasis/src/src/engine.js and character.js (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``, two rows.
  - ``village_gate`` (kind "other"): ``state`` "open" or "closed" from the game's own ``villageDoor``
    node, which the game disables to open the gate (``villageDoor.setEnabled(false)``, engine.js:184;
    hook ``gateOpen`` = ``!villageDoor.isEnabled()``). ``goal`` is the game's own target, 14 non
    skeleton enemies destroyed (``let villageDoorHealth = 14``, engine.js:176, counted down per frame
    at 177-191). ``count`` is null: the game's counter ``villageDoorHealth`` is a closure local, reset
    to 14 every frame the gate stays shut (engine.js:190), so neither the hook nor a page script can
    read it, and counting destroyed enemies here is forbidden (ruling 1).
  - ``all_enemies`` (kind "kill_goal"): ``goal`` is the game's own 19 (``if(enemiesDestroyed >= 19)``,
    engine.js:203); ``state`` is "completed" once the game has declared the victory (below), else null.
    ``count`` is null for the same reason (``enemiesDestroyed`` is a per frame local, engine.js:196-200).
* ``episode.outcome``: "won" only when the game itself has declared the victory. The game does so by
  ``alert("Thank you for playing ! ")`` and ``location.reload()`` (engine.js:203-208), which the
  working copy's patch turns into ``window.__ufaWon=1`` (hook/apply_hook.py PATCHES; hook ``won``).
  Every other end is "unknown": the adapter's end at ``health <= 0`` (the game itself never ends on
  death, its "Game Over" alert and reload are commented out, character.js:47-48), the adapter's own
  "victory" from ``all actors dead`` before the game has set its flag (the game's check runs in
  ``onBeforeRenderObservable``, so on the step of the last kill it may not have run yet), and the
  adapter's ``max_steps``.

Not filled, and why:

* Enemies left: the 1.3 ``extra.enemies_left`` is counted by the adapter from the actors, not held by
  the game, so it is not reused (ruling 1).
* ``extra.move_state``: the game keeps no ground flag (the hook's ``ground`` is a picked floor height).
* ``extra.zone``, ``extra.streak``, buys and ``dropped_by``: not in the game (pickups are collected by
  walking over them).
* zoom and drop are declared False. The survey's zoom hint is NOT verified: the game's pointer handler
  acts only on ``evt.button == 0`` (engine.js:282-302) and nothing in src/*.js writes ``camera.fov``
  (it stays at Babylon's default 0.8 rad). So zoom is not a game batch item unless a reader finds a
  zoom in the shipped bundle. No drop in the game.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: engine.js:176 ``let villageDoorHealth = 14`` (non skeleton enemies to destroy before the gate opens)
GATE_GOAL = 14
#: engine.js:203 ``if(enemiesDestroyed >= 19)``
ALL_ENEMIES_GOAL = 19

CLAIMS = {
    "extra.objective": ("village_gate: state from the game's own villageDoor node (hook gateOpen), goal 14 "
                        "(engine.js:176); all_enemies: goal 19 (engine.js:203), state completed once the game "
                        "declared the victory; count null for both, the game's counters are frame locals"),
    "episode.outcome": ("won only when the game itself declared the victory (engine.js:203-208, its reload "
                        "patched to window.__ufaWon, hook won); unknown at every other end, including death, "
                        "which the game never ends on (character.js:47-48 commented out)"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("Theasis: gate and all enemies rows and the outcome. No zoom found in the "
                                "game source (only button 0 is handled, camera.fov is never written), no drop."))


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    won = bool(raw.get("won"))
    obs["extra"]["objective"] = [
        {"id": "village_gate", "kind": "other", "progress": None, "timer_s": None, "owner": None,
         "state": "open" if raw.get("gateOpen") else "closed", "count": None, "goal": GATE_GOAL},
        {"id": "all_enemies", "kind": "kill_goal", "progress": None, "timer_s": None, "owner": None,
         "state": "completed" if won else None, "count": None, "goal": ALL_ENEMIES_GOAL}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif won:
        ep["outcome"] = "won"
    else:
        ep["outcome"] = "unknown"
    return obs
