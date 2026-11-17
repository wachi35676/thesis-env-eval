"""Contract 1.4 for Alien Arena (fix group ``contract_1_4``, off by default). Python only: every value
is already sent by the shipped hook (hook/ufa_hook.c), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the engine's own ``a->groundentity != NULL``, sent by the hook as
  ``ground`` (hook/ufa_hook.c:135-137). Read from the CURRENT hook line; null when the line carries no
  player block (no client). The hook sends no wall contact, ladder or water state, so
  ``wall_contact`` and ``on_ladder`` are null and ``mode`` is not given.
* ``episode.outcome``: "unknown" at every end, null while the episode runs. The episode ends at the
  game's own intermission (hook ``inter``, ``level.intermissiontime > 0``, hook/ufa_hook.c:120-121) or
  at the adapter's ``max_steps`` cap. The launched free for all sets fraglimit 0 and timelimit 0, so
  CheckDMRules (source/game/g_main.c:1092) has no fraglimit end (guard at g_main.c:1236) or
  timelimit end (guard at g_main.c:1183) there; other intermissions (EndDMLevel callers, a
  target_changelevel at source/game/g_target.c:648) are not excluded. Where an
  intermission does happen the game does pick a winner edict (source/game/p_hud.c:329, placed on the
  victory pad at p_hud.c:419-421), but the hook does not send which edict it is, and deciding it here from scores would
  be a value computed in Python, so the outcome stays "unknown" (ruling 2).
* Not claimed: zone, objective (the frag limit is adapter config, not a game report), streak, buys,
  dropped_by (not sent). zoom=False and drop=False: the game has a zoom whose fov change would have to
  be proven live in a pilot (ruling 6) and no input is mapped for it or for a drop, and none is added.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from the engine's groundentity (hook ground, a->groundentity != NULL), "
                         "wall_contact and on_ladder null (not sent)"),
    "episode.outcome": ("unknown at every end (game intermission or adapter max_steps); the hook does not "
                        "send the winner the game names at intermission"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Alien Arena: move_state and outcome (always unknown). No zoom, no drop.")


def post_obs(st: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    obs["extra"]["move_state"] = {"on_ground": bool(st["ground"]) if "ground" in st else None,
                                  "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    ep["outcome"] = "unknown" if ep.get("done") else None
    return obs
