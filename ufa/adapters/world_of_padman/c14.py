"""Contract 1.4 for World of Padman 1.7.0 (fix group ``contract_1_4``, off by default). Python only:
every value is already sent by the shipped hook (hook/thesis_ctl.c), no game side change.

Source citations. The game module is built from commit 8da7d0e (ADAPTER.md:91), which is NOT in the
clone at D:/fps-slr/games/R61940-worldofpadman/src (HEAD 630c0dd, a later commit). Game lines are
cited at 630c0dd; line numbers there have drifted from 8da7d0e (the adapter cites PMF_RESPAWNED at
bg_public.h:206, the clone has it at :210), so a reviewer with 8da7d0e should re-check them.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own ``playerState_t.groundEntityNum``, which pmove sets
  to the entity under the feet (code/game/bg_pmove.c:1160) or to ENTITYNUM_NONE in the air
  (bg_pmove.c:363, :1022, :1063, :1112, :1125). The hook sends ``groundEntityNum != ENTITYNUM_NONE``
  as ``agent.ground`` (hook/thesis_ctl.c:348). It is read from the CURRENT step's agent record, so it
  is null while the hook reports no spawned agent (thesis_ctl.c:376, ``{"spawned":0,"alive":0}``),
  unlike 1.3's ``extra.onground``, which repeats the last record. The game keeps no wall contact or
  ladder state in the player state (its pm_flags, bg_public.h:203 to :217, have no such bit), so both
  are null. No mode.
* Not claimed, and why:
    - extra.streak: the default runtime (adapter cfg ``rt`` = RT, built by hook/build_runtime.sh from
      this folder's thesis_ctl.c) sends no streak counter: ``TB_BuildState`` (thesis_ctl.c:306 to
      :415) has only whole episode kills and deaths and the score. The excellent award count ``exc``
      exists only on another runtime (adapter ``_v13``, a count of awards, not a streak), so nothing
      is claimed. A streak rebuilt from kill events is forbidden (ruling 1).
    - episode.outcome: the default launch is free for all with pointlimit 0 and timelimit 0
      (adapter CFG and launch defaults), so the game never reaches intermission; where it does
      (another config), the hook sends only the intermission flag (thesis_ctl.c:313 to :314) and no
      winner or rank, so the outcome would be "unknown" at every end, and it is not claimed.
    - extra.objective: free for all with no point or time limit has no goal; zone, buys, dropped_by:
      not sent.
* Zoom: the game has one, but it is client side (cgame ``cg.zoomed``, code/cgame/cg_view.c:443 to
  :452) and this adapter drives a server slot through the server side hook with a constant fov, so it
  NEEDS THE GAME BATCH. Drop: the game's ``dropTeamItem`` / ``dropCartridge`` command
  (code/game/g_cmds.c:1754 to :1762 and :1988 to :1990) drops cartridges in Spray Your Color and flags
  in CTF only, nothing in free for all; NEEDS THE GAME BATCH if a team mode is ever run. Both are
  declared False here.
Live check (game batch): ``ground`` reads false in the air after a jump and true on landing, and
on_ground is null on a step where the hook reports the agent unspawned.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from playerState groundEntityNum != ENTITYNUM_NONE (hook agent.ground, "
                         "thesis_ctl.c TB_BuildState), wall_contact and on_ladder null (not kept by the game)"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("World of Padman: move_state only. No streak counter and no winner are sent; "
                                "zoom (client side) and drop (team modes) need the game batch."))


def post_obs(st: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    ag = st.get("agent") or {}
    obs["extra"]["move_state"] = {"on_ground": bool(ag["ground"]) if "ground" in ag else None,
                                  "wall_contact": None, "on_ladder": None}
    return obs
