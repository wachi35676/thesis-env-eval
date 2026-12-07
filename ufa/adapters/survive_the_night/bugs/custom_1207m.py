"""Gates and oracles for the MORE-BUGS task, 2026-12-07 (label rule of 2026-12-07: labels from the gate structure and the
unmodified game source, never from reach).

Written from the game source (clean tree D:/fps-slr/adapters/work/R26731/src, commit 9e32eb4) and the CORE DEV streams only
(it0 groups 473001..473003 and the verification DEV group 473019, bodies coach, reflex_v3, random). Committed, with its hash in
state.json, BEFORE the fresh block that measures the new candidates runs. Never edits an earlier module.

Game facts the gates lean on (each cited with file and line in the design table):
- a life starts with the Knife in hand (slot 2) and the Pistol in slot 1 (server/game/survivors.js:25, :119; the adapter's
  default is the shipped knife spawn); the hook's next_weapon cycles slots 0, 1, 2 only (stn_hook.mjs), so the Hammer
  (slot 4) is never in hand;
- the Knife does 38 (x1.6 on the head, 60.8) per light swing (shared/weapons/knife.js:7, server/combat.js:487..488); a Walker
  has at least 110, a Runner at least 75, a Mother at least 160 health (shared/defs/zombies.js:53, :54, :127,
  server/zombies.js:161 hp = def.hp x hpMul x diff, hpMul >= 1). So a knife kill of any of those three needs an earlier hit on
  that target, a Mother two earlier hits;
- a zombie's health only falls (server/combat.js:596 z.hp -= amount), except by the DMG-03 heal patch on special kinds, so a
  Walker or Runner seen at or below a health below its spawn value has been hit before;
- a jump costs 9 stamina and needs the survivor on the ground (shared/playersim.js:239, :436..440, shared/constants.js:55),
  stamina regenerates at 19 per second after 0.9 s (shared/stamina.js:19..20, constants.js:53..54) and is 100 at spawn, so
  stamina at or below 40 needs several earlier jumps (sprint is off in the contract);
- items only enter the pack by a pickup or Game.giveItem (server/game/items.js:202, :324, :338); crafting, building and the
  inventory screen are off in the contract (ADAPTER.md), so a pack count above the starting kit needs a pickup;
- every damage_taken event of the hook comes from Game.damagePlayer reaching server/game/harm.js:89 or :108, both of which set
  p.lastDamageT = this.time, so "a damage event at an earlier step" implies "lastDamageT at or after that time".
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num
from ufa.adapters.survive_the_night.bugs import custom_1203 as base

KNIFE, PISTOL = 50, 55
WEAPON = {"knife": (KNIFE,), "pistol": (PISTOL,), "any": (KNIFE, PISTOL)}
PART_ITEMS = ("Car Battery", "Spare Tire", "Spark Plugs", "Jerry Can", "Fan Belt")


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def _up_both(s: Stream, t: int) -> bool:
    return bool(s.alive(t - 1) and s.alive(t) and s.extra(t - 1, "downed") is False and s.extra(t, "downed") is False)


def _both(s: Stream, t: int, fn) -> list:
    return [fn(t - 1), fn(t)]


def _inv(s: Stream, t: int, item: str) -> float:
    inv = s.extra(t, "inventory")
    if not isinstance(inv, list):
        return 0.0
    return float(sum(x[1] for x in inv if isinstance(x, list) and len(x) == 2 and x[0] == item and isinstance(x[1], (int, float))))


def _dist(s: Stream, t: int, e: dict) -> float | None:
    return base._hit_dist(s, t, e)


def _dist_end(s: Stream, t: int, e: dict) -> float | None:
    """Agent to target at the END of step t (the target must still be in the actor list)."""
    from ufa.bugs.stream import vec3, dist
    me, a = s.pos(t), s.actor(t, e.get("target"))
    if me is None or a is None:
        return None
    q = vec3(a.get("pos"))
    return None if q is None else dist(me, q)


def _event_ok(s: Stream, t: int, e: dict, cfg: dict) -> bool:
    d = e.get("detail") or {}
    if d.get("hostile") is not True or d.get("fire"):
        return False
    w = d.get("weapon")
    if w not in WEAPON[cfg.get("weapon", "any")]:
        return False
    if (w == KNIFE) != bool(d.get("melee")):
        return False
    if cfg.get("head") is not None and bool(d.get("headshot")) != bool(cfg["head"]):
        return False
    if "ztypes" in cfg and d.get("ztype") not in cfg["ztypes"]:
        return False
    if "min_dist" in cfg or "max_dist" in cfg:
        for dd in ([_dist(s, t, e), _dist_end(s, t, e)] if cfg.get("dist_both") else [_dist(s, t, e)]):
            if dd is None or dd < float(cfg.get("min_dist", 0)) or dd > float(cfg.get("max_dist", 1e9)):
                return False
    if "tgt_hp_max" in cfg:
        a = s.actor(t - 1, e.get("target"))
        h = num(a.get("hp")) if a else None
        if h is None or h > float(cfg["tgt_hp_max"]):
            return False
    return True


def _state_ok(s: Stream, t: int, cfg: dict) -> bool:
    """Filters on the agent's own state at BOTH ends of step t."""
    if base._restart(s, t) or s.life_id(t - 1) != s.life_id(t):
        return False
    if cfg.get("alive_up", True) and not _up_both(s, t):
        return False
    if cfg.get("air_both") and not (s.extra(t - 1, "on_ground") is False and s.extra(t, "on_ground") is False):
        return False
    if cfg.get("ground_both") and not (s.extra(t - 1, "on_ground") is True and s.extra(t, "on_ground") is True):
        return False
    if cfg.get("crouch_both") and not (s.me(t - 1).get("crouched") is True and s.me(t).get("crouched") is True):
        return False
    if "stam_max" in cfg:
        st = _both(s, t, lambda k: num(s.extra(k, "stamina")))
        if None in st or max(st) > float(cfg["stam_max"]):
            return False
    if "hp_cap" in cfg:
        h = _both(s, t, lambda k: num(s.me(k).get("hp")))
        if None in h or max(h) >= float(cfg["hp_cap"]):
            return False
    if "hp_floor" in cfg:
        h = _both(s, t, lambda k: num(s.me(k).get("hp")))
        if None in h or min(h) <= float(cfg["hp_floor"]):
            return False
    if "hp_below" in cfg:
        h = _both(s, t, lambda k: num(s.me(k).get("hp")))
        if None in h or min(h) >= float(cfg["hp_below"]):
            return False
    if "weapon_both" in cfg:
        if not (s.me(t - 1).get("weapon") == cfg["weapon_both"] == s.me(t).get("weapon")):
            return False
    if cfg.get("not_reloading_both") and (s.extra(t - 1, "reloading") or s.extra(t, "reloading")):
        return False
    if "res_max_both" in cfg:
        r = _both(s, t, lambda k: num(s.me(k).get("ammo_reserve")))
        if None in r or max(r) > float(cfg["res_max_both"]):
            return False
    if "mag_max_both" in cfg:
        m = _both(s, t, lambda k: num(s.me(k).get("ammo_mag")))
        if None in m or max(m) > float(cfg["mag_max_both"]):
            return False
    for item, n in (cfg.get("inv_min") or {}).items():
        if min(_inv(s, t - 1, item), _inv(s, t, item)) < float(n):
            return False
    return True


