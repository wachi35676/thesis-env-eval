"""Contract 1.4 for Turf War: Taipei (fix group ``contract_1_4``, off by default).

Python only. Every value below is already sent by the shipped hook (``hook/ufa_hook.js``
``snapshot()``: the ``st``, ``me`` and ``player`` blocks), which reads it from the game's own
``MatchState`` (``G.link.state()``) and the client ``Player``. No hook or game file is changed and no
page script is added, and nothing is counted or rebuilt here (ruling 1).

Game source: D:/fps-slr/games/R48980-turf-war-taipei/src (read only), shared/match/state.ts,
shared/match/sim.ts, shared/movement.ts, src/game/offline.ts, src/game/game.ts.

* ``extra.objective``.
  - ``round``: ``timer_s`` is the game's own ``MatchState.phaseLeft``, the seconds left in the current
    round phase (state.ts:204-205), ``state`` the game's own ``roundPhase`` (freeze, live, over;
    state.ts:141), ``round`` beside it the game's own round counter ``MatchState.round``.
  - ``match``: ``state`` the game's own match ``phase`` (``live``, ``ended``, ...).
  - ``rounds_t<n>``: ``count`` is the game's own ``MatchState.scores[n]``, round wins per team
    (state.ts:209-210), owner the team as the 1.3 actors name it (``t0``, ``t1``). ``goal`` is null:
    ``config.roundsToWin`` is not sent by the hook.
* ``extra.move_state``: ``on_ground`` from the game's own movement flag ``Player.m.grounded`` (hook
  ``player.grounded``; shared/movement.ts, the client side player, the same object the 1.3 position
  is read from). The hook sends no wall contact or ladder state, so both are null.
* ``episode.outcome``: "won" or "lost" only when the game's own ``endRound`` (sim.ts:435-436) has set
  ``roundPhase`` "over" and named ``roundWinner`` 0 or 1, compared with the agent's team (hook
  ``me.team``), or when the game's own match end (sim.ts:456) has set ``phase`` "ended" with
  ``winner`` 0 or 1. Every other end is "unknown": a drawn round (``roundWinner`` -1), the agent's death
  while the round is still live (the adapter ends the episode, the round goes on), and the adapter's
  ``max_steps`` (``time_limit``).

Not filled, and why:

* ``extra.zone``: the game's bomb sites appear only in bomb events (``objective`` events with the site
  index); the game's own membership is not sent every step, and none is derived from positions.
* The bomb: ``MatchState.bomb`` (site, armed, progress, by; state.ts:190-199, 223) is not sent by the
  hook, and a bomb row latched from events would be rebuilt here, so no bomb row. The ``?bench`` match
  is Elimination (state.ts:179), which has no bomb.
* ``events.pickup.via_buy``: the agent has no purchase path in this adapter (no buy action, the hook
  never opens the buy menu or calls ``link.buy``; the only caller is the buy menu, src/game/game.ts:281),
  and the game's ``OfflineLink.buy`` discards the ``{ok, message}`` result of ``economy.ts buy()``
  (src/game/offline.ts:84). No page script is added; a buy channel is a later step.
* zoom and drop declared False. Later step (game batch): aim down sights (the hook's input key
  ``aim``, never set) with the live ``camera.fov`` (already ``self.fov_deg``), which needs a one line
  page script; not implemented here.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"

CLAIMS = {
    "extra.objective": ("round row: the game's own MatchState.phaseLeft (timer_s), roundPhase and round; match row: "
                        "MatchState.phase; rounds_t<n> rows: MatchState.scores[n] (round wins per team), goal null "
                        "(roundsToWin not sent)"),
    "extra.move_state": ("on_ground from the game's own movement flag Player.m.grounded (hook player.grounded); "
                         "wall_contact and on_ladder null (not sent)"),
    "episode.outcome": ("won or lost from the game's own roundWinner (endRound, sim.ts:435-436, roundPhase over) or "
                        "match winner (sim.ts:456, phase ended) against the agent's team; unknown at a draw, at the "
                        "agent's death while the round is live, and at the adapter's max_steps"),
}
LATER = ("zoom: aim down sights through the hook's aim key with the live camera.fov (a one line page script, game "
         "batch); buys: no agent purchase path (OfflineLink.buy discards the game's result, offline.ts:84); bomb "
         "state and site membership: MatchState.bomb is not sent")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Turf War: Taipei: round clock and score rows, on_ground and outcome. Later step: " + LATER)


def _int(v: Any) -> int | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not v.is_integer():
        return None
    return int(v) if v >= 0 else None


def _team(v: Any) -> int | None:
    t = _int(v)
    return t if t in (0, 1) else None


def outcome(raw: Mapping[str, Any]) -> str:
    st, me = raw["st"], raw["me"]
    mine = _team(me.get("team"))
    named = None
    if st.get("roundPhase") == "over":
        named = _team(st.get("roundWinner"))
    elif st.get("phase") == "ended":
        named = _team(st.get("winner"))
    if named is None or mine is None:
        return "unknown"
    return "won" if named == mine else "lost"


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    st = raw["st"]
    ex = obs["extra"]
    pl = st.get("phaseLeft")
    rows: list[dict[str, Any]] = [
        {"id": "round", "kind": "match_clock", "progress": None,
         "timer_s": float(pl) if isinstance(pl, (int, float)) and not isinstance(pl, bool) else None,
         "owner": None, "state": None if st.get("roundPhase") is None else str(st["roundPhase"]),
         "round": _int(st.get("round"))},
        {"id": "match", "kind": "other", "progress": None, "timer_s": None, "owner": None,
         "state": None if st.get("phase") is None else str(st["phase"])},
    ]
    for n, s in enumerate(st.get("scores") or []):
        rows.append({"id": f"rounds_t{n}", "kind": "other", "progress": None, "timer_s": None, "owner": f"t{n}",
                     "state": None, "count": _int(s), "goal": None})
    ex["objective"] = rows
    g = (raw.get("player") or {}).get("grounded")
    ex["move_state"] = {"on_ground": None if g is None else bool(g), "wall_contact": None, "on_ladder": None}
    ep = obs["episode"]
    ep["outcome"] = outcome(raw) if ep.get("done") else None
    return obs
