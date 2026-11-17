"""Contract 1.4 for Last Line (fix group ``contract_1_4``, off by default). Python only: every value is
already returned by the shipped harness (``hook/ufa_harness.ts`` ``observe`` and ``translate``), no
harness change and no rebuild of the bundle.

Game source: D:/fps-slr/games/R49685-last-line/src/src/ (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.zone``. ``regions``: one row, the game's own shrinking safe zone ``MatchState.safeZone``
  (game/state/types.ts:80 to :91), sent by the harness as ``extra.safe_zone`` (ufa_harness.ts:300 to
  :301). Kind "safe", shape "circle": the game's own test is a horizontal distance against the radius,
  with no height bound (game/modes/BattleRoyaleMode.ts:237 to :240, :664 to :666). ``radius`` is the
  game's own ``safeZone.radius`` (it shrinks, :187). ``state`` the game's own ``safeZone.status``
  ("waiting", "shrinking", "closed"). ``damage_per_s`` the game's own ``safeZone.damagePerSecond``,
  which the game applies to actors OUTSIDE this safe region (:224 to :252). ``center`` is
  ``[cx, cz, ZONE_CENTER_HEIGHT]`` in the contract frame (game (x, y up, z) to (x, z, y), as the adapter
  converts every position): ``cx`` and ``cz`` are the game's own ``safeZone.center.x`` and ``.z`` sent by
  the harness; the height is not sent, and is the game's own literal 0 (``center = { x: 0, y: 0, z: 0 }``
  at :613, every target centre built with ``y: 0`` at :639, the live centre only ever interpolated
  between those, :186 and :656 to :661), the same kind of cited source literal as Operation Ironhold's
  ``KILLS_TO_WIN``. The game's membership test ignores the height. ``inside`` is NULL: the
  game computes who is outside only inside ``applySafeZoneDamage`` (:237 to :240) and keeps no
  membership, and the harness sends none. Membership is never derived here from positions.
* ``extra.objective``: one row ``safe_zone`` of kind "other". ``count`` is the game's own
  ``safeZone.stageIndex`` (the zone stage counter, 0 based, raised by the game at :194 and :206; harness
  ``stage``), ``state`` the game's own ``safeZone.status``. ``goal`` null (the stage total is the
  config's ``safeZoneStages.length``, not sent), ``timer_s`` null (the game's own
  ``safeZone.secondsRemaining`` is not sent).
* ``episode.outcome``.
  - "won": the game's own ``MatchState.result.winnerId`` is the agent ("player"). The game sets it in
    ``finishIfOnlyOneRemains`` (BattleRoyaleMode.ts:256 to :270) and shows the victory card
    (client/ui/GameHud.ts:535 to :539, ``victory = result.winnerId === playerId``). Read from the
    harness's ``objective`` event of the game's ``match-finished`` (``detail.winner``,
    ufa_harness.ts:208 to :209).
  - "lost": the agent's own death (harness reason "death", the game's ``actor.alive`` false,
    ufa_harness.ts:287). The game itself declares it a failure: on the agent's ``actor-died`` its
    session shows the eliminated card titled "mission failed" (in Chinese) with the placement
    (app/BattleRoyaleSession.ts:364 to :378, GameHud.ts:522 to :532). Also "lost" when the game's
    ``match-finished`` names a winner that is not the agent (free for all: the agent's side is itself).
  - "unknown": the harness's own ``max_steps`` end ("time_limit", ufa_harness.ts:285, :289), a match
    end with no winner named, and any other end.

Not filled, and why:

* ``alive_count`` (the survey's alive count): NOT claimed as a counter. The harness counts living
  actors itself (``Object.values(state.actors).filter(alive).length``, ufa_harness.ts:290); the game
  keeps no such counter (its own uses are local counts, BattleRoyaleMode.ts:102,
  BattleRoyaleSession.ts:367). A counter the hook counts itself is not held by the game (ruling 1).
* ``extra.move_state``: NOT claimed. The game's ``deployment`` "grounded" means landed after the
  parachute, not ground contact during a jump (types.ts:53), and the game keeps no ground flag.
* Buys, ``extra.streak``: not in the game. ``dropped_by``: the game marks dropped loot
  (``GroundLootState.source`` "drop" or "death", types.ts:60 to :69) but not by whom in the sent list,
  and ``extra.items`` belongs to another fix group.
* zoom False and drop False. The game has a scope (client side ``HumanController.scopeHeld``,
  controllers/HumanController.ts:212 to :234), but the harness reports a constant ``BASE_FOV``
  (ufa_harness.ts:21, :296), so ``self.fov_deg`` is not live. The game has a drop
  (``ActorCommand.dropItem``, the ``item-dropped`` event, types.ts:137; HumanController.ts:107, :342),
  not implemented in this step.

Rebuild plan (values the TypeScript harness would have to send; not done in this Python only step):
``safeZone.center.y`` (or the whole centre vector) so the region ``center`` height is read rather than
taken from the source literal; the game's own membership
for the agent (the horizontal distance test of ``applySafeZoneDamage`` exported, or the game's own
outside flag) for ``inside``; ``safeZone.secondsRemaining`` for ``timer_s`` and
``config.safeZoneStages.length`` for ``goal``; a scope state with a live field of view for zoom; a
``dropItem`` command in ``step`` for drop.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: ufa_harness.ts:19 ``const PLAYER = "player"``: the agent's own actor id in the game.
PLAYER = "player"
#: BattleRoyaleMode.ts:613 ``const center = { x: 0, y: 0, z: 0 }`` and :639 ``y: 0``: the game's safe zone
#: centre height is the literal 0 (the harness does not send it; rebuild item).
ZONE_CENTER_HEIGHT = 0.0

CLAIMS = {
    "extra.zone": ("regions: the game's own MatchState.safeZone (harness extra.safe_zone: radius, status, "
                   "damagePerSecond), a horizontal circle (BattleRoyaleMode.ts:237-240); center from cx, cz "
                   "and the game's own literal centre height 0 (BattleRoyaleMode.ts:613, :639); inside null (the game keeps no membership)"),
    "extra.objective": ("safe_zone: count = the game's own safeZone.stageIndex, state = safeZone.status; goal "
                        "and timer_s null (not sent)"),
    "episode.outcome": ("won when the game's own match-finished names the agent as winner (result.winnerId, "
                        "BattleRoyaleMode.ts:256-270); lost at the agent's death (the game's eliminated "
                        "card, BattleRoyaleSession.ts:364-378) or another named winner; unknown at the "
                        "harness's max_steps"),
}
GAME_BATCH = ("zoom: the game's scope is client side and the harness fov is a constant (needs a rebuild); "
              "drop: the game's ActorCommand.dropItem exists, not implemented")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("Last Line: the shrinking safe zone (radius, status, damage, stage) and "
                                "outcome. Zone centre height, membership, stage timer and the alive count "
                                "are not held or not sent. " + GAME_BATCH))


def reset_state(adapter: Any) -> None:
    adapter._c14_state = {"winner_seen": False, "winner": None}


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _center(sz: Mapping[str, Any]) -> list[float] | None:
    cx, cz = _num(sz.get("cx")), _num(sz.get("cz"))
    return None if cx is None or cz is None else [cx, cz, ZONE_CENTER_HEIGHT]


def _stage(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        return None
    return v


def post_obs(adapter: Any, raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    st = getattr(adapter, "_c14_state", None)
    if st is None:
        reset_state(adapter)
        st = adapter._c14_state
    # The harness's objective event of the game's match-finished (ufa_harness.ts:208-209); read from the
    # raw events, whose detail.winner is the game's own actor id.
    for e in raw.get("events") or []:
        d = e.get("detail")
        if e.get("type") == "objective" and isinstance(d, dict) and "winner" in d:
            st["winner_seen"] = True
            st["winner"] = d["winner"]
    sz = (raw.get("extra") or {}).get("safe_zone") or {}
    status = sz.get("status") if isinstance(sz.get("status"), str) else None
    ex = obs["extra"]
    ex["zone"] = {"inside": None,
                  "regions": [{"id": "safe_zone", "kind": "safe", "shape": "circle", "center": _center(sz),
                               "radius": _num(sz.get("r")), "min": None, "max": None, "state": status,
                               "damage_per_s": _num(sz.get("dps"))}]}
    ex["objective"] = [{"id": "safe_zone", "kind": "other", "progress": None, "timer_s": None, "owner": None,
                        "state": status, "count": _stage(sz.get("stage")), "goal": None}]
    ep = obs["episode"]
    reason = raw.get("reason")
    if not ep.get("done"):
        ep["outcome"] = None
    elif reason == "death":
        ep["outcome"] = "lost"
    elif st["winner_seen"] and st["winner"] == PLAYER:
        ep["outcome"] = "won"
    elif st["winner_seen"] and isinstance(st["winner"], str) and st["winner"]:
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
