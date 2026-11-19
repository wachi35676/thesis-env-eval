"""Contract 1.4 for Dead Signal: Exclusion Zone (fix group ``contract_1_4``, off by default). Python only:
every value is already returned by the shipped hook (``hook/ufa_hook.ts`` ``canonicalState``, lines 133
to 160), no hook change and no rebuild of the bundle.

Game source: D:/fps-slr/games/R26875-dead-signal-exclusion-zone/src/src/ (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``, four rows, all from the hook's ``mission`` block (ufa_hook.ts:154 to :156).
  - ``mission_clock`` (kind "match_clock"): ``timer_s`` is the game's own ``Mission.remaining``, the
    seconds left, ``max(0, deadline - time)`` (mission/Mission.ts:44 to :46; deadline 900 s, clamped by
    the game in the final phase, :66). ``state`` is the game's own ``Mission.outcome`` ("active",
    "victory", "dead", "timeout", Mission.ts:36).
  - ``defense`` (kind "capture_point", the hold zone contract): ``progress`` is the game's own
    ``DefenseContract.progress``, which the game itself keeps in [0, 1] (mission/Contracts.ts:22 to :26:
    raised by dt / hold time, decayed with a floor at 0, set to 1 at completion); a value outside [0, 1]
    is given as null, never clamped here. ``state`` is the game's own ``DefenseContract.status``
    ("inactive", "active", "complete", Contracts.ts:4, :7). Owner null (single player, no teams).
  - ``hunt`` (kind "other"): ``state`` is the game's own ``HuntContract.status`` ("tracking",
    "complete", Contracts.ts:36, :39). No counter (one elite target).
  - ``extraction`` (kind "exit"): ``state`` is the game's own ``ExtractionFSM.state`` ("locked",
    "available", "called", "landed", "boarded", "failed", mission/Extraction.ts:4, :9). The landing
    countdown is not sent, so ``timer_s`` is null.
* ``extra.move_state``: ``on_ground`` from the game's own ``Player.grounded`` (player/Player.ts:21, :126,
  :139; hook ``grounded``). The game keeps no wall contact
  state: null. ``on_ladder`` is False (ruling H261, 2026-11-20): the shipped player movement has no
  ladder or climb state (player/Player.ts lines 123 to 144: grounded, crouch, sprint, jump and gravity
  only); the ladder in world/Level.ts lines 690 to 694 is a decorative mesh.
* ``episode.outcome``: from the game's own ``Mission.outcome`` (hook ``mission.outcome``), read only when
  the game itself left the playing state (hook ``state`` not "playing").
  - "victory": "won". Set by the game's ``onVictory`` (core/Game.ts:721 to :723) when the living agent
    boards the landed helicopter (Game.ts:531, Extraction.ts:40 to :47); the game shows "EXTRACTED",
    "MISSION REPORT . SUCCESS" (ui/Menus.ts:82 to :84).
  - "dead": "lost". Set by the game's ``onDeath`` (Game.ts:440, :698 to :700); "KILLED IN ACTION",
    "MISSION REPORT . FAILURE" (Menus.ts:82 to :84).
  - "timeout": the game's own mission deadline (Mission.ts:89 to :92, Game.ts:441, :712 to :719); the
    game itself declares it a failure ("ZONE LOST", "MISSION REPORT . FAILURE", Menus.ts:82 to :84), so it
    is "lost" while ``GAME_EXPIRY_IS_LOST`` is True (the same reviewer choice as Operation Ironhold).
  - "unknown": the adapter's own ``max_steps`` end (the game is still "playing"), and any other end.
  The adapter's ``episode.reason`` is not used.

Not filled, and why:

* ``extra.zone``: NOT claimed. The game knows whether the agent stands in the defence circle
  (``DefenseContract.inZone``, Contracts.ts:20; the test itself at Mission.ts:74) and in the
  contamination hazard (``Mission.inContamination``, Mission.ts:57 to :59), but the hook sends neither,
  nor the defence centre (``Mission.defenseCenter``), its radius, the contamination centre and radius,
  the stations, the radio or the landing pad. Membership is never derived here from positions.
* Buys (``events.pickup.via_buy``): NOT claimed. The game has buy stations (Game.ts:564 to :626,
  ``applyPurchase`` and ``purchaseCost``, mission/Economy.ts), but the agent cannot open them through the
  contract and the hook reports no purchase.
* ``extra.streak``, ``dropped_by``: not in the game, or not sent.
* zoom False and drop False. Zoom exists in the game (right mouse aim, ``Input.aimHeld``,
  core/Input.ts:169; the hook's ``fov`` already narrows with ``ws.adsT``, ufa_hook.ts:145 to :146) but
  the hook's ``step`` never presses aim, so it needs a rebuild. The game has no drop (G is a grenade, Q a
  plate, core/Input.ts:11).

Rebuild plan (values the TypeScript hook would have to send; not done in this Python only step):
``mission.defense.inZone`` and ``mission.inContamination(p.x, p.z)`` for zone ``inside``;
``mission.defenseCenter`` with ``MISSION.defenseRadius``, ``mission.center`` with
``mission.contaminationRadius``, the station, radio and landing pad positions for zone ``regions``;
``mission.extraction.countdown`` for the extraction ``timer_s``; a wrap of the game's purchase path
(``applyPurchase`` with ``purchaseCost``) pushing a pickup with the item and the price; and an aim input
in ``step`` (right mouse) for zoom.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: The game's own mission deadline is declared a failure by the game ("ZONE LOST", "MISSION REPORT .
#: FAILURE", ui/Menus.ts:82-84), so it is "lost". A reviewer who reads ruling 2's "time out" as covering
#: a game's own mission timer sets this to False, which makes that end "unknown".
GAME_EXPIRY_IS_LOST = True

CLAIMS = {
    "extra.objective": ("mission_clock: timer_s = the game's own Mission.remaining (Mission.ts:44), state = "
                        "Mission.outcome; defense: progress = DefenseContract.progress (held in [0, 1] by the "
                        "game, Contracts.ts:22-26), state = its status; hunt: HuntContract.status; extraction: "
                        "ExtractionFSM.state (hook mission block, ufa_hook.ts:154-156)"),
    "extra.move_state": ("on_ground from the game's own Player.grounded (hook grounded); wall_contact null "
                         "(not kept); on_ladder False, no ladder or climb state in player/Player.ts 123-144 (H261)"),
    "episode.outcome": ("won or lost from the game's own Mission.outcome once the game leaves the playing "
                        "state: victory (onVictory on boarding, Game.ts:721) is won, dead (Game.ts:698) and "
                        "the game's own deadline timeout (ZONE LOST, FAILURE) are lost; unknown at the "
                        "adapter's max_steps"),
}
GAME_BATCH = ("zoom: right mouse aim (Input.aimHeld) narrows the hook's fov with WeaponSystem.adsT, but the "
              "hook's step never presses it (needs a rebuild); no drop in the game")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("Dead Signal: mission clock, defence, hunt and extraction contracts, ground "
                                "flag and outcome. Zone membership and buys are known to the game but not "
                                "sent by the hook (rebuild items). " + GAME_BATCH))


def _progress(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if 0.0 <= f <= 1.0 else None


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) else None


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    # Built from the hook's raw reply; obs["extra"]["mission"] is the same dict and is never written.
    m = raw.get("mission") or {}
    ex = obs["extra"]
    ex["objective"] = [
        {"id": "mission_clock", "kind": "match_clock", "progress": None, "timer_s": _num(m.get("remaining")),
         "owner": None, "state": _str(m.get("outcome"))},
        {"id": "defense", "kind": "capture_point", "progress": _progress(m.get("defenseProgress")),
         "timer_s": None, "owner": None, "state": _str(m.get("defense"))},
        {"id": "hunt", "kind": "other", "progress": None, "timer_s": None, "owner": None,
         "state": _str(m.get("hunt"))},
        {"id": "extraction", "kind": "exit", "progress": None, "timer_s": None, "owner": None,
         "state": _str(m.get("extraction"))},
    ]
    g = raw.get("grounded")
    ex["move_state"] = {"on_ground": None if g is None else bool(g), "wall_contact": None, "on_ladder": False}
    ep = obs["episode"]
    out = m.get("outcome")
    if not ep.get("done"):
        ep["outcome"] = None
    elif raw.get("state") == "playing":
        ep["outcome"] = "unknown"           # the adapter's own max_steps end
    elif out == "victory":
        ep["outcome"] = "won"
    elif out == "dead" or (out == "timeout" and GAME_EXPIRY_IS_LOST):
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
