"""Inexor bug set rework 2026-12-06 (worker bugs-inexor): gates and oracles added for the rework. Loaded beside
``custom_2026_12`` (the 2026-12-03 module, unchanged), whose oracles IXN_HP, IXN_ARMOR and IXN_COUNTER are reused.

Gates read only the clean contract 1.4 telemetry. Each one is written so that the guarded patch of its cause can test the
SAME quantities in the engine: the patches keep a snapshot of the agent's state at every control step boundary (the moment
the hook writes an observation), so ammunition, positions, step speed, life and step time are the very values this stream
holds. A gate here is therefore never wider than its patch (ruling 11.7, audit of 2026-12-06).

The plan chain used by the P and RP causes is game enforced (inexor source, hook_only tree):
  * fpsstate.hpp:188 to 195, the ffa branch of spawnstate (mode 1 is "ffa", gamemode.hpp:48): a life starts with 40 pistol
    rounds (and respawn() at fpsstate.hpp:116 to 118 first sets every gun to 0).
  * weapon.cpp:957 ``if(d->gunselect) d->ammo[d->gunselect]--;`` is the only decrement, one round per shot, and
    weapon.cpp:946 to 955 refuses a shot at 0.
  * Ammunition rises only by a pickup (fpsstate.hpp pickup(), cartridges for the pistol) or a respawn.
So a pistol act with at most k rounds left needs at least 40 - k earlier pistol shots in the same life: spend rounds, then
act with the lowered magazine (AUDIT-PLAN-CHAINS-2026-12-06.md section 8, first rule).

Pistol is gun index 6 (guns.hpp:91, ``extra.ammo_all[6]``, ``detail.gun`` 6, ``self.weapon`` "pistol").
Standard library only.
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import dist, num, vec3

PISTOL = 6
AMMO_ITEM_OF_GUN = {1: 8, 2: 9, 3: 10, 4: 11, 5: 12, 6: 13}     # gun index -> ammo item type (ents.hpp:41, guns.hpp itemstats)


def _ammo(s, t, gun=PISTOL):
    a = s.extra(t, "ammo_all")
    return a[gun] if isinstance(a, list) and len(a) > gun else None


def _target_dist_start(s, t, target):
    me = s.pos(t - 1)
    a = s.actor(t - 1, target)
    p = None if a is None else vec3(a.get("pos"))
    return None if me is None or p is None else dist(me, p)


def _pistol_step(s, t) -> bool:
    """Alive and holding the pistol at both ends of step t, no respawn inside it."""
    return (s.alive(t - 1) and s.alive(t) and not s.events(t, "respawn")
            and s.me(t - 1).get("weapon") == "pistol" and s.me(t).get("weapon") == "pistol")


def gate_pact(s, P, cfg):
    """A pistol act with a lowered magazine. Passes at step t when the agent, alive and holding the pistol at both ends of
    the step, lands an own pistol hit (``damage_dealt`` with ``detail.gun`` 6) on an actor alive at t-1 while its pistol
    reserve at the START of the step (``extra.ammo_all[6]`` at t-1) is at most ``ammo_le``. ``kill`` True: the hit's
    ``detail.health_after`` is 0 or less (the killing hit). ``min_dist``: the target is at least this far at t-1 (positions
    at the start of the step, as the shared gates measure). The patch reads the same boundary snapshot, the same gun and
    the same health_after at the damage call."""
    k = float(cfg["ammo_le"])
    kill = bool(cfg.get("kill", False))
    dmin = cfg.get("min_dist")
    out = []
    for t in range(1, len(s)):
        if not _pistol_step(s, t):
            continue
        a0 = _ammo(s, t - 1)
        if a0 is None or a0 > k:
            continue
        for e in s.events(t, "damage_dealt", source=AGENT):
            d = e.get("detail") or {}
            if d.get("gun") != PISTOL:
                continue
            tgt = s.actor(t - 1, e.get("target"))
            if tgt is None or tgt.get("alive") is False:
                continue
            if kill and not (isinstance(d.get("health_after"), (int, float)) and d["health_after"] <= 0):
                continue
            if dmin is not None:
                dd = _target_dist_start(s, t, e.get("target"))
                if dd is None or dd < float(dmin):
                    continue
            out.append(t)
            break
    return out


def gate_phit(s, P, cfg):
    """Own PISTOL hits while moving: the shared DMG gate (``min_self_speed`` is the agent's displacement between the two
    observations of the step over their game time difference, ``min_count`` hits whose last ``min_count`` span at most
    ``window_s`` game seconds of step time) restricted to hits whose ``detail.gun`` is 6 on an actor alive at t-1, the
    agent alive and holding the pistol at both ends of the step."""
    v = float(cfg.get("min_self_speed", 0))
    n = int(cfg.get("min_count", 1))
    w = cfg.get("window_s")
    hits = []
    for t in range(1, len(s)):
        if not _pistol_step(s, t):
            continue
        sp = s.speed(t)
        if sp is None or sp < v:
            continue
        for e in s.events(t, "damage_dealt", source=AGENT):
            d = e.get("detail") or {}
            if d.get("gun") != PISTOL:
                continue
            tgt = s.actor(t - 1, e.get("target"))
            if tgt is None or tgt.get("alive") is False:
                continue
            hits.append(t)
    out = []
    for i, t in enumerate(hits):
        lo = i - n + 1
        if lo < 0:
            continue
        if w is not None and s.time(t) - s.time(hits[lo]) > float(w):
            continue
        if not out or out[-1] != t:
            out.append(t)
    return out


def oracle_gunammo(s, P, cfg):
    """Own ammunition of ONE gun (``gun``, the index in ``extra.ammo_all``). ``dir`` up: it must not rise without a pickup
    of that gun's own ammunition item (guns 1 to 6) or at all (other guns). ``dir`` down: it must not fall on a step with
    no own ``weapon_fired`` of that gun. Steps with a death or respawn are not judged (the game's own reset)."""
    g = int(cfg["gun"])
    names = list(cfg["names"])
    up = cfg.get("dir", "up") == "up"
    item = AMMO_ITEM_OF_GUN.get(g)
    out = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t) and not s.events(t, "respawn")):
            continue
        a, b = _ammo(s, t - 1, g), _ammo(s, t, g)
        if a is None or b is None:
            continue
        if up and b > a:
            pk = {int((e.get("detail") or {}).get("item_type", -1)) for e in s.events(t, "pickup", source=AGENT)}
            if item is not None and item in pk:
                continue
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="gun_ammo_up_without_pickup",
                              detail={"gun": g, "before": a, "after": b}))
        if not up and b < a:
            fired = any((e.get("detail") or {}).get("weapon") == names[g] for e in s.events(t, "weapon_fired", source=AGENT))
            if not fired:
                out.append(Firing(step=t, time=s.time(t), body=AGENT, check="gun_ammo_down_without_shot",
                                  detail={"gun": g, "before": a, "after": b}))
    return out


