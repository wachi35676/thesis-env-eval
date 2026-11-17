"""Contract 1.4 for Claude of Duty (fix group ``contract_1_4``, off by default).

Python only, and the outcome only. The driver (``hook/driver.mjs``) answers a fixed set of commands
(reset, step, state, screenshot, close) and has no way to evaluate a new page script, and the hook
files are not edited in this batch, so only what ``hook/ufa_hook.js`` ``state()`` already returns can be
used. What a later step would need is listed under GAME_BATCH.

Game source: D:/fps-slr/games/R00049-claude-of-duty/src (read only).

What the game really has, and where the value comes from (ruling 1, nothing rebuilt in Python):

* ``episode.outcome``: "lost" when the game's own ``player.health.dead`` is set (hook ``dead``;
  ``this.dead = true`` and the ``player:death`` event at ``value <= 0``, src/player/health.js 125-128).
  The death is final in the shipped game: ``Player.respawn`` (src/player/index.js 657) and
  ``health.reset`` are reached only from ``respawn`` and the ``debugState('reset')`` developer state
  (index.js 711-713), and nothing in src calls ``respawn``. "unknown" at every other end, all of them
  the adapter's own: ``enemies_cleared`` (the game has no victory state; its HUD kill count is a UI
  counter, ui/index.js 201) and ``time_limit`` (the adapter's ``max_episode_s``; the HUD
  ``timeLeft`` 600 is never decremented by the game, only by the demo overlay, ui/index.js 121 and
  ui/demo.js 119). The game never says "won", so "won" is never given.

Not filled, and why:

* ``extra.objective``: the game keeps no running clock or score goal (the HUD clock is static, see
  above), and the HUD kill counter is not returned by the default hook path.
* ``extra.move_state``: the game keeps ``movement.grounded`` (src/player/camera.js 213, 219, 303), but
  ``state()`` does not return it and the driver cannot evaluate a new page script: later step.
* ``extra.zone``, ``extra.streak``, ``dropped_by``, buys: not in the game.
* zoom and drop are declared False in this batch. Needs the game batch: zoom, the shipped aim down
  sights (``input.ads``, src/player/index.js 308) narrows the camera by ``adsFovScale`` 0.72
  (core/config.js 87; player/camera.js 305 and 350), and ``self.fov_deg`` is already the live
  ``camera.fov``. The game has no drop (KeyG is the grenade, core/input.js 24).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "episode.outcome": ("lost when the game's own player.health.dead is set (hook dead; health.js 125-128; the "
                        "shipped game never respawns the player), unknown at the adapter's enemies_cleared and "
                        "time_limit ends; the game has no victory state, so never won"),
}
GAME_BATCH = ("move_state.on_ground: movement.grounded is not returned by state() and the driver has no page "
              "script command; zoom: shipped ADS narrows camera.fov (player/camera.js 305, 350), fov_deg is "
              "already live, the hook never raises ADS")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Claude of Duty: outcome only (lost at the game's own death). Game batch: " + GAME_BATCH)


def post_obs(st: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif st.get("dead") is True:
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
