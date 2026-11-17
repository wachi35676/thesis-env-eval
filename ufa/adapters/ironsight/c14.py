"""Contract 1.4 for IRONSIGHT (fix group ``contract_1_4``, off by default). Python only: every value is
already returned by the shipped hook (``hook/ufa_hook.ts`` ``snapshot``, lines 121 to 180), no hook
change and no rebuild of the bundle.

Game source: D:/fps-slr/games/R00918-ironsight/src/src/ (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``.
  - One row per Conquest point of the game's own ``MatchState.points`` (game/conquest.ts:111, built at
    :137 to :155), sent by the hook as ``match.points`` (ufa_hook.ts:175). Kind "capture_point".
    ``owner`` is the game's own ``CapturePointRuntime.owner`` (a ``Team`` name; null while "Neutral"),
    given in lower case ("coalition", "insurgent") as ``extra.team`` names the agent's team. ``state``
    is "contested" or "uncontested" from the game's own ``contested`` flag (conquest.ts:219).
    ``progress`` is NULL: the game's capture meter runs from -1 to +1 through zero, signed by team
    (conquest.ts:16 to :19, :72 to :75, :238), not in [0, 1], and no ratio or absolute value is taken
    here.
  - One row per team of kind "other" for the game's own ``MatchState.tickets`` (hook
    ``match.tickets``, [Coalition, Insurgent]). ``count`` is the ticket value ONLY when the game holds a
    whole number: the game bleeds tickets by ``bleed * dt`` (conquest.ts:304 to :317), so they are
    fractional most of the time, and a fractional value is given as null rather than rounded here.
    ``goal`` null (tickets drain toward 0).
  - ``match_clock`` (kind "match_clock"): ``timer_s`` is the game's own ``MatchState.timeRemaining``
    (hook ``match.time``) during the Live and Overtime phases, the seconds left of the round or of the
    overtime (conquest.ts:175 to :177, :367); null in Warmup, where the game counts the same
    field down from the round length rather than the warmup (:168 to :173), and in Ended. ``state`` is
    the game's own ``MatchPhase`` name ("Warmup", "Live", "Overtime", "Ended").
* ``extra.move_state``: ``on_ground`` from the game's own ``PlayerState.grounded`` (game/locomotion.ts:996;
  hook ``player.grounded``), ``mode`` the game's own ``MoveMode`` name (hook ``player.move``). The game
  keeps no wall contact or ladder flag: null.
* ``episode.outcome``: from the game's own ``MatchState.winner`` (hook ``match.winner``, a ``Team``
  name, null at a draw), set by ``IronConquest.end`` (conquest.ts:374 to :378) when a side's tickets
  reach 0 or the time runs out with the higher ticket count (:354 to :372). Read only at the game's own
  match end (hook ``match.phase`` "Ended" or ``ended``, the adapter's "match_end"). "won" when the
  winner is the agent's own team (hook ``player.team``, the game's ``Team`` value 0 Coalition, 1
  Insurgent, engine/types.ts:499 to :503), "lost" when it is the other team. "unknown" at a draw
  (winner null, conquest.ts:375) and at the adapter's own ``max_steps`` end ("time_limit").

Not filled, and why:

* ``extra.zone``: NOT claimed. The game keeps each point as a cylinder (``def.centre``, ``def.radius``,
  ``def.height``, conquest.ts:206 to :212) and counts who stands in it (``occupants``), but the hook
  sends no centre, radius or height and not the agent's membership. Membership is never derived here.
* ``extra.streak``, buys, ``dropped_by``: not in the game, or not sent.
* zoom False and drop False. The game has aim down sights (``Btn.Ads``, engine/types.ts:397) and a
  camera fov that narrows with ``viewmodel.fovMultiplier``, but the camera rig updates it in the render
  path (render/camera-rig.ts:180 to :201) and the hook's lockstep steps do not render, so the reported
  fov is not live; the hook's ``step`` also never presses ``Btn.Ads``. The game has no drop button.

Rebuild plan (values the TypeScript hook would have to send; not done in this Python only step): each
point's ``def.centre``, ``def.radius`` and ``def.height`` for zone ``regions``; the agent's own point
membership (the occupancy test of conquest.ts:203 to :215 for the local entity) for zone ``inside``;
each point's own ``CaptureState`` (``point.state``, conquest.ts:147, :222, :274; held, not sent) for a
richer row ``state``;
``Btn.Ads`` in ``step`` and a camera fov update in the lockstep path for zoom.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4

GROUP = "contract_1_4"
#: engine/types.ts:499-503 ``enum Team { Coalition = 0, Insurgent = 1, Neutral = 2 }``
TEAM_ENUM = {0: "Coalition", 1: "Insurgent"}
#: Phases in which MatchState.timeRemaining is the seconds left of the round or overtime.
CLOCK_PHASES = ("Live", "Overtime")

CLAIMS = {
    "extra.objective": ("capture points from the game's own MatchState.points (hook match.points: owner, "
                        "contested; progress null, the game's meter is signed -1..+1); team tickets from "
                        "MatchState.tickets, count only while whole numbers; match_clock timer_s = "
                        "MatchState.timeRemaining in Live and Overtime, state = MatchPhase"),
    "extra.move_state": ("on_ground from the game's own PlayerState.grounded (locomotion.ts:996), mode from "
                         "MoveMode; wall_contact and on_ladder null (not kept)"),
    "episode.outcome": ("won or lost from the game's own MatchState.winner (conquest.ts:374-378) against the "
                        "agent's team at the game's match end; unknown at a draw or the adapter's max_steps"),
}
GAME_BATCH = ("zoom: Btn.Ads exists, but the hook never presses it and the camera fov is updated only in the "
              "render path (not live under lockstep): needs a rebuild; no drop in the game")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes=("IRONSIGHT: Conquest points (owner, contested), tickets, match clock, ground "
                                "flag and outcome. Point extents, membership and the signed capture meter "
                                "are not sent or not in [0, 1]. " + GAME_BATCH))


def _team(name: Any) -> str | None:
    if not isinstance(name, str) or name == "Neutral":
        return None
    return name.lower()


def _count(v: Any) -> int | None:
    """The game's ticket value as an int only when the game holds a whole number; else null."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not v.is_integer():
        return None
    return int(v) if v >= 0 else None


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    # Built from the hook's raw reply; obs["extra"]["match"] is the same dict and is never written.
    m = raw.get("match") or {}
    objs: list[dict[str, Any]] = []
    for q in m.get("points") or []:
        c = q.get("contested")
        objs.append({"id": "point_" + str(q["id"]), "kind": "capture_point", "progress": None, "timer_s": None,
                     "owner": _team(q.get("owner")),
                     "state": None if c is None else ("contested" if c else "uncontested")})
    for n, t in enumerate(m.get("tickets") or []):
        objs.append({"id": "tickets_" + TEAM_ENUM.get(n, str(n)).lower(), "kind": "other", "progress": None,
                     "timer_s": None, "owner": TEAM_ENUM.get(n, str(n)).lower(), "state": None,
                     "count": _count(t), "goal": None})
    phase = m.get("phase") if isinstance(m.get("phase"), str) else None
    tr = m.get("time")
    objs.append({"id": "match_clock", "kind": "match_clock", "progress": None,
                 "timer_s": float(tr) if phase in CLOCK_PHASES and isinstance(tr, (int, float))
                 and not isinstance(tr, bool) else None,
                 "owner": None, "state": phase})
    obs["extra"]["objective"] = objs
    p = raw.get("player") or {}
    g = p.get("grounded")
    mv = p.get("move")
    obs["extra"]["move_state"] = {"on_ground": None if g is None else bool(g), "wall_contact": None,
                                  "on_ladder": None, "mode": mv if isinstance(mv, str) else None}
    ep = obs["episode"]
    w = m.get("winner")
    mine = TEAM_ENUM.get(p.get("team")) if isinstance(p.get("team"), int) else None
    game_end = bool(raw.get("ended")) or phase == "Ended"
    if not ep.get("done"):
        ep["outcome"] = None
    elif game_end and ep.get("reason") == "match_end" and isinstance(w, str) and w in TEAM_ENUM.values() \
            and mine is not None:
        ep["outcome"] = "won" if w == mine else "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
