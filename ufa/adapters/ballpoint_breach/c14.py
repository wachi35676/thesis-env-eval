"""Contract 1.4 for BALLPOINT BREACH (fix group ``contract_1_4``, off by default). Python only: every
value is already returned by the shipped hook (``hook/hook.js`` ``state()``), no hook change and no
rebuild. Written 2026-11-24 for the planting rollout, on the pattern of dead_signal_exclusion_zone (the
frozen three.js game of the same family).

Game source: D:/fps-slr/games/R52200-ballpoint-breach/src/src (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.move_state``: ``on_ground`` is the game's own ``body.grounded`` of the player's capsule body
  (hook ``self.grounded``, ``!!b.grounded``), set and cleared by the game's own physics step
  (physics/PhysicsWorld.ts 67, 75 and 78) and read by the game's own movement
  (player/PlayerController.ts 76). The game keeps no wall contact state and no ladder state, and the
  hook sends none, so both are null.
* ``extra.objective``, one row ``wave`` (kind "wave"). ``count`` is the game's own ``state.wave`` (hook
  ``extra.wave``, game/GameState.ts 6). ``state`` is the game's own wave director state (hook
  ``extra.wave_state``, ``WaveDirector.getSnapshot().state``, waves/WaveDirector.ts 185 to 197, one of
  idle, announcement, spawning, combat, intermission, victory, waves/types.ts 4). ``enemies_remaining``
  is the director's own ``enemiesRemaining`` (WaveDirector.ts 113 to 115), kept beside them. No goal is
  given: the number of waves is the length of the game's wave list, which the hook does not send.
  ``progress`` and ``timer_s`` are null (no ratio is computed here, and the intermission countdown is
  not sent).
* ``episode.outcome``: from the game's own ``state.mode`` (hook ``mode``, game/GameState.ts 1).
  "victory" is "won": the game's ``finish('victory')`` runs when the wave director emits its own
  victory event after the last wave is cleared (game/Game.ts 830 to 831, WaveDirector.ts 225 to 226 and
  285 to 287). "defeat" is "lost": the game's ``finish('defeat')`` runs when the player's damage handler
  reports death (Game.ts 739). Every other end, which is the adapter's own ``max_steps`` end while the
  game is still "playing", is "unknown".

Not filled, and why:

* ``extra.zone``, ``extra.streak`` (the hook sends ``combo``, a score multiplier, not a kill streak),
  ``dropped_by``, buys: not in the game or not sent.
* zoom and drop are declared False. The game has an aim input (``input.secondary`` holds
  ``weapons.setAimHeld``, Game.ts 540) and a camera field of view that moves towards a target
  (player/PlayerController.ts 189), but the hook's ``step`` always sends ``secondary: false`` and no
  live fov proof exists (ruling 6), so zoom needs the game batch. The game has no drop.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.move_state": ("on_ground from the game's own body.grounded (hook self.grounded, "
                         "physics/PhysicsWorld.ts 67, 75, 78); wall_contact and on_ladder null (not kept, not sent)"),
    "extra.objective": ("wave: count = the game's own state.wave (hook extra.wave), state = the wave director's "
                        "own state (hook extra.wave_state, waves/WaveDirector.ts 185-197), enemies_remaining "
                        "beside them; no goal (the wave list length is not sent)"),
    "episode.outcome": ("won at the game's own mode victory (finish('victory') on the wave director's victory "
                        "event, game/Game.ts 830-831), lost at the game's own mode defeat (finish('defeat') on "
                        "death, Game.ts 739), unknown at the adapter's max_steps"),
}
GAME_BATCH = ("zoom: the game's aim input (input.secondary, game/Game.ts 540) is never pressed by the hook and no "
              "live fov proof exists; no drop in the game")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Ballpoint Breach: ground flag, wave row and outcome. Game batch: " + GAME_BATCH)


def _count(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return None
    return v


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    s = raw.get("self") if isinstance(raw.get("self"), Mapping) else {}
    rx = raw.get("extra") if isinstance(raw.get("extra"), Mapping) else {}
    g = s.get("grounded")
    ex = obs["extra"]
    ex["move_state"] = {"on_ground": None if g is None else bool(g), "wall_contact": None, "on_ladder": None}
    ws = rx.get("wave_state")
    ex["objective"] = [{"id": "wave", "kind": "wave", "progress": None, "timer_s": None, "owner": None,
                        "state": ws if isinstance(ws, str) else None, "count": _count(rx.get("wave")),
                        "enemies_remaining": _count(rx.get("enemies_remaining"))}]
    ep = obs["episode"]
    mode = raw.get("mode")
    if not ep.get("done"):
        ep["outcome"] = None
    elif mode == "victory":
        ep["outcome"] = "won"
    elif mode == "defeat":
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
