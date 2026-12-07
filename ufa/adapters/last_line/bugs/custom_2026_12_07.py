"""Gates and oracles of the Last Line bug set of 2026-12-07 (task MORE-BUGS, label rule of 2026-12-07).

Registered with ``ufa.bugs`` next to ``custom`` and ``custom_2026_12_03``. Every gate and oracle reads the canonical
observation only, never the armed list. Values come from ``params_2026-12-07.json``.

One generic gate ``LL7`` and one generic oracle ``LL7_SYM`` carry every new cause. The gate is a chain of LINKS (steps the
unmodified game enforces, see DESIGN-2026-12-07.md for the source line of each) optionally followed by a FINAL reflex event
(a kill or a hit under conditions). The patch side (harness support ``__ufaLink`` and friends) logs the same links from the
game's own call sites, so every place this gate passes is a place where the patch acts.

Links (observable definitions, per life of the agent, at step t with t-1 and t alive and t not a restart):
  A     an own pickup of the ammunition item of the held weapon (same weapon and slot at t-1 and t)
  A0    A with the reserve 0 before and above 0 after (the shipped start reserve is 0, so every reload needs it)
  A2    A with the reserve above 0 before and reserve + amount above the item's max stack (the split branch)
  W2    an own pickup of weapon X, slot 0 held, weapon unchanged, X not the held type, no weapon pickup before in this life
  WAE   an own pickup of weapon X that moved the agent from slot 0 to slot 1 with X in hand, magazine and reserve 0 before
  WR0 / WR1  an own pickup of weapon X that replaced the held weapon in slot 0 / 1 (X now held, differs), after W2 or WAE
  E0    an own shot that left magazine 0 and reserve 0
  F1    an own shot with slot 1 held at t-1 and no own switch or pickup at t
  RS0 / RSp  the reload flag rose with the same weapon and slot, magazine 0 / above 0
  RC0 / RCp  the reload flag fell with the magazine up, same weapon and slot, completing an RS0 / RSp of this life
  SW1 / SW0  the next_weapon action with the slot changing 0 to 1 / 1 to 0
  AR1   an own armour pickup with no armour pickup before in this life (start level 0)
  ARU   an own armour pickup of a higher level than the life's level (the replace branch)
  ARR   an own armour pickup of the life's level with the armour below level x 50 before (the refill branch)
  H1 / H2  an own helmet pickup with life helmet level 0 / above 0
  DTA   a damage_taken event from another actor (not the zone) with the armour down in the step
  AD    DTA with the armour reaching 0
  DTH   a damage_taken event from another actor with amount above 0 after a helmet pickup in this life
"""
from __future__ import annotations

import math
from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, dist, get_path, num, vec3

KINDS_PICK = ("A", "A0", "A2", "W2", "WAE", "WR0", "WR1", "AR1", "ARU", "ARR", "H1", "H2")


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def _restart(s: Stream, t: int) -> bool:
    return bool(s.events(t, "round_start"))


def _pair(s: Stream, t: int) -> bool:
    return t >= 1 and s.alive(t - 1) and s.alive(t) and not _restart(s, t)


def _n(v: Any):
    return num(v)


def _slot(s: Stream, t: int):
    return s.extra(t, "weapon_slot")


def _rel(s: Stream, t: int) -> bool:
    return bool(s.extra(t, "reloading"))


def _hspeed(s: Stream, t: int) -> float:
    v = s.me(t).get("vel")
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        return 0.0
    return math.hypot(float(v[0]), float(v[1]))


def _vy(s: Stream, t: int) -> float:
    v = s.me(t).get("vel")
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        return 0.0
    return float(v[2])


def _own(s: Stream, t: int, typ: str) -> list:
    return s.events(t, typ, source=AGENT)


def _ext_hits(s: Stream, t: int) -> list:
    """damage_taken events on the agent from another actor (not the zone, not itself)."""
    return [e for e in s.events(t, "damage_taken", target=AGENT)
            if e.get("source") not in (None, AGENT) and get_path(e, "detail.zone") is not True]


# ====================================================================== links

