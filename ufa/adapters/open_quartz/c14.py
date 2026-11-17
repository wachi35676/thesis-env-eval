"""Contract 1.4 for Open Quartz (fix group ``contract_1_4``, off by default). Python only: every value
is already sent by the shipped hook (hook/ufa_hook.c), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: bit ``FL_ONGROUND`` (512) of the player edict's own ``flags`` field,
  which the hook sends as ``self.flags`` (hook/ufa_hook.c:326 and :336, the integer value of
  ``fields.server->flags``). The bit is defined by the engine the game runs on (DarkPlaces source of
  2009-10-01, the one hook/apply.py builds from D:/fps-slr/games/N0409-nexuiz/dl/nexuiz-252.zip:
  server.h:342 ``#define FL_ONGROUND 512``). The engine's own physics sets it when a move touches a
  floor plane (sv_phys.c:935 to :946, SV_FlyMove, normal z above 0.7) and clears it when a walk move
  touches no floor (sv_phys.c:1772 to :1774, SV_WalkMove). It is the server's value at the end of the
  step, read by the hook. When the hook sends ``self: null`` (no player edict) the flag is null.
  The hook sends no wall contact or ladder state (the engine's edict flags above have no such bit),
  so both are null. No ``mode`` is given: the engine never sets ``FL_INWATER`` (server.h:337; no
  engine source file assigns it), so it is the shipped QuakeC's, whose source is not shipped (only
  the compiled progs.dat in pak0.pak), and the hook does not send ``waterlevel``.
* Not claimed:
    - ``episode.outcome``. The launched mode is free for all deathmatch with ``fraglimit 0`` and
      ``timelimit 0`` (adapter config "mode"), so the game never ends a match on its own, and at an
      intermission the hook sends only ``cl.intermission`` (hook/ufa_hook.c:305 to :306), never a
      winner. Every end would be "unknown", so the key is not claimed (ruling 2).
    - ``extra.objective``: no goal exists with both limits at 0; the frag counter is already the
      1.3 ``extra.score.self``.
    - zone, streak, buys, dropped_by: not in the game or not sent.
* Zoom and drop: declared False in this batch. The game DOES have a zoom with a live field of view:
  the shipped id1/pak0.pak default.cfg lines 90 to 96 define ``zoom_on`` and ``zoom_off`` aliases
  that step the ``fov`` cvar 90, 70, 50, 30, 10, 5 (and back), bound to MOUSE3 (line 14) and F11
  (line 87), also bound in the shipped id1/config.cfg (lines 51 and 62). The hook reports
  ``scr_fov.value`` every step as ``fov_x`` (hook/ufa_hook.c:305 to :306) and the adapter derives
  ``self.fov_deg`` from it, so a zoom input NEEDS THE GAME BATCH (a live fov proof, ruling 6) and is
  not implemented now. No drop input was found: neither shipped default.cfg nor config.cfg binds
  one (the compiled progs.dat carries a ``DropBackpack`` function name; its QuakeC source is not
  shipped, so whether it is reachable other than at death is not checked here).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: DarkPlaces server.h:342
FL_ONGROUND = 512

CLAIMS = {
    "extra.move_state": ("on_ground from the player edict's flags bit FL_ONGROUND 512 (hook self.flags, "
                         "ufa_hook.c:326; DarkPlaces server.h:342, set sv_phys.c:946, cleared :1774); "
                         "wall_contact and on_ladder null (not sent)"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("Open Quartz: move_state only. Outcome not claimed (the launched free "
                                "for all has no limits and the hook names no winner). The shipped "
                                "default.cfg zoom alias narrows the live fov: zoom needs the game batch."))


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    s = raw.get("self")
    fl = s.get("flags") if isinstance(s, Mapping) else None
    obs["extra"]["move_state"] = {"on_ground": None if fl is None else bool(int(fl) & FL_ONGROUND),
                                  "wall_contact": None, "on_ladder": None}
    return obs
