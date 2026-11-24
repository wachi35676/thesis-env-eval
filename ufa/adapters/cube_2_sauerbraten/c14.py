"""Contract 1.4 for Cube 2: Sauerbraten (fix group ``contract_1_4``, off by default). Python only: every
value is already sent by the shipped hook (``hook/ufa_hook.cpp``), no game side change and no rebuild.
Written 2026-11-24 for the planting rollout, on the pattern of open_quartz and cube (Python only games
that run in WSL) and with the static items form that the contract 1.4 freeze note requires (ruling 2 of
decision H400).

This file is attached by ``adapter_c14_r20261124.py``, a dated revision beside ``adapter.py``.
``adapter.py``, ``__init__.py`` and the hook files are named in the pin of the reflex trial R-1d
(``ufa/r1d/driver.py`` EXTERNAL_PIN) and are not edited.

Game source: D:/fps-slr/adapters/work/N0306-S/sauerbraten/src (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state.on_ground``: the game's own floor test ``physstate >= PHYS_SLOPE`` on the player's
  own ``physstate``, which the hook sends as ``p.physstate`` (hook/ufa_hook.cpp 326 and 331). The states
  are the engine's own enum (shared/ents.h 62: PHYS_FLOAT 0, PHYS_FALL 1, PHYS_SLIDE 2, PHYS_SLOPE 3,
  PHYS_FLOOR 4, PHYS_STEP_UP 5, PHYS_STEP_DOWN 6, PHYS_BOUNCE 7), and ``>= PHYS_SLOPE`` is the term the
  engine itself uses for "on a floor" where it allows a jump and picks floor friction
  (engine/physics.cpp 1601, 1621, 1643 and 1665). It is null when the hook sends no ``physstate``.
  The hook sends no wall contact, no ladder state and no liquid flag, so ``wall_contact`` and
  ``on_ladder`` are null and no ``mode`` is given.
* Not claimed:
    - ``episode.outcome``. The launched mode is a local free for all and the hook sends only the
      ``intermission`` flag, never a winner. Every end would be "unknown", so the key is not claimed.
    - ``extra.objective``. The hook sends ``timeleft_ms`` as ``maplimit - lastmillis``, and the game's
      ``maplimit`` is -1 when no limit is set (fpsgame/fps.cpp 6 and 630). A negative value then cannot
      be told from an expired clock without the game's own clamp (fps.cpp 955), so no clock row is
      built here.
    - zone, streak, buys, dropped_by: not in the game or not sent.
* zoom and drop are declared False. The hook takes no zoom input and no live fov proof exists
  (ruling 6). The hook takes no drop input.

The items declaration, static form with a refusal (H400 ruling 2, review round 3 section 5).
``adapter.py`` declares ``extra.items`` whenever the Round 2 group ``items`` is on, and writes it only
when the reply carries ``items``. The shipped hook never sends that field, so the 1.3 level declaration
is false for the shipped build. That 1.3 path is a frozen Round 2 defect, it is NOT changed here, and it
waits for the student's ruling. Two static facts fix the claim under ``contract_1_4`` only. The first is
the constant ``SHIPPED_HOOK_SENDS_ITEMS``, False, because the word items does not occur in
``hook/ufa_hook.cpp`` (the offline test reads the file and asserts it). The second is the launch's own
config key ``claim_items``, default False, which the bug rollout of 2026-11-08 added to this adapter for a
private hook only copy whose hook does send the list (the armed sets of the sibling games assaultcube,
blue_nebula and cube set it true, and ``D:/fps-slr/adapters/work/N0306-S/bugs/rollout-2026-11-08/hook``
holds such a copy for this game). ``items_declared(config)`` is that key, so a launch of the shipped
binary declares none. When it is False the claim ``extra.items`` is
removed from the contract 1.4 capabilities, whatever the reply holds. Every reply is then checked
against the declaration, and a reply that contradicts it in either direction is refused
(``C14ItemsRefused``): a reply with ``items`` when none is declared, or a reply without ``items`` when
they are declared. The claim never follows a reply.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: shared/ents.h 62, the engine's own enum
PHYS_SLOPE = 3
#: the shipped hook (hook/ufa_hook.cpp) sends no items field. Asserted on the file by the offline test
SHIPPED_HOOK_SENDS_ITEMS = False
#: the adapter's own config key that states a build whose hook sends the items list (default False)
ITEMS_CONFIG_KEY = "claim_items"
ITEMS_CLAIM = "extra.items"

CLAIMS = {
    "extra.move_state": ("on_ground from the game's own floor test physstate >= PHYS_SLOPE (shared/ents.h 62, "
                         "engine/physics.cpp 1601, 1621, 1643, 1665) on the player's physstate (hook p.physstate, "
                         "ufa_hook.cpp 326, 331); wall_contact and on_ladder null (not sent)"),
}


class C14ItemsRefused(RuntimeError):
    """A game reply contradicts the static items declaration of this launch (fail closed)."""


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def items_declared(config: Mapping[str, Any] | None) -> bool:
    """The static items declaration of a contract 1.4 launch. A fixed rule on the launch configuration,
    never derived from a reply."""
    return bool((config or {}).get(ITEMS_CONFIG_KEY))


def caps(c: dict[str, Any], config: Mapping[str, Any] | None) -> dict[str, Any]:
    out = mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                        notes=("Cube 2 Sauerbraten: move_state only. Outcome not claimed (the hook names no "
                               "winner). The items claim is fixed by the config key claim_items and a reply "
                               "that contradicts it is refused. No zoom or drop declared."))
    declared = items_declared(config)
    ob = out.get("obs")
    dropped = False
    if not declared and isinstance(ob, dict) and ITEMS_CLAIM in ob:
        del ob[ITEMS_CLAIM]
        dropped = True
    out["contract_1_4"]["items_declaration"] = {
        "declared": declared, "key": ITEMS_CONFIG_KEY, "claim_removed": dropped,
        "rule": "static, from the launch config only. A reply that contradicts it is refused (H400 ruling 2)"}
    return out


def check_items(raw: Mapping[str, Any], config: Mapping[str, Any] | None) -> None:
    """Refuse a reply that contradicts the static items declaration, in either direction."""
    declared = items_declared(config)
    sent = "items" in raw
    if sent and not declared:
        raise C14ItemsRefused("contract_1_4: the game reply carries items but this launch declares none "
                              f"(config {ITEMS_CONFIG_KEY} is not set), refused")
    if declared and not sent:
        raise C14ItemsRefused("contract_1_4: this launch declares items "
                              f"(config {ITEMS_CONFIG_KEY}) but the game reply carries none, refused")


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any], config: Mapping[str, Any] | None) -> dict[str, Any]:
    check_items(raw, config)
    p = raw.get("p") if isinstance(raw.get("p"), Mapping) else {}
    ps = p.get("physstate")
    ok = isinstance(ps, int) and not isinstance(ps, bool)
    obs["extra"]["move_state"] = {"on_ground": (ps >= PHYS_SLOPE) if ok else None,
                                  "wall_contact": None, "on_ladder": None}
    return obs