def links(s: Stream, P: Params) -> list[list[dict]]:
    """Per life, the list of links in step order: {"t", "k", "w", "slot"}. Cached on the stream."""
    c = getattr(s, "_ll7_links", None)
    if c is not None:
        return c
    ammo = dict(P.need("ammo.item"))
    maxst = dict(P.need("ammo.max_stack"))
    per = float(P.need("armor.per_level"))
    out: list[list[dict]] = []
    for (a, b) in s.lives():
        L: list[dict] = []
        alvl, hlvl, weapon_picks = 0, 0, 0
        last_rs: dict[Any, str] = {}
        for t in range(a + 1, b + 1):
            if not _pair(s, t):
                continue
            m0, m1 = s.me(t - 1), s.me(t)
            w0, w1 = m0.get("weapon"), m1.get("weapon")
            sl0, sl1 = _slot(s, t - 1), _slot(s, t)
            mag0, mag1 = _n(m0.get("ammo_mag")), _n(m1.get("ammo_mag"))
            r0, r1 = _n(m0.get("ammo_reserve")), _n(m1.get("ammo_reserve"))
            ar0, ar1 = _n(m0.get("armor")) or 0.0, _n(m1.get("armor")) or 0.0
            same = w0 is not None and w0 == w1 and sl0 == sl1

            def add(k, w=w1, slot=sl1):
                L.append({"t": t, "k": k, "w": w, "slot": slot})

            picks = _own(s, t, "pickup")
            if len(picks) == 1:
                e = picks[0]
                item = str(get_path(e, "detail.item") or "")
                q = _n(e.get("amount")) or 0
                if item.startswith("ammo."):
                    if same and ammo.get(w0) == item and r0 is not None and r1 is not None:
                        add("A", w0, sl0)
                        if r0 == 0 and r1 > 0:
                            add("A0", w0, sl0)
                        if r0 > 0 and r0 + q > float(maxst.get(item, 1e9)):
                            add("A2", w0, sl0)
                elif item.startswith("weapon."):
                    x = item[len("weapon."):]
                    if sl0 == 0 and sl1 == 0 and w1 == w0 and x != w0 and weapon_picks == 0:
                        add("W2", x, 1)
                    elif sl0 == 0 and sl1 == 1 and w1 == x and mag0 == 0 and r0 == 0 and weapon_picks == 0:
                        add("WAE", x, 1)
                    elif sl0 == sl1 and sl0 in (0, 1) and w1 == x and x != w0 and weapon_picks > 0:
                        add(f"WR{sl0}", x, sl0)
                    weapon_picks += 1
                elif item.startswith("armor."):
                    lv = int(item.split(".")[1])
                    if alvl == 0:
                        add("AR1")
                    elif lv > alvl:
                        add("ARU")
                    elif lv == alvl and ar0 < per * lv - 1e-9:
                        add("ARR")
                    alvl = max(alvl, lv)
                elif item.startswith("helmet."):
                    add("H1" if hlvl == 0 else "H2")
                    hlvl = max(hlvl, int(item.split(".")[1]))
            elif len(picks) > 1:
                for e in picks:     # several pickups in one step: levels kept, no link claimed
                    item = str(get_path(e, "detail.item") or "")
                    if item.startswith("armor."):
                        alvl = max(alvl, int(item.split(".")[1]))
                    elif item.startswith("helmet."):
                        hlvl = max(hlvl, int(item.split(".")[1]))
                    elif item.startswith("weapon."):
                        weapon_picks += 1
            # reloads
            if same and not _rel(s, t - 1) and _rel(s, t):
                k = "RS0" if mag1 == 0 else "RSp"
                last_rs[sl1] = k
                add(k)
            if same and _rel(s, t - 1) and not _rel(s, t) and mag0 is not None and mag1 is not None and mag1 > mag0 and sl1 in last_rs:
                add("RC0" if last_rs[sl1] == "RS0" else "RCp")
            # switches
            if int(s.action(t).get("next_weapon", 0) or 0) == 1 and sl0 != sl1:
                add("SW1" if sl1 == 1 else "SW0")
            # shots
            if _own(s, t, "weapon_fired"):
                if same and mag1 == 0 and r1 == 0:
                    add("E0")
                if sl0 == 1 and not _own_switch_or_pick(s, t):
                    add("F1", w0, 1)
            # damage taken
            ext = _ext_hits(s, t)
            if ext:
                if ar1 < ar0 - 1e-9:
                    add("DTA")
                    if ar1 <= 1e-9:
                        add("AD")
                if hlvl > 0 and any((_n(e.get("amount")) or 0) > 0 for e in ext):
                    add("DTH")
        out.append(L)
    s._ll7_links = out
    return out