def _window_hit(s: Stream, t: int, w: int, head: bool | None) -> bool:
    """Another own hostile hit (knife or pistol, not fire) at a step in [t-w, t-1] of the same life."""
    for k in range(max(1, t - w), t):
        if s.life_id(k) != s.life_id(t):
            continue
        for e in s.events(k, "hit", source=AGENT):
            d = e.get("detail") or {}
            if d.get("hostile") is True and not d.get("fire") and d.get("weapon") in (KNIFE, PISTOL):
                if head is None or bool(d.get("headshot")) == head:
                    return True
    return False


def _window_damage(s: Stream, t: int, w: int) -> bool:
    """A damage_taken event on the agent at a step in [t-w, t-1] of the same life (never step t itself: a damage after the
    hit inside step t could not be seen by the patch at the hit)."""
    for k in range(max(1, t - w), t):
        if s.life_id(k) == s.life_id(t) and s.events(k, "damage_taken", target=AGENT):
            return True
    return False


# ------------------------------------------------------------------ gates
def gate_ev8(s: Stream, P: Params, cfg: dict) -> list[int]:
    """An own hostile hit (ev "hit", default) or kill (ev "kill") on step t, not fire, by the weapon cfg weapon (knife, pistol or
    any = knife or pistol), with the event filters head, ztypes, min_dist, max_dist (agent to target at t-1), tgt_hp_max
    (target health at t-1 at most this), the state filters of _state_ok at both ends (alive_up default True, air_both,
    ground_both, crouch_both, stam_max, hp_cap, weapon_both, not_reloading_both, res_max_both, mag_max_both, inv_min), and the
    window filters react (a damage_taken event on the agent at one of the react steps before t) and multi (another own hostile
    hit at one of the multi steps before t; multi_head: that hit also a head hit)."""
    ev = cfg.get("ev", "hit")
    out = []
    for t in range(1, len(s)):
        evs = s.events(t, ev, source=AGENT)
        if not evs or not _state_ok(s, t, cfg):
            continue
        if not any(_event_ok(s, t, e, cfg) for e in evs):
            continue
        if "react" in cfg and not _window_damage(s, t, int(cfg["react"])):
            continue
        if "multi" in cfg and not _window_hit(s, t, int(cfg["multi"]), cfg.get("multi_head")):
            continue
        out.append(t)
    return out