def oracle_mono(s, P, cfg):
    """An own statistic that the game only ever raises must not fall while the agent lives: ``counter`` totalshots
    (``extra.totalshots``, raised by a shot at weapon.cpp:998) or totaldamage (``extra.totaldamage``, raised by an own hit at
    weapon.cpp:440). Both are set only at map start (fps.cpp:673) or by the server's resume message (client.cpp:1357), so steps
    with a death or respawn are not judged."""
    key = str(cfg["counter"])
    out = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t) and not s.events(t, "respawn")):
            continue
        a, b = num(s.extra(t - 1, key)), num(s.extra(t, key))
        if a is None or b is None:
            continue
        if b < a:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check=f"{key}_fell", detail={"before": a, "after": b}))
    return out


def oracle_fistbit(s, P, cfg):
    """The fist's ammunition count (``extra.ammo_all[0]``) is set to 1 by respawn() (fpsstate.hpp:118) and nothing in play changes
    it within a life: no shot lowers gun 0 (weapon.cpp:957 skips gunselect 0) and no pickup raises it (fpsstate.hpp:103, items 8 to
    13 feed guns 1 to 6). Several causes share this channel, each adding its own power of two at most once per step, so a cause is
    told apart by its own ``bit`` of the per step rise. Fires on a live step with no respawn whose rise is positive and has the bit.
    Steps with a death or respawn are not judged (the game's own reset)."""
    bit = int(cfg["bit"])
    out = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t) and not s.events(t, "respawn")):
            continue
        a, b = _ammo(s, t - 1, 0), _ammo(s, t, 0)
        if a is None or b is None:
            continue
        d = int(b) - int(a)
        if d > 0 and d & bit:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="fist_ammo_bit",
                              detail={"bit": bit, "before": a, "after": b}))
    return out


register_oracle("IXN6_FISTBIT", oracle_fistbit)
register_gate("IXN6_PACT", gate_pact)
register_oracle("IXN6_MONO", oracle_mono)
register_gate("IXN6_PHIT", gate_phit)
register_oracle("IXN6_GUNAMMO", oracle_gunammo)
