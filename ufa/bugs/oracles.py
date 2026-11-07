"""Shared oracles, one per archetype (INJECTION-PLAN.md 1.2 and 1.4).

An oracle (Stage 3 PROTOCOL 1.5) is code separate from the gate that detects the
SYMPTOM by comparing an authoritative quantity in the observation with the value the
game's own rules give for it (the per-game parameter file). Rules kept here:

1. Authoritative state only: the canonical observation and the contract 1.3 extra keys.
   An oracle never reads the armed list, a guarded fire counter or a wall clock.
2. Attribution: every firing names ``body``, the body whose action or state satisfied
   the symptom predicate, read from the event's ``source``/``target`` or from whose
   state is wrong. Nothing defaults to the agent (PROTOCOL 1.5 rule 4).
3. Game time only (PROTOCOL 1.5 rule 6).
4. State hygiene: an oracle is a pure function of ONE episode, so its rolling state is
   reset at every episode start by construction (PROTOCOL 1.5 rule 5).

Signature:  oracle(s: Stream, P: Params, cfg: dict) -> list[Firing]

TOLERANCES. Every comparison that needs slack reads it from the parameter file's
``tolerances`` section or from the cause's oracle cfg, and the built-in default is
always the STRICTEST value (0 slack, margin 1.0, event lag 0). A default can therefore
only make an oracle fire more, never hide a symptom. Every tolerance in effect is
written into each firing's ``detail`` so a report shows what was compared.

Standard library only.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping

from .gates import _fired, _item_id, _kind, _reload_starts, agent_kill_steps, item_takes, respawn_interval
from .params import Params
from .stream import AGENT, Stream, dist, get_path, num, vec3


@dataclass
class Firing:
    """One oracle firing. ``step`` is the control step whose observation shows the
    symptom; ``body`` the trigger body ("self" for the agent, else an actor id, None
    when the symptom has no body)."""
    step: int
    time: float
    body: Any
    check: str
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


OracleFn = Callable[[Stream, Params, dict], list]

ORACLES: dict[str, OracleFn] = {}


def register_oracle(name: str, fn: OracleFn, *, replace: bool = False) -> OracleFn:
    """Register a per-game custom oracle under ``name`` (used as ``{"type": name}``)."""
    if name in ORACLES and not replace and ORACLES[name] is not fn:
        raise ValueError(f"oracle {name!r} already registered")
    ORACLES[name] = fn
    return fn


def _oracle(name: str) -> Callable[[OracleFn], OracleFn]:
    def deco(fn: OracleFn) -> OracleFn:
        ORACLES[name] = fn
        return fn
    return deco


def evaluate_oracle(spec: Mapping[str, Any], s: Stream, P: Params) -> list[Firing]:
    if not isinstance(spec, Mapping) or "type" not in spec:
        raise ValueError(f"oracle spec must be a dict with a 'type': {spec!r}")
    fn = ORACLES.get(spec["type"])
    if fn is None:
        raise KeyError(f"unknown oracle type {spec['type']!r} (registered: {sorted(ORACLES)})")
    cfg = {k: v for k, v in spec.items() if k != "type"}
    out = list(fn(s, P, cfg))
    out.sort(key=lambda f: (f.step, str(f.body), f.check))
    return out


# ================================================================== tolerances

def tol(P: Params, cfg: Mapping[str, Any], key: str, default: float) -> float:
    """cfg[key], else params tolerances.<key>, else the strict default."""
    if cfg.get(key) is not None:
        return float(cfg[key])
    v = P.get("tolerances." + key)
    return float(v) if v is not None else float(default)


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _window_has(s: Stream, t: int, lag: int, pred: Callable[[int], bool]) -> bool:
    for u in range(max(0, t - lag), min(len(s), t + lag + 1)):
        if pred(u):
            return True
    return False


def _counter(s: Stream, t: int, path: str) -> float | None:
    return num(get_path(s.obs(t), path))


# ================================================================== DMG

def _dmg_values(P: Params, w: Any) -> list[float] | None:
    d = P.weapon(w).get("damage")
    if d is None:
        return None
    vals = d if isinstance(d, list) else [d]
    out = [float(v) for v in vals if num(v) is not None]
    return out or None


@_oracle("DMG")
def oracle_dmg(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Damage value wrong at the shared damage function.

    ``amount_vs_table`` (default on): each ``damage_dealt`` event (cfg ``event``) whose
        shooter's weapon is known (the agent's weapon at the start of the step, or the
        event's ``detail.weapon``) must carry an amount equal, within ``damage_tol``, to
        one of the game's own values for that weapon (``weapons.<w>.damage``, a number or
        a list such as head/body values). Hits that clip at the target's remaining health
        (target hp at the start of the step at most the largest table value plus tol) are
        excluded, as Stage 3 oracle 306 does. With cfg ``hits_per_event`` "amount_hit"
        the expected value is multiplied by the number of agent ``hit`` events naming the
        same target in the step (adapters that sum a step's hits into one event).
    ``hp_drop_vs_amount`` (cfg ``checks`` must list it): the target actor's health drop
        over the step equals the summed ``damage_dealt`` amounts naming it, within
        ``damage_tol``, unless it died or respawned.

    Per game cfg keys added by a dated amendment (Red Eclipse, 2026-11-06, ruling B2).
    Absent, the behaviour above is unchanged.
    ``weapon_from_event`` (E1): every hit, the agent's included, is judged against the
        weapon the event itself names (``detail.weapon``); the step start weapon is used
        only when the event names none.
    ``regen_tick`` (E5): the health drop may also equal the summed amount minus one
        regeneration quantum, min(params ``regen.quantum``, params ``spawn.hp_max`` minus
        the start health), when a tick was due inside the step, that is when the target
        was not hurt (no ``damage_dealt`` naming it) during the last params
        ``regen.delay_s`` minus one control step before the step started. A tick only
        makes the drop smaller, so this cannot hide extra damage.
    """
    checks = cfg.get("checks", ["amount_vs_table"])
    ev = cfg.get("event", "damage_dealt")
    dt = tol(P, cfg, "damage_tol", 0.0)
    w_from_event = bool(cfg.get("weapon_from_event", False))
    regen_tick = bool(cfg.get("regen_tick", False))
    if regen_tick:
        r_q = float(P.need("regen.quantum"))
        r_delay = float(P.need("regen.delay_s"))
        hp_max = float(P.need("spawn.hp_max"))
    last_pain: dict[Any, float] = {}
    out: list[Firing] = []
    for t in range(1, len(s)):
        evs = s.events(t, ev)
        if "amount_vs_table" in checks:
            for e in evs:
                amt = num(e.get("amount"))
                if amt is None:
                    continue
                src = e.get("source")
                d = e.get("detail") if isinstance(e.get("detail"), Mapping) else {}
                if w_from_event:
                    w = d.get("weapon") if d.get("weapon") is not None else (
                        s.weapon_at_start(t) if src == AGENT else None)
                else:
                    w = s.weapon_at_start(t) if src == AGENT else d.get("weapon")
                if w is None:
                    continue
                vals = _dmg_values(P, w)
                if not vals:
                    continue
                mult = 1
                if cfg.get("hits_per_event") == "amount_hit":
                    mult = max(1, sum(int(num(h.get("amount")) or 1)
                                      for h in s.events(t, "hit", source=src, target=e.get("target"))))
                exp = [v * mult for v in vals]
                tgt = s.actor(t - 1, e.get("target"))
                pre = None if tgt is None else num(tgt.get("hp"))
                if pre is not None and pre <= max(exp) + dt:
                    continue                                   # overkill clip
                if all(abs(amt - v) > dt for v in exp):
                    out.append(_f(s, t, src, "amount_vs_table", weapon=w, amount=amt,
                                  expected=exp, target=e.get("target"), damage_tol=dt))
        if "hp_drop_vs_amount" in checks:
            per_tgt: dict[Any, list] = {}
            for e in evs:
                if e.get("target") is not None and num(e.get("amount")) is not None:
                    per_tgt.setdefault(e["target"], []).append(e)
            for tid, es in per_tgt.items():
                a0, a1 = s.actor(t - 1, tid), s.actor(t, tid)
                if a0 is None or a1 is None or not a0.get("alive") or not a1.get("alive"):
                    continue
                h0, h1 = num(a0.get("hp")), num(a1.get("hp"))
                if h0 is None or h1 is None or h1 > h0:
                    continue
                total = sum(float(e["amount"]) for e in es)
                allowed = [total]
                if regen_tick:
                    lp = last_pain.get(tid)
                    if lp is None or s.time(t - 1) - lp >= r_delay - (s.time(t) - s.time(t - 1)) - 1e-9:
                        allowed.append(total - min(r_q, max(0.0, hp_max - h0)))
                if all(abs((h0 - h1) - a) > dt for a in allowed):
                    srcs = sorted({str(e.get("source")) for e in es})
                    body = es[0].get("source") if len(srcs) == 1 else None
                    extra = {"regen_allowed": allowed[1:]} if regen_tick else {}
                    out.append(_f(s, t, body, "hp_drop_vs_amount", target=tid, hp_drop=h0 - h1,
                                  amount=total, damage_tol=dt, **extra))
        if regen_tick:
            for e in evs:
                if e.get("target") is not None:
                    last_pain[e["target"]] = s.time(t)
    return out


