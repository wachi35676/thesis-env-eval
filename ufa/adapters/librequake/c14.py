"""Contract 1.4 for LibreQuake on Ironwail (fix group ``contract_1_4``, off by default). Python only:
every value is already sent by the shipped hook (hook/ufa_hook.c ``ufa_state``), no game side change.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: bit FL_ONGROUND (512) of the player edict's own ``flags`` field,
  which the hook sends as ``self.flags`` (hook/ufa_hook.c:326 and :334). The bit is defined by the
  game at src/qcsrc/defs.qc:272 (``#define FL_ONGROUND 512 // standing on something``). ``mode`` is
  "liquid" while bit FL_INWATER (16, src/qcsrc/defs.qc:267) is set, null otherwise. The game's own
  WaterMove (src/qcsrc/client.qc:1016) sets it whenever the player's waterlevel is non zero, in water,
  slime or lava alike (client.qc:1088 to :1100), and clears it when waterlevel is 0 (client.qc:1050
  to :1056), so it says "in some liquid", not which one. Quake
  keeps no wall contact and has no ladders, so both are null. While the map restarts after a death
  the hook sends ``self`` null, and every flag is null then.
* ``extra.objective``: the game's own level tallies, the QuakeC globals ``killed_monsters`` and
  ``total_monsters`` (row "monsters", kind "kill_goal") and ``found_secrets`` and ``total_secrets``
  (row "secrets", kind "collect"), sent by the hook as ``counts`` (hook/ufa_hook.c:323 and :327 to
  :328, the same four the adapter already prints as extra.killed_monsters and the others). They are
  the counters the game shows on its own scoreboard. Neither is a condition of the level's end (the
  end is the exit, carried by episode.outcome below), so ``state`` is null. progress is null (no
  ratio is computed here). count and goal are null while the hook sends no counts (self null).
* ``episode.outcome``: "won" only when the episode ends at the game's own intermission
  (adapter reason "intermission") with the hook's ``intermission`` (``cl.intermission``,
  hook/ufa_hook.c:319 to :320) equal to 1 or 2:
    - 1 is sent by SVC_INTERMISSION, which only ``execute_changelevel`` writes
      (src/qcsrc/client.qc:330 and :341). In single player that runs only after the player touches
      the exit, ``changelevel_touch`` (client.qc:387, ``if (other.classname != "player") return``);
      its other caller, ``NextLevel`` (client.qc:880), is reached only from ``CheckRules``, which is
      called only ``if (deathmatch || coop)`` (client.qc:1163 to :1164). So in this single player
      campaign intermission 1 means the player reached the level's exit.
    - 2 is sent by SVC_FINALE: the episode end, either the epilogue after an exit intermission
      (client.qc:239 and :268) or the death of the final boss (``finale_1``, monsters/shub.qc:150,
      installed as its ``th_die`` at monsters/shub.qc:311).
    - 3 is SVC_CUTSCENE, a camera cutscene (src/qcsrc/lq1/cutscene_camera.qc:176 to :177, "Tell the
      engine to turn on intermission 3"), which is not a level end, so it is "unknown".
  DOUBT: that SVC_INTERMISSION sets ``cl.intermission`` to 1 and SVC_FINALE to 2 is the standard
  Quake client (cl_parse.c), which is not in the game source read here (only the QuakeC and an
  engine binary are); only the value 3 is stated by the game's own QuakeC. A reviewer should confirm
  the 1 and 2 against the Ironwail cl_parse.c before relying on "won".
  There is no game "lost" end: a death restarts the map through the game's own ``restart``
  (client.qc:441) and does not end the episode. A map change the adapter detects by name
  (reason "level_change", the exit of a NO_INTERMISSION trigger or any other ``changelevel``) is an
  end the adapter infers from a comparison, so it is "unknown", as is ``max_steps``.
* Not claimed: zone, streak, buys, dropped_by (not in the game or not sent); zoom (Quake has no
  zoom input mapped, and the hook's fov is the fixed console ``fov``) and drop (no input).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
FL_INWATER = 16       # src/qcsrc/defs.qc:267
FL_ONGROUND = 512     # src/qcsrc/defs.qc:272
#: cl.intermission values that would end a level as the game's own win (1 exit intermission, 2 finale).
#: EMPTY by the orchestrator's rule of 2026-11-17 ("check the game source first, leave unknown if it does
#: not say so"): the QuakeC shows SVC_INTERMISSION after the exit and SVC_FINALE at the episode end, but
#: that the ENGINE maps them to cl.intermission 1 and 2 is in Ironwail's cl_parse.c, which is not in the
#: game source folder read here. Until that file is checked every intermission end reads "unknown".
#: Re-enable as (1, 2) only with that citation.
WON_INTERMISSIONS: tuple[int, ...] = ()

CLAIMS = {
    "extra.move_state": ("on_ground from FL_ONGROUND (512, qcsrc/defs.qc:272) of the player edict's flags "
                         "(hook self.flags), mode liquid from FL_INWATER (16, defs.qc:267), wall_contact and "
                         "on_ladder null (not kept by the game)"),
    "extra.objective": ("the game's own level tallies killed_monsters/total_monsters and "
                        "found_secrets/total_secrets (hook counts) as count and goal, not end conditions"),
    "episode.outcome": ("won at the game's own intermission 1 (exit touched, qcsrc/client.qc:330,387) or 2 "
                        "(finale, client.qc:239,268, monsters/shub.qc:150); unknown at a cutscene (3), a map "
                        "change by name and every adapter end; a death restarts the map, so no lost end"),
}


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="LibreQuake: move_state, the level tallies and outcome. No zoom, no drop.")


def _int(v: Any) -> int | None:
    return None if v is None else int(v)


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    s = raw.get("self")
    flags = s.get("flags") if isinstance(s, Mapping) else None
    if flags is None:
        ms = {"on_ground": None, "wall_contact": None, "on_ladder": None, "mode": None}
    else:
        f = int(flags)
        ms = {"on_ground": bool(f & FL_ONGROUND), "wall_contact": None, "on_ladder": None,
              "mode": "liquid" if f & FL_INWATER else None}
    obs["extra"]["move_state"] = ms
    counts = raw.get("counts") or [None] * 4
    obs["extra"]["objective"] = [
        {"id": "monsters", "kind": "kill_goal", "progress": None, "timer_s": None, "owner": None,
         "state": None, "count": _int(counts[0]), "goal": _int(counts[1])},
        {"id": "secrets", "kind": "collect", "progress": None, "timer_s": None, "owner": None,
         "state": None, "count": _int(counts[2]), "goal": _int(counts[3])}]
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") == "intermission" and int(raw.get("intermission") or 0) in WON_INTERMISSIONS:
        ep["outcome"] = "won"
    else:
        ep["outcome"] = "unknown"
    return obs