def _spec(x) -> dict:
    return {"k": x} if isinstance(x, str) else dict(x)


def _link_ok(l: dict, sp: dict, w) -> bool:
    k = sp["k"]
    if (l["k"] not in k) if isinstance(k, list) else (l["k"] != k):
        return False
    if "slot" in sp and l["slot"] != sp["slot"]:
        return False
    if w is not None and l["w"] != w:
        return False
    return True


def _match_prefix(L: list[dict], specs: list[dict], before_t: int, w) -> list[dict] | None:
    """Greedy earliest match of specs at strictly increasing steps, all below before_t. Returns the matched links."""
    out, cur = [], -1
    for sp in specs:
        hit = next((l for l in L if l["t"] > cur and l["t"] < before_t and _link_ok(l, sp, w)), None)
        if hit is None:
            return None
        out.append(hit)
        cur = hit["t"]
    return out


def _life_start_weapon(s: Stream, t: int):
    for (a, b) in s.lives():
        if a <= t <= b:
            return s.me(a).get("weapon")
    return None


def _final_events(s: Stream, t: int, ev: str) -> list:
    """Own kill or hit events at t on an actor alive at t-1: [(victim id, event)]."""
    out = []
    if ev == "kill":
        for e in _own(s, t, "kill"):
            a = s.actor(t - 1, e.get("target"))
            if a is not None and a.get("alive"):
                out.append((e.get("target"), e))
    else:
        for e in _own(s, t, "damage_dealt"):
            a = s.actor(t - 1, e.get("target"))
            if a is not None and a.get("alive") and (_n(e.get("amount")) or 0) > 0:
                out.append((e.get("target"), e))
    return out


def _own_switch_or_pick(s: Stream, t: int) -> bool:
    return int(s.action(t).get("next_weapon", 0) or 0) == 1 or bool(_own(s, t, "pickup"))


def _final_ok(s: Stream, P: Params, t: int, fin: dict, matched: list[dict], life: tuple[int, int]) -> bool:
    if not _pair(s, t):
        return False
    w = s.me(t - 1).get("weapon")
    sl0 = _slot(s, t - 1)
    # the weapon and slot held at t-1 fired the final shot; a slot change inside step t by the agent's own switch or pickup
    # makes that ambiguous, so it is excluded (a slot change by anything else, such as a cause's own symptom, is not)
    if w is None or _own_switch_or_pick(s, t):
        return False
    if fin.get("w") is not None and w != fin["w"]:
        return False
    if fin.get("slot") is not None and sl0 != fin["slot"]:
        return False
    if fin.get("w_from"):
        lk = next((l for l in matched if l["k"] == fin["w_from"]), None)
        if lk is None or w != lk["w"]:
            return False
        if fin.get("not_start_weapon") and w == _life_start_weapon(s, t):
            return False
    if fin.get("reloaded"):
        lk = next((l for l in reversed(matched) if l["k"] in ("RC0", "RCp")), None)
        if lk is None or lk["w"] != w or lk["slot"] != sl0:
            return False
        if any(_own(s, u, "pickup") and any(str(get_path(e, "detail.item") or "").startswith("weapon.") for e in _own(s, u, "pickup"))
               for u in range(lk["t"] + 1, t + 1)):
            return False
    if fin.get("speed") is not None:
        if int(s.action(t).get("move", 0) or 0) == 0:
            return False
        if _hspeed(s, t - 1) < fin["speed"] or _hspeed(s, t) < fin["speed"]:
            return False
    if fin.get("air"):
        if _vy(s, t - 1) == 0.0 or _vy(s, t) == 0.0:
            return False
    if fin.get("react_link"):
        lk = next((l for l in reversed(matched) if l["k"] == fin["react_link"]["k"]), None)
        if lk is None or s.time(t) - s.time(lk["t"]) > fin["react_link"]["win"]:
            return False
    evs = _final_events(s, t, fin["ev"])
    if fin["ev"] == "kill":
        evs = [(v, e) for (v, e) in evs if get_path(e, "detail.weapon") in (None, w)]
    me = s.pos(t - 1)
    for (v, e) in evs:
        a = s.actor(t - 1, v)
        tp = None if a is None else vec3(a.get("pos"))
        if me is None or tp is None:
            continue
        d = dist(me, tp)
        if fin.get("dmax") is not None and d > fin["dmax"]:
            continue
        if fin.get("dmin") is not None and d < fin["dmin"]:
            continue
        if fin.get("nhits"):
            n, win = fin["nhits"]["n"], fin["nhits"]["win"]
            cnt = 0
            for u in range(life[0] + 1, t + 1):
                if s.time(u) >= s.time(t) - win:
                    # hits counted by distinct steps: a shotgun blast applies each pellet as its own damage event, and one blast
                    # must not count as several hits (label audit 2026-12-07)
                    cnt += 1 if any(x.get("target") == v and (_n(x.get("amount")) or 0) > 0 for x in _own(s, u, "damage_dealt")) else 0
            if cnt < n:
                continue
        if fin.get("nkills"):
            n, win = fin["nkills"]["n"], fin["nkills"]["win"]
            cnt = 0
            for u in range(life[0] + 1, t + 1):
                if s.time(u) >= s.time(t) - win:
                    cnt += len(_own(s, u, "kill"))
            if cnt < n:
                continue
        if fin.get("react_hurt") is not None:
            ok = False
            for u in range(life[0] + 1, t + 1):
                if s.time(t) - s.time(u) <= fin["react_hurt"] and any(x.get("source") == v for x in _ext_hits(s, u)):
                    ok = True
                    break
            if not ok:
                continue
        return True
    return False


