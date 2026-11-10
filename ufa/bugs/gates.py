"""Shared gate predicates, one per archetype (INJECTION-PLAN.md 1.2 and 1.4).

A gate (Stage 3 PROTOCOL 1.1, 1.4) is a predicate over the authoritative telemetry
stream that must have been true FOR THE AGENT'S OWN BODY before the injected cause can
produce its symptom. It is evaluated from the stream alone: no engine call, no
detector state, no armed list. Every gate function has the signature

    gate(s: Stream, P: Params, cfg: dict) -> list[int]

and returns the sorted control steps at which the agent satisfied the predicate (a
"gate pass"). The first pass is ``min``; the list is empty when the gate never opened.

A gate is named in an armed-set spec as a dict ``{"type": <name>, ...cfg}``. ``type`` is
an archetype code (DMG, KIL, FIR, AMM, WSW, PKR, LAT, STK, OBJ, SPW, COL, HAZ), one of
the combinators ``none``, ``alive``, ``chain``, ``any``, or a name registered with
``register_gate`` by a per-game plugin module (custom AI or other catalogue causes).

Placement filters (the means of putting an R gate where the coach's rule ladder does
not go, Addendum M) are cfg keys accepted by every event-based gate:

    weapons      list of weapon ids (as in ``self.weapon``) held at the start of the step
    min_dist, max_dist   distance from the agent to the event's target actor (obs units)
    min_self_speed       the agent's own speed at the step (obs units per game second)
    crouched     True or False: the agent's crouch state must match
    head         True or False: the event's ``detail.head`` flag (the game's own
                 headshot flag, as the adapter reports it) must match. An event with no
                 such flag, or a gate with no event, fails. Added 2026-11-07 (ruling D4,
                 Sandstorm R3), absent from every earlier spec, so no earlier gate changes
    min_target_hspeed  the event's ``detail.target_hspeed`` (the victim's horizontal speed
                 at the call, as the adapter's hook records it) strictly above this
    max_contact_s      the event's ``detail.contact_s`` (game seconds since the target
                 entered the agent's line of sight, as the hook records it) at or below this
    min_att_dist       the event's ``detail.att_dist`` (attacker to victim distance at the
                 kill call, as the hook records it) at or above this. These three read ONE
                 value the hook records at the very call the guarded patch reads, and fail
                 when the event lacks it. Added 2026-11-07 (rulings E4 and E5, Sandstorm R1,
                 R2 and R4), absent from every earlier spec, so no earlier gate changes
    min_count    qualifying events needed (default 1), counted ...
    window_s     ... within this many game seconds (sliding), and/or
    same_life    ... within one life of the agent (default False)
    window_on    "step" (default, the step's game time) or "event": ``window_s`` is measured
                 on each event's own ``detail.gtime`` (the game time of the call), the clock
                 a guard inside the call uses. An event without it does not qualify. Added
                 2026-11-07 (ruling E5, Sandstorm R1)

Standard library only.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from .params import Params
from .stream import AGENT, Stream, dist, get_path, num, vec3

GateFn = Callable[[Stream, Params, dict], list]

GATES: dict[str, GateFn] = {}


def register_gate(name: str, fn: GateFn, *, replace: bool = False) -> GateFn:
    """Register a per-game custom gate under ``name`` (used as ``{"type": name}``)."""
    if name in GATES and not replace and GATES[name] is not fn:
        raise ValueError(f"gate {name!r} already registered")
    GATES[name] = fn
    return fn


def _gate(name: str) -> Callable[[GateFn], GateFn]:
    def deco(fn: GateFn) -> GateFn:
        GATES[name] = fn
        return fn
    return deco


def evaluate_gate(spec: Mapping[str, Any], s: Stream, P: Params) -> list[int]:
    """Evaluate a gate spec on one episode; returns sorted pass steps."""
    if not isinstance(spec, Mapping) or "type" not in spec:
        raise ValueError(f"gate spec must be a dict with a 'type': {spec!r}")
    name = spec["type"]
    fn = GATES.get(name)
    if fn is None:
        raise KeyError(f"unknown gate type {name!r} (registered: {sorted(GATES)})")
    cfg = {k: v for k, v in spec.items() if k != "type"}
    return sorted(set(int(t) for t in fn(s, P, cfg)))


def first_pass(spec: Mapping[str, Any], s: Stream, P: Params) -> int | None:
    passes = evaluate_gate(spec, s, P)
    return passes[0] if passes else None


# ================================================================== filters

def _target_dist(s: Stream, t: int, target: Any) -> float | None:
    """Agent-to-target distance at the start of step t (target may have died at t)."""
    me = s.pos(max(0, t - 1))
    a = s.actor(max(0, t - 1), target) or s.actor(t, target)
    p = None if a is None else vec3(a.get("pos"))
    return None if me is None or p is None else dist(me, p)


_DETAIL_KEY = {"min_target_hspeed": "target_hspeed", "max_contact_s": "contact_s", "min_att_dist": "att_dist"}


def _detail_num(e: Mapping[str, Any] | None, key: str) -> float | None:
    """A finite number from an event's ``detail``, else None (booleans are not numbers)."""
    d = None if e is None else e.get("detail")
    if not isinstance(d, Mapping):
        return None
    v = d.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if v == v and v not in (float("inf"), float("-inf")) else None