# ================================================================== KIL

def _score_path(P: Params, cfg: Mapping[str, Any]) -> str:
    c = cfg.get("counter") or P.get("score.counter") or "self"
    return c if "." in str(c) else "extra.score." + str(c)


@_oracle("KIL")
def oracle_kil(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Kill credit or score ledger wrong. On a step with n kills by the agent, the
    game's own counter (cfg ``counter`` or params ``score.counter``: "self" for
    ``extra.score.self``, "kills" for ``extra.score.kills``, or a dotted path) must
    change by n * ``score.per_kill`` (params, required). The change is read from the
    step before to some step within ``event_lag_steps`` after (default 0). Steps where
    the agent also dies, suicides or completes an objective inside that window are
    skipped, since those move the counter by other rules."""
    path = _score_path(P, cfg)
    per = float(cfg.get("per_kill") if cfg.get("per_kill") is not None else P.need("score.per_kill"))
    lag = int(tol(P, cfg, "event_lag_steps", 0))
    out = []
    for t, n in agent_kill_steps(s):
        c0 = _counter(s, t - 1, path)
        if c0 is None:
            continue
        confound = _window_has(s, t, lag, lambda u: bool(
            s.events(u, "death", target=AGENT) or s.events(u, "objective", source=AGENT)
            or any(e.get("target") == AGENT for e in s.events(u, "kill"))))
        if confound:
            continue
        want = c0 + n * per
        seen = []
        ok = False
        for u in range(t, min(len(s), t + lag + 1)):
            c = _counter(s, u, path)
            seen.append(c)
            if c is not None and abs(c - want) <= 1e-9:
                ok = True
                break
        if not ok and any(c is not None for c in seen):
            out.append(_f(s, t, AGENT, "kill_credit", counter=path, before=c0, after=seen,
                          kills=n, expected=want, event_lag_steps=lag))
    return out


# ================================================================== FIR

@_oracle("FIR")
def oracle_fir(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Refire timer jammed or a fire command dropped, against ``weapons.<w>.refire_s``.

    While the agent holds fire continuously (the delivered action), alive, the same
    weapon, ammunition in the magazine (or no magazine), and no reload in progress
    (``extra.reload_active``):
    ``slow``: no own ``weapon_fired`` for longer than refire_s * ``fire_margin`` plus one
        control step since the later of the hold start and the last shot. Once per gap.
    ``fast``: shots arrive faster than the game allows: for consecutive shot events at
        times a < b, (b - a) / n_b < refire_s / ``fire_margin`` (n_b the shots in b, the
        event amount when it counts shots).
    cfg ``direction``: "slow", "fast" or "both" (default). ``fire_margin`` default 1.0.
    cfg ``switch_grace_s`` (default 0): time after a weapon change that is skipped.

    Per game cfg keys added by a dated amendment (Red Eclipse, 2026-11-06, ruling B2).
    Absent, the behaviour above is unchanged.
    ``held_path`` (E3): a dotted observation path to the game's own trigger state. The
        hold also needs it True at steps t-1 and t.
    ``ready_path`` (E3): a dotted observation path to the game's own "selected weapon has
        finished its wait" flag. The hold also needs it True at step t-1.
    ``held_weapon_shots_only`` (E4): a ``weapon_fired`` event counts as a shot only when
        its ``detail.weapon`` is the held weapon (events that name no weapon still count).
    """
    direction = cfg.get("direction", "both")
    margin = tol(P, cfg, "fire_margin", 1.0)
    grace = float(cfg.get("switch_grace_s", 0.0))
    held_path = cfg.get("held_path")
    ready_path = cfg.get("ready_path")
    held_only = bool(cfg.get("held_weapon_shots_only", False))
    out: list[Firing] = []
    hold_t0: float | None = None
    last_shot: float | None = None
    last_switch = -math.inf
    flagged_gap = False
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1), s.me(t)
        if m0.get("weapon") != m1.get("weapon"):
            last_switch = s.time(t)
        w = m0.get("weapon")
        rf = num(P.weapon(w).get("refire_s"))
        mag = m0.get("ammo_mag")
        holding = (int(s.action(t).get("fire", 0)) == 1 and m0.get("alive") and m1.get("alive")
                   and (mag is None or mag > 0) and s.extra(t - 1, "reload_active") is not True
                   and s.extra(t, "reload_active") is not True
                   and m0.get("weapon") == m1.get("weapon") and s.time(t) - last_switch > grace
                   and rf is not None and rf > 0)
        if holding and held_path:
            holding = get_path(s.obs(t - 1), held_path) is True and get_path(s.obs(t), held_path) is True
        if holding and ready_path:
            holding = get_path(s.obs(t - 1), ready_path) is True
        if held_only:
            n = 0
            for e in s.events(t, "weapon_fired", source=AGENT):
                dd = e.get("detail") if isinstance(e.get("detail"), Mapping) else {}
                if dd.get("weapon") is not None and dd.get("weapon") != w:
                    continue
                a = num(e.get("amount"))
                n += int(a) if a is not None and a >= 1 else 1
        else:
            n = _fired(s, t)
        if not holding:
            hold_t0, last_shot, flagged_gap = None, None, False
            continue
        if hold_t0 is None:
            hold_t0 = s.time(t - 1)
        if n:
            if direction in ("fast", "both") and last_shot is not None:
                gap = (s.time(t) - last_shot) / n
                if gap < rf / margin - 1e-9:
                    out.append(_f(s, t, AGENT, "refire_fast", weapon=w, refire_s=rf, shots=n,
                                  interval=round(gap, 6), fire_margin=margin))
            last_shot = s.time(t)
            flagged_gap = False
        elif direction in ("slow", "both") and not flagged_gap:
            since = s.time(t) - (last_shot if last_shot is not None else hold_t0)
            step = s.time(t) - s.time(t - 1)
            if since > rf * margin + step + 1e-9:
                out.append(_f(s, t, AGENT, "refire_slow", weapon=w, refire_s=rf, since=round(since, 6),
                              fire_margin=margin))
                flagged_gap = True
    return out


