"""Contract 1.4 for Sandstorm / Cla-Go (fix group ``contract_1_4``, off by default).

Game side: ``hook/ufa_c14.js``, evaluated in the page over CDP after the boot only when the group is
on. It is never written into a served copy, so ``ufa_hook.js``, ``ufa_init.js`` and both hook-only
copies under the shared work folder are byte identical with the group off or on.

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.zone``. ``inside``: the game's own ``map.inSite(pos)`` (site name or null) and, in the
  bomb mode, ``map.inBuyZone(team, pos)`` for the agent's team, both already sent by ufa_hook.js
  (``inSite``, ``inBuyZone``). ``regions``: the map's own boxes ``map.sites`` (A, B, with the game's
  centre point) and ``map.buyZones`` (T, CT), read in the page. The game's boxes are ground plane
  rectangles with no height bound, so ``shape`` is "box", ``min`` and ``max`` are null, and the
  rectangle is given as ``footprint_min_xy`` and ``footprint_max_xy`` in the contract frame.
* ``extra.move_state``: ``on_ground`` from the game's own ``player.onGround``. The game keeps no wall
  contact or ladder state, so both are null.
* ``extra.objective``: the round clock (``mode.timeLeft()``, the game's own seconds left, null while
  the bomb is planted, as the game itself stops it, and null in the range mode) and, in the bomb
  mode, the bomb (state from the game's own flags, ``timer_s`` the game's own fuse ``bomb.timer``
  while planted, owner the carrier).
* ``events.pickup.via_buy``: a purchase by the agent through the game's own ``Game.buy`` (the only
  path the adapter has is the opt in armour purchase of the launch key ``buy``). ``price`` is the money
  the game took, read before and after the call. The event is ADDED whole (marked ``c14: "event"``).
* ``episode.outcome``: "won" or "lost" only when the game's own ``endRound`` (or the deathmatch
  ``finish``) named a winner this episode, compared with the agent's team. Every other end is
  "unknown": the agent's death under ``end_on_death`` (the round goes on, the adapter ends the
  episode), the adapter's ``max_steps`` (``time_limit``), and a drawn deathmatch.
* ``zoom`` declared: the game's own scope (right mouse) on its scoped weapon, the AWP (weapons.js
  ``scope: true, zoom: [40, 12]``). ``self.fov_deg`` is the live ``camera.fov``, which the game narrows
  to the scope's field of view (game.js line 860), proven by the pilot fov test. With any other
  weapon held, zoom does nothing (the game has no zoom there).
* ``drop`` declared: the game's own drop key G (``game.dropActive``: drops the held primary or
  secondary, or the bomb).
* Not claimed: ``extra.items.dropped_by``. The game records the dropper (``drop.owner``), but this
  adapter deliberately does not claim ``extra.items`` (the floor list is the unclaimed
  ``extra.drops``, ADAPTER.md), and the plan ties dropped_by to extra.items. ``extra.streak``: the game
  keeps match kill totals only.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4, new_event
from ufa.contract_1_4_runtime import take_buttons

HERE = Path(__file__).resolve().parent
C14_JS = HERE / "hook" / "ufa_c14.js"
GROUP = "contract_1_4"

CLAIMS = {
    "extra.zone": ("inside from the game's map.inSite(pos) and map.inBuyZone(team, pos) (hook inSite, "
                   "inBuyZone), regions from map.sites and map.buyZones (ground plane boxes, read in the page "
                   "by hook/ufa_c14.js)"),
    "extra.move_state": "on_ground from player.onGround, wall_contact and on_ladder null (not kept by the game)",
    "extra.objective": ("round clock from mode.timeLeft(), bomb state, carrier and fuse bomb.timer from the "
                        "game's ModeComp.bomb"),
    "events.pickup.via_buy": ("the agent's purchases through the game's own Game.buy, recorded by "
                              "hook/ufa_c14.js, price = the money the game took"),
    "episode.outcome": ("won or lost from the winner named by the game's own ModeComp.endRound or "
                        "ModeTDM.finish against the agent's team, unknown at every other end"),
}
ZOOM_FOV_LIVE = ("self.fov_deg is the live camera.fov, narrowed by the game to the scope's field of view "
                 "(game.js line 860); the pilot fov test zooms with the AWP and reads a smaller value")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def install(cdp: Any) -> str:
    """Evaluate the c14 page script once per page load (idempotent)."""
    return str(cdp.eval(C14_JS.read_text(encoding="utf-8"), timeout=30))


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=True, drop=True, zoom_fov_live=ZOOM_FOV_LIVE,
                         notes=("Sandstorm: zoom is the game's own scope, effective only with the AWP held; "
                                "drop is the game's own G key. dropped_by is known to the game but not "
                                "claimed because extra.items is not claimed."))


def step_args(adapter: Any) -> dict[str, int]:
    """The zoom and drop bits for this step's page call (0 and 0 when unset)."""
    return take_buttons(adapter)