def _passes_filters(s: Stream, t: int, e: Mapping[str, Any] | None, cfg: Mapping[str, Any]) -> bool:
    ws = cfg.get("weapons")
    if ws is not None and str(s.weapon_at_start(t)) not in {str(w) for w in ws}:
        return False
    if cfg.get("crouched") is not None and bool(s.me(t).get("crouched")) != bool(cfg["crouched"]):
        return False
    if cfg.get("head") is not None:
        d = None if e is None else e.get("detail")
        if not isinstance(d, Mapping) or not isinstance(d.get("head"), bool) or d["head"] != bool(cfg["head"]):
            return False
    for key, op in (("min_target_hspeed", "gt"), ("max_contact_s", "le"), ("min_att_dist", "ge")):
        if cfg.get(key) is not None:
            x = _detail_num(e, _DETAIL_KEY[key])
            lim = float(cfg[key])
            if x is None or not (x > lim if op == "gt" else x <= lim if op == "le" else x >= lim):
                return False
    if cfg.get("min_self_speed") is not None:
        v = s.speed(t)
        if v is None or v < float(cfg["min_self_speed"]):
            return False
    if cfg.get("min_dist") is not None or cfg.get("max_dist") is not None:
        d = None if e is None else _target_dist(s, t, e.get("target"))
        if d is None:
            return False
        if cfg.get("min_dist") is not None and d < float(cfg["min_dist"]):
            return False
        if cfg.get("max_dist") is not None and d > float(cfg["max_dist"]):
            return False
    return True


def _count_passes(s: Stream, hits: list[int], cfg: Mapping[str, Any],
                  times: list[float] | None = None) -> list[int]:
    """Given steps with one qualifying event each (repeats allowed), return the steps at
    which ``min_count`` qualifying events have occurred within ``window_s`` and/or one
    life (``same_life``). ``times`` (one per hit), when given, are the clock for
    ``window_s`` instead of the steps' game time (``window_on`` "event")."""
    k = int(cfg.get("min_count", 1))
    win = cfg.get("window_s")
    same_life = bool(cfg.get("same_life", False))
    out = []
    for n, t in enumerate(hits):
        lo = n - k + 1
        if lo < 0:
            continue
        t0 = hits[lo]
        if win is not None:
            span = (times[n] - times[lo]) if times is not None else (s.time(t) - s.time(t0))
            if span > float(win):
                continue
        if same_life and (s.life_id(t0) is None or s.life_id(t0) != s.life_id(t)):
            continue
        out.append(t)
    return out


