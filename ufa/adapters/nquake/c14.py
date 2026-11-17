"""Contract 1.4 for nQuake (fix group ``contract_1_4``, off by default). Python only: the value is
already sent by the shipped KTX hook (hook/ufa_hook.c), no hook or game side change.

What the game really has, and where the value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: bit ``FL_ONGROUND`` of the agent edict's own ``flags`` field, tested
  in the hook with the game module's own macro (``((int)a->s.v.flags & FL_ONGROUND) ? 1 : 0``,
  hook/ufa_hook.c:313) and sent as ``s.ground`` (the 1.3 adapter prints it as
  ``extra.on_ground``). The game keeps no wall contact or ladder state, so both are null. ``mode`` is
  not given: the hook sends the edict's ``waterlevel`` (hook/ufa_hook.c:314, 1.3 ``extra.water_level``),
  but turning it into a liquid mode would rest on a reading of KTX that was not checked here (its
  source is not in the paths this batch may read).
* ``episode.outcome`` is NOT claimed. The hook ends the episode at the game's own
  ``intermission_running || match_over`` with the reason "match_end" (hook/ufa_hook.c:413 to :414)
  and sends no winner. A winner taken from the frag counts in Python is forbidden (ruling 2), so every
  end would be "unknown", and an outcome that is unknown at every end is not claimed. Whether KTX
  itself names a winner at the match end was not checked: its source is outside the allowed paths.
  If it does, the hook would have to send it (game batch).
* Not claimed: ``extra.objective`` (the frag goal would need the agent's ``frags``, which Quake lets go
  negative on a suicide, against the ``fraglimit`` cvar, often 0 for none; the time left is not sent),
  ``extra.zone``, ``extra.streak``, buys, ``dropped_by``.
* zoom False: the adapter reports a constant field of view (FOV_V from nQuake's shipped fov 110) and
  the hook's command line carries no zoom field. drop False in this batch: the command line carries
  an impulse slot (used for next_weapon), and whether KTX has a drop command reachable by impulse was
  not checked (its source is outside the allowed paths), so drop is a game batch question.
* Live check (game batch): ``ground`` 0 while the bot client agent is airborne after a jump.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from the edict's FL_ONGROUND flag (hook s.ground, ufa_hook.c:313), "
                         "wall_contact and on_ladder null (not kept by the game)"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("nQuake: move_state only. Outcome not claimed (the hook sends no winner). "
                                "No zoom, no drop."))


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    s = raw.get("s") or {}
    g = s.get("ground")
    obs["extra"]["move_state"] = {"on_ground": None if g is None else bool(g),
                                  "wall_contact": None, "on_ladder": None}
    return obs