def reset_state(adapter: Any) -> None:
    adapter._c14_state = {"winner": None, "regions": None, "last_tick": 0}


def _c(v: Any) -> list[float] | None:
    return None if v is None else [float(v[0]), float(-v[2]), float(v[1])]


def _regions(regs: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in regs:
        (x0, z0), (x1, z1) = r["min"], r["max"]
        out.append({"id": r["id"], "kind": r["kind"], "shape": "box", "center": _c(r.get("center")),
                    "radius": None, "min": None, "max": None, "state": None, "damage_per_s": None,
                    "name": r.get("name"),
                    # game (x, z) -> contract (x, -z): the rectangle in the contract ground plane
                    "footprint_min_xy": [float(x0), float(-z1)], "footprint_max_xy": [float(x1), float(-z0)]})
    return out


def post_obs(adapter: Any, raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    st = getattr(adapter, "_c14_state", None)
    if st is None:
        reset_state(adapter)
        st = adapter._c14_state
    c = raw.get("c14") or {}
    ex = obs["extra"]
    if st["regions"] is None and c.get("regions") is not None:
        st["regions"] = _regions(c["regions"])
    inside = []
    if raw.get("inSite"):
        inside.append({"id": "site_" + str(raw["inSite"]), "kind": "objective",
                       "name": "bomb site " + str(raw["inSite"])})
    if raw.get("inBuyZone"):
        team = ex.get("team")
        inside.append({"id": "buy_" + str(team), "kind": "buy", "name": "buy zone " + str(team)})
    ex["zone"] = {"inside": inside, "regions": st["regions"]}
    ex["move_state"] = {"on_ground": bool(c["onGround"]) if "onGround" in c else None,
                        "wall_contact": None, "on_ladder": None}
    objs: list[dict[str, Any]] = []
    tl = raw.get("timeLeft")
    objs.append({"id": "round_clock", "kind": "match_clock", "progress": None,
                 "timer_s": None if tl is None else float(tl), "owner": None, "state": raw.get("phase")})
    b = raw.get("bomb")
    if isinstance(b, dict):
        state = ("exploded" if b.get("exploded") else "defused" if b.get("defused") else
                 "planted" if b.get("planted") else "dropped" if b.get("dropped") else "carried")
        objs.append({"id": "bomb", "kind": "bomb", "progress": None,
                     "timer_s": float(b["timer"]) if b.get("planted") and b.get("timer") is not None else None,
                     "owner": c.get("bombCarrier"), "state": state, "site": b.get("site")})
    ex["objective"] = objs
    # Unclaimed diagnostics of the zoom latch (the game's own scope flag and level). Stripped with
    # the group's other additions by strip_extra_diagnostics.
    ex["c14_zoom"] = {"scope_weapon": c.get("scopeWeapon"), "scoped": c.get("scoped"),
                      "presses": c.get("zoomPresses")}
    for e in obs["events"]:
        if e["type"] == "round_end" and isinstance(e.get("detail"), dict):
            st["winner"] = e["detail"].get("winner")
    for bb in c.get("buys") or []:
        # the purchase is made inside this step (before its frames), so it carries this step's tick
        obs["events"].append(new_event("pickup", obs["tick"], source="self", target=None, amount=None,
                                       detail={"via": "buy", "item": bb.get("item"), "price": bb.get("price")}))
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif ep.get("reason") in ("victory", "defeat") and st["winner"] is not None:
        ep["outcome"] = "won" if st["winner"] == ex.get("team") else "lost"
    else:
        ep["outcome"] = "unknown"
    st["last_tick"] = obs["tick"]
    return obs
