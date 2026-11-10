"""Per-game gates, oracles and sabotage routes for the Sandstorm (Cla-Go) armed set.

Registered with ``ufa.bugs`` (API.md section 6, "Custom causes"). Every gate and oracle
reads the canonical observation only (authoritative game state the adapter reports),
uses game time only, never reads the armed list, and names the trigger body from the
game's own data. Every rule value comes from ``params.json`` (read from the shipped game
files, each with its source).

Frames. The canonical position is (x, y, z) = (x3, -z3, y3) of the game's three.js
frame (ADAPTER.md section 3). The game's own rectangles (bomb sites, buy zones) and the
bomb position are in the game frame, so the helpers convert back: x3 = x, z3 = -y,
y3 = z, which is exact (a sign flip).

Sabotage routes are ``callable`` hooks ``fn(adapter, obs, step)`` (API.md section 3):
each moves the authoritative quantity by an admin route through the page (the DevTools
evaluate channel the adapter already holds), never through the injected block, and is
only ever used in the sabotage leg.
"""
from __future__ import annotations

import json
import math
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num

# ====================================================================== helpers


def _game_xz(p: Any) -> tuple[float, float] | None:
    """Canonical position -> the game's (x3, z3)."""
    if not isinstance(p, (list, tuple)) or len(p) != 3:
        return None
    return float(p[0]), -float(p[1])


def _rect_has(rect: Mapping[str, Any], x3: float, z3: float) -> bool:
    """The game's own test (map.js inSite and inBuyZone): inclusive on every edge."""
    mn, mx = rect["min"], rect["max"]
    return x3 >= mn[0] and x3 <= mx[0] and z3 >= mn[1] and z3 <= mx[1]


def _site_of(P: Params, pos: Any) -> str | None:
    """The bomb site whose rectangle (params ``sites``) holds the position, in the game's
    own order (A then B), or None."""
    g = _game_xz(pos)
    if g is None:
        return None
    for k in ("A", "B"):
        r = P.get("sites." + k)
        if r and _rect_has(r, g[0], g[1]):
            return k
    return None


def _phase_name(s: Stream, t: int) -> Any:
    ph = s.extra(t, "phase")
    return ph.get("name") if isinstance(ph, Mapping) else None


def _out_of_own_zone(s: Stream, t: int) -> bool:
    return s.extra(t, "in_buy_zone") is False


def _bomb(s: Stream, t: int) -> Mapping[str, Any] | None:
    b = s.extra(t, "bomb")
    return b if isinstance(b, Mapping) else None


def _edge(flags: list[bool]) -> list[int]:
    """Rising edges of a boolean series (index of each False->True)."""
    out, prev = [], False
    for t, f in enumerate(flags):
        if f and not prev:
            out.append(t)
        prev = f
    return out


# ====================================================================== gates