def _agent_event_steps(s: Stream, types: Any, cfg: Mapping[str, Any], *,
                       need_live_target: bool = False) -> list[int]:
    on = cfg.get("window_on", "step")
    if on not in ("step", "event"):
        raise ValueError(f"window_on must be 'step' or 'event', not {on!r}")
    hits: list[int] = []
    times: list[float] = []
    for t in range(1, len(s)):
        for e in s.events(t, types, source=AGENT):
            if need_live_target and e.get("target") is not None:
                a = s.actor(t - 1, e.get("target"))
                if a is not None and a.get("alive") is False:
                    continue
            if not _passes_filters(s, t, e, cfg):
                continue
            if on == "event":
                gt = _detail_num(e, "gtime")
                if gt is None:
                    continue
                times.append(gt)
            hits.append(t)
    return _count_passes(s, hits, cfg, times if on == "event" else None)


# ================================================================== combinators

@_gate("none")
def gate_none(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Empty gate (class A): satisfied at the reset observation."""
    return [0] if len(s) else []


@_gate("alive")
def gate_alive(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Any mover: every step at which the agent is alive (class A)."""
    return [t for t in range(len(s)) if s.alive(t)]


@_gate("chain")
def gate_chain(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Ordered chain of sub-gates (a P chain, or an RP chain whose last link is R).

    cfg: ``links`` (list of gate specs, at least 2), ``same_life`` (all links in one
    life, default False), ``within_s`` (first to last link within this many game
    seconds, default no limit), ``strict`` (each link strictly after the previous one,
    default False: the same step is allowed). Passes at each step where the LAST link
    passes after the earlier links passed in order.
    """
    links = cfg.get("links") or []
    if len(links) < 2:
        raise ValueError("chain needs at least 2 links")
    lists = [evaluate_gate(l, s, P) for l in links]
    strict = bool(cfg.get("strict", False))
    same_life = bool(cfg.get("same_life", False))
    within = cfg.get("within_s")
    out = []
    for t_last in lists[-1]:
        cur = t_last
        ok = True
        chosen = [t_last]
        for lst in reversed(lists[:-1]):
            cands = [x for x in lst if (x < cur if strict else x <= cur)]
            if not cands:
                ok = False
                break
            cur = max(cands)                # the latest earlier pass keeps the chain tight
            chosen.append(cur)
        if not ok:
            continue
        first = chosen[-1]
        if same_life and (s.life_id(first) is None or s.life_id(first) != s.life_id(t_last)):
            continue
        if within is not None and s.time(t_last) - s.time(first) > float(within):
            continue
        out.append(t_last)
    return out


@_gate("any")
def gate_any(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Union of sub-gates: cfg ``gates`` is a list of gate specs."""
    out: set[int] = set()
    for g in cfg.get("gates") or []:
        out.update(evaluate_gate(g, s, P))
    return sorted(out)


def chain_parts(spec: Mapping[str, Any]) -> tuple[dict | None, dict | None]:
    """For an RP gate written as a chain: (P prefix as a gate spec, R link as a gate
    spec), each measurable standalone (Addendum M). A two-link chain's prefix is the
    first link itself."""
    if not isinstance(spec, Mapping) or spec.get("type") != "chain":
        return None, None
    links = list(spec.get("links") or [])
    if len(links) < 2:
        return None, None
    r_link = dict(links[-1])
    prefix_links = links[:-1]
    if len(prefix_links) == 1:
        prefix = dict(prefix_links[0])
    else:
        prefix = {k: v for k, v in spec.items() if k != "links"}
        prefix["links"] = prefix_links
    return prefix, r_link


# ================================================================== archetype gates

@_gate("DMG")
def gate_dmg(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a hit on a live enemy (event ``damage_dealt`` by the agent, or
    cfg ``event`` "hit"), passing the placement filters."""
    return _agent_event_steps(s, cfg.get("event", "damage_dealt"), cfg, need_live_target=True)


@_gate("KIL")
def gate_kil(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands the killing blow (event ``kill`` by the agent), with filters."""
    return _agent_event_steps(s, "kill", cfg)


@_gate("FIR")
def gate_fir(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent holds fire for at least ``k`` consecutive steps (cfg, required) while
    alive, with ammunition in the magazine (unless the game has no magazine, or cfg
    ``require_ammo`` is False) and, when ``require_target`` (default True), a hostile
    actor in line of sight on each of those steps. Weapon and speed filters apply to
    every step of the run."""
    k = int(cfg["k"])
    need_ammo = bool(cfg.get("require_ammo", True))
    need_tgt = bool(cfg.get("require_target", True))
    run = 0
    out = []
    for t in range(1, len(s)):
        ok = int(s.action(t).get("fire", 0)) == 1 and s.alive(t - 1)
        if ok and need_ammo:
            mag = s.me(t - 1).get("ammo_mag")
            ok = mag is None or mag > 0
        if ok and need_tgt:
            ok = s.hostile_in_los(t - 1)
        if ok:
            ok = _passes_filters(s, t, None, {k2: v for k2, v in cfg.items()
                                              if k2 in ("weapons", "crouched", "min_self_speed")})
        run = run + 1 if ok else 0
        if run >= k:
            out.append(t)
    return out


def _reload_starts(s: Stream) -> list[int]:
    """Steps at which a reload of the agent's weapon starts: ``extra.reload_active``
    rising when the adapter sends it, else a reload press with room in the magazine."""
    out = []
    has_key = any("reload_active" in (s.obs(t).get("extra") or {}) for t in range(len(s)))
    for t in range(1, len(s)):
        if has_key:
            if s.extra(t, "reload_active") is True and s.extra(t - 1, "reload_active") is not True:
                out.append(t)
        elif int(s.action(t).get("reload", 0)) == 1:
            out.append(t)
    return out


def _fired(s: Stream, t: int) -> int:
    n = 0
    for e in s.events(t, "weapon_fired", source=AGENT):
        a = num(e.get("amount"))
        n += int(a) if a is not None and a >= 1 else 1
    return n


@_gate("AMM")
def gate_amm(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent empties a magazine by its own fire (``ammo_mag`` goes from above 0 to 0
    on a step with its own ``weapon_fired``, weapon unchanged), then a reload starts in
    the same life with reserve left (``ammo_reserve`` > 0; unknown reserve passes only
    with cfg ``allow_unknown_reserve``). cfg ``within_s`` bounds the gap. cfg
    ``after_pickup`` (list of item kinds, or True for any) makes it a P variant: a
    pickup by the agent must come first in the same life."""
    empt: list[int] = []
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1).get("ammo_mag"), s.me(t).get("ammo_mag")
        if (isinstance(m0, int) and isinstance(m1, int) and m0 > 0 and m1 == 0
                and _fired(s, t) > 0 and s.me(t - 1).get("weapon") == s.me(t).get("weapon")):
            if _passes_filters(s, t, None, {k: v for k, v in cfg.items() if k == "weapons"}):
                empt.append(t)
    if not empt:
        return []
    picks = None
    if cfg.get("after_pickup"):
        kinds = cfg["after_pickup"]
        picks = [t for t in range(1, len(s)) for e in s.events(t, "pickup", source=AGENT)
                 if kinds is True or _kind(e) in {str(k) for k in kinds}]
    win = cfg.get("within_s")
    out = []
    for r in _reload_starts(s):
        res = s.me(r - 1).get("ammo_reserve")
        if res is None and not cfg.get("allow_unknown_reserve"):
            continue
        if res is not None and res <= 0:
            continue
        prior = [e for e in empt if e <= r and s.life_id(e) is not None and s.life_id(e) == s.life_id(r)]
        if not prior:
            continue
        e0 = max(prior)
        if win is not None and s.time(r) - s.time(e0) > float(win):
            continue
        if picks is not None and not any(p <= e0 and s.life_id(p) == s.life_id(e0) for p in picks):
            continue
        out.append(r)
    return out


@_gate("WSW")
def gate_wsw(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent presses next_weapon, its ``self.weapon`` changes within ``switch_s``
    (default 2.0 game s), and it then fires (own ``weapon_fired``) within ``window_s``
    (default 2.0 game s) of the change."""
    sw = float(cfg.get("switch_s", 2.0))
    wi = float(cfg.get("window_s", 2.0))
    presses = [t for t in range(1, len(s)) if int(s.action(t).get("next_weapon", 0)) == 1]
    changes = [t for t in range(1, len(s)) if s.me(t).get("weapon") != s.me(t - 1).get("weapon")
               and s.me(t).get("weapon") is not None and s.alive(t)]
    out = []
    for c in changes:
        if not any(p <= c and s.time(c) - s.time(p) <= sw for p in presses):
            continue
        for t in range(c, len(s)):
            if s.time(t) - s.time(c) > wi:
                break
            if _fired(s, t) > 0:
                out.append(t)
                break
    return out


def _kind(e: Mapping[str, Any]) -> str | None:
    d = e.get("detail")
    if isinstance(d, Mapping):
        for k in ("kind", "item", "class", "type"):
            if d.get(k) is not None:
                return str(d[k])
    elif isinstance(d, str):
        return d
    return None


def _item_id(e: Mapping[str, Any]) -> Any:
    d = e.get("detail")
    if isinstance(d, Mapping):
        for k in ("item_id", "id"):
            if d.get(k) is not None:
                return d[k]
    return e.get("target")


def item_takes(s: Stream) -> list[dict[str, Any]]:
    """Every take of an ``extra.items`` entity. A take is either an availability flip
    (True at the step before, False now) or a ``pickup`` event naming the item id (its
    ``target``, or ``detail.item_id``/``detail.id``), which also catches an item that
    respawned and was taken again inside one control step. One take per item per step.
    Returns dicts with step, id, kind, pos, respawn_s (the row's value) and taker (the
    ``source`` of the pickup event naming the item, else None)."""
    out = []
    prev: dict[Any, dict] = {}
    for t in range(len(s)):
        rows = s.extra(t, "items")
        if not isinstance(rows, list):
            continue
        cur = {r.get("id"): r for r in rows if isinstance(r, dict)}
        named: dict[Any, Any] = {}
        for e in s.events(t, "pickup"):
            iid = _item_id(e)
            if iid in cur and iid not in named:
                named[iid] = e.get("source")
        for iid, r in cur.items():
            p = prev.get(iid)
            flip = p is not None and p.get("available") is True and r.get("available") is False
            if flip or iid in named:
                out.append({"step": t, "id": iid, "kind": r.get("kind"), "pos": vec3(r.get("pos")),
                            "respawn_s": num(r.get("respawn_s")), "taker": named.get(iid)})
        prev = cur
    return out


def respawn_interval(P: Params, take: Mapping[str, Any]) -> float | None:
    """The game's RULE for the item's respawn interval: params ``items.<kind>.respawn_s``
    (read from the shipped data) first, the observed row's ``respawn_s`` only when the
    params give none. The rule comes first because a defect or a sabotage may change
    the live entity's own field, and the oracle must compare against the shipped rule."""
    v = P.item(take.get("kind")).get("respawn_s")
    if v is not None:
        return float(v)
    if take.get("respawn_s") is not None:
        return float(take["respawn_s"])
    return None


@_gate("PKR")
def gate_pkr(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent takes item i (an ``extra.items`` take whose pickup event names the
    agent), stays alive until the item's respawn interval has elapsed (params
    ``items.<kind>.respawn_s``, else the row's ``respawn_s``), and is then within
    ``reach`` (cfg, required, obs units) of the item. cfg ``kinds`` filters items."""
    reach = float(cfg["reach"])
    kinds = cfg.get("kinds")
    out = []
    for tk in item_takes(s):
        if tk["taker"] != AGENT or tk["pos"] is None:
            continue
        if kinds is not None and str(tk["kind"]) not in {str(k) for k in kinds}:
            continue
        iv = respawn_interval(P, tk)
        if iv is None:
            continue
        t0, life = tk["step"], s.life_id(tk["step"])
        for t in range(t0, len(s)):
            if s.life_id(t) != life:
                break
            if s.time(t) - s.time(t0) < iv:
                continue
            me = s.pos(t)
            if me is not None and dist(me, tk["pos"]) <= reach:
                out.append(t)
                break
    return out


@_gate("LAT")
def gate_lat(s: Stream, P: Params, cfg: dict) -> list[int]:
    """A latch after a chain. cfg ``mode``:

    ``armor_absorb`` (default): the agent gains armour (``self.armor`` rises) and later,
        in the same life, takes damage (event ``damage_taken`` with target the agent)
        while its armour at the start of the step is above 0.
    ``effect_duration``: the agent picks up an item of cfg ``kinds`` and stays alive
        until the params ``items.<kind>.duration_s`` has elapsed.
    """
    mode = cfg.get("mode", "armor_absorb")
    out = []
    if mode == "armor_absorb":
        gains = [t for t in range(1, len(s))
                 if num(s.me(t).get("armor")) is not None and num(s.me(t - 1).get("armor")) is not None
                 and s.me(t)["armor"] > s.me(t - 1)["armor"] and s.alive(t - 1)]
        for t in range(1, len(s)):
            a0 = num(s.me(t - 1).get("armor"))
            if a0 is None or a0 <= 0 or not s.events(t, "damage_taken", target=AGENT):
                continue
            if any(g < t and s.life_id(g) == s.life_id(t - 1) for g in gains):
                out.append(t)
        return out
    if mode == "effect_duration":
        kinds = {str(k) for k in cfg["kinds"]}
        for t in range(1, len(s)):
            for e in s.events(t, "pickup", source=AGENT):
                k = _kind(e)
                if k not in kinds:
                    continue
                dur = num(P.item(k).get("duration_s"))
                if dur is None:
                    continue
                life = s.life_id(t)
                for u in range(t, len(s)):
                    if s.life_id(u) != life:
                        break
                    if s.time(u) - s.time(t) >= dur:
                        out.append(u)
                        break
        return out
    raise ValueError(f"LAT gate: unknown mode {mode!r}")


def agent_kill_steps(s: Stream) -> list[tuple[int, int]]:
    """(step, number of kills by the agent at that step)."""
    out = []
    for t in range(1, len(s)):
        n = len(s.events(t, "kill", source=AGENT))
        if n:
            out.append((t, n))
    return out


@_gate("STK")
def gate_stk(s: Stream, P: Params, cfg: dict) -> list[int]:
    """``k`` kills by the agent within one life (cfg ``k``, else params ``streak.k``).
    Passes at the step of the k-th kill and every later kill in that life."""
    k = int(cfg.get("k") or P.need("streak.k"))
    count: dict[Any, int] = {}
    out = []
    for t, n in agent_kill_steps(s):
        life = s.life_id(t - 1) if s.life_id(t) is None else s.life_id(t)
        count[life] = count.get(life, 0) + n
        if count[life] >= k and _passes_filters(s, t, None, {kk: v for kk, v in cfg.items()
                                                              if kk in ("weapons",)}):
            out.append(t)
    return out


@_gate("OBJ")
def gate_obj(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent completes one of the game's own objective steps: an ``objective`` event
    whose source is the agent and whose detail kind is in cfg ``kinds`` (any kind when
    omitted), ``min_count`` times (default 1)."""
    kinds = cfg.get("kinds")
    hits = []
    for t in range(1, len(s)):
        for e in s.events(t, "objective", source=AGENT):
            if kinds is None or _kind(e) in {str(k) for k in kinds}:
                hits.append(t)
    return _count_passes(s, hits, cfg)


@_gate("SPW")
def gate_spw(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent dies and respawns: every step at which it is alive again after being
    dead. cfg ``include_initial`` also counts the reset observation (class A form)."""
    out = list(s.respawn_steps())
    if cfg.get("include_initial") and len(s) and s.alive(0):
        out.insert(0, 0)
    return out


@_gate("COL")
def gate_col(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Any mover (class A): the first step at which the agent's position changed."""
    for t in range(1, len(s)):
        a, b = s.pos(t - 1), s.pos(t)
        if a is not None and b is not None and dist(a, b) > 0:
            return [t]
    return []


@_gate("HAZ")
def gate_haz(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Empty gate (class A), the reset observation."""
    return gate_none(s, P, cfg)


def path_value(s: Stream, t: int, path: str) -> Any:
    return get_path(s.obs(t), path)
