"""Contract 1.4 for Cube (2005) (fix group ``contract_1_4``, off by default). Python only: every value
is already sent by the shipped hook (hook/ufa_hook.cpp), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the engine's own ``physent.onfloor`` (hook ``p.onfloor``). The game
  keeps no wall contact or ladder state, so both are null. ``mode`` is "water" while the engine's own
  ``inwater`` is set, "dry" while it is clear (ruling H262, 2026-11-20), null only when the
  hook omits it.
* ``extra.objective``: the single player monster invasion of the DMSP mode, one row of kind
  "kill_goal" with the game's own counters ``numkilled`` (count) and ``monstertotal`` (goal), and
  ``spawnremain`` (monsters still to spawn) as ``state``-free extra key ``spawn_remaining``. progress
  is null (no ratio is computed here).
* ``episode.outcome``: "won" when the game itself enters ``intermission`` (the map cleared, reason
  ``map_cleared``). A death does not end the episode (the game restarts the map), so there is no game
  "lost" end. Every end the adapter supplies (``max_steps``) is "unknown".
* Not claimed: zone, streak, buys, dropped_by (not in the game or not sent); zoom (the game has none,
  fov never narrows) and drop (no input).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from physent.onfloor (hook p.onfloor), mode water or dry (H262) from p.inwater, "
                         "wall_contact and on_ladder null (not kept by the game)"),
    "extra.objective": "kill goal from the game's numkilled and monstertotal, spawnremain beside them",
    "episode.outcome": ("won at the game's own intermission (map cleared), unknown at every adapter end; "
                        "a death restarts the map, so the game has no lost end"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Cube: move_state, the invasion kill goal and outcome. No zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    p = raw.get("p") or {}
    obs["extra"]["move_state"] = {"on_ground": bool(p["onfloor"]) if "onfloor" in p else None,
                                  "wall_contact": None, "on_ladder": None,
                                  "mode": None if p.get("inwater") is None else ("water" if p["inwater"] else "dry")}
    obs["extra"]["objective"] = [{"id": "invasion", "kind": "kill_goal", "progress": None, "timer_s": None,
                                  "owner": None, "state": "cleared" if raw.get("intermission") else None,
                                  "count": int(raw["numkilled"]), "goal": int(raw["monstertotal"]),
                                  "spawn_remaining": int(raw["spawnremain"])}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") == "map_cleared" and raw.get("intermission"):
        ep["outcome"] = "won"
    else:
        ep["outcome"] = "unknown"
    return obs