# ================================================================== AMM

@_oracle("AMM")
def oracle_amm(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Magazine or reload logic wrong. Checks (cfg ``checks``, default all):

    ``negative``      ``ammo_mag`` or ``ammo_reserve`` below 0.
    ``over_capacity`` ``ammo_mag`` above ``weapons.<w>.mag_size``.
    ``empty_shot``    an own shot on a step that began with an empty magazine, the same
                      weapon throughout and the magazine still at most 0 after it.
    ``reload_stuck``  a reload starts with room in the magazine and reserve above 0, the
                      agent stays alive with the same weapon, and neither does the
                      magazine rise nor the reserve fall within ``weapons.<w>.reload_s``
                      * ``reload_margin`` (default 1.0) plus one control step.
    """
    checks = set(cfg.get("checks", ["negative", "over_capacity", "empty_shot", "reload_stuck"]))
    margin = tol(P, cfg, "reload_margin", 1.0)
    out: list[Firing] = []
    for t in range(len(s)):
        m = s.me(t)
        if not m.get("alive"):
            continue
        if "negative" in checks:
            for k in ("ammo_mag", "ammo_reserve"):
                if isinstance(m.get(k), int) and m[k] < 0:
                    out.append(_f(s, t, AGENT, "negative", field=k, value=m[k]))
        if "over_capacity" in checks:
            ms = P.weapon(m.get("weapon")).get("mag_size")
            if isinstance(m.get("ammo_mag"), int) and ms is not None and m["ammo_mag"] > int(ms):
                if t == 0 or s.me(t - 1).get("ammo_mag") is None or s.me(t - 1)["ammo_mag"] <= int(ms) \
                        or s.me(t - 1).get("weapon") != m.get("weapon"):
                    out.append(_f(s, t, AGENT, "over_capacity", weapon=m.get("weapon"),
                                  ammo_mag=m["ammo_mag"], mag_size=int(ms)))
        if "empty_shot" in checks and t > 0:
            m0 = s.me(t - 1)
            ms = P.weapon(m0.get("weapon")).get("mag_size")
            if (ms is not None and m0.get("ammo_mag") == 0 and m0.get("weapon") == m.get("weapon")
                    and isinstance(m.get("ammo_mag"), int) and m["ammo_mag"] <= 0 and _fired(s, t) > 0):
                out.append(_f(s, t, AGENT, "empty_shot", weapon=m.get("weapon")))
    if "reload_stuck" in checks:
        for r in _reload_starts(s):
            m0 = s.me(r - 1)
            w = m0.get("weapon")
            ms, rs = P.weapon(w).get("mag_size"), num(P.weapon(w).get("reload_s"))
            mag, res = m0.get("ammo_mag"), m0.get("ammo_reserve")
            if ms is None or rs is None or not isinstance(mag, int) or not isinstance(res, int):
                continue
            if mag >= int(ms) or res <= 0 or not m0.get("alive"):
                continue
            deadline = s.time(r - 1) + rs * margin
            moved = False
            for u in range(r, len(s)):
                mu = s.me(u)
                if not mu.get("alive") or mu.get("weapon") != w:
                    moved = True               # interrupted: not a stuck reload
                    break
                if (isinstance(mu.get("ammo_mag"), int) and mu["ammo_mag"] > mag) or \
                        (isinstance(mu.get("ammo_reserve"), int) and mu["ammo_reserve"] < res):
                    moved = True
                    break
                if _fired(s, u) > 0:
                    moved = True               # the game let it shoot: the reload was cancelled
                    break
                step = s.time(u) - s.time(u - 1) if u > 0 else 0.0
                if s.time(u) > deadline + step + 1e-9:
                    out.append(_f(s, u, AGENT, "reload_stuck", weapon=w, reload_s=rs, started=r,
                                  ammo_mag=mag, ammo_reserve=res, reload_margin=margin))
                    moved = True
                    break
    return out


# ================================================================== WSW

@_oracle("WSW")
def oracle_wsw(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Weapon switch latch: an own ``weapon_fired`` event whose fired weapon (cfg
    ``fired_weapon`` path inside the event, default ``detail.weapon``) is neither the
    weapon held at the start nor at the end of the step. Events without the field are
    skipped, so the archetype needs an adapter that reports the fired weapon."""
    path = cfg.get("fired_weapon", "detail.weapon")
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "weapon_fired", source=AGENT):
            fw = get_path(e, path)
            if fw is None:
                continue
            held = {str(s.me(t - 1).get("weapon")), str(s.me(t).get("weapon"))}
            if str(fw) not in held:
                out.append(_f(s, t, AGENT, "fired_not_selected", fired=fw, selected=sorted(held)))
    return out


