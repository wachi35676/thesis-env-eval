"""Contract 1.4 for Survive The Night (fix group ``contract_1_4``, off by default).

Python only. Every value below is already sent by the shipped hook (``hook/stn_hook.mjs``
``observe()``, the ``extra`` block), which reads it from the game's own server ``Game`` instance. No
hook or game file is changed, and nothing is counted or rebuilt here (ruling 1).

Game source: D:/fps-slr/games/R26731-survive-the-night/src (read only), server/game.js,
server/game/phases.js, server/game/harm.js, server/spawns.js, shared/constants.js, shared/playersim.js.

* ``extra.objective``, three kinds of row.
  - ``phase``: ``state`` is the name of the game's own ``Game.phase`` (hook ``phase``; PHASE in
    shared/constants.js:291-298: waiting, day, night, gameover, victory, crossing). ``timer_s`` is the
    game's own ``Game.timeLeft``, the seconds left of the day, the night or the crossing (hook
    ``time_left_s``, rounded by the hook to 0.01 s; set at phases.js:53 and :97, game.js:531-532),
    null in the other phases, where the game does not count it down. ``day`` beside it is the game's
    own ``Game.day`` (hook ``day``, ``this.day++`` at phases.js:96).
  - ``night_wave``: ``count`` is the game's own ``Game.wave`` (hook ``night_wave``; ``this.wave = k + 1``
    at phases.js:289, 0 by day, phases.js:100). ``goal`` is the game's own ``NIGHT_WAVES`` 3
    (constants.js:159; nightWaves builds one wave per k < NIGHT_WAVES, spawns.js:47 and :80).
  - ``supply_<i>``: ``count`` is the game's own ``Game.supplies[i]``, the car supplies installed per
    entry (hook ``supplies``; ``this.supplies[i] += n`` at game/interact.js:42). ``goal`` is null: the
    need (``this.sup.need``, game/escape.js:24-25) depends on the act, which the hook does not send.
* ``extra.move_state``: ``on_ground`` from the game's own player state ``s.onGround`` (hook
  ``on_ground``; set in shared/playersim.js:248 and :433). The game keeps no wall contact or ladder
  flag, so both are null.
* ``episode.outcome``, keyed on the game's own phase, never on the hook's end reason: "won" when
  ``Game.phase`` is VICTORY (``victory()``, phases.js:152-156, reached only by the plane taking off,
  game/escape.js:85-94); "lost" when it is GAMEOVER (``gameOver()``, phases.js:169-172; with one
  survivor a death runs ``killPlayer`` then ``checkAllDead`` then ``gameOver`` in the same tick,
  harm.js:129-131 and :221, phases.js:180-187). "unknown" at every other end (a death while the phase
  is still day or night, and the adapter's ``max_steps``).

Not filled, and why:

* ``extra.zone``: the hook sends no region or membership. ``extra.streak``: not in the game.
* zoom and drop declared False. Aim down sights is outside the contract and the camera field of view
  is the client's fixed 75 degrees (hook FOV_DEG), so there is no live zoom. Later step (game side code
  in the Node hook, not added here): the game's drop commands ``ACTION.DROP_SLOT`` and
  ``ACTION.DROP_WEAPON`` (shared/protocol.js:117-118).
* Not used: ``zombies_alive`` and ``stats``, which the hook counts itself.
"""
from __future__ import annotations

from typing import Any

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: shared/constants.js:291-298
PHASE_NAMES = {0: "waiting", 1: "day", 2: "night", 3: "gameover", 4: "victory", 5: "crossing"}
PHASE_GAMEOVER, PHASE_VICTORY = 3, 4
#: the phases in which the game counts Game.timeLeft down (phases.js day and night, game.js:527-536)
CLOCK_PHASES = (1, 2, 5)
#: shared/constants.js:159, one wave per k < NIGHT_WAVES (server/spawns.js:47, :80)
NIGHT_WAVES = 3

CLAIMS = {
    "extra.objective": ("phase row: the game's own Game.phase (state), Game.timeLeft (timer_s, day, night or "
                        "crossing only) and Game.day; night_wave row: Game.wave against NIGHT_WAVES 3 "
                        "(constants.js:159); supply rows: Game.supplies[i], goal null (the act's need is not sent)"),
    "extra.move_state": ("on_ground from the game's own player state s.onGround (hook on_ground, "
                         "shared/playersim.js:248, :433); wall_contact and on_ladder null (not kept by the game)"),
    "episode.outcome": ("won when the game's own Game.phase is VICTORY (phases.js:156), lost when it is GAMEOVER "
                        "(phases.js:172, a solo death ends the run there, harm.js:221, phases.js:180-187); unknown "
                        "otherwise (a death in day or night, the adapter's max_steps)"),
}
LATER = ("drop: the game's ACTION.DROP_SLOT and ACTION.DROP_WEAPON (shared/protocol.js:117-118) need game side "
         "code in the Node hook; zone: no region or membership sent")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("Survive The Night: phase, wave and supplies rows, on_ground and outcome. No zoom "
                                "(fixed 75 deg camera, aim down sights outside the contract). Later step: " + LATER))


def _int(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not v.is_integer():
        return None
    return int(v) if v >= 0 else None


def post_obs(obs: dict[str, Any]) -> dict[str, Any]:
    """Add the 1.4 fields from the hook's own ``extra`` values (read before anything is added)."""
    ex = obs["extra"]
    phase = _int(ex.get("phase"))
    t = ex.get("time_left_s")
    timer = float(t) if phase in CLOCK_PHASES and isinstance(t, (int, float)) and not isinstance(t, bool) else None
    rows: list[dict[str, Any]] = [
        {"id": "phase", "kind": "match_clock", "progress": None, "timer_s": timer, "owner": None,
         "state": PHASE_NAMES.get(phase) if phase is not None else None, "day": _int(ex.get("day"))},
        {"id": "night_wave", "kind": "wave", "progress": None, "timer_s": None, "owner": None, "state": None,
         "count": _int(ex.get("night_wave")), "goal": NIGHT_WAVES},
    ]
    for i, n in enumerate(ex.get("supplies") or []):
        rows.append({"id": f"supply_{i}", "kind": "collect", "progress": None, "timer_s": None, "owner": None,
                     "state": None, "count": _int(n), "goal": None})
    g = ex.get("on_ground")
    ex["objective"] = rows
    ex["move_state"] = {"on_ground": None if g is None else bool(g), "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif phase == PHASE_VICTORY:
        ep["outcome"] = "won"
    elif phase == PHASE_GAMEOVER:
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
