"""Red Eclipse gates for the "more bugs" round (task MORE-BUGS-2026-12-07, label rule of 2026-12-07). Written from the game source
(hook only tree, src/game) and the CORE DEV streams (dev iterations it0 and it1) only, before any fresh block of this round ran.
Authoritative stream state only (the agent's own events, its own self block and extra fields).

Gates (all return the steps at which they pass):
* ``RE_KILX`` agent kills (event ``kill``, source self) with optional filters: ``weapons``, ``head`` (kill flags bit HIT_HEAD,
  weapons.h 98, flags&1), ``max_dist``/``min_dist`` (metres, start of step), ``min_self_speed`` (m/s, the generic 3D step displacement speed; the new gates use ``min_hspeed`` instead), ``min_abs_vz``
  (|vertical velocity| m/s at the kill step and the step before, both with the same sign, so no landing lies between them),
  ``react_s`` (a damage_taken event on the agent from a hostile in the same life at an EARLIER step, at most this many seconds
  before the kill step; the kill step itself is excluded so the damage is always processed by the server before the kill),
  ``min_count``/``window_s``/``same_life`` (the shared count rule over qualifying kills).
  ``min_hspeed``: the agent's own HORIZONTAL velocity (self vel x and y, m/s, the game's vel plus falling) is at least this at the
  step before and at the kill step (label audit 2026-12-07 P0: the generic min_self_speed is 3D displacement over the step and
  passes on a standing jump, while the patches read a horizontal speed). Kills and hits also require the event's own weapon
  (detail.weapon) to be in ``weapons`` as well as the weapon held at the start of the step.
* ``RE_HITX`` agent hits (event ``damage_dealt``, source self, live target), the same filters (no head, the hit event has no flags).
  ``same_attacker`` with ``react_s``: the hit's target is the actor that damaged the agent inside the window.
* ``RE_SWITCH`` the agent's weapon becomes cfg ``weapon`` from another weapon while alive on both steps (a switch, never a spawn).
  ``no_pickup``: not when the agent has a pickup event at the step or the step before (a pickup selects the weapon through
  useitem, game.h 874, which never passes through the server's switchevent).
* ``RE_PTSX`` (oracle): the agent's points change d at step t read wrap tolerant, V = (d + 32) mod 2**32. Clean play moves points
  by -3 to +5 per step on DEV and the shipped kill bonuses (vars.h 605-622) add at most about 11 per kill, so a clean change of
  -32 to +31 stays in the low 6 bits of V. Fires with body self when the field of
  ``width`` bits starting at bit ``shift`` of V is not zero. Fields of width 2 hold up to three acts of one cause at one step.
* ``RE_FIREW`` an own ``weapon_fired`` event naming one of ``weapons``.
* ``RE_PICKK`` an own pickup of a map item whose kind is in ``kinds`` (the item list of the step before or the step).
* ``RE_REGEN`` the agent's hp rises between two alive steps of one life with no own pickup and no respawn (the only source of a hp
  rise in this mode and map is regeneration, server.cpp 5246 to 5267), with ``max_hp_before`` (hp at the step before).
* ``RE_PRELOAD`` a reload start (extra.reload_active rising) with one of ``weapons`` in hand at r-1 and r and a magazine of at least
  ``min_mag`` at r-1 (a partial reload; a full magazine cannot be reloaded, game.h 867).
* ``RE_TRELOAD`` a tight emptied reload of one of ``weapons`` (as RE_AMMT, but no reserve requirement for the pistol, whose store is
  infinite, weapons.h 196 ammostore -1), with ``nth`` (the n-th such reload of the life, default 1, passes for n and later).
* ``RE_DRY`` the agent's own fire takes the smg magazine from above 0 to 0 while its reserve is 0 at the step before and the step.
"""
from __future__ import annotations
from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _count_passes, _fired, _passes_filters, _reload_starts, _target_dist
from ufa.bugs.stream import num

_BASE = ("weapons", "max_dist", "min_dist", "min_self_speed")
_CLIP = {"smg": 30, "pistol": 10, "rifle": 6, "grenade": 2}


def _base_cfg(cfg):
    return {k: cfg[k] for k in _BASE if k in cfg}


def _vz(s, t):
    v = s.me(t).get("vel")
    try:
        return abs(float(v[2]))
    except Exception:                                   # noqa: BLE001
        return None


