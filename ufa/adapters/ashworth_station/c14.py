"""Contract 1.4 for Ashworth Station (fix group ``contract_1_4``, off by default). Python only: every
value is already sent by the shipped hook (``hook/ufa_hook.js`` ``state()``), no page script. (The hook
lives inside the game's ``boot()`` closure, so a CDP script could not reach any other game value.)

Game source: D:/fps-slr/games/R41865-ashworth-station/src/index.html (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``: one row, the wave. ``count`` is the game's own wave counter ``waveNum`` (hook
  ``wave.num``; raised in ``startWave``, index.html:3405). ``goal`` is the game's own ``FINAL_WAVE``
  (``const FINAL_WAVE=15``, index.html:2920; the victory test ``waveNum>=FINAL_WAVE``, 3506).
  ``state`` is the game's own ``wave.state`` (hook ``wave.state``: idle, intermission, train,
  spawning, fighting; index.html:3372-3517). ``timer_s`` is the game's own ``wave.t`` ONLY while the
  state is "intermission", where it is the seconds left before the next wave (``wave.t-=dt; if(wave.t<=0)
  startWave()``, 3476-3479, shown as "NEXT WAVE IN"); in "fighting" the same field is the train door
  timer (3496, 3501-3503) and in the other states it is stale, so ``timer_s`` is null there. Beside them,
  under its own name, ``spawn_queue`` is the game's own ``wave.queue`` (zombies of the wave not yet
  spawned, 3410 and 3469).
* ``extra.move_state``: ``on_ground`` from the game's own ``player.onGround`` (hook
  ``player.onGround``; set at 3240-3250). The game keeps no wall contact or ladder state: null.
* ``episode.outcome``: "won" when the game's own ``gameState`` is "won" (``victory()``,
  index.html:3857-3858, called only at 3506 after the final wave is cleared, "STATION HELD"); "lost"
  when it is "over" (``gameOver()``, 3888-3889, called at 3368 when ``player.hp<=0``, "STATION LOST").
  Every other end (the adapter's ``max_steps``, reason "time_limit") is "unknown".

Not filled, and why:

* Enemies left: the game's HUD shows ``wave.queue + aliveCount()`` ("N LEFT", 3493 and 3500), but the
  hook does not send ``aliveCount()``, and counting live actors here is forbidden (ruling 1).
* ``extra.zone``, ``extra.streak``, buys and ``dropped_by``: the game has no zones, no shop and no
  streak, and its floor pickups (``dropMed``, ``dropAmmo``) are dropped by zombies, not by players.
* zoom and drop are declared False in this batch. Needs the game batch: zoom. The game's aim down
  sights is the right mouse (``aiming=true`` on ``e.button===2``, index.html:3562 and 3566), and the
  live ``camera.fov`` (already reported as ``self.fov_deg``, hook ``player.fov``) is moved toward the
  weapon's ``adsFov`` (default 57) from 74 while aiming (index.html:3318-3321). The game has no drop.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: index.html:2920 ``const FINAL_WAVE=15``
FINAL_WAVE = 15

CLAIMS = {
    "extra.objective": ("the wave: count = the game's own waveNum (hook wave.num), goal = the game's own "
                        "FINAL_WAVE 15 (index.html:2920), state = wave.state, timer_s = wave.t only while the "
                        "state is intermission (the game's own seconds to the next wave), spawn_queue = wave.queue"),
    "extra.move_state": "on_ground from the game's own player.onGround; wall_contact and on_ladder null (not kept)",
    "episode.outcome": ("won when the game's own gameState is 'won' (victory(), index.html:3857), lost when it is "
                        "'over' (gameOver(), 3888, on hp <= 0), unknown at the adapter's max_steps"),
}
GAME_BATCH = ("zoom: right mouse aim down sights, camera.fov lerps from 74 to the weapon's adsFov "
              "(index.html:3318-3321, 3562); not implemented in this batch")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Ashworth Station: wave row, ground flag and outcome. Game batch: " + GAME_BATCH)


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    w = raw["wave"]
    state = w.get("state")
    t = w.get("t")
    obs["extra"]["objective"] = [{
        "id": "wave", "kind": "wave", "progress": None,
        "timer_s": float(t) if state == "intermission" and t is not None else None,
        "owner": None, "state": None if state is None else str(state),
        "count": int(w["num"]), "goal": FINAL_WAVE,
        "spawn_queue": None if w.get("queue") is None else int(w["queue"])}]
    og = raw["player"].get("onGround")
    obs["extra"]["move_state"] = {"on_ground": None if og is None else bool(og),
                                  "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    gs = raw.get("gameState")
    if not ep.get("done"):
        ep["outcome"] = None
    elif gs == "won":
        ep["outcome"] = "won"
    elif gs == "over":
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
