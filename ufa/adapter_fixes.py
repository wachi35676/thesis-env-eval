"""Opt-in switch for the adapter fixes of 2026-11-14 (coach review, fix 5, batches B1 to B3).

The census of 2026-11-10 pinned every adapter by hash. The fixes in
``docs/fps-expansion/coach-v3/ADAPTER-FIXES-RECORD.md`` correct what adapters PUBLISH
(item lists, map scale, event fields). They change observation only, never game rules.
So the old census stays reproducible, every fix is OFF by default and is switched on by

  * the launch config key ``"adapter_fixes"`` (``True``, ``"on"``, or a list of groups), or
  * the environment variable ``UFA_ADAPTER_FIXES`` (``1`` or a comma list of groups)
    when the config does not carry the key.

A config value of ``False``, ``0`` or ``"off"`` forces the old behaviour even when the
environment variable is set. When any group is on an adapter adds
``capabilities()["adapter_fixes"] = {"version": ..., "groups": [...]}``, so every run
record that stores the capabilities shows which behaviour it measured. When all groups
are off the capabilities, observations and events are exactly as before (no new key).

Standard library only. Pure functions, no module level state that changes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping

FIXES_VERSION = "adapter-fixes-2026-11-14"
CONFIG_KEY = "adapter_fixes"
ENV_KEY = "UFA_ADAPTER_FIXES"

#: Fix groups. ``True`` (or "1", "on") switches on DEFAULT_GROUPS. A group that waits
#: for a student ruling is never in DEFAULT_GROUPS and must be named explicitly, as a
#: list in the config (``["items", "scale", "events", "scale_estimate"]``) or a comma
#: list in the environment variable (``UFA_ADAPTER_FIXES=items,scale,events``).
#:   items           publish extra.items from data the game already sends (batch B1)
#:   scale           correct a declared scale that is provably wrong, or declare one the
#:                   game's own source states (batch B2)
#:   events          contract hygiene in events and fields (batch B3)
#:   scale_estimate  declare a scale ESTIMATED from the player's eye height, one convention
#:                   for every game (ruling H46 of 2026-11-14, student question 8, see
#:                   SCALE_ESTIMATES below). Round 2 and later only
#:   aim_target      adapter side aim point corrections, waiting for question 8
#:   contract_1_4    contract 1.4 observation fields and the zoom and drop actions, filled only
#:                   from the game's own signals (ufa/contract_1_4.py, 2026-11-17). Never in
#:                   DEFAULT_GROUPS. Each adapter's 1.4 code is in its own c14 file
GROUPS: tuple[str, ...] = ("items", "scale", "events", "scale_estimate", "aim_target", "contract_1_4")
DEFAULT_GROUPS: tuple[str, ...] = ("items", "scale", "events")

_TRUE = {"1", "true", "on", "yes", FIXES_VERSION.lower()}
_FALSE = {"0", "false", "off", "no", ""}


def _groups(v: Any) -> frozenset[str] | None:
    """Parse a switch value into a set of groups. None means the value says nothing."""
    if v is None:
        return None
    if isinstance(v, (bool, int, float)):
        return frozenset(DEFAULT_GROUPS) if v else frozenset()
    if isinstance(v, (list, tuple, set, frozenset)):
        names = [str(x).strip().lower() for x in v]
    else:
        st = str(v).strip().lower()
        if st in _TRUE:
            return frozenset(DEFAULT_GROUPS)
        if st in _FALSE:
            return frozenset()
        names = [x.strip() for x in st.split(",") if x.strip()]
    bad = [n for n in names if n not in GROUPS]
    if bad:
        raise ValueError(f"{CONFIG_KEY}: unknown fix group(s) {bad}, known {GROUPS}")
    return frozenset(names)


def enabled_groups(config: Mapping[str, Any] | None = None,
                   environ: Mapping[str, str] | None = None) -> frozenset[str]:
    """The fix groups switched on for this launch (empty set means the old behaviour)."""
    cfg = config or {}
    if CONFIG_KEY in cfg:
        g = _groups(cfg.get(CONFIG_KEY))
        if g is not None:
            return g
    env = os.environ if environ is None else environ
    return _groups(env.get(ENV_KEY)) or frozenset()


def fix_on(groups: frozenset[str] | set[str], group: str) -> bool:
    """True when ``group`` is in force. Raises on a misspelt group name."""
    if group not in GROUPS:
        raise ValueError(f"unknown fix group {group!r}")
    return group in groups


def fixes_enabled(config: Mapping[str, Any] | None = None,
                  environ: Mapping[str, str] | None = None) -> bool:
    """True when any fix group is on."""
    return bool(enabled_groups(config, environ))


def mark_caps(caps: dict[str, Any], groups: frozenset[str] | set[str]) -> dict[str, Any]:
    """Stamp ``caps`` with the version and the groups in force. No groups leaves it untouched."""
    if groups:
        caps["adapter_fixes"] = {"version": FIXES_VERSION, "groups": sorted(groups)}
    return caps


def item_row(rid: Any, kind: str, pos: Any, available: bool | None,
             respawn_s: float | None = None, **more: Any) -> dict[str, Any]:
    """One ``extra.items`` row in the contract 1.3 shape (ufa/contract.py EXTRA_KEYS).

    ``kind`` must be the game's own item class name or a plain word derived from it
    (for example ``"health"``, ``"ammo_shells"``, ``"weapon_rocketlauncher"``).
    """
    row: dict[str, Any] = {"id": rid, "kind": str(kind),
                           "pos": [float(pos[0]), float(pos[1]), float(pos[2])],
                           "available": None if available is None else bool(available)}
    if respawn_s is not None:
        row["respawn_s"] = float(respawn_s)
    row.update(more)
    return row


# ---------------------------------------------------------------------------------------
# Estimated scales, group ``scale_estimate`` (ruling H46, 2026-11-14)
#
# The student answered question 8 of STUDENT-QUESTIONS.md with "yes estimate". The single
# convention, for every game and every round from Round 2 on, is
#
#     units per metre = the player's standing eye height above its feet, in game units,
#                       read from the game's own source or shipped data (never from play),
#                       divided by EYE_M_ASSUMED = 1.6 metres.
#
# Each estimate also carries a plausibility check from an independent game fact
# (docs/fps-expansion/coach-v3/SCALE-ESTIMATES.md, section 2 gives the rule). A game whose
# check disagrees is ``settled = False`` and declares NO scale even with the group on, so
# it is measured exactly as with the group off. Only settled games declare their estimate.
# ---------------------------------------------------------------------------------------

#: The assumed standing eye height of an adult, in metres. The only metre value in the sum.
EYE_M_ASSUMED = 1.6
SCALE_CONVENTION = ("units per metre = standing eye height above the feet in game units, from "
                    "the game's own source or shipped data, divided by 1.6 m (ruling H46)")


@dataclass(frozen=True)
class ScaleEstimate:
    game: str
    eye_units: float           # standing eye height above the feet, game units
    eye_source: str            # file and line in the game's source or shipped data
    settled: bool              # True only when every plausibility check agrees
    check: str                 # the independent fact and its verdict, one line

    @property
    def units_per_m(self) -> float:
        return self.eye_units / EYE_M_ASSUMED

    def basis(self) -> str:
        return (f"estimate: eye {self.eye_units:g} units above the feet ({self.eye_source}) "
                f"over an assumed {EYE_M_ASSUMED:g} m eye height (ruling H46)")

    def record(self) -> dict[str, Any]:
        return {"convention": SCALE_CONVENTION, "eye_units": self.eye_units,
                "eye_m_assumed": EYE_M_ASSUMED, "units_per_m": self.units_per_m,
                "eye_source": self.eye_source, "settled": self.settled,
                "declared": self.settled, "check": self.check}


#: Every estimate, one per game. ``settled`` is decided by SCALE-ESTIMATES.md section 3.
SCALE_ESTIMATES: dict[str, ScaleEstimate] = {e.game: e for e in [
    ScaleEstimate("black_shades", 6.532,
                  "data/animations/breathe/frames/0.tsv head y 7.2296 and neck y 5.8343, "
                  "camera at their mean, src/GameTick.cpp 2361-2365", True,
                  "jog 33 units/s (Person.cpp 606 and 707) is 8.1 m/s, inside the human band"),
    ScaleEstimate("dungeon_of_quake", 3.15,
                  "src/game/player.odin 10 to 19 (half height PLAYER_SIZE.y 2.25 plus "
                  "PLAYER_HEAD_CENTER_OFFSET 0.9, camera at 372-373, feet at 207)", False,
                  "body 4.5 units over 1.75 m gives 2.571 (+30.6 percent), and PLAYER_SPEED "
                  "100 units/s is 50.8 m/s. Held"),
    ScaleEstimate("ex_astris", 3.25,
                  "barcode/src/barcode/gamestate.cpp 533-534 (PLAYER_HEIGHT, box bottom 3.25 "
                  "below the camera), hydra_network/src/network/netclient.cpp 59-60", True,
                  "box 4.0 units tall (half extent 2.0, gamestate.cpp 534) over 1.75 m gives "
                  "2.286 (+12.5 percent)"),
    ScaleEstimate("forest_chung", 0.27,
                  "src/forest_chung/forest_chung.html 9088 (z = zsol + 0.27 on foot)", False,
                  "forward 4 units/s (forest_chung.html 9111) is 23.7 m/s. Held"),
    ScaleEstimate("g_2_slowa_do_ojca_dyr", 0.5,
                  "ComponentPlay.cs 185 (z = floor + 0.5) and Player.cs 12, decompiled game "
                  "in adapters/work/R62073/dev/srcview", False,
                  "walls 2 units high (ArenaBlock.cs 37, ADAPTER.md) over a 2.5 m room give "
                  "0.8 (+156 percent). Held"),
    ScaleEstimate("irr_chung", 145.0,
                  "bin/irr_chung/irr_chung.bas 1254-1255 (yh = 145 above the terrain)", True,
                  "forward 25 x kfps per frame with kfps = 22 / fps (irr_chung.bas 2008-2009, "
                  "3693) is 550 units/s, 6.1 m/s, inside the human band"),
    ScaleEstimate("linkinland", 310.0,
                  "src/com/main/Game.java 94 and 117 (MOVZ = YFOCUS = HEIGHT / 2), "
                  "MainFrame.java 33 (HEIGHT 620)", True,
                  "WALKING_SPEED 40 units per 50 ms frame (MainFrame.java 51, Engine.java 7) "
                  "is 800 units/s, 4.1 m/s, inside the human band"),
    ScaleEstimate("monstersmash", 50.0,
                  "src/src/src/Camera.cpp 157 (trace box -50 to 50 about the camera)", False,
                  "the 100 unit box over 1.75 m gives 57.1 (+82.9 percent). Held"),
    ScaleEstimate("potato_killer", 0.5,
                  "src/pkgame/objects.py 44 and 107 (height 1, camera at height / 2)", False,
                  "body height 1 over 1.75 m gives 0.571 (+82.9 percent), speed 5 tiles/s "
                  "(objects.py 211) is 16 m/s. Held"),
    ScaleEstimate("quest_for_nothing", 0.5,
                  "src/src/qfn/player.h 155 (m4_translate_y(&mtx_head, 0.5f))", False,
                  "ceiling at cell_scale 2 (level.h 39 and 57) over a 2.5 m room gives 0.8 "
                  "(+156 percent). Held"),
    ScaleEstimate("theasis", 2.0,
                  "src/src/engine.js 34 (camera ellipsoid 1, 1, 1) with the Babylon collider "
                  "centred ellipsoid.y below the camera (dist/main.js), so the feet are 2.0 below",
                  False,
                  "run 25.3 units/s (character.js 338, Babylon speed law, inertia 0.9) is "
                  "20.2 m/s. Held"),
    ScaleEstimate("tuer_truly_unusual_experience_of_revolut", 0.5,
                  "src/main/java/engine/statemachine/GameState.java 574 and 658 "
                  "(cam.setLocation(x, 0.5, z))", False,
                  "moveSpeed 5 units/s (ScenegraphStateMachine.java 127, "
                  "ExtendedFirstPersonControl.java 174) is 16 m/s. Held"),
    ScaleEstimate("unvanquished", 48.0,
                  "configs/classes/human_naked.model.cfg 8 and 15 in res-players_0.56.dpk "
                  "(viewheight 24 above the origin, mins z -24)", True,
                  "box 56 units (same file 8-9) over 1.75 m gives 32.0 (+6.7 percent), "
                  "g_speed 320 (sg_main.cpp 59) is 10.7 m/s, inside the widened band"),
    ScaleEstimate("zombie_survival_fps", 2.0,
                  "src/script.js 4147-4150 (camera y held at 2 or above on flat ground)", False,
                  "door 2.5 units (script.js 1217) agrees exactly, but the terminal speed "
                  "40 units/s (script.js 4116-4124) is 32 m/s. Held"),
]}

#: Games with no eye height in their source or shipped data. They stay unmeasured.
SCALE_UNMEASURED: dict[str, str] = {
    "keep_firing_3d": ("the adapter's 0.5 is measured in play and lies above the body centre, "
                       "not the feet. No eye height was found in the Unity scene or scripts"),
}


def scale_estimate_for(game: str) -> ScaleEstimate:
    """The estimate record of ``game``. Raises KeyError for a game with none."""
    return SCALE_ESTIMATES[game]


def estimated_units_per_m(game: str, groups: frozenset[str] | set[str]) -> float | None:
    """The estimated units per metre ``game`` declares, or None. None when the group is off
    or when the estimate is held (not settled)."""
    if not fix_on(groups, "scale_estimate"):
        return None
    e = SCALE_ESTIMATES[game]
    return e.units_per_m if e.settled else None


def apply_scale_estimate(caps: dict[str, Any], game: str,
                         groups: frozenset[str] | set[str]) -> dict[str, Any]:
    """Under the ``scale_estimate`` group, record the estimate in
    ``caps["adapter_fixes"]["scale_estimate"]`` and, only when it is settled, declare it as
    ``caps["units_per_m"]`` with ``caps["units_per_m_basis"]``. Group off leaves ``caps``
    untouched. A held estimate leaves ``units_per_m`` as the adapter declared it without
    the group."""
    if not fix_on(groups, "scale_estimate"):
        return caps
    e = SCALE_ESTIMATES[game]
    af = caps.setdefault("adapter_fixes", {"version": FIXES_VERSION, "groups": sorted(groups)})
    af["scale_estimate"] = e.record()
    if e.settled:
        caps["units_per_m"] = e.units_per_m
        caps["units_per_m_basis"] = e.basis()
    return caps