def _vzs(s, t):
    v = s.me(t).get("vel")
    try:
        return float(v[2]) > 0
    except Exception:                                   # noqa: BLE001
        return None


def _hspeed(s, t):
    v = s.me(t).get("vel")
    try:
        return (float(v[0]) ** 2 + float(v[1]) ** 2) ** 0.5
    except Exception:                                   # noqa: BLE001
        return None


def _hspeed_ok(s, t, cfg):
    lim = cfg.get("min_hspeed")
    if lim is None:
        return True
    a, b = _hspeed(s, t - 1), _hspeed(s, t)
    return a is not None and b is not None and min(a, b) >= float(lim)


def _weap_ok(e, cfg):
    ws = cfg.get("weapons")
    return ws is None or str((e.get("detail") or {}).get("weapon")) in {str(w) for w in ws}


def _react_ok(s, t, cfg, target=None):
    w = cfg.get("react_s")
    if w is None:
        return True
    lt = s.life_id(t)
    for u in range(t - 1, -1, -1):
        if s.time(t) - s.time(u) > float(w):
            break
        if s.life_id(u) != lt:
            break
        for e in s.events(u, "damage_taken", target=AGENT):
            if e.get("source") in (None, AGENT, "self"):
                continue
            if cfg.get("same_attacker") and target is not None and e.get("source") != target:
                continue
            return True
    return False


def _kill_events(s, cfg):
    hits = []
    for t in range(1, len(s)):
        for e in s.events(t, "kill", source=AGENT):
            d = e.get("detail") or {}
            if d.get("self") or d.get("friendly"):
                continue
            if cfg.get("head") is not None:
                fl = d.get("flags")
                if not isinstance(fl, int) or bool(fl & 1) != bool(cfg["head"]):
                    continue
            if not _passes_filters(s, t, e, _base_cfg(cfg)) or not _weap_ok(e, cfg) or not _hspeed_ok(s, t, cfg):
                continue
            if cfg.get("min_abs_vz") is not None:
                a, b = _vz(s, t - 1), _vz(s, t)
                sa, sb = _vzs(s, t - 1), _vzs(s, t)
                if a is None or b is None or min(a, b) < float(cfg["min_abs_vz"]) or sa is None or sb is None or sa != sb:
                    continue
            if not _react_ok(s, t, cfg, e.get("target")):
                continue
            hits.append(t)
            break
    return hits


def gate_kilx(s, P, cfg):
    return _count_passes(s, _kill_events(s, cfg), cfg)


def gate_hitx(s, P, cfg):
    hits = []
    for t in range(1, len(s)):
        for e in s.events(t, "damage_dealt", source=AGENT):
            tg = e.get("target")
            if tg is not None:
                a = s.actor(t - 1, tg)
                if a is not None and a.get("alive") is False:
                    continue
            d = e.get("detail") or {}
            if d.get("self") or d.get("friendly"):
                continue
            if not _passes_filters(s, t, e, _base_cfg(cfg)) or not _weap_ok(e, cfg) or not _hspeed_ok(s, t, cfg):
                continue
            if not _react_ok(s, t, cfg, tg):
                continue
            hits.append(t)
            break
    return _count_passes(s, hits, cfg)


def gate_switch(s, P, cfg):
    w = str(cfg["weapon"])
    out = [t for t in range(1, len(s)) if s.alive(t - 1) and s.alive(t) and s.life_id(t - 1) == s.life_id(t)
           and str(s.me(t).get("weapon")) == w and str(s.me(t - 1).get("weapon")) != w]
    if cfg.get("no_pickup"):
        out = [t for t in out if not s.events(t, "pickup", source=AGENT) and not s.events(t - 1, "pickup", source=AGENT)]
    return out


def gate_firew(s, P, cfg):
    ws = {str(x) for x in cfg["weapons"]}
    out = []
    for t in range(1, len(s)):
        if any(str((e.get("detail") or {}).get("weapon")) in ws for e in s.events(t, "weapon_fired", source=AGENT)):
            out.append(t)
    return out


def _item_kind(s, t, iid):
    for u in (t - 1, t):
        rows = s.extra(u, "items") if 0 <= u < len(s) else None
        for r in rows or []:
            if isinstance(r, dict) and r.get("id") == iid:
                return str(r.get("kind"))
    return None


