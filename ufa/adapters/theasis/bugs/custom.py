"""Per-game gates and oracles for the Theasis armed set (rollout 2026-11-08).

Registered with ``ufa.bugs`` (API.md section 6). Every gate and oracle reads the
canonical observation only, uses game time only, never reads the armed list, and names
the trigger body from the game's own data. Rule values come from ``params.json``.

In Theasis only the agent's shots damage or destroy an enemy (engine.js onPointerDown is
the only place enemy health falls), so enemy deaths and the village gate are the agent's
own steps.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _non_skeleton_dead(s: Stream, t: int) -> int:
    return sum(1 for a in s.obs(t).get("actors") or []
               if isinstance(a, Mapping) and a.get("monster") != "skeleton" and a.get("alive") is False)


def _gate_open(s: Stream, t: int) -> bool:
    return s.extra(t, "gate_open") is True


# ---------------------------------------------------------------------- gates

def gate_gate_kills(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The step at which the agent has destroyed all non-skeleton enemies (the gate rule's
    count, engine.js lines 175 to 191), and every later step."""
    n = int(P.need("gate.non_skeleton"))
    return [t for t in range(1, len(s)) if _non_skeleton_dead(s, t) >= n]


def gate_ammo_pickup(s: Stream, P: Params, cfg: dict) -> list[int]:
    """Steps at which the agent takes an ammunition pack (a pickup event naming one)."""
    names = set((P.get("ammo_pickups") or {}).keys())
    return [t for t in range(1, len(s)) if any(str(e.get("target")) in names for e in s.events(t, "pickup"))]


def gate_empty_press(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent emptied its weapon by its own fire (an own shot that left the magazine at
    0) and later presses fire again with that weapon still empty."""
    out = []
    emptied: set[Any] = set()
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1), s.me(t)
        w = m0.get("weapon")
        if (w in emptied and m0.get("ammo_mag") == 0 and m1.get("weapon") == w
                and (s.action(t) or {}).get("fire")):
            out.append(t)
        if s.events(t, "weapon_fired", source=AGENT) and m1.get("ammo_mag") == 0 and m1.get("weapon") == w:
            emptied.add(w)
    return out


# ---------------------------------------------------------------------- oracles

def oracle_dmg_rule(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Each hit by the agent takes the weapon's damage (engine.js line 339). An enemy still
    alive after the step lost exactly that, one destroyed may have had less left. cfg
    ``gate`` "open" or "closed" restricts the check to steps that began with the village
    gate in that state, cfg ``weapons`` to the agent's weapon at the start of the step."""
    ws = {str(w) for w in cfg.get("weapons") or []}
    want_open = {"open": True, "closed": False}.get(str(cfg.get("gate")))
    out: list[Firing] = []
    for t in range(1, len(s)):
        if want_open is not None and _gate_open(s, t - 1) != want_open:
            continue
        w = s.weapon_at_start(t)
        if ws and str(w) not in ws:
            continue
        dmg = num(P.weapon(w).get("damage"))
        if dmg is None:
            continue
        for e in s.events(t, "damage_dealt"):
            if e.get("source") != AGENT:
                continue
            amt = num(e.get("amount"))
            if amt is None:
                continue
            a1 = s.actor(t, e.get("target"))
            alive_after = a1 is not None and a1.get("alive") is True
            if (amt != dmg) if alive_after else (amt > dmg):
                out.append(_f(s, t, AGENT, "hit_damage", weapon=w, amount=amt, expected=dmg,
                              target=e.get("target"), alive_after=alive_after))
    return out


def oracle_gate(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Once all non-skeleton enemies are destroyed the village gate is open by the end of
    that step (the rule runs every frame). Fires once."""
    n = int(P.need("gate.non_skeleton"))
    for t in range(1, len(s)):
        if _non_skeleton_dead(s, t) >= n and not _gate_open(s, t):
            return [_f(s, t, AGENT, "gate_closed", destroyed=_non_skeleton_dead(s, t), needed=n)]
    return []


def oracle_pickup_ammo(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """An ammunition pack adds its own amount to its own weapon slot (character.js ammoUp).
    Steps where that weapon is in hand and fired, or fire was pressed, are skipped (a shot
    also moves it)."""
    table = P.get("ammo_pickups") or {}
    out: list[Firing] = []
    for t in range(1, len(s)):
        names = [str(e.get("target")) for e in s.events(t, "pickup") if str(e.get("target")) in table]
        if not names:
            continue
        a0, a1 = s.extra(t - 1, "ammo_all"), s.extra(t, "ammo_all")
        if not (isinstance(a0, list) and isinstance(a1, list)):
            continue
        add: dict[int, float] = {}
        for nm in names:
            slot, amount = table[nm]
            add[int(slot)] = add.get(int(slot), 0) + float(amount)
        cur = s.extra(t - 1, "weapon_index")
        for slot, amount in add.items():
            # Amendment 2026-11-08 (clean suite firing, random group 17605 step 280): a shot in the
            # same step as the pickup lowers the slot by one, and the hook derives weapon_fired only
            # when the magazine fell over the step, so a fire press in the step also skips it.
            if slot == cur and (s.events(t, "weapon_fired", source=AGENT) or (s.action(t) or {}).get("fire")):
                continue
            if slot >= len(a0) or slot >= len(a1):
                continue
            if a1[slot] - a0[slot] != amount:
                out.append(_f(s, t, AGENT, "ammo_pickup", slot=slot, before=a0[slot], after=a1[slot],
                              expected=a0[slot] + amount, packs=names))
    return out


register_gate("TH_GATE_KILLS", gate_gate_kills)
register_gate("TH_AMMO_PICKUP", gate_ammo_pickup)
register_gate("TH_EMPTY_PRESS", gate_empty_press)
register_oracle("TH_DMG_RULE", oracle_dmg_rule)
register_oracle("TH_GATE", oracle_gate)
register_oracle("TH_PICKUP_AMMO", oracle_pickup_ammo)
