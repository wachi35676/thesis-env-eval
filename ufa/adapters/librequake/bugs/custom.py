"""LibreQuake per-game gates and oracles for the rollout of 2026-11-08 (ufa/bugs/API.md 6).

Same rules as the shared code: authoritative observation only, game time only, never the
armed list, and the trigger body named from the game's own data. Every number is a
parameter from params.json (with its source there) or a spec value with its source in
ARMED-SET-2026-11-08.md.

  LQ_GAIN_ITEM   gate   the agent's own items bits gain cfg ``bit`` (a pickup of that
                        weapon or item, read from the player edict's ``items``)
  LQ_DMG_FACTOR  oracle an agent damage event, with cfg ``weapon`` held at the start of the
                        step and no quad damage held, whose amount equals cfg ``factor``
                        times a legal per call value of that weapon and is not itself legal
                        (the pilot form of ruling E3, OA_DMG_FACTOR)
  LQ_KIL_UNDER   oracle the game's own monster kill counter rises by less than the agent's
                        kills in a step (monster infighting only ever adds to it)
  LQ_AMM_DEBIT   oracle with cfg ``weapon`` held through a step, its ammunition pool falls
                        by more than the shipped cost of one shot (the weapon cannot fire
                        twice in one step, its refire time being longer than a step)
  LQ_SECRET      oracle one secret found by the agent raises the game's found secrets
                        counter by more than one
  LQ_SPAWN_YAW   oracle at the reset observation and at each respawn, the view yaw must be
                        the shipped spawn point's angle up to the yaw commanded on that step

Standard library only.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.oracles import tol
from ufa.bugs.stream import Stream, num
from ufa.contract import TURN_DEG, wrap_deg


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _items(s: Stream, t: int) -> int | None:
    v = num((s.obs(t).get("extra") or {}).get("items"))
    return None if v is None else int(v)


def _extra(s: Stream, t: int, key: str) -> float | None:
    return num((s.obs(t).get("extra") or {}).get(key))


def _ammo(s: Stream, t: int, idx: Any) -> float | None:
    """One ammunition pool from ``extra.ammo``: a list indexed by number (LibreQuake) or a
    dict keyed by pool name (nQuake)."""
    a = (s.obs(t).get("extra") or {}).get("ammo")
    if isinstance(a, dict):
        return num(a.get(str(idx)))
    if not isinstance(a, (list, tuple)) or not isinstance(idx, int) or len(a) <= idx:
        return None
    return num(a[idx])


def _restart_in_step(s: Stream, t: int) -> bool:
    """A death, a respawn (the game's own map restart), an intermission or a map change
    in step t: every counter of the map may restart, so a counter check is skipped."""
    if s.events(t, ("death", "respawn", "round_end", "level_change")):
        return True
    return not (s.alive(t - 1) and s.alive(t))


# ================================================================== gates

def gate_gain_item(s: Stream, P, cfg: dict) -> list[int]:
    bit = int(cfg["bit"])
    out = []
    for t in range(1, len(s)):
        a, b = _items(s, t - 1), _items(s, t)
        if a is None or b is None or not s.alive(t - 1) or not s.alive(t):
            continue
        if (b & bit) and not (a & bit):
            out.append(t)
    return out


# ================================================================== oracles

def oracle_dmg_factor(s: Stream, P, cfg: dict) -> list[Firing]:
    w = str(cfg["weapon"])
    factor = float(cfg["factor"])
    quad = int(P.need("items_bits.quad"))
    d = P.weapon(w).get("damage")
    legal = [float(v) for v in (d if isinstance(d, list) else [d])]
    dt = tol(P, cfg, "damage_tol", 0.0)
    out = []
    for t in range(1, len(s)):
        # the weapon must be held at the start AND at the end of the step: a weapon switch
        # inside the step fires the new weapon (amendment of 2026-11-08, found on clean group
        # 11213 episode 1 step 919, a switch to the super shotgun scored 32 against the shotgun)
        if s.weapon_at_start(t) != w or s.me(t).get("weapon") != w:
            continue
        i0, i1 = _items(s, t - 1), _items(s, t)
        if i0 is None or i1 is None or (i0 & quad) or (i1 & quad):
            continue
        for e in s.events(t, "damage_dealt", source=AGENT):
            amt = num(e.get("amount"))
            if amt is None:
                continue
            if any(abs(amt - v) <= dt for v in legal):
                continue
            if any(abs(amt - factor * v) <= dt for v in legal):
                out.append(_f(s, t, AGENT, "damage_factor", weapon=w, amount=amt, factor=factor,
                              legal=legal, target=e.get("target"), damage_tol=dt))
    return out


def oracle_kil_under(s: Stream, P, cfg: dict) -> list[Firing]:
    key = str(cfg.get("counter", "killed_monsters"))
    steady = cfg.get("weapon")
    out = []
    for t in range(1, len(s)):
        # cfg weapon: only steps where that weapon is held at the start AND at the end, the
        # gate's own weapon (amendment of 2026-11-08, found on k only group 11231 steps 134 and
        # 587, a switch from the axe to the shotgun inside the step killed with the gate closed)
        if steady is not None and (s.weapon_at_start(t) != steady or s.me(t).get("weapon") != steady):
            continue
        # one kill per event, or the event's amount when an adapter sums a step's kills into
        # one event (Alien Arena); an amount of 0 or none still means one kill (nQuake)
        n = sum(max(1, int(num(e.get("amount")) or 0)) for e in s.events(t, "kill", source=AGENT))
        if not n or _restart_in_step(s, t):
            continue
        c0, c1 = _extra(s, t - 1, key), _extra(s, t, key)
        if c0 is None or c1 is None:
            continue
        if c1 - c0 < n:
            out.append(_f(s, t, AGENT, "kill_not_counted", counter=key, before=c0, after=c1, kills=n))
    return out


def oracle_amm_debit(s: Stream, P, cfg: dict) -> list[Firing]:
    w = str(cfg["weapon"])
    idx = P.need(f"weapons.{w}.ammo_index")
    cost = float(P.need(f"weapons.{w}.ammo_per_shot"))
    out = []
    for t in range(1, len(s)):
        if s.weapon_at_start(t) != w or s.me(t).get("weapon") != w or _restart_in_step(s, t):
            continue
        a0, a1 = _ammo(s, t - 1, idx), _ammo(s, t, idx)
        if a0 is None or a1 is None:
            continue
        if a0 - a1 > cost:
            out.append(_f(s, t, AGENT, "ammo_over_debit", weapon=w, before=a0, after=a1, cost=cost))
    return out


def oracle_secret(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "objective", source=AGENT):
            d = e.get("detail")
            if d != "secret_found" and not (isinstance(d, dict) and d.get("kind") == "secret_found"):
                continue
            amt = num(e.get("amount"))
            if amt is not None and amt > 1:
                out.append(_f(s, t, AGENT, "secret_counted_twice", amount=amt,
                              found=_extra(s, t, "found_secrets"), total=_extra(s, t, "total_secrets")))
    return out


def _commanded_dyaw(s: Stream, t: int) -> float:
    a = s.action(t)
    look = a.get("look")
    if isinstance(look, (list, tuple)) and look:
        return abs(float(look[0]))
    return abs(float(TURN_DEG[int(a.get("turn", 0) or 0)]))


def _spawn_yaw(s: Stream, P, t: int) -> float | None:
    """The shipped spawn angle: params ``spawn.yaw_deg`` for a map with one start point, or
    the angle of the nearest of params ``spawn.points`` ({"pos": [x, y, z], "yaw": a}) to
    the agent's position, for a map with several (nQuake)."""
    pts = P.get("spawn.points")
    if not pts:
        return float(P.need("spawn.yaw_deg"))
    me = s.pos(t)
    if me is None:
        return None
    best = min(pts, key=lambda p: sum((float(a) - float(b)) ** 2 for a, b in zip(p["pos"], me)))
    return float(best["yaw"])


def oracle_spawn_yaw(s: Stream, P, cfg: dict) -> list[Firing]:
    yt = tol(P, cfg, "yaw_tol", 0.0)
    steps = []
    if len(s) and s.alive(0):
        steps.append(0)
    steps += [t for t in s.respawn_steps() if t > 0]
    out = []
    for t in steps:
        y = num(s.me(t).get("yaw_deg"))
        want = _spawn_yaw(s, P, t)
        if y is None or want is None:
            continue
        allow = (_commanded_dyaw(s, t) if t > 0 else 0.0) + yt
        off = abs(wrap_deg(y - want))
        if off > allow + 1e-6:
            out.append(_f(s, t, AGENT, "spawn_yaw", yaw=y, expected=want, off=off, allowed=allow))
    return out


register_gate("LQ_GAIN_ITEM", gate_gain_item)
register_oracle("LQ_DMG_FACTOR", oracle_dmg_factor)
register_oracle("LQ_KIL_UNDER", oracle_kil_under)
register_oracle("LQ_AMM_DEBIT", oracle_amm_debit)
register_oracle("LQ_SECRET", oracle_secret)
register_oracle("LQ_SPAWN_YAW", oracle_spawn_yaw)
