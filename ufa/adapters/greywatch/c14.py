"""Contract 1.4 for Greywatch (fix group ``contract_1_4``, off by default). Python only: every value is
already sent by the shipped page hook (hook/ufa_hook.js ``U.obs``, lines 171 to 188), no hook or game
side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python).
Game source paths are under D:/fps-slr/games/R40000-greywatch/src/.

* ``extra.zone``. ``regions``: one row per Conquest flag from the game's own
  ``ConquestSystem.points`` (src/systems/ConquestSystem.ts:66), sent by the hook as ``points`` with
  ``q.def.id`` and ``q.def.pos`` (hook/ufa_hook.js:187). Kind "objective", shape "circle": the game's
  own membership test ``pointAt`` is a ground plane disc with no height bound
  (ConquestSystem.ts:139 to :146, ``dx*dx + dz*dz < def.radius^2``). ``center`` is ``def.pos`` in the
  contract frame (Babylon (x, y up, z) to (x, z, y), as the adapter converts every position).
  ``radius`` is NULL: the game keeps it per flag in ``def.radius`` (src/world/MapBuilder.ts:125) and
  the hook does not send it; a config constant is not used in its place. ``inside`` is NULL: the game
  knows who stands in which flag (``pointAt`` and ``ControlPoint.present``, ConquestSystem.ts:31 to
  :53) but the hook does not send the agent's membership.
* ``extra.objective``: one row per flag of kind "capture_point", ``owner`` the game's own
  ``ControlPoint.owner`` (ConquestSystem.ts:34, a Team 0 or 1, null while neutral, sent as
  ``points[].owner``), given as the team name "team0" or "team1" so it cannot be read as the actor id
  0 or 1 (``extra.team`` keeps the agent's Team index as the hook sends it). ``progress`` is null: the
  game's capture meter runs -1..+1 (ConquestSystem.ts:36 to :40) and the hook does not send it. Then
  one row per team of kind "other", ``count`` the game's own ``ConquestSystem.tickets[n]``
  (ConquestSystem.ts:67, sent as ``tickets``; whole numbers, decremented by 1 per death and by the
  integer bleed, floored at 0, ConquestSystem.ts:126 to :129 and :206 to :209), ``goal`` null (the
  tickets drain toward 0, there is no target to reach). ``timer_s`` is null everywhere: Conquest has
  no round clock.
* ``extra.move_state.on_ground``: the game's own ``Player.grounded`` (src/entities/Player.ts:1885 and
  :1887, set by its own floor probe), sent as ``grounded`` (hook/ufa_hook.js:183). The game keeps no
  wall contact or ladder state, so both are null.
* ``episode.outcome``: the game's own ``ConquestSystem.winner`` (ConquestSystem.ts:69, set by
  ``checkWin`` when a side's tickets reach 0, :378 to :382), sent as ``winner``. The offline game
  ends the round on it (``endRound(this.conquest.winner)``, src/core/Game.ts:8305 to :8306) and
  itself decides ``playerWon = winner === this.player.team`` (Game.ts:9046). "won" when the winner
  equals the agent's team (hook ``team`` = ``p.team``), "lost" when it is the other team, both only at
  the hook's own round end (reason "round_end"). "unknown" at the adapter's ``time_limit`` end, and at
  a "roundover" state with no winner (a netplay path, not reached offline).
* Not claimed: ``extra.streak``, buys, ``dropped_by`` (not in the game or not sent).
* zoom False and drop False in this batch. Needs the game batch: the game has aim down sights with a
  live field of view (the hook sends ``camera.fov``, which narrows with the sight; the adapter already
  holds the game's own ADS input under an existing launch option through hook/ufa_ads.js), so zoom
  is a candidate there. The game's G key is a grenade, not a drop (src/core/InputManager.ts:854).
* Needs the game batch too: point membership (``pointAt`` or ``present``), ``def.radius``, the
  capture meter and the contested flag, which the hook would have to send.
* Live check (game batch): a round that really ends (``winner`` non null with reason "round_end"),
  the tickets arriving as whole numbers, and ``grounded`` false during a jump.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.zone": ("regions from the game's ConquestSystem.points (hook points: def.id, def.pos), discs "
                   "per pointAt (ConquestSystem.ts:139-146); radius null (def.radius not sent); inside "
                   "null (membership not sent)"),
    "extra.objective": ("capture points with the game's own ControlPoint.owner, and the game's own "
                        "ConquestSystem.tickets per team (hook points, tickets)"),
    "extra.move_state": ("on_ground from Player.grounded (hook grounded, Player.ts:1885-1887), "
                         "wall_contact and on_ladder null (not kept by the game)"),
    "episode.outcome": ("won or lost from the game's own ConquestSystem.winner against the agent's team "
                        "(Game.ts:8305, :9046) at the round end; unknown at the adapter's time_limit"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("Greywatch: Conquest flags (regions, owners), tickets, move_state and "
                                "outcome. Zoom (aim down sights, live camera fov) is left to the game "
                                "batch; no drop."))


def _team(t: Any) -> str | None:
    return None if t is None else "team" + str(int(t))


def _count(v: Any) -> int | None:
    """The game's ticket value as an int (it is a whole number in the game); anything else is null."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not v.is_integer():
        return None
    return int(v) if v >= 0 else None


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    # Built from the hook's raw points, never from obs["extra"]["points"] (another fix group
    # rewrites that list's axis order).
    ex = obs["extra"]
    regions: list[dict[str, Any]] = []
    objs: list[dict[str, Any]] = []
    for q in raw.get("points") or []:
        x, y, z = q["pos"]
        regions.append({"id": str(q["id"]), "kind": "objective", "shape": "circle",
                        "center": [float(x), float(z), float(y)], "radius": None, "min": None, "max": None,
                        "state": None, "damage_per_s": None})
        objs.append({"id": "point_" + str(q["id"]), "kind": "capture_point", "progress": None,
                     "timer_s": None, "owner": _team(q.get("owner")), "state": None})
    for n, t in enumerate(raw.get("tickets") or []):
        objs.append({"id": "tickets_" + str(n), "kind": "other", "progress": None, "timer_s": None,
                     "owner": "team" + str(n), "state": None, "count": _count(t), "goal": None})
    ex["zone"] = {"inside": None, "regions": regions}
    ex["objective"] = objs
    g = raw.get("grounded")
    ex["move_state"] = {"on_ground": None if g is None else bool(g), "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    w = raw.get("winner")
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") == "round_end" and w is not None and raw.get("team") is not None:
        ep["outcome"] = "won" if int(w) == int(raw["team"]) else "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