def gate_ll7(s: Stream, P: Params, cfg: dict) -> list[int]:
    """LL7: cfg {"links": [link spec, ...], "same_w": bool, "final": {...} or absent}. Without final the gate passes at every
    step where the LAST link occurs after the earlier links (greedy, strictly earlier steps, same life). With final it passes
    at every step of a final event matching the reflex spec after all links, same life."""
    specs = [_spec(x) for x in cfg.get("links", [])]
    fin = cfg.get("final")
    same_w = bool(cfg.get("same_w"))
    out: list[int] = []
    lives = s.lives()
    for li, L in enumerate(links(s, P)):
        life = lives[li]
        if fin is None:
            last = specs[-1]
            for l in L:
                if not _link_ok(l, last, None):
                    continue
                w = l["w"] if same_w else None
                if _match_prefix(L, specs[:-1], l["t"], w) is not None:
                    out.append(l["t"])
        else:
            for t in range(life[0] + 1, life[1] + 1):
                if not _final_events(s, t, fin["ev"]):
                    continue
                w = s.me(t - 1).get("weapon") if same_w else None
                m = _match_prefix(L, specs, t, w)
                if m is None:
                    continue
                if _final_ok(s, P, t, fin, m, life):
                    out.append(t)
    return sorted(set(out))


register_gate("LL7", gate_ll7, replace=True)


# ====================================================================== oracle

def _ctx(s: Stream, P: Params, t: int, ctx: str | None) -> bool:
    if ctx is None:
        return True
    if ctx == "kill":
        return bool(_own(s, t, "kill"))
    if ctx == "hit":
        return any((_n(e.get("amount")) or 0) > 0 for e in _own(s, t, "damage_dealt"))
    if ctx == "shot":
        return bool(_own(s, t, "weapon_fired"))
    if ctx == "dt":
        return bool(_ext_hits(s, t))
    if ctx in ("rs", "rc"):
        m0, m1 = s.me(t - 1), s.me(t)
        same = m0.get("weapon") is not None and m0.get("weapon") == m1.get("weapon") and _slot(s, t - 1) == _slot(s, t)
        if not same:
            return False
        if ctx == "rs":
            return (not _rel(s, t - 1)) and _rel(s, t)
        a, b = _n(m0.get("ammo_mag")), _n(m1.get("ammo_mag"))
        return _rel(s, t - 1) and not _rel(s, t) and a is not None and b is not None and b > a
    if ctx == "sw":
        return int(s.action(t).get("next_weapon", 0) or 0) == 1 and _slot(s, t - 1) != _slot(s, t)
    if ctx.startswith("pk:"):
        pre = ctx[3:]
        return any(str(get_path(e, "detail.item") or "").startswith(pre) for e in _own(s, t, "pickup"))
    raise ValueError(ctx)