def gate_pickk(s, P, cfg):
    ks = {str(x) for x in cfg["kinds"]}
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "pickup", source=AGENT):
            iid = e.get("target")
            if iid is None:
                iid = (e.get("detail") or {}).get("ent")
            if _item_kind(s, t, iid) in ks:
                out.append(t)
                break
    return out


def gate_regen(s, P, cfg):
    lim = cfg.get("max_hp_before")
    out = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)) or s.life_id(t - 1) != s.life_id(t):
            continue
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is None or h1 is None or h1 <= h0:
            continue
        if s.events(t, "pickup", source=AGENT) or s.events(t, "respawn", target=AGENT):
            continue
        if lim is not None and h0 > float(lim):
            continue
        out.append(t)
    return out


def gate_preload(s, P, cfg):
    ws = {str(x) for x in cfg["weapons"]}
    mn = int(cfg.get("min_mag", 1))
    out = []
    for r in _reload_starts(s):
        a, b = s.me(r - 1), s.me(r)
        if str(a.get("weapon")) not in ws or str(b.get("weapon")) not in ws:
            continue
        m = a.get("ammo_mag")
        if not isinstance(m, int) or m < mn or m >= _CLIP.get(str(a.get("weapon")), 10 ** 6):
            continue
        out.append(r)
    return out


def _empties(s, ws):
    out = []
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1).get("ammo_mag"), s.me(t).get("ammo_mag")
        w0, w1 = s.me(t - 1).get("weapon"), s.me(t).get("weapon")
        if isinstance(m0, int) and isinstance(m1, int) and m0 > 0 and m1 == 0 and _fired(s, t) > 0 and w0 == w1 and str(w1) in ws:
            out.append((t, str(w1)))
    return out


def tight_reloads_any(s, ws):
    empt = _empties(s, ws)
    out = []
    for r in _reload_starts(s):
        a, b = s.me(r - 1), s.me(r)
        w = str(a.get("weapon"))
        if w not in ws or str(b.get("weapon")) != w or a.get("ammo_mag") != 0:
            continue
        if w != "pistol":
            res = a.get("ammo_reserve")
            if res is None or res <= 0:
                continue
        if not any(e <= r and ew == w and s.life_id(e) is not None and s.life_id(e) == s.life_id(r) for e, ew in empt):
            continue
        out.append(r)
    return out


def gate_treload(s, P, cfg):
    ws = {str(x) for x in cfg["weapons"]}
    n = int(cfg.get("nth", 1))
    er = tight_reloads_any(s, ws)
    out = []
    for i, r in enumerate(er):
        if len([x for x in er[:i] if s.life_id(x) == s.life_id(r)]) >= n - 1:
            out.append(r)
    return out


def gate_dry(s, P, cfg):
    out = []
    for t in range(1, len(s)):
        a, b = s.me(t - 1), s.me(t)
        if str(a.get("weapon")) != "smg" or str(b.get("weapon")) != "smg":
            continue
        m0, m1 = a.get("ammo_mag"), b.get("ammo_mag")
        if isinstance(m0, int) and isinstance(m1, int) and m0 > 0 and m1 == 0 and _fired(s, t) > 0 \
                and a.get("ammo_reserve") == 0 and b.get("ammo_reserve") == 0:
            out.append(t)
    return out


for _n, _f in (("RE_KILX", gate_kilx), ("RE_HITX", gate_hitx), ("RE_SWITCH", gate_switch), ("RE_FIREW", gate_firew),
               ("RE_PICKK", gate_pickk), ("RE_REGEN", gate_regen), ("RE_PRELOAD", gate_preload), ("RE_TRELOAD", gate_treload),
               ("RE_DRY", gate_dry)):
    register_gate(_n, _f, replace=True)


def oracle_ptsx(s, P, cfg):
    sh, wd = int(cfg["shift"]), int(cfg.get("width", 1))
    out = []
    for t in range(1, len(s)):
        p0, p1 = num((s.extra(t - 1, "score") or {}).get("self")), num((s.extra(t, "score") or {}).get("self"))
        if p0 is None or p1 is None:
            continue
        v = (int(round(p1 - p0)) + 32) % (1 << 32)
        f = (v >> sh) & ((1 << wd) - 1)
        if f:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="points_field",
                              detail={"before": p0, "after": p1, "shift": sh, "width": wd, "field": f}))
    return out


register_oracle("RE_PTSX", oracle_ptsx, replace=True)
