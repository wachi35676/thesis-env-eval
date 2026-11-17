"""Contract 1.4 for Xonotic (fix group ``contract_1_4``, off by default). Python only: every value is
already sent by the shipped hook (hook/ufa_hook.c), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: bit FL_ONGROUND (512) of the player edict's own ``flags``, which the
  hook sends raw as ``self.flags`` (hook/ufa_hook.c:421 and 433). The bit is defined by the game:
  ``#define FL_ONGROUND 512`` in source/darkplaces/server.h:376, ``const int FL_ONGROUND = 512`` in
  source/qcsrc/common/constants.qh:76 (a QuakeC const, not a #define), read by the game's own
  ``IS_ONGROUND`` macro (source/qcsrc/common/physics/movetypes/movetypes.qh:16), and set and cleared on
  the walking player by the engine in SV_WalkMove (source/darkplaces/sv_phys.c:2280, 2341 and 2456),
  or, when the player runs the QuakeC physics (source/qcsrc/server/client.qc:2655), by
  source/qcsrc/common/physics/movetypes/walk.qc:61 and 177; both paths keep the same bit. Null when the hook
  sends ``self`` null. No wall contact or ladder state is sent, so both are null and ``mode`` is not
  given.
* ``episode.outcome``: "unknown" at every end, null while the episode runs. The episode ends at the
  game's intermission (hook ``intermission``, cl.intermission, hook/ufa_hook.c:385-386) or at the
  adapter's ``max_steps`` cap. The launched mode sets fraglimit_override 0 and timelimit_override 0,
  so the match has no frag or time limit end there (other intermissions, such as a map exit, are
  not excluded), and the hook sends no winner at any intermission (the QuakeC's own winner was not
  searched); deciding one
  here from frags would be a value computed in Python, so the outcome stays "unknown" (ruling 2).
* Not claimed: zone, objective, streak, buys, dropped_by (not sent). zoom=False and drop=False: the
  game has a zoom whose fov change would have to be proven live in a pilot (ruling 6), and no input is
  mapped for it or for a drop, and none is added.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
FL_ONGROUND = 512          # source/qcsrc/common/constants.qh:76, source/darkplaces/server.h:376

CLAIMS = {
    "extra.move_state": ("on_ground from bit FL_ONGROUND (512) of the player edict's flags (hook self.flags), "
                         "wall_contact and on_ladder null (not sent)"),
    "episode.outcome": ("unknown at every end (game intermission or adapter max_steps); the hook sends "
                        "no winner"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Xonotic: move_state and outcome (always unknown). No zoom, no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    s = raw.get("self")
    on_ground = bool(int(s["flags"]) & FL_ONGROUND) if isinstance(s, Mapping) and "flags" in s else None
    obs["extra"]["move_state"] = {"on_ground": on_ground, "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    ep["outcome"] = "unknown" if ep.get("done") else None
    return obs