def _scope(s: Stream, t: int, scope: str | None) -> bool:
    if scope is None:
        return True
    # the slot and weapon held at t-1, with no own switch or pickup at t (a slot change by a cause's own symptom stays in scope)
    if _own_switch_or_pick(s, t):
        return False
    sl0 = _slot(s, t - 1)
    w = s.me(t - 1).get("weapon")
    if scope == "slot1":
        return sl0 == 1
    if scope == "slot0":
        return sl0 == 0
    if scope == "s0:new":
        return sl0 == 0 and w is not None and w != _life_start_weapon(s, t)
    if scope.startswith("s0:"):
        return sl0 == 0 and w == scope[3:]
    raise ValueError(scope)


def _inactive_reload_windows(s: Stream, P: Params) -> list[tuple[float, float]]:
    """Time windows in which a reload of a weapon that is no longer held may complete (it draws on the shared stack)."""
    c = getattr(s, "_ll7_inact", None)
    if c is not None:
        return c
    out = []
    rs_time: dict[Any, tuple[float, Any]] = {}
    for t in range(1, len(s)):
        if not _pair(s, t):
            rs_time.clear()
            continue
        if not _rel(s, t - 1) and _rel(s, t):
            rs_time[_slot(s, t)] = (s.time(t), s.me(t).get("weapon"))
        if _slot(s, t - 1) != _slot(s, t) and _slot(s, t - 1) in rs_time:
            t0, w = rs_time.pop(_slot(s, t - 1))
            rl = float(P.get(f"weapons.{w}.reload_s") or 3.0)
            out.append((s.time(t) - 0.5, t0 + rl + 0.5))
    s._ll7_inact = out
    return out


