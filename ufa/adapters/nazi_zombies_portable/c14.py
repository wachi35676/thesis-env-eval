"""Contract 1.4 for Nazi Zombies: Portable (fix group ``contract_1_4``, off by default). Python only:
every value is already sent by the bridge every step (``NZPB_WriteState`` in
hook/fteqw-f937b9d-nzp-bridge-hl2.patch), no bridge or game change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``, two rows.
  - "round", kind "wave": ``count`` is the game's own round counter, the QuakeC global ``rounds``
    (patch line 677, ``g.rounds``). ``goal`` is null, the game has no last round. Beside it, under the
    game's own names and unchanged, the QuakeC globals ``Total_Zombies``, ``Current_Zombies`` and
    ``Remaining_Zombies`` (patch lines 678-680) and ``dogRound`` (line 683). Their exact meaning is
    not checked here, so none of them is used as ``count`` or ``goal`` and nothing is subtracted.
  - "power", kind "other": ``state`` "on" or "off" from the QuakeC global ``isPowerOn`` (patch line
    681), with ``activated_power_switches`` (line 682) beside it.
  ``progress`` and ``timer_s`` are null (no ratio here, and the game holds no countdown the bridge
  sends). While the server is not active the bridge sends no globals (patch lines 667-670) and every
  value of both rows is null.
* ``episode.outcome``: "lost" at the game's own game over on a map with no ending trigger, "unknown"
  at every other end. The bridge sets ``gameover`` while an entity of class ``gameover_watcher``
  exists (patch lines 690-695). In the shipped progs (``game/nzp/progs.dat``, its function and
  statement tables read offline; QuakeC source files are not shipped and the file names are stripped)
  that class is spawned by ``EndGameSetup``, whose only callers are ``LastStand_Begin`` (the player
  goes down with no revive left: the loss), ``touch_ending`` (the touch of a ``func_ending`` entity,
  a map's bought ending) and ``Gamemode_GunGame_EndGame`` (the gun game mode's end). The only other
  functions naming the class, ``Gamemode_Sticks_Frame`` and ``Gamemode_WW_Frame``, look it up by
  classname (a find, not a spawn) and are dispatched from ``Gamemode_Frame`` by a switch on
  ``current_gamemode``, so they run only in their own modes. The game over flag alone therefore does
  not say lost. In the loss path ``EndGameSetup`` sets the downed player's
  ``downed`` back to 0 and its ``health`` to 100 before it returns, so neither field marks the loss
  at the game over step and neither is used. The
  default map ``nzp_warehouse`` has no ``func_ending`` entity in its shipped BSP (checked by text
  search of ``game/nzp/maps/nzp_warehouse.bsp``; ``4all`` and ``bunker-defense`` do have one), and the
  adapter runs classic mode (ADAPTER.md pass 3: ``sv_gamemode 0``), so on that map the only route to
  game over is the loss. Any other map is "unknown". ``map_restarted``, an inactive server and
  ``max_steps`` are ends the game does not declare as lost or won: "unknown".

  RUN TREE CONFIRMED (auditor note, docs/fps-expansion/coach-v3/relay/C14-AUDITOR-NOTE-2026-11-17.md
  item 1, BLIND SAFE, written by the non blind auditor who read the progs the run tree actually loads
  and its source): on ``nzp_warehouse`` in the launched default mode the solo player going down
  without the revive perk is the game's own game over, which ends the game and moves to the map
  rotation, so it reads "lost"; the map has no game ending win, so there is never "won". Every other
  end (the step cap, our own stop) stays "unknown". (The auditor's wording "does not belong in
  NO_ENDING_MAPS" refers to the empty list of the previous commit; the constant is renamed
  GAMEOVER_IS_LOSS_MAPS below to say what it means.)

Not filled, and why:

* ``events.pickup.via_buy`` is NOT claimed. The bridge reports no purchase event: it sends the agent's
  ``points`` (patch line 708) and the interactables list ``it`` with each entity's ``cost`` (patch
  lines 768-788). The adapter's existing ``objective`` event with ``spent_points`` and its weapon
  ``pickup`` events are read from a fall in points and a newly held weapon between two steps, which
  is an inference, and ruling 1 forbids building a buy (item and price paid) from such a difference.
* ``extra.move_state`` is NOT claimed. The bridge sends the edict ``flags`` (patch line 720), but no
  file available here shows that the engine keeps the ground bit current for this client body under
  the game's own player physics; that needs a live check (the bit clearing during a jump) first.
* zoom: the engine narrows the view while aiming down sights (``viewzoom``), but the contract has no
  mapped input for it and ruling 6 needs a live field of view proof, which is left to the pilot's fov
  test. Declared False. drop: no input. Declared False.
* zone, streak and dropped_by: not sent. Not claimed.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: Maps on which the game's own game over, in the launched default mode, is the loss (no game ending
#: win exists there): confirmed for the run tree by the auditor's note of 2026-11-17, item 1.
GAMEOVER_IS_LOSS_MAPS: frozenset[str] = frozenset({"nzp_warehouse"})
#: The old name, kept so a reader of earlier commits finds it.
NO_ENDING_MAPS = GAMEOVER_IS_LOSS_MAPS

CLAIMS = {
    "extra.objective": ("round row: count from the QuakeC global rounds, with Total_Zombies, Current_Zombies, "
                        "Remaining_Zombies and dogRound beside it unchanged; power row: state from isPowerOn"),
    "episode.outcome": ("lost at the game's own game over (gameover_watcher, spawned by EndGameSetup) on a map "
                        "with no func_ending in classic mode, where only LastStand_Begin reaches it; unknown at "
                        "every other end and on every other map"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("Nazi Zombies: Portable: round and power rows and the outcome. No buy events "
                                "(the bridge reports none), no move state, no zoom (needs the live fov test), "
                                "no drop."))


def _int(v: Any) -> int | None:
    """A QuakeC float global as an int, or null when absent, not finite, negative or not whole."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if not math.isfinite(f) or f < 0 or not f.is_integer():
        return None
    return int(f)


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    g = raw.get("g") or {}
    power = _int(g.get("isPowerOn"))
    dog = _int(g.get("dogRound"))
    obs["extra"]["objective"] = [
        {"id": "round", "kind": "wave", "progress": None, "timer_s": None, "owner": None,
         "state": None, "count": _int(g.get("rounds")), "goal": None,
         "total_zombies": _int(g.get("Total_Zombies")), "current_zombies": _int(g.get("Current_Zombies")),
         "remaining_zombies": _int(g.get("Remaining_Zombies")),
         "dog_round": None if dog is None else bool(dog)},
        {"id": "power", "kind": "other", "progress": None, "timer_s": None, "owner": None,
         "state": None if power is None else ("on" if power else "off"), "count": None, "goal": None,
         "activated_power_switches": _int(g.get("activated_power_switches"))}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") == "gameover" and raw.get("gameover") and raw.get("map") in GAMEOVER_IS_LOSS_MAPS:
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