def gate_live_alive(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The round is live (the game's own phase name, after the shipped freeze) and the
    agent is alive."""
    return [t for t in range(len(s)) if s.alive(t) and _phase_name(s, t) == "live"]


def gate_out_zone(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent, alive in the live phase, stands outside its team's buy zone (the game's
    own ``inBuyZone``). cfg ``buy_time``: only while the game's buy time remains, that is
    the live clock ``time_left_s`` above roundTime minus (buyWindow minus freezeTime)."""
    lim = None
    if cfg.get("buy_time"):
        lim = float(P.need("round.round_time_s")) - (float(P.need("round.buy_window_s"))
                                                      - float(P.need("round.freeze_time_s")))
    out = []
    for t in range(len(s)):
        if not (s.alive(t) and _phase_name(s, t) == "live" and _out_of_own_zone(s, t)):
            continue
        if lim is not None:
            tl = num(s.extra(t, "time_left_s"))
            if tl is None or not tl > lim:
                continue
        out.append(t)
    return out


def gate_in_site(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent, alive, stands inside a bomb-site rectangle (params ``sites``)."""
    return [t for t in range(len(s)) if s.alive(t) and _site_of(P, s.me(t).get("pos")) is not None]


def gate_planted(s: Stream, P: Params, cfg: dict) -> list[int]:
    """A bomb is planted and live (the game's bomb state: planted, not defused, not
    exploded) while the agent is alive."""
    out = []
    for t in range(len(s)):
        b = _bomb(s, t)
        if s.alive(t) and b and b.get("planted") and not b.get("defused") and not b.get("exploded"):
            out.append(t)
    return out


def gate_near_bomb(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent stands where the game would let it defuse: on the ground, horizontal
    distance to the planted bomb below ``defuse.radius_m`` and height difference below
    ``defuse.height_m`` (game.js ModeComp.tick), bomb planted and live."""
    rad, hgt = float(P.need("defuse.radius_m")), float(P.need("defuse.height_m"))
    out = []
    for t in range(len(s)):
        b = _bomb(s, t)
        if not (s.alive(t) and b and b.get("planted") and not b.get("defused") and not b.get("exploded")):
            continue
        if s.extra(t, "on_ground") is not True:
            continue
        p, bp = s.me(t).get("pos"), b.get("pos")
        if not isinstance(p, list) or not isinstance(bp, list):
            continue
        dx = float(p[0]) - float(bp[0])
        dz = -float(p[1]) - float(bp[2])
        if dx * dx + dz * dz < rad * rad and abs(float(p[2]) - float(bp[1])) < hgt:
            out.append(t)
    return out


def gate_defuse_done(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent sustains the defuse input until the game's defuse time is reached: a
    ``defuse`` objective by the agent, or the game's defuse progress at or above the
    no-kit time while the agent is the defuser."""
    need = float(P.need("defuse.time_no_kit_s"))
    out = []
    for t in range(1, len(s)):
        done = any((e.get("detail") or {}).get("kind") == "defuse" for e in s.events(t, "objective", source=AGENT))
        dt = num(s.extra(t, "defuse_t"))
        if done or (dt is not None and dt >= need and s.extra(t, "defuser_is_agent") is True):
            out.append(t)
    return out


def gate_pickup_out(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent takes a floor weapon (its own ``pickup`` event) while outside its buy
    zone. cfg ``kinds`` filters the weapon ids."""
    kinds = cfg.get("kinds")
    out = []
    for t in range(1, len(s)):
        if not _out_of_own_zone(s, t):
            continue
        for e in s.events(t, "pickup", source=AGENT):
            k = (e.get("detail") or {}).get("kind")
            if kinds is None or k in kinds:
                out.append(t)
                break
    return out


def gate_fired_gun(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent fires a gun (its own ``weapon_fired`` that is not a melee swing)."""
    out = []
    for t in range(1, len(s)):
        if any(not (e.get("detail") or {}).get("melee") for e in s.events(t, "weapon_fired", source=AGENT)):
            out.append(t)
    return out


def gate_kill_in_site(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a killing blow on an enemy while standing in a bomb site."""
    out = []
    for t in range(1, len(s)):
        ks = [e for e in s.events(t, "kill", source=AGENT) if not (e.get("detail") or {}).get("team_kill")]
        if ks and (_site_of(P, s.me(t - 1).get("pos")) or _site_of(P, s.me(t).get("pos"))):
            out.append(t)
    return out


# ====================================================================== oracles

def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def armour_rule(raw: float, armor: float, helmet: bool, group: str, pen: float) -> float:
    """game.js Game.applyDamage: the armour split, the integer floor and the 1 floor, in
    the game's own order of operations (IEEE doubles, so the result is exact)."""
    d = raw
    armored = armor > 0 and group != "leg" and group != "fall" and (group != "head" or helmet)
    if armored:
        to_h = d * pen
        to_a = (d - to_h) * 0.5
        if to_a > armor:
            to_a = armor
            to_h = d - to_a * 2
        d = to_h
    return float(max(1, math.floor(d)))


def oracle_dmg_rule(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Damage value wrong at the damage function. Every ``damage_dealt`` by the agent
    with a weapon in cfg ``weapons`` must carry the amount the game's own rule gives
    from the raw damage the bullet or blade delivered: min(target health before, the
    armour split of params ``weapons.<w>.armor_pen`` floored and at least 1). The raw
    value, the target's armour, helmet and health before the hit are the game's values
    at the call (event detail). ``damage_tol`` (default 0) applies.

    cfg ``symptom`` (ruling E6 of 2026-11-07, absent means the check above, unchanged):
    "doubled" fires only when the amount equals min(hp before, 2 x the rule value) and
    differs from the rule (SS-DMG-01); "plus_raw" with cfg ``plus_raw`` (15 for SS-DMG-02)
    fires only when the amount equals min(hp before, the rule applied to raw plus that
    much) and differs from the rule. Disclosed: such an oracle names its injected value,
    unlike Stage 3's oracles, which were defined by the game's own rule only."""
    ws = set(cfg["weapons"])
    tol = float(cfg.get("damage_tol", P.get("tolerances.damage_tol", 0.0)) or 0.0)
    sym = cfg.get("symptom")
    if sym not in (None, "doubled", "plus_raw"):
        raise ValueError(f"SS_DMG_RULE symptom must be absent, 'doubled' or 'plus_raw', not {sym!r}")
    plus = float(cfg["plus_raw"]) if sym == "plus_raw" else 0.0
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "damage_dealt", source=AGENT):
            d = e.get("detail") or {}
            w = d.get("weapon")
            if w not in ws or d.get("team_hit"):
                continue
            raw, ar, hp0, amt = num(d.get("raw")), num(d.get("armor_before")), num(d.get("hp_before")), num(e.get("amount"))
            pen = num(P.weapon(w).get("armor_pen"))
            if None in (raw, ar, hp0, amt, pen):
                continue
            hm, grp = bool(d.get("helmet_before")), str(d.get("group"))
            want = min(hp0, armour_rule(raw, ar, hm, grp, pen))
            if not abs(amt - want) > tol:
                continue
            if sym is None:
                out.append(_f(s, t, AGENT, "amount_vs_rule", weapon=w, amount=amt, expected=want, raw=raw,
                              armor_before=ar, group=d.get("group"), target=e.get("target"), damage_tol=tol))
                continue
            if sym == "doubled":
                sv = min(hp0, 2.0 * armour_rule(raw, ar, hm, grp, pen))
            else:
                sv = min(hp0, armour_rule(raw + plus, ar, hm, grp, pen))
            if abs(amt - sv) <= tol:
                out.append(_f(s, t, AGENT, "amount_" + sym, weapon=w, amount=amt, expected=want, symptom=sv,
                              raw=raw, armor_before=ar, group=d.get("group"), target=e.get("target"),
                              damage_tol=tol))
    return out


def oracle_kill_reward(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Kill award mis-credited. On a step with the agent's kills of enemies, the agent's
    money (``extra.money``, the game's own ``money``) must move from its value before by
    the game's rule, applied kill by kill: money = min(cap, money + reward(weapon)) with
    params ``weapons.<w>.kill_reward`` (the game's ``def.killReward || 300``). Steps with a
    round end, an objective or the agent's death are skipped, since those pay by other
    rules."""
    cap = float(P.need("economy.money_cap"))
    dflt = float(P.need("economy.default_kill_reward"))
    out = []
    for t in range(1, len(s)):
        ks = [e for e in s.events(t, "kill", source=AGENT) if not (e.get("detail") or {}).get("team_kill")]
        if not ks:
            continue
        if s.events(t, ("round_end", "objective")) or s.events(t, "death", target=AGENT):
            continue
        m0, m1 = num(s.extra(t - 1, "money")), num(s.extra(t, "money"))
        if m0 is None or m1 is None:
            continue
        want = m0
        for e in ks:
            w = (e.get("detail") or {}).get("weapon")
            r = num(P.weapon(w).get("kill_reward"))
            want = min(cap, want + (r if r else dflt))
        if m1 != want:
            out.append(_f(s, t, AGENT, "kill_reward", before=m0, after=m1, expected=want, kills=len(ks)))
    return out


def _hud_int(txt: Any) -> int | None:
    if not isinstance(txt, str):
        return None
    t = txt.strip().lstrip("$").strip()
    return int(t) if t.lstrip("-").isdigit() else None


def oracle_hud(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Displayed value diverges from the authoritative one. cfg ``field``: ``money`` (the
    game's HUD money text against its own ``money``) or ``mag`` (the HUD magazine text
    against ``self.ammo_mag``, gun held). Compared at every step after the first, when
    the game has drawn at least one frame, while the agent is alive. Fires on each
    rising edge of a mismatch."""
    field = cfg["field"]
    flags = [False] * len(s)
    det: dict[int, Any] = {}
    for t in range(1, len(s)):
        if not s.alive(t):
            continue
        hud = s.extra(t, "hud") or {}
        shown = _hud_int(hud.get(field))
        if field == "money":
            truth = num(s.extra(t, "money"))
        else:
            truth = s.me(t).get("ammo_mag")
            if not isinstance(truth, int):
                continue
        if shown is None or truth is None:
            continue
        if shown != truth:
            flags[t] = True
            det[t] = (shown, truth)
    return [_f(s, t, AGENT, "hud_" + field, shown=det[t][0], truth=det[t][1]) for t in _edge(flags)]


def oracle_buyhint(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Displayed buy availability true while the game's own ``canBuy`` is false (the HUD
    buy hint against ``extra.can_buy``), the agent alive, after the first frame. Rising
    edges."""
    flags = [False] * len(s)
    for t in range(1, len(s)):
        hud = s.extra(t, "hud") or {}
        if s.alive(t) and hud.get("buyhint") is True and s.extra(t, "can_buy") is False:
            flags[t] = True
    return [_f(s, t, AGENT, "buyhint_without_buy") for t in _edge(flags)]


def oracle_site(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Site area wrong: the agent stands inside a bomb-site rectangle of the shipped map
    (params ``sites``) while the game's own site test (``extra.in_site``) reports another
    site or none. Rising edges."""
    flags = [False] * len(s)
    det: dict[int, Any] = {}
    for t in range(len(s)):
        if not s.alive(t):
            continue
        k = _site_of(P, s.me(t).get("pos"))
        rep = s.extra(t, "in_site")
        if k is not None and rep != k:
            flags[t] = True
            det[t] = (k, rep)
    return [_f(s, t, AGENT, "site_area", site=det[t][0], reported=det[t][1]) for t in _edge(flags)]


def oracle_defuse_no_use(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Action when not allowed: the agent is defusing (the game's own ``defusing`` flag)
    at the end of a step on which the delivered action never pressed use. Rising
    edges."""
    flags = [False] * len(s)
    for t in range(1, len(s)):
        if s.alive(t) and s.extra(t, "defusing") is True and int(s.action(t).get("use", 0)) == 0:
            flags[t] = True
    return [_f(s, t, AGENT, "defuse_without_use") for t in _edge(flags)]


def oracle_defuse_no_end(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Defuse completes but the round does not end: the game's bomb state reads defused
    while the round phase is still ``live`` in the same observation (the game ends the
    round in the same call that sets defused). Body: the agent when the game's defuser
    is the agent, else None. Rising edges."""
    flags = [False] * len(s)
    body: dict[int, Any] = {}
    for t in range(len(s)):
        b = _bomb(s, t)
        if b and b.get("defused") and _phase_name(s, t) == "live":
            flags[t] = True
            body[t] = AGENT if s.extra(t, "defuser_is_agent") is True else None
    return [_f(s, t, body[t], "defused_round_live") for t in _edge(flags)]


def oracle_pickup(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Pickup collected but not granted as dropped: after the agent's pickup of a floor
    weapon, the agent's inventory slot for that weapon (params ``weapons.<w>.slot``)
    must hold that weapon with the magazine and reserve it had on the floor (the
    pickup event's detail, read before the take). Skipped when the agent is dead at the
    step or a round starts in it."""
    out = []
    for t in range(1, len(s)):
        if not s.alive(t) or s.events(t, "round_start"):
            continue
        last: dict[str, Mapping[str, Any]] = {}
        for e in s.events(t, "pickup", source=AGENT):
            d = e.get("detail") or {}
            slot = P.weapon(d.get("kind")).get("slot")
            if slot in (1, 2):
                last["primary" if slot == 1 else "secondary"] = d
        inv = s.extra(t, "inv") or {}
        for key, d in last.items():
            have = inv.get(key) or {}
            if have.get("id") != d.get("kind") or have.get("mag") != d.get("mag") or have.get("reserve") != d.get("reserve"):
                out.append(_f(s, t, AGENT, "pickup_not_granted", slot=key, dropped={"id": d.get("kind"),
                              "mag": d.get("mag"), "reserve": d.get("reserve")}, held=have))
    return out


def oracle_team_score(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Round score ledger wrong: the game's team scores (``extra.score.teams``) change
    only at a round end, and then by +1 for the winner (game.js ModeComp.endRound).
    Body: the agent when the agent killed an enemy in that step, else None."""
    out = []
    for t in range(1, len(s)):
        a = (s.extra(t - 1, "score") or {}).get("teams")
        b = (s.extra(t, "score") or {}).get("teams")
        if not isinstance(a, Mapping) or not isinstance(b, Mapping) or a == b:
            continue
        ends = s.events(t, "round_end")
        want = dict(a)
        for e in ends:
            w = (e.get("detail") or {}).get("winner")
            if w in want and isinstance(want[w], (int, float)):
                want[w] = want[w] + 1
        if dict(b) != want:
            killer = AGENT if s.events(t, "kill", source=AGENT) else None
            out.append(_f(s, t, killer, "team_score", before=dict(a), after=dict(b), expected=want))
    return out


for _n, _fn in (("SS_LIVE", gate_live_alive), ("SS_OUTZONE", gate_out_zone), ("SS_INSITE", gate_in_site),
                ("SS_PLANTED", gate_planted), ("SS_NEARBOMB", gate_near_bomb),
                ("SS_DEFUSE_DONE", gate_defuse_done), ("SS_PICKUP_OUT", gate_pickup_out),
                ("SS_FIRED_GUN", gate_fired_gun), ("SS_KILL_IN_SITE", gate_kill_in_site)):
    register_gate(_n, _fn, replace=True)
for _n, _fn in (("SS_DMG_RULE", oracle_dmg_rule), ("SS_KILL_REWARD", oracle_kill_reward), ("SS_HUD", oracle_hud),
                ("SS_BUYHINT", oracle_buyhint), ("SS_SITE", oracle_site), ("SS_DEFUSE_NO_USE", oracle_defuse_no_use),
                ("SS_DEFUSE_NO_END", oracle_defuse_no_end), ("SS_PICKUP", oracle_pickup),
                ("SS_TEAM_SCORE", oracle_team_score)):
    register_oracle(_n, _fn, replace=True)


# ====================================================================== sabotage routes
# Admin routes through the page. ``adapter`` is the human-like layer (``.inner`` is the
# game adapter) or the game adapter itself. Each acts on its own steps only.

def _cdp(adapter: Any) -> Any:
    ad = getattr(adapter, "inner", adapter)
    return ad._need()


def _run(adapter: Any, js: str) -> Any:
    return _cdp(adapter).eval("(function(){const g=Engine.game,P=g.player,md=g.mode;" + js + "})()")


def _run_in_tick(adapter: Any, js: str) -> Any:
    """Run the admin call inside the next game tick, through the game's own timer list
    (Game.later). A call made between steps would emit its events before the hook clears
    the step's event list, so event-producing routes must run inside the step."""
    return _run(adapter, "g.later(0.0001,function(){" + js + "});")


_ENEMY = "const v=g.actors.find(a=>a!==P&&a.alive&&a.team!==P.team);"


def sab_hp(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """HAZ: take one health point away by assignment (no damage call, no event)."""
    if step == 70:
        _run(adapter, "if(P.alive&&P.hp>1) P.hp-=1;")


def sab_hud_money(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Displayed money: overwrite the HUD money text (the HUD's write cache keeps it)."""
    if step == 20:
        _run(adapter, "document.getElementById('money').textContent='$'+(P.money+1);")


def sab_hud_mag(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Displayed magazine: overwrite the HUD magazine text while a gun is held."""
    if step == 20:
        _run(adapter, "if(P.weapon&&P.weapon.def.mag) document.getElementById('mag').textContent=String(P.weapon.mag+3);")


def sab_buyhint(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Displayed buy availability: show the buy hint after the buy window has closed."""
    if 200 <= step <= 202:
        _run(adapter, "if(!(md.canBuy&&md.canBuy(P))) document.getElementById('buyhint').classList.remove('hidden');")


def _damage_js(weapon: str, melee: bool) -> str:
    return (_ENEMY + "if(!v) return; v.armor=Math.max(v.armor,50);"
            f"const def=Object.assign({{}},WEAPONS['{weapon}'],{{armorPen:0.1}});"
            f"g.applyDamage(v,P,40,'chest',def,new THREE.Vector3(0,0,1),v.pos.clone().add(new THREE.Vector3(0,1.3,0)),false,{str(melee).lower()});")


def sab_dmg_usp(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Damage: an admin damage call with the usp but a changed armour penetration."""
    if step in (70, 90):
        _run_in_tick(adapter, "if(!P.alive) return;" + _damage_js("usp", False))


# Sabotage routes of the E6 symptom oracles (2026-11-07). Each makes an admin usp damage call
# whose armour penetration is chosen so that the game's own damage function itself returns the
# symptom value for the recorded raw 40 against at least 50 armour, with the cause DISARMED:
# usp rule floor(40 x 0.505) = 20, so penetration 1.0 gives 40 = 2 x 20 ("doubled") and
# penetration 0.68 gives floor(27.2) = 27 = floor((40 + 15) x 0.505) ("plus_raw" 15). The target
# needs more than 40 health so the health cap cannot hide the value.
def _damage_js_pen(pen: float) -> str:
    return ("const v=g.actors.find(a=>a!==P&&a.alive&&a.team!==P.team&&a.hp>40&&!(a.spawnProtect>0));"
            "if(!v) return; v.armor=Math.max(v.armor,50);"
            f"const def=Object.assign({{}},WEAPONS['usp'],{{armorPen:{pen!r}}});"
            "g.applyDamage(v,P,40,'chest',def,new THREE.Vector3(0,0,1),v.pos.clone().add(new THREE.Vector3(0,1.3,0)),false,false);")


def sab_dmg_usp_doubled(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """SS-DMG-01 under symptom "doubled": admin usp call whose amount is twice the rule."""
    if step in (70, 90):
        _run_in_tick(adapter, "if(!P.alive) return;" + _damage_js_pen(1.0))


def sab_dmg_usp_plus15(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """SS-DMG-02 under symptom "plus_raw" 15: admin usp call whose amount is the rule of raw + 15."""
    if step in (70, 90):
        _run_in_tick(adapter, "if(!P.alive) return;" + _damage_js_pen(0.68))


def sab_dmg_knife(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    if step in (70, 90):
        _run_in_tick(adapter, "if(!P.alive) return; const kid=P.inv.knife.id;" + _damage_js("usp", True).replace("WEAPONS['usp']", "WEAPONS[kid]"))


def sab_dmg_picked(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    if step in (70, 90):
        _run_in_tick(adapter, "if(!P.alive) return;" + _damage_js("ak47", False))


_KILL = (_ENEMY + "if(!v) return;"
         "g.kill(v,P,WEAPONS.usp,false,new THREE.Vector3(0,0,1),false,'chest');")


def sab_kill_counter(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Kill counter: an admin kill by the agent, then one more kill credited by hand."""
    if step == 70:
        _run_in_tick(adapter, "if(!P.alive) return;" + _KILL + "P.kills+=1;")


def sab_kill_reward(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    if step == 70:
        _run_in_tick(adapter, "if(!P.alive) return;" + _KILL + "P.money+=50;")


def sab_mag_over(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Magazine over capacity: set the held gun's magazine one above its size."""
    if step == 70:
        _run(adapter, "if(P.alive&&P.weapon&&P.weapon.def.mag) P.weapon.mag=P.weapon.def.mag+1;")


def sab_pickup(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Pickup: an admin take of a floor pistol, then its reserve changed in the same call."""
    if step == 70:
        _run_in_tick(adapter, "if(!P.alive) return; const i=g.drops.findIndex(d=>!d.c4&&d.inst.def.slot===2);"
                      "if(i<0) return; const d=g.drops[i]; g.take(P,d,i); d.inst.reserve=d.inst.reserve+7;")


def sab_site(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Site area: replace the map's site test by a stub, then move the agent into site A."""
    if step == 70:
        _run(adapter, "if(!P.alive) return; g.map.inSite=function(){return null;};"
                      "const s=g.map.sites.A; P.pos.set((s.min[0]+s.max[0])/2, s.center.y, (s.min[1]+s.max[1])/2);")


def sab_defuse_flag(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Defusing without use: set the agent's defusing flag by hand."""
    if 70 <= step <= 80:
        _run(adapter, "if(P.alive) P.defusing=true;")


def sab_defused_live(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Defused but live: plant the bomb by an admin call, then mark it defused by the agent."""
    if step == 70:
        _run(adapter, "if(md.phase!=='live') return; const tb=g.actors.find(a=>a.alive&&a.team==='T');"
                      "if(!tb||!md.bomb) return; if(!md.bomb.planted){ if(md.bomb.carrier) md.bomb.carrier.inv.c4=false;"
                      " md.plantBomb(tb,'A'); } md.bomb.defused=true; md.bomb.defuser=P;")


def sab_team_score(adapter: Any, obs: Mapping[str, Any], step: int) -> None:
    """Team score: add a round to the agent's team score by hand."""
    if step == 70:
        _run(adapter, "md.score[P.team]+=1;")


def memguard() -> None:
    """Launch preflight: the shared runner already refuses below 4 GB available and 10 GB
    commit; nothing game-specific is needed for a browser game (one Edge per launch)."""
    return None


def prepare(spec_path: str) -> dict:
    """Mirror the hook-only copy into the patched and sabotage copies, then write the
    cause blocks (patched) and the cause plus selftest blocks (sabotage)."""
    from pathlib import Path

    from ufa.adapters.sandstorm_cla_go.hook import apply_hook
    from ufa.bugs import patchctl
    from ufa.bugs.spec import load_armed_set
    aset = load_armed_set(spec_path)
    cps = patchctl.copies(aset)
    # the spec's hook variant (launch.config.hook_variant, absent = the default hook); the
    # spec's hook-only copy must be that variant's copy, so patches and strip hashes are
    # computed against the page the builds serve (2026-11-07)
    variant = (aset.launch.get("config") or {}).get("hook_variant")
    if Path(cps["hook_only"]).resolve() != apply_hook.work_src(variant).resolve():
        raise RuntimeError(f"spec copies.hook_only {cps['hook_only']} is not the hook-only copy of "
                           f"variant {variant or 'base'} ({apply_hook.work_src(variant)})")
    out = {}
    for tgt in ("patched", "sabotage"):
        root = Path(cps[tgt])
        out[tgt + "_mirror"] = apply_hook.mirror(root, variant)
        out[tgt] = patchctl.apply(aset, target=tgt)
    return json.loads(json.dumps(out, default=str))