def _sym(s: Stream, P: Params, t: int, sym: str) -> dict | None:
    m0, m1 = s.me(t - 1), s.me(t)
    same = m0.get("weapon") is not None and m0.get("weapon") == m1.get("weapon") and _slot(s, t - 1) == _slot(s, t)
    picks = _own(s, t, "pickup")
    nshot = len(_own(s, t, "weapon_fired"))
    hp0, hp1 = _n(m0.get("hp")), _n(m1.get("hp"))
    if sym == "HP_UP":
        return {"hp_before": hp0, "hp_after": hp1} if hp0 is not None and hp1 is not None and hp1 > hp0 + 1e-6 else None
    if sym == "HP_SILENT":
        rep = sum((_n(e.get("amount")) or 0.0) for e in s.events(t, "damage_taken", target=AGENT))
        if hp0 is not None and hp1 is not None and hp0 - hp1 > rep + 1e-6:
            return {"hp_before": hp0, "hp_after": hp1, "reported": rep}
        return None
    if sym in ("HPMAX_UP", "HPMAX_DOWN"):
        a, b = _n(m0.get("hp_max")), _n(m1.get("hp_max"))
        if a is None or b is None:
            return None
        if (sym == "HPMAX_UP" and b > a + 1e-6) or (sym == "HPMAX_DOWN" and b < a - 1e-6):
            return {"hp_max_before": a, "hp_max_after": b}
        return None
    if sym == "AR_UP":
        if any(str(get_path(e, "detail.item") or "").startswith("armor.") for e in picks):
            return None
        a, b = _n(m0.get("armor")), _n(m1.get("armor"))
        return {"armor_before": a, "armor_after": b} if a is not None and b is not None and b > a + 1e-6 else None
    if sym == "AR_ABOVE":
        per = float(P.need("armor.per_level"))
        lv = [int(str(get_path(e, "detail.item")).split(".")[1]) for e in picks if str(get_path(e, "detail.item") or "").startswith("armor.")]
        b = _n(m1.get("armor"))
        if len(lv) == 1 and b is not None and b > per * lv[0] + 1e-6:
            return {"armor_after": b, "level": lv[0]}
        return None
    if sym == "MAG_GAIN":
        if not same or _rel(s, t - 1) or any(str(get_path(e, "detail.item") or "").startswith("weapon.") for e in picks):
            return None
        a, b = _n(m0.get("ammo_mag")), _n(m1.get("ammo_mag"))
        if a is not None and b is not None and b > a - nshot + 1e-9:
            return {"mag_before": a, "mag_after": b, "shots": nshot}
        return None
    if sym == "MAG_OVER":
        w = m1.get("weapon")
        cap = P.get(f"weapons.{w}.mag_size") if w else None
        b = _n(m1.get("ammo_mag"))
        if cap is not None and b is not None and b > float(cap) + 1e-9:
            return {"mag_after": b, "mag_size": cap, "weapon": w}
        return None
    if sym == "MAG_DOWN":
        if not same or _rel(s, t - 1) or any(str(get_path(e, "detail.item") or "").startswith("weapon.") for e in picks):
            return None
        a, b = _n(m0.get("ammo_mag")), _n(m1.get("ammo_mag"))
        if a is not None and b is not None and a - b > nshot + 1e-9:
            return {"mag_before": a, "mag_after": b, "shots": nshot}
        return None
    if sym == "RES_UP":
        if not same or picks:
            return None
        a, b = _n(m0.get("ammo_reserve")), _n(m1.get("ammo_reserve"))
        return {"reserve_before": a, "reserve_after": b} if a is not None and b is not None and b > a + 1e-9 else None
    if sym == "RES_DOWN":
        if not same or picks:
            return None
        now = s.time(t)
        if any(lo <= now <= hi for (lo, hi) in _inactive_reload_windows(s, P)):
            return None
        a, b = _n(m0.get("ammo_reserve")), _n(m1.get("ammo_reserve"))
        ma, mb = _n(m0.get("ammo_mag")), _n(m1.get("ammo_mag"))
        if None in (a, b, ma, mb):
            return None
        loaded = (mb - ma + nshot) if (_rel(s, t - 1) and not _rel(s, t)) else 0.0
        if a - b > max(0.0, loaded) + 1e-9:
            return {"reserve_before": a, "reserve_after": b, "loaded": loaded}
        return None
    if sym in ("KILL_OVER", "KILL_UNCRED"):
        k0, k1 = _n(s.extra(t - 1, "kills")), _n(s.extra(t, "kills"))
        if k0 is None or k1 is None:
            return None
        n = len(_own(s, t, "kill"))
        d = k1 - k0
        if sym == "KILL_OVER" and d > n:
            return {"kills_events": n, "counter_delta": d}
        if sym == "KILL_UNCRED" and n >= 1 and d < n:
            return {"kills_events": n, "counter_delta": d}
        return None
    if sym == "SLOT_JUMP":
        if _slot(s, t - 1) == _slot(s, t) or int(s.action(t).get("next_weapon", 0) or 0) == 1:
            return None
        if any(str(get_path(e, "detail.item") or "").startswith("weapon.") for e in picks):
            return None
        return {"slot_before": _slot(s, t - 1), "slot_after": _slot(s, t)}
    raise ValueError(sym)


def oracle_ll7(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """LL7_SYM: cfg {"sym": symptom, "ctx": step context or null, "scope": slot or weapon scope or null}. Fires at every step t
    (t-1 and t alive, t not a restart) of the context and scope where the symptom holds. Symptoms are read against the
    shipped rules: health never rises (the contract has no healing action), health never falls by more than the damage the
    game reports, max health and the kill counter only change as the game's own rules say, armour only rises by an armour
    pickup and is set to level x 50 by it, the magazine only rises by a reload and only falls by shots, the reserve only
    rises by a pickup and only falls by the rounds a reload loads, and the slot only changes by a switch or a weapon pickup."""
    sym, ctx, scope = cfg["sym"], cfg.get("ctx"), cfg.get("scope")
    out = []
    for t in range(1, len(s)):
        if not _pair(s, t) or not _scope(s, t, scope) or not _ctx(s, P, t, ctx):
            continue
        d = _sym(s, P, t, sym)
        if d is not None:
            out.append(_f(s, t, sym.lower(), ctx=ctx, scope=scope, **d))
    return out


register_oracle("LL7_SYM", oracle_ll7, replace=True)
