"""Contract 1.4 for Rind (fix group ``contract_1_4``, off by default). Python only: every value is already
sent by the shipped hook (hook/UfaHook.cpp ``state_json``), no game side change and no hook change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own ``CharacterEntity::isGrounded()`` (``grounded ||
  groundedTimer <= coyoteTime``, CharacterEntity.h line 50 of the pristine source, so it includes the
  game's own coyote time), sent by the hook as ``grounded`` (UfaHook.cpp line 213). The game keeps no
  wall contact or ladder state, so both are null. No ``mode`` is given.
* ``extra.zone``: the heal zones. Every ``rind::TempTrigger`` is a heal zone (Enemy.cpp line 294 spawns
  one where an enemy dies, lifetime 4 s; Player.cpp lines 561 to 584 treat any TempTrigger the body's
  collider intersects as one).
  - ``regions``: one row per ``zones`` entry, the game's own ``TempTrigger::getWorldPosition()`` (hook
    UfaHook.cpp lines 246 to 249) as ``center``, after the adapter's fixed axis swap (native y up to
    canonical z up, the same proper rotation the adapter applies to every position). The hook sends no
    extent (the trigger is an OBB scaled from the dying enemy's transform), so ``shape``, ``radius``,
    ``min`` and ``max`` are null; no size is assumed here. ``kind`` is "other" (a heal pad, none of the
    fixed kinds fits better), ``state`` and ``damage_per_s`` null. The id is the zone's position as
    text (a zone never moves), with a suffix on a repeat, the same naming as the items group.
  - ``inside``: from the game's own membership flag ``Player::inHealZone`` (Player.cpp lines 561 to
    584, sent as ``heal_zone``, UfaHook.cpp line 219). The game keeps a yes or no, not WHICH zone, so
    while the flag is set ``inside`` holds one class row, id "heal_zone", that deliberately matches no
    region id, and ``[]`` while it is clear. Which region the body is in is never resolved from
    positions here (ruling 1).
* ``episode.outcome``: "lost" when the game's own ``Player::isDead`` is set (Player.cpp lines 1094 to
  1096, the "You Died" screen; read by the hook through ``PlayerAccess::dead``, UfaHook.cpp lines 68
  and 209, as ``alive``), which the adapter maps to done with reason "death". The game has endless
  waves and no win end, so "won" never occurs. The adapter's own ``max_steps`` end is "unknown".
* Not claimed: objective (the hook sends no wave number or wave goal; ``score`` has no target), streak
  (not kept by the game), buys, dropped_by (no buying or dropping); zoom (right mouse is heal, there is
  no aim down sights, ``fov`` stays 60) and drop (no input). Both actions are declared False.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
HEAL_ZONE_INSIDE_ID = "heal_zone"

CLAIMS = {
    "extra.move_state": ("on_ground from the game's CharacterEntity::isGrounded() (hook grounded, includes "
                         "the game's coyote time), wall_contact and on_ladder null"),
    "extra.zone": ("regions: the game's TempTrigger world positions (hook zones), extent not sent so null; "
                   "inside: the game's own Player::inHealZone flag (hook heal_zone), a class row, not which zone"),
    "episode.outcome": "lost from the game's own Player::isDead (hook alive); no win end; max_steps unknown",
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Rind: move_state, heal zones and outcome. No zoom, no drop.")


def _canon(v: list[float]) -> list[float]:
    # the adapter's fixed axis swap (adapter._pos): native x, z horizontal, y up -> X = x, Y = -z, Z = y
    return [round(float(v[0]), 4), round(-float(v[2]), 4), round(float(v[1]), 4)]


def _regions(zones: list[list[float]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for z in zones:
        p = _canon(z)
        base = "heal_zone@%.2f,%.2f,%.2f" % (p[0], p[1], p[2])
        n = seen.get(base, 0)
        seen[base] = n + 1
        rows.append({"id": base if n == 0 else f"{base}#{n}", "kind": "other", "shape": None,
                     "center": p, "radius": None, "min": None, "max": None, "state": None,
                     "damage_per_s": None})
    return rows


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    ex = obs["extra"]
    ex["move_state"] = {"on_ground": bool(raw["grounded"]) if "grounded" in raw else None,
                        "wall_contact": None, "on_ladder": None}
    inside = None
    if "heal_zone" in raw:
        inside = ([{"id": HEAL_ZONE_INSIDE_ID, "kind": "other", "name": "heal zone"}]
                  if raw["heal_zone"] else [])
    ex["zone"] = {"inside": inside,
                  "regions": _regions(raw["zones"]) if raw.get("zones") is not None else None}
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") == "death" and not raw.get("alive", True):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
