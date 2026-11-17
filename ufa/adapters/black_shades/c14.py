"""Contract 1.4 for Black Shades (fix group ``contract_1_4``, off by default). The rebuild pilot of
the rebuild family (ufa/c14_pilot_runs/REBUILD-PLAN.md section 1).

The group needs the c14 hook (``hook/c14/ufa_hook.cpp``), built into its own scratch install from the
pristine source (plan section 0b, C1). With the group on the adapter sets ``UFA_BS_C14=1`` and starts
the binary of the install named by config ``work_inst``. It refuses to launch when no such install is
configured (the shared install runs the old hook and would report nothing new), when the bug guard
list is not empty (C2), and at the first reply that lacks the hook's ``"c14"`` marker.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own ``Person::onground`` of the player
  (src/src/Person.h:45), cleared and set by the game's Tick (GameTick.cpp:464, :499, :525). The c14
  hook sends it as ``c14.onground`` after the step's last tick, read as a plain field. Null when the
  field is absent. The game keeps no wall contact or ladder state, so both are null.
* ``extra.objective``: one row "protect_vip" of kind "other". ``timer_s`` is the game's own level
  timer ``Game::timeremaining`` (Game.h:126), set from the level time (GameInitDispose.cpp:278) and
  lowered by every Tick (GameTick.cpp:975), sent raw by the hook as ``timeremaining`` (the shipped
  hook already sends it). ``progress`` is null (a time ratio would be computed here), ``state`` and
  ``owner`` are null (the only end signal sent is the hook's own ``reason``, not a value the game
  holds).
* Not claimed: ``episode.outcome`` (the hook ends the episode by applying the game's loss and win
  predicates itself, before the game's own branches run, so under ruling 5 it would always be
  unknown; held back for the reviewer, plan section 1.1), zone, streak, buys, dropped_by (not in the
  game). zoom and drop are not declared: the c14 hook can press the sniper scope, but zoom waits for
  a live fov proof (ruling 6) and the game has no drop key.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: the hook's switch (hook/c14/ufa_hook.cpp), set only with the group on
SWITCH_ENV = "UFA_BS_C14"
#: the marker the c14 hook adds to every reply while the switch is set
MARKER = "c14"

CLAIMS = {
    "extra.move_state": ("on_ground from the player's Person::onground (Person.h:45), sent by the c14 hook "
                         "as c14.onground; wall_contact and on_ladder null (not kept by the game)"),
    "extra.objective": ("protect_vip: timer_s is the game's own level timer Game::timeremaining "
                        "(Game.h:126, lowered by Tick, GameTick.cpp:975), raw; progress, owner and state null"),
}


class C14LaunchRefused(RuntimeError):
    """The group is on but this launch cannot run the c14 hook (fail closed)."""


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def check_launch(config: Mapping[str, Any] | None, merged: Mapping[str, Any], shared_work: str) -> None:
    """Refuse a group on launch that would not run the c14 hook from its own scratch install, or that
    carries a bug guard list (condition C2). Called before anything is started."""
    cfg = config or {}
    if merged.get("ufa_bugs"):
        raise C14LaunchRefused("contract_1_4: the bug guard list must be empty (REBUILD-PLAN 0b, C2)")
    inst = cfg.get("work_inst")
    if not inst:
        raise C14LaunchRefused("contract_1_4: no c14 runtime configured (config work_inst); the shared "
                               "install runs the old hook")
    s = str(inst).rstrip("/")
    root = shared_work.rstrip("/")
    if s == root or s.startswith(root + "/"):
        raise C14LaunchRefused(f"contract_1_4: work_inst {s} is the shared install, not a c14 build")


def env(e: dict[str, str]) -> dict[str, str]:
    e[SWITCH_ENV] = "1"
    return e


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Black Shades: move_state.on_ground from the c14 hook, the protect_vip level "
                               "timer. Outcome held back for the reviewer. No zoom (no live fov proof yet), no drop.")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    m = raw.get(MARKER)
    if not isinstance(m, dict):
        raise RuntimeError("contract_1_4: the game reply lacks the c14 marker, so the binary does not run "
                           "the c14 hook with UFA_BS_C14 set (fail closed)")
    g = m.get("onground")
    obs["extra"]["move_state"] = {"on_ground": None if g is None else bool(g),
                                  "wall_contact": None, "on_ladder": None}
    obs["extra"]["objective"] = [{"id": "protect_vip", "kind": "other", "progress": None,
                                  "timer_s": raw["timeremaining"], "owner": None, "state": None}]
    return obs
