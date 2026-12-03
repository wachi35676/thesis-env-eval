"""Cube (2005) gates and oracles for the bug round of 2026-12-03 (bug worker, Sonnet). New file, the November custom.py is untouched.

Everything reads the authoritative observation of the CLEAN hook only (no hook addition): pickup events carry detail.item_type and detail.ent,
hit/damage_dealt/kill events carry the target actor id and an amount, self.weapon, extra.ammo_all, extra.armourtype, extra.frags,
extra.numkilled, extra.onfloor.

Gates
  CU_PICK     own pickup events with detail.item_type in cfg ``types``. cfg ``min_count``, ``window_s``, ``same_life`` as the shared event gates.
  CU_HITX     the shared DMG (cfg event damage_dealt) or KIL (cfg ``kill`` true) gate with two extra placement filters read from the observation:
              ``airborne`` True (extra.onfloor false at the start AND the end of the step) and ``max_hp`` (self.hp at the start of the step at or below).
              All shared filters (weapons, min_dist, max_dist, min_count, window_s, same_life) work as in gates.py.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _agent_event_steps, _count_passes
from ufa.bugs.stream import Stream, num

_SHARED = ("weapons", "min_dist", "max_dist", "min_self_speed", "crouched")


def _item(e: dict) -> int | None:
    d = e.get("detail")
    return int(d["item_type"]) if isinstance(d, dict) and d.get("item_type") is not None else None


def gate_pick(s: Stream, P, cfg: dict) -> list[int]:
    types = {int(x) for x in cfg["types"]}
    hits = [t for t in range(1, len(s)) for e in s.events(t, "pickup", source=AGENT) if _item(e) in types]
    return _count_passes(s, hits, cfg)


def gate_hitx(s: Stream, P, cfg: dict) -> list[int]:
    base = {k: v for k, v in cfg.items() if k in _SHARED}
    kill = bool(cfg.get("kill"))
    steps = _agent_event_steps(s, "kill" if kill else "damage_dealt", base, need_live_target=not kill)
    keep = []
    for t in steps:
        if cfg.get("airborne"):
            if s.extra(t - 1, "onfloor") is not False or s.extra(t, "onfloor") is not False:
                continue
        if cfg.get("max_hp") is not None:
            h = num(s.me(t - 1).get("hp"))
            if h is None or h > float(cfg["max_hp"]):
                continue
        keep.append(t)
    keep = sorted(set(keep))
    sub = {k: v for k, v in cfg.items() if k in ("min_count", "window_s", "same_life")}
    return _count_passes(s, keep, sub)


register_gate("CU_PICK", gate_pick, replace=True)
register_gate("CU_HITX", gate_hitx, replace=True)


# ================================================================== oracles (written and committed before their first run)
#  CU_DMGRES  a shotgun hit of the agent whose amount leaves residue r modulo 10 (the game's shotgun amounts are multiples of 10: 10 damage per ray) with
#             r in 1..7 and (r AND cfg bit) non zero. Judged only on steps where the agent fired the shotgun and nothing else, held the shotgun at both
#             ends of the step (so a rocket splash of an earlier shot cannot be read as a shotgun hit).
#  CU_RISE    the agent's own value of cfg channel (hp, armor, sg, rl, cg) is higher than the authoritative events explain, by u in 1..7 with
#             (u AND cfg bit) non zero. hp: previous minus the health part of every damage_taken. armor: previous minus the armour part. sg, rl, cg:
#             previous minus the agent's weapon_fired events of that gun. Judged only on plain steps (alive at both ends, no death, respawn,
#             level_change, no pickup of the agent) with at most one agent damage_dealt event and at most one agent kill event, so an additive cause
#             that acts once per event decodes by its bit.
#  CU_FRAGS   extra.frags below extra.numkilled (the game assigns frags = numkilled at every monster death, monster.cpp monsterpain). Fires when the
#             deficit grows.
_GUN = {"sg": "shotgun", "rl": "rocketlauncher", "cg": "chaingun", "ri": "rifle"}   # "ri" added 2026-12-03 for the P causes written after the first conflict tests (disclosed)


def _plain_step(s: Stream, t: int) -> bool:
    if not (s.alive(t - 1) and s.alive(t)):
        return False
    for e in s.obs(t).get("events") or []:
        if isinstance(e, dict) and (e.get("type") in ("respawn", "death", "level_change") or (e.get("type") == "pickup" and e.get("source") == AGENT)):
            return False
    return True


def _fd(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def oracle_dmgres(s: Stream, P, cfg: dict) -> list[Firing]:
    bit = int(cfg["bit"])
    out = []
    for t in range(1, len(s)):
        fired = [str((e.get("detail") or {}).get("weapon")) for e in s.events(t, "weapon_fired", source=AGENT)]
        if not fired or any(w != "shotgun" for w in fired):
            continue
        if s.me(t - 1).get("weapon") != "shotgun" or s.me(t).get("weapon") != "shotgun":
            continue
        for e in s.events(t, "damage_dealt", source=AGENT):
            a = num(e.get("amount"))
            if a is None or a != int(a):
                continue
            r = int(a) % 10
            if 1 <= r <= 7 and (r & bit):
                out.append(_fd(s, t, "dmg_residue", amount=a, residue=r, bit=bit))
    return out


def _channel(s: Stream, t: int, ch: str):
    if ch == "hp":
        return num(s.me(t).get("hp"))
    if ch == "armor":
        return num(s.me(t).get("armor"))
    return num((s.extra(t, "ammo_all") or {}).get(_GUN[ch]))


def oracle_rise(s: Stream, P, cfg: dict) -> list[Firing]:
    ch, bit = str(cfg["channel"]), int(cfg["bit"])
    out = []
    for t in range(1, len(s)):
        if not _plain_step(s, t):
            continue
        if len(s.events(t, "damage_dealt", source=AGENT)) > 1 or len(s.events(t, "kill", source=AGENT)) > 1:
            continue
        a, b = _channel(s, t - 1, ch), _channel(s, t, ch)
        if a is None or b is None:
            continue
        if ch == "hp":
            exp = a - sum(num((e.get("detail") or {}).get("health")) or 0 for e in s.events(t, "damage_taken", target=AGENT))
        elif ch == "armor":
            exp = a - sum(num((e.get("detail") or {}).get("armour")) or 0 for e in s.events(t, "damage_taken", target=AGENT))
        else:
            exp = a - sum(1 for e in s.events(t, "weapon_fired", source=AGENT) if (e.get("detail") or {}).get("weapon") == _GUN[ch])
        u = int(round(b - exp))
        if 1 <= u <= 7 and (u & bit):
            out.append(_fd(s, t, "rise_" + ch, prev=a, now=b, expected=exp, u=u, bit=bit))
    return out


def oracle_frags(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    prev = 0
    for t in range(0, len(s)):
        f, k = num(s.extra(t, "frags")), num(s.extra(t, "numkilled"))
        if f is None or k is None:
            continue
        d = int(k - f)
        if d > prev and d > 0:
            out.append(_fd(s, t, "frags_deficit", frags=f, numkilled=k, deficit=d))
        prev = max(d, 0)
    return out


register_oracle("CU_DMGRES", oracle_dmgres, replace=True)
register_oracle("CU_RISE", oracle_rise, replace=True)
register_oracle("CU_FRAGS", oracle_frags, replace=True)


# ================================================================== oracle CU_RISE2 (added 2026-12-03 after the first trigger runs, disclosed)
# The v1 oracle CU_RISE judged a step 'plain' when the step itself held no pickup of the agent. The first disarmed trigger run showed that the game
# applies a health pickup one step AFTER the pickup event (the server acknowledgement), so a natural +6 appeared one step later and the v1 hp oracle
# fired disarmed. CU_RISE2 is the same oracle with the agent pickup exclusion widened to the steps t-3 to t. The v1 oracle and every v1 cause
# (ids ending 11, 12, 13, 14) are dropped unused for classification, the v2 causes (ids 2x) carry this oracle.
def oracle_rise2(s: Stream, P, cfg: dict) -> list[Firing]:
    base = oracle_rise(s, P, cfg)
    pick = [t for t in range(len(s)) if any(e.get("type") == "pickup" and e.get("source") == AGENT for e in (s.obs(t).get("events") or []))]
    out = []
    for f in base:
        if any(f.step - 3 <= p <= f.step for p in pick):
            continue
        out.append(f)
    return out


register_oracle("CU_RISE2", oracle_rise2, replace=True)


# ================================================================== oracle CU_FRAGS2 (added 2026-12-03 after the step 3 clean suite, disclosed)
# The v3 oracle CU_FRAGS (frags below numkilled) fired once in the 54 clean step 3 episodes: the random body killed itself with its own rocket and the
# game's suicide rule (clientgame.cpp selfdamage actor -1: --player1->frags) lowers frags below numkilled. CU_FRAGS2 judges only steps where the agent is alive at
# both ends and the step holds no death, respawn or level_change, so a suicide step is never read. The v3 cause CU-KIL-21 is dropped (clean suite firing),
# CU-KIL-31 is the same patch with this oracle, a NEW candidate added after the numbers.
def oracle_frags2(s: Stream, P, cfg: dict) -> list[Firing]:
    out = []
    prev = 0
    for t in range(1, len(s)):
        f, k = num(s.extra(t, "frags")), num(s.extra(t, "numkilled"))
        if f is None or k is None:
            continue
        d = max(int(k - f), 0)
        if _plain_step(s, t) and d > prev:
            out.append(_fd(s, t, "frags_deficit", frags=f, numkilled=k, deficit=d))
        prev = d
    return out


register_oracle("CU_FRAGS2", oracle_frags2, replace=True)