# ================================================================== PKR

@_oracle("PKR")
def oracle_pkr(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Item never respawns or vanishes, from ``extra.items``.

    For every take of an item (available True -> False), the game's own interval (params
    ``items.<kind>.respawn_s``, else the row's ``respawn_s``) times ``pkr_margin``
    (default 1.0) plus ``pkr_grace_s`` (default 0) gives a deadline. If the item has not
    been available again by then, the oracle fires at the first step after the deadline
    at which a body (the agent, or an actor) stands within ``reach`` (cfg, required) of
    the item, with that body as trigger (the body the game refused); the agent is
    preferred when both are there. Once per take. ``vanish`` (default on): a listed item
    id that disappears from ``extra.items`` fires at once with the taker as body.
    """
    reach = float(cfg["reach"])
    margin = tol(P, cfg, "pkr_margin", 1.0)
    grace = tol(P, cfg, "pkr_grace_s", 0.0)
    out: list[Firing] = []
    for tk in item_takes(s):
        iv = respawn_interval(P, tk)
        if iv is None or tk["pos"] is None:
            continue
        deadline = s.time(tk["step"]) + iv * margin + grace
        for u in range(tk["step"] + 1, len(s)):
            rows = s.extra(u, "items")
            row = None
            if isinstance(rows, list):
                row = next((r for r in rows if isinstance(r, dict) and r.get("id") == tk["id"]), None)
            if row is None:
                break                                   # vanish is handled below
            if row.get("available") is True or any(_item_id(e) == tk["id"] for e in s.events(u, "pickup")):
                break                                   # it came back (and may have been taken again)
            if s.time(u) < deadline:
                continue
            bodies = []
            me = s.pos(u)
            if s.alive(u) and me is not None and dist(me, tk["pos"]) <= reach:
                bodies.append(AGENT)
            for a in s.obs(u).get("actors") or []:
                p = vec3(a.get("pos")) if isinstance(a, dict) else None
                if p is not None and a.get("alive") and dist(p, tk["pos"]) <= reach:
                    bodies.append(a.get("id"))
            if bodies:
                out.append(_f(s, u, bodies[0], "not_respawned", item=tk["id"], kind=tk["kind"],
                              taken_step=tk["step"], respawn_s=iv, taker=tk["taker"],
                              pkr_margin=margin, pkr_grace_s=grace))
                break
    if cfg.get("vanish", True):
        prev_ids = None
        for t in range(len(s)):
            rows = s.extra(t, "items")
            if not isinstance(rows, list):
                continue
            ids = {r.get("id") for r in rows if isinstance(r, dict)}
            if prev_ids is not None:
                for gone in sorted(prev_ids - ids, key=str):
                    takers = [tk["taker"] for tk in item_takes(Stream(s.records[: t + 1]))
                              if tk["id"] == gone]
                    out.append(_f(s, t, takers[-1] if takers else None, "vanished", item=gone))
            prev_ids = ids
    return out


# ================================================================== LAT

def _effect_active(s: Stream, t: int, eff: Mapping[str, Any]) -> bool | None:
    v = num(get_path(s.obs(t), eff["path"]))
    ref = eff.get("value")
    r = num(get_path(s.obs(t), ref)) if isinstance(ref, str) else num(ref)
    if v is None or r is None:
        return None
    op = eff.get("op", ">")
    return {">": v > r, ">=": v >= r, "<": v < r, "<=": v <= r, "==": v == r, "!=": v != r}[op]


@_oracle("LAT")
def oracle_lat(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A state latch. cfg ``mode``:

    ``armor_absorb`` (default): on a step with ``damage_taken`` naming the agent, armour
        at the start at least ``min_armor`` (default above 0), health falling, no armour
        pickup by the agent, and armour NOT falling, the armour did not absorb. With
        params ``armor.absorb`` and cfg ``ratio_check`` True, the armour loss must also
        equal min(armour before, amount * absorb) within ``armor_tol`` (default 0).
    ``effect_duration``: after an agent pickup of cfg ``kinds``, the effect (cfg
        ``effect``: ``{"path": dotted obs path, "op": ">", "value": number or path}``)
        must be inactive by pickup time + params ``items.<kind>.duration_s`` *
        ``lat_margin`` (default 1.0) plus one control step, unless another pickup of
        those kinds came in between or the agent died.
    """
    mode = cfg.get("mode", "armor_absorb")
    out: list[Firing] = []
    if mode == "armor_absorb":
        min_a = float(cfg.get("min_armor", 0.0))
        at = tol(P, cfg, "armor_tol", 0.0)
        absorb = num(P.get("armor.absorb"))
        for t in range(1, len(s)):
            dmg = s.events(t, "damage_taken", target=AGENT)
            if not dmg or not s.alive(t - 1) or not s.alive(t):
                continue
            a0, a1 = num(s.me(t - 1).get("armor")), num(s.me(t).get("armor"))
            h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
            if None in (a0, a1, h0, h1) or a0 <= min_a or h1 >= h0:
                continue
            if s.events(t, "pickup", source=AGENT):
                continue
            if a1 >= a0:
                out.append(_f(s, t, AGENT, "armor_not_absorbed", armor_before=a0, armor_after=a1,
                              hp_before=h0, hp_after=h1))
            elif cfg.get("ratio_check") and absorb is not None:
                amount = sum(float(num(e.get("amount")) or 0.0) for e in dmg)
                want = min(a0, amount * absorb)
                if abs((a0 - a1) - want) > at:
                    out.append(_f(s, t, AGENT, "armor_ratio", armor_loss=a0 - a1, expected=want,
                                  amount=amount, absorb=absorb, armor_tol=at))
        return out
    if mode == "effect_duration":
        kinds = {str(k) for k in cfg["kinds"]}
        eff = cfg["effect"]
        margin = tol(P, cfg, "lat_margin", 1.0)
        picks = [(t, _kind(e)) for t in range(1, len(s)) for e in s.events(t, "pickup", source=AGENT)
                 if _kind(e) in kinds]
        for n, (t, k) in enumerate(picks):
            dur = num(P.item(k).get("duration_s"))
            if dur is None:
                continue
            nxt = picks[n + 1][0] if n + 1 < len(picks) else len(s)
            deadline = s.time(t) + dur * margin
            for u in range(t, nxt):
                if not s.alive(u):
                    break
                step = s.time(u) - s.time(u - 1) if u > 0 else 0.0
                if s.time(u) > deadline + step + 1e-9:
                    if _effect_active(s, u, eff):
                        out.append(_f(s, u, AGENT, "effect_not_expired", kind=k, duration_s=dur,
                                      picked_step=t, lat_margin=margin))
                    break
        return out
    raise ValueError(f"LAT oracle: unknown mode {mode!r}")


# ================================================================== STK

@_oracle("STK")
def oracle_stk(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Streak credit wrong. At the step on which the agent's kills in one life reach
    ``k`` (cfg, else params ``streak.k``), the counter (``streak.counter`` or the score
    counter, see KIL) must change by n * ``score.per_kill`` + ``streak.award`` (params),
    read as KIL does, with the same confounders skipped."""
    k = int(cfg.get("k") or P.need("streak.k"))
    award = float(cfg.get("award") if cfg.get("award") is not None else P.need("streak.award"))
    per = float(cfg.get("per_kill") if cfg.get("per_kill") is not None else P.get("score.per_kill", 0) or 0)
    path_cfg = dict(cfg)
    if P.get("streak.counter") and not cfg.get("counter"):
        path_cfg["counter"] = P.get("streak.counter")
    path = _score_path(P, path_cfg)
    lag = int(tol(P, cfg, "event_lag_steps", 0))
    count: dict[Any, int] = {}
    out = []
    for t, n in agent_kill_steps(s):
        life = s.life_id(t - 1) if s.life_id(t) is None else s.life_id(t)
        before = count.get(life, 0)
        count[life] = before + n
        if not (before < k <= count[life]):
            continue
        c0 = _counter(s, t - 1, path)
        if c0 is None:
            continue
        if _window_has(s, t, lag, lambda u: bool(s.events(u, "death", target=AGENT)
                                                 or s.events(u, "objective", source=AGENT))):
            continue
        want = c0 + n * per + award
        seen = [_counter(s, u, path) for u in range(t, min(len(s), t + lag + 1))]
        if not any(c is not None and abs(c - want) <= 1e-9 for c in seen) and any(c is not None for c in seen):
            out.append(_f(s, t, AGENT, "streak_award", counter=path, before=c0, after=seen,
                          expected=want, k=k, event_lag_steps=lag))
    return out


# ================================================================== OBJ

def _phase(s: Stream, t: int) -> tuple[Any, Any] | None:
    ph = s.extra(t, "phase")
    if not isinstance(ph, Mapping):
        return None
    return ph.get("name"), ph.get("index")


@_oracle("OBJ")
def oracle_obj(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Objective, round, wave or level transition wrong, from ``extra.phase``.

    ``skip``    ``index`` rises by more than ``phases.max_index_step`` (params, default 1)
                between two steps, or a name change not allowed by params
                ``phases.transitions`` (name -> list of allowed next names) when given.
    ``repeat``  ``index`` falls, unless the new name is in ``phases.reset_names``.
    ``stall``   an ``objective`` event of a kind in params ``phases.completes`` (kind ->
                seconds within which the phase must change) is not followed by a change
                of name or index within that time * ``obj_margin`` (default 1.0) plus one
                control step. Trigger body: the completing event's source.
    For ``skip`` and ``repeat`` the trigger body is the source of the latest
    ``objective`` event within ``attrib_window_s`` (cfg, default 0: same step) before the
    change, else None (a match-level symptom, PROTOCOL 1.5 rule 4).
    """
    checks = set(cfg.get("checks", ["skip", "repeat", "stall"]))
    max_step = int(P.get("phases.max_index_step", 1) or 1)
    trans = P.get("phases.transitions")
    resets = set(P.get("phases.reset_names", []) or [])
    completes = P.get("phases.completes", {}) or {}
    margin = tol(P, cfg, "obj_margin", 1.0)
    win = float(cfg.get("attrib_window_s", 0.0))
    out: list[Firing] = []

    def attrib(t: int) -> Any:
        for u in range(t, -1, -1):
            if s.time(t) - s.time(u) > win:
                break
            evs = s.events(u, "objective")
            if evs:
                return evs[-1].get("source")
        return None

    for t in range(1, len(s)):
        a, b = _phase(s, t - 1), _phase(s, t)
        if a is None or b is None or a == b:
            continue
        (n0, i0), (n1, i1) = a, b
        if "skip" in checks:
            if isinstance(i0, int) and isinstance(i1, int) and i1 - i0 > max_step:
                out.append(_f(s, t, attrib(t), "phase_skip", before=list(a), after=list(b)))
            elif isinstance(trans, Mapping) and n0 != n1 and n0 in trans and n1 not in (trans.get(n0) or []):
                out.append(_f(s, t, attrib(t), "phase_transition", before=list(a), after=list(b)))
        if "repeat" in checks and isinstance(i0, int) and isinstance(i1, int) and i1 < i0 and n1 not in resets:
            out.append(_f(s, t, attrib(t), "phase_repeat", before=list(a), after=list(b)))
    if "stall" in checks and completes:
        for t in range(1, len(s)):
            for e in s.events(t, "objective"):
                k = _kind(e)
                lim = num(completes.get(k)) if k is not None else None
                if lim is None:
                    continue
                start = _phase(s, t - 1)
                deadline = s.time(t) + lim * margin
                for u in range(t, len(s)):
                    if _phase(s, u) != start:
                        break
                    step = s.time(u) - s.time(u - 1)
                    if s.time(u) > deadline + step + 1e-9:
                        out.append(_f(s, u, e.get("source"), "phase_stall", kind=k, completed_step=t,
                                      limit_s=lim, obj_margin=margin))
                        break
    return out


# ================================================================== SPW

@_oracle("SPW")
def oracle_spw(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Spawn or respawn state wrong. At every respawn of the agent (and the reset
    observation when cfg ``include_initial``), each field in params ``spawn`` among
    ``hp``, ``hp_max``, ``armor``, ``weapon``, ``ammo_mag``, ``ammo_reserve`` must equal
    the game's start rule (numbers within ``spawn_tol``, default 0). Params
    ``spawn.protect`` (``{"path", "op", "value"}`` as LAT's effect) with
    ``spawn.protect_s`` checks that spawn protection ends by protect_s * ``spawn_margin``
    (default 1.0) plus one control step."""
    sp = P.get("spawn") or {}
    st = tol(P, cfg, "spawn_tol", 0.0)
    margin = tol(P, cfg, "spawn_margin", 1.0)
    steps = list(s.respawn_steps())
    if cfg.get("include_initial") and len(s) and s.alive(0):
        steps.insert(0, 0)
    out: list[Firing] = []
    for t in steps:
        m = s.me(t)
        for k in ("hp", "hp_max", "armor", "weapon", "ammo_mag", "ammo_reserve"):
            if k not in sp or sp[k] is None:
                continue
            want, got = sp[k], m.get(k)
            if isinstance(want, (int, float)) and not isinstance(want, bool):
                g = num(got)
                bad = g is None or abs(g - float(want)) > st
            else:
                bad = str(got) != str(want)
            if bad:
                out.append(_f(s, t, AGENT, "spawn_" + k, expected=want, got=got, spawn_tol=st))
        prot, ps = sp.get("protect"), num(sp.get("protect_s"))
        if isinstance(prot, Mapping) and ps is not None:
            deadline = s.time(t) + ps * margin
            for u in range(t, len(s)):
                if not s.alive(u):
                    break
                step = s.time(u) - s.time(u - 1) if u > 0 else 0.0
                if s.time(u) > deadline + step + 1e-9:
                    if _effect_active(s, u, prot):
                        out.append(_f(s, u, AGENT, "spawn_protect_not_ended", spawned_step=t,
                                      protect_s=ps, spawn_margin=margin))
                    break
    return out


# ================================================================== COL

@_oracle("COL")
def oracle_col(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Movement or collision geometry. For the agent (and every actor when cfg
    ``bodies`` is "all"): position outside params ``bounds.min``/``bounds.max`` by more
    than ``bounds_tol`` (default 0), below ``bounds.floor_z``, or speed above params
    ``max_speed`` * ``speed_margin`` (default 1.0). Speed is not judged on a step where
    that body died, respawned or was dead before, nor on a step with ``level_change``
    or ``round_start``. Fires on the rising edge of each condition, per body."""
    bmin, bmax = vec3(P.get("bounds.min")), vec3(P.get("bounds.max"))
    floor_z = num(P.get("bounds.floor_z"))
    vmax = num(P.get("max_speed"))
    bt = tol(P, cfg, "bounds_tol", 0.0)
    sm = tol(P, cfg, "speed_margin", 1.0)
    out: list[Firing] = []
    state: dict[tuple[Any, str], bool] = {}

    def bodies_at(t: int) -> list[tuple[Any, dict]]:
        b = [(AGENT, s.me(t))]
        if cfg.get("bodies") == "all":
            b += [(a.get("id"), a) for a in s.obs(t).get("actors") or [] if isinstance(a, dict)]
        return b

    for t in range(len(s)):
        reset_like = bool(s.events(t, ("level_change", "round_start")))
        for body, st_ in bodies_at(t):
            if not st_.get("alive"):
                continue
            p = vec3(st_.get("pos"))
            if p is None:
                continue
            conds = {}
            if bmin is not None and bmax is not None:
                conds["out_of_bounds"] = any(p[i] < bmin[i] - bt or p[i] > bmax[i] + bt for i in range(3))
            if floor_z is not None:
                conds["below_floor"] = p[2] < floor_z - bt
            if vmax is not None and t > 0 and not reset_like:
                prev = s.me(t - 1) if body == AGENT else s.actor(t - 1, body)
                v = s.speed(t, body) if prev is not None and prev.get("alive") else None
                died_or_spawned = bool(s.events(t, ("death", "respawn"), target=body)) or \
                    bool(s.events(t, ("death", "respawn"), source=body))
                conds["over_speed"] = v is not None and not died_or_spawned and v > vmax * sm
            for c, on in conds.items():
                was = state.get((body, c), False)
                if on and not was:
                    out.append(_f(s, t, body, c, pos=list(p), bounds=[bmin, bmax], floor_z=floor_z,
                                  max_speed=vmax, speed_margin=sm, bounds_tol=bt))
                state[(body, c)] = on
    return out


# ================================================================== HAZ

@_oracle("HAZ")
def oracle_haz(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Hazard, regeneration or ambient timer: the agent's health changes with nothing to
    explain it. Between two alive steps, a fall in ``hp`` needs a ``damage_taken`` event
    naming the agent within ``event_lag_steps`` (default 0); a rise needs an own
    ``pickup``, or must fit params ``regen.per_s`` * dt * ``regen_margin`` (default 1.0)
    without passing ``regen.cap`` (default ``hp_max``). Steps with ``respawn``,
    ``death``, ``round_start`` or ``level_change`` events are skipped."""
    lag = int(tol(P, cfg, "event_lag_steps", 0))
    rm = tol(P, cfg, "regen_margin", 1.0)
    per_s = num(P.get("regen.per_s")) or 0.0
    cap = num(P.get("regen.cap"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        if s.events(t, ("respawn", "death", "round_start", "level_change")):
            continue
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is None or h1 is None or h0 == h1:
            continue
        if h1 < h0:
            if not _window_has(s, t, lag, lambda u: bool(s.events(u, "damage_taken", target=AGENT))):
                out.append(_f(s, t, AGENT, "unexplained_loss", hp_before=h0, hp_after=h1, event_lag_steps=lag))
        else:
            if _window_has(s, t, lag, lambda u: bool(s.events(u, "pickup", source=AGENT))):
                continue
            dt = s.time(t) - s.time(t - 1)
            c = cap if cap is not None else num(s.me(t).get("hp_max"))
            allowed = per_s * dt * rm
            if h1 - h0 > allowed + 1e-9 or (c is not None and per_s > 0 and h1 > c + 1e-9 and h1 > h0):
                out.append(_f(s, t, AGENT, "unexplained_gain", hp_before=h0, hp_after=h1,
                              regen_per_s=per_s, regen_margin=rm, cap=c))
    return out
