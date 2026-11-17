"""Contract 1.4 for Astra Floor (fix group ``contract_1_4``, off by default).

Game side, for the purchases only: ``hook/ufa_c14.js``, evaluated in the page over CDP after the boot
(every reset reloads the page, so once per reset, after ``window.__ufa`` is ready and before
``__ufa.reset``), only when the group is on. It is never written into a served copy or any file under
the shared work folder, so ``ufa_hook.js`` and the working copy are byte identical with the group off
or on. Every other value is already sent by the shipped hook (``hook/ufa_hook.js`` ``state()``).

Game source: D:/fps-slr/games/R15350-astra-floor/src/lib/game.ts and lib/hans.ts (read only).

What the game really has, and where each value comes from (ruling 1, nothing rebuilt in Python):

* ``extra.objective``: one row, the wave. ``count`` is the game's own wave counter ``state.wave``
  (hook ``wave``; ``this.state.wave++`` in ``nextWave``, game.ts:1968). ``goal`` is the game's own last
  wave ``HANS.wave`` 7 (hans.ts:5; ``completeWave`` finishes 'won' when ``state.wave >= HANS.wave``,
  game.ts:2819-2821). ``state`` is the game's own ``state.mode`` (menu, playing, paused, cleared, shop,
  dead, won; game.ts:16). Beside them, under their own names, ``enemies_left`` is the game's own
  ``state.remaining`` (set to the wave's total at 1972, ``remaining--`` on each kill at 2477; the wave
  ends when it and ``pending`` are 0, 3470-3476) and ``spawn_pending`` the game's own ``pending`` (not
  yet spawned, 1970 and 2913). ``timer_s`` and ``progress`` are null (the game has no wave clock; the
  shop is entered and left by the hook at once).
* ``events.pickup.via_buy``: the agent's purchases through the game's own ``buy(id)`` (game.ts:2009),
  made only by the hook's shop step for the launch key ``buy`` list (and the ``shop_ammo`` handicap
  fix), recorded by ``hook/ufa_c14.js``. A sale is taken from the game's own success path (the
  ``message('SUPPLIES RECEIVED')`` call at game.ts:2088, reached only after ``state.cash -= price[id]``
  at 2041), never from a money change. ``price`` is the cash the game took inside that call. With an
  empty buy list there are no buys and no events. The event is ADDED whole (``c14: "event"``).
* ``episode.outcome``: "won" when the game's own ``state.mode`` is "won" (``finish('won')`` after the
  boss wave, game.ts:2821 and 3353-3357); "lost" when it is "dead" (``finish('dead')`` at
  ``health <= 0``, game.ts:2941). The adapter's ``max_steps`` end is "unknown".

Not filled, and why:

* ``extra.move_state``: the game keeps no ground flag (only the height ``feet`` and the vertical speed;
  a test ``feet == 0`` would be this adapter's own comparison).
* ``extra.zone``, ``extra.streak``, ``dropped_by``: not in the game.
* zoom and drop are declared False in this batch. Needs the game batch: zoom. The game's aim is the
  right mouse (``this.aiming = true`` on ``e.button === 2``, game.ts:2200-2202; scoped sniper
  ``isScoped()``, 2220), and the live ``camera.fov`` (already ``self.fov_deg``, hook ``fov``) is lerped
  toward the aim field of view while aiming (game.ts:3440-3441). The game has no drop (KeyG throws a
  grenade, game.ts:2138).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from ufa.adapter_fixes import fix_on
from ufa.contract_1_4 import mark_caps_1_4, new_event

HERE = Path(__file__).resolve().parent
C14_JS = HERE / "hook" / "ufa_c14.js"
GROUP = "contract_1_4"
#: lib/hans.ts:5 ``HANS = { kind: 7, wave: 7, ... }``, the game's last wave (game.ts:2819-2821)
FINAL_WAVE = 7

CLAIMS = {
    "extra.objective": ("the wave: count = the game's own state.wave, goal = HANS.wave 7 (hans.ts:5), state = "
                        "state.mode, enemies_left = state.remaining, spawn_pending = pending"),
    "events.pickup.via_buy": ("the agent's purchases through the game's own buy(id) (game.ts:2009), made by the hook's "
                              "shop step for the launch key buy list, recorded by hook/ufa_c14.js on the game's own "
                              "success message; price = the cash the game took inside the call"),
    "episode.outcome": ("won when the game's own state.mode is 'won' (finish('won') after wave 7), lost when it is "
                        "'dead' (finish('dead') at health <= 0, game.ts:2941), unknown at the adapter's max_steps"),
}
GAME_BATCH = ("zoom: right mouse aim and the sniper scope, camera.fov lerps while aiming (game.ts:2200-2202, "
              "2220, 3440-3441); not implemented in this batch")


def on(adapter: Any) -> bool:
    return fix_on(getattr(adapter, "_fix", frozenset()), GROUP)


def install(cdp: Any) -> str:
    """Evaluate the c14 page script once per page load (idempotent). The buy claim rests on it, so a
    page where it could not attach fails the reset instead of running without it."""
    r = str(cdp.eval(C14_JS.read_text(encoding="utf-8"), timeout=30))
    if r not in ("installed", "already"):
        raise RuntimeError(f"contract 1.4 page script not installed: {r}")
    return r


def caps(c: dict[str, Any]) -> dict[str, Any]:
    return mark_caps_1_4(c, claims=CLAIMS, zoom=False, drop=False,
                         notes="Astra Floor: wave row, shop purchases and outcome. Game batch: " + GAME_BATCH)


def post_obs(raw: Mapping[str, Any], obs: dict[str, Any]) -> dict[str, Any]:
    mode = raw.get("mode")
    obs["extra"]["objective"] = [{
        "id": "wave", "kind": "wave", "progress": None, "timer_s": None, "owner": None,
        "state": None if mode is None else str(mode), "count": int(raw["wave"]), "goal": FINAL_WAVE,
        "enemies_left": None if raw.get("remaining") is None else int(raw["remaining"]),
        "spawn_pending": None if raw.get("pending") is None else int(raw["pending"])}]
    for b in (raw.get("c14") or {}).get("buys") or []:
        price = b.get("price")
        obs["events"].append(new_event("pickup", obs["tick"], source="self", target=None, amount=None,
                                       detail={"via": "buy", "item": str(b.get("item")),
                                               "price": None if price is None else float(price)}))
    ep = obs["episode"]
    if not ep.get("done"):
        ep["outcome"] = None
    elif mode == "won":
        ep["outcome"] = "won"
    elif mode == "dead":
        ep["outcome"] = "lost"
    else:
        ep["outcome"] = "unknown"
    return obs
