"""Gates and oracles added for the 2026-12-03 bug phase of Xo Beta (INVENTORY.md of the worker, errata 1).

The November module ``custom.py`` is not edited. Everything here reads the canonical observation only, never the armed
list, and names the trigger body from the game's own data (the agent is source ``self``). All numbers come from the
shipped TypeScript, see ``params-2026-12-03.json``.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, get_path, num

# A fist hit reaches the stream as a hit event whose weapon is 'melee' (match.ts onMeleeHit emits weaponId 'melee'),
# a fist swing as weapon_fired with detail.melee true and weapon 'fists'.
NOT_GUNS = (None, "fists", "melee")
AIR = ("freefall", "glide")


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _alive_before(s: Stream, t: int, target: Any) -> bool:
    a = s.actor(t - 1, target)
    return a is None or a.get("alive") is not False


# ====================================================================== gates

def gate_gun_hit_v2(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a gun hit (hit event whose weapon is a gun, not a fist swing) on a live opponent."""
    return [t for t in range(1, len(s))
            if any(get_path(e, "detail.weapon") not in NOT_GUNS and _alive_before(s, t, e.get("target"))
                   for e in s.events(t, "hit", source=AGENT))]


def gate_headshot_hit_v2(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a head hit with a gun (the game's headshot flag) on a live opponent."""
    return [t for t in range(1, len(s))
            if any(get_path(e, "detail.headshot") is True and get_path(e, "detail.weapon") not in NOT_GUNS
                   and _alive_before(s, t, e.get("target")) for e in s.events(t, "hit", source=AGENT))]


def gate_fist_hit(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a fist hit (hit event whose weapon is melee) on a live opponent."""
    return [t for t in range(1, len(s))
            if any(get_path(e, "detail.weapon") == "melee" and _alive_before(s, t, e.get("target"))
                   for e in s.events(t, "hit", source=AGENT))]


def gate_fist_head(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a fist head hit (the game's headshot flag on a melee hit) on a live opponent."""
    return [t for t in range(1, len(s))
            if any(get_path(e, "detail.weapon") == "melee" and get_path(e, "detail.headshot") is True
                   and _alive_before(s, t, e.get("target")) for e in s.events(t, "hit", source=AGENT))]


def gate_landed(s: Stream, P: Params, cfg: dict) -> list[int]:
    """First ground contact after the drop: grounded now, not in the air movement states, phase live, and the
    previous observation was airborne or in freefall or glide."""
    out = []
    for t in range(1, len(s)):
        if s.get(t, "extra.phase") != "live" or not s.get(t, "extra.grounded") or s.get(t, "extra.move_state") in AIR:
            continue
        if (not s.get(t - 1, "extra.grounded")) or s.get(t - 1, "extra.move_state") in AIR:
            out.append(t)
    return out


def gate_weapon_pickup(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s))
            if any(get_path(e, "detail.kind") == "weapon" for e in s.events(t, "pickup", source=AGENT))]


def gate_ammo_pickup(s: Stream, P: Params, cfg: dict) -> list[int]:
    """An own ammo pickup while holding a gun at the previous observation."""
    return [t for t in range(1, len(s))
            if s.alive(t - 1) and s.me(t - 1).get("weapon") not in NOT_GUNS
            and any(get_path(e, "detail.kind") == "ammo" for e in s.events(t, "pickup", source=AGENT))]


def gate_tac_reload(s: Stream, P: Params, cfg: dict) -> list[int]:
    """A reload starts with rounds still in the magazine: reload_active rises, the weapon is a gun and the magazine at
    the previous observation is above 0 and below its size."""
    out = []
    for t in range(1, len(s)):
        if not s.get(t, "extra.reload_active") or s.get(t - 1, "extra.reload_active"):
            continue
        m0, size = num(s.me(t - 1).get("ammo_mag")), num(s.get(t - 1, "extra.mag_size"))
        if s.me(t - 1).get("weapon") in NOT_GUNS or m0 is None or size is None:
            continue
        if 0 < m0 < size:
            out.append(t)
    return out


# ====================================================================== oracles

def oracle_fist_head_zero(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A fist head hit by the agent that removes less than the shipped head damage although the target is still alive
    at the end of the step. MELEE.damage 18 times MELEE.headMult 1.5, rounded, is 27 and Actor.applyDamage deals all
    of it to a target with enough shield plus health."""
    want = num(P.need("melee.head_damage"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        for e in s.events(t, "damage_dealt", source=AGENT):
            a = num(e.get("amount"))
            tgt = s.actor(t, e.get("target"))
            if (get_path(e, "detail.weapon") == "melee" and get_path(e, "detail.headshot") is True
                    and a is not None and a < want and tgt is not None and tgt.get("alive")):
                out.append(_f(s, t, AGENT, "fist_head_zero", target=e.get("target"), amount=a, expected=want))
    return out


def oracle_fist_rate(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Two agent fist swings closer together than the shipped cooldown allows. MELEE.rpm 150 is a 0.4 s cooldown, which
    is 3 control steps of 8 ticks at 1/60 s, so a gap of 0 steps (two swings in one step), 1 or 2 steps cannot occur
    in the game. Only swings of one life are compared."""
    gap_min = int(P.need("melee.min_gap_steps"))
    out: list[Firing] = []
    last: tuple[int, Any] | None = None
    for t in range(1, len(s)):
        swings = [e for e in s.events(t, "weapon_fired", source=AGENT) if get_path(e, "detail.melee") is True]
        if not swings:
            continue
        life = s.life_id(t)
        if len(swings) > 1:
            out.append(_f(s, t, AGENT, "fist_rate", gap=0, swings=len(swings)))
        if last is not None and last[1] == life and t - last[0] < gap_min:
            out.append(_f(s, t, AGENT, "fist_rate", gap=t - last[0]))
        last = (t, life)
    return out


def oracle_item_repick(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The agent picks up the same world item twice (the game removes an item when it is picked up)."""
    seen: set = set()
    out: list[Firing] = []
    for t in range(1, len(s)):
        for e in s.events(t, "pickup", source=AGENT):
            tid = e.get("target")
            if tid is None:
                continue
            if tid in seen:
                out.append(_f(s, t, AGENT, "item_repicked", item=tid))
            seen.add(tid)
    return out


def oracle_reserve_over(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The reserve of the held weapon's ammo type is above the shipped reserve cap (Inventory.addAmmo clamps to it)."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        w = s.me(t).get("weapon")
        cap = num(P.get(f"weapons.{w}.reserve_max")) if isinstance(w, str) else None
        r = num(s.me(t).get("ammo_reserve"))
        if cap is not None and r is not None and r > cap:
            out.append(_f(s, t, AGENT, "reserve_over_cap", weapon=w, reserve=r, cap=cap))
    return out


def oracle_reload_dup(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The rounds of the held weapon (magazine plus reserve) rise with no pickup, no weapon change and no slot change.
    A reload only moves rounds from the reserve to the magazine, a shot only lowers the sum."""
    out: list[Firing] = []
    for t in range(1, len(s)):
        a, b = s.me(t - 1), s.me(t)
        if not (s.alive(t - 1) and s.alive(t)) or a.get("weapon") != b.get("weapon") or a.get("weapon") in NOT_GUNS:
            continue
        if s.get(t - 1, "extra.slots") != s.get(t, "extra.slots") or s.events(t, ("pickup", "round_start", "respawn")):
            continue
        m0, r0, m1, r1 = (num(a.get("ammo_mag")), num(a.get("ammo_reserve")), num(b.get("ammo_mag")), num(b.get("ammo_reserve")))
        if None in (m0, r0, m1, r1):
            continue
        if m1 + r1 > m0 + r0:
            out.append(_f(s, t, AGENT, "rounds_gained", before=m0 + r0, after=m1 + r1))
    return out


for _n, _fn in (("XO_GUN_HIT_V2", gate_gun_hit_v2), ("XO_HEADSHOT_HIT_V2", gate_headshot_hit_v2), ("XO_FIST_HIT", gate_fist_hit),
                ("XO_FIST_HEAD", gate_fist_head), ("XO_LANDED", gate_landed), ("XO_WEAPON_PICKUP", gate_weapon_pickup),
                ("XO_AMMO_PICKUP", gate_ammo_pickup), ("XO_TAC_RELOAD", gate_tac_reload)):
    register_gate(_n, _fn, replace=True)
for _n, _fn in (("XO_FIST_HEAD_ZERO", oracle_fist_head_zero), ("XO_FIST_RATE", oracle_fist_rate),
                ("XO_ITEM_REPICK", oracle_item_repick), ("XO_RESERVE_OVER", oracle_reserve_over),
                ("XO_RELOAD_DUP", oracle_reload_dup)):
    register_oracle(_n, _fn, replace=True)