def gate_state8(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Every step t whose agent state passes _state_ok (a prefix link: the state the game only reaches after earlier steps)."""
    return [t for t in range(1, len(s)) if _state_ok(s, t, cfg)]


def gate_pick8(s: Stream, P: Params, cfg: dict) -> list[int]:
    """A pickup event of the named item (cfg item, the shipped name) on the agent, alive at both ends."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not (s.alive(t - 1) and s.alive(t)):
            continue
        if any((e.get("detail") or {}).get("item") == cfg["item"] for e in s.events(t, "pickup")):
            out.append(t)
    return out


register_gate("STN_EV8", gate_ev8, replace=True)
register_gate("STN_STATE8", gate_state8, replace=True)
register_gate("STN_PICK8", gate_pick8, replace=True)


# ------------------------------------------------------------------ oracles
def oracle_supply(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Car supply slot cfg index rose on a step in one life, no restart, with no car part leaving the pack: a supply was
    installed that nobody brought (the shipped install, server/game/interact.js:36..42, takes the part from the pack)."""
    i = int(cfg["index"])
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or s.life_id(t - 1) != s.life_id(t):
            continue
        a, b = s.extra(t - 1, "supplies"), s.extra(t, "supplies")
        if not (isinstance(a, list) and isinstance(b, list) and len(a) > i and len(b) > i):
            continue
        if num(b[i]) is None or num(a[i]) is None or num(b[i]) <= num(a[i]):
            continue
        if any(_inv(s, t, it) < _inv(s, t - 1, it) for it in PART_ITEMS):
            continue
        out.append(_f(s, t, "supply_appeared", index=i, before=a[i], after=b[i]))
    return out


register_oracle("STN_SUPPLY8", oracle_supply, replace=True)


def oracle_inv_exact(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The count of one backpack item (cfg item) rose by EXACTLY cfg amount on a step with no pickup event of any kind, alive
    and up at both ends, one life, no restart. Several candidates share one item at different amounts (1, 3, 7): one firing
    of one bug never produces another bug's amount."""
    item, amount = cfg["item"], float(cfg["amount"])
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or s.events(t, "pickup") or not (s.alive(t - 1) and s.alive(t)):
            continue
        if s.life_id(t - 1) != s.life_id(t):
            continue
        c0, c1 = _inv(s, t - 1, item), _inv(s, t, item)
        if abs((c1 - c0) - amount) < 1e-9:
            out.append(_f(s, t, "item_appeared_exact", item=item, amount=amount, before=c0, after=c1))
    return out


register_oracle("STN_INVGAIN8", oracle_inv_exact, replace=True)
