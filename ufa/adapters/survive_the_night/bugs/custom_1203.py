"""Gates and oracles for the Survive The Night bug set of 2026-12-03 (BUG-WORKER-BRIEF-2026-12-03).

Registered with ``ufa.bugs`` next to the November ``custom.py`` (which this file never edits). Every function reads
the canonical observation stream only, never the armed list. Each oracle watches ONE symptom channel with filters
that keep it disjoint from the other oracles, so that no cause's symptom is read as another's.

Facts the code leans on (all from the shipped game, commit 9e32eb4, file and line in params_2026-12-03.json):
a hit event carries detail.headshot, .melee, .ztype, .hostile, .fire; a restart (the game's own one life restart)
shows as a ``round_start`` event on the first step of the new life; ztype 0 is Walker and 1 is Runner, every other
kind is a special; the passive heal starts HEAL_DELAY (8 s) after the last damage and gives 0.4 hp per second.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, dist, get_path, num

STEP_S = 1.0 / 7.5
SPECIAL_EXCLUDE = (0, 1)


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def _restart(s: Stream, t: int) -> bool:
    return bool(s.events(t, "round_start"))


def _own_hits(s: Stream, t: int) -> list[dict]:
    return [e for e in s.events(t, "hit", source=AGENT) if get_path(e, "detail.hostile") is True]


def _hit_dist(s: Stream, t: int, e: dict) -> float | None:
    me, a = s.pos(t - 1), s.actor(t - 1, e.get("target"))
    if me is None or a is None:
        return None
    from ufa.bugs.stream import vec3
    p = vec3(a.get("pos"))
    return None if p is None else dist(me, p)


def _special(e: dict) -> bool:
    z = get_path(e, "detail.ztype")
    return isinstance(z, int) and z not in SPECIAL_EXCLUDE


# ------------------------------------------------------------------ gates
def gate_hit(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a hit on one of the dead. cfg: head (True/False), melee (default False: a ranged hit),
    special (True: only the special kinds), min_dist, max_dist (agent to target at the start of the step)."""
    out = []
    for t in range(1, len(s)):
        for e in _own_hits(s, t):
            d = e.get("detail") or {}
            if cfg.get("head") is not None and bool(d.get("headshot")) != bool(cfg["head"]):
                continue
            if bool(d.get("melee")) != bool(cfg.get("melee", False)):
                continue
            if cfg.get("special") and not _special(e):
                continue
            if cfg.get("ztype") is not None and get_path(e, "detail.ztype") != cfg["ztype"]:
                continue
            if d.get("fire"):
                continue
            if "min_dist" in cfg or "max_dist" in cfg:
                dd = _hit_dist(s, t, e)
                if dd is None or dd < float(cfg.get("min_dist", 0)) or dd > float(cfg.get("max_dist", 1e9)):
                    continue
            out.append(t)
            break
    return out


def gate_kill(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent lands a killing blow. cfg: melee (True: with the knife), hp_below (the agent's lower health of the
    step's two ends is below this), nth_in_life (this is at least the n-th kill of the life)."""
    out, n, last = [], 0, None
    for t in range(1, len(s)):
        life = s.life_id(t)
        if life != last:
            n, last = 0, life
        for e in s.events(t, "kill", source=AGENT):
            n += 1
            if cfg.get("melee") and get_path(e, "detail.melee") is not True:
                continue
            if "hp_below" in cfg:
                h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
                if h0 is None or h1 is None or min(h0, h1) >= float(cfg["hp_below"]):
                    continue
            if n < int(cfg.get("nth_in_life", 1)):
                continue
            out.append(t)
            break
    return out


def gate_quiet(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent was hurt, then went ``steps`` control steps (default 75, 10 s) without any damage in the same life
    while below full health. Passes at every step where that holds."""
    need = int(cfg.get("steps", 75))
    out, last_dmg, life0 = [], None, None
    for t in range(1, len(s)):
        life = s.life_id(t)
        if life != life0:
            last_dmg, life0 = None, life
        if s.events(t, "damage_taken", target=AGENT):
            last_dmg = t
        if last_dmg is not None and t - last_dmg > need and s.alive(t):
            hp, mx = num(s.me(t).get("hp")), num(s.me(t).get("hp_max"))
            if hp is not None and mx is not None and hp < mx:
                out.append(t)
    return out


register_gate("STN_HIT", gate_hit, replace=True)
register_gate("STN_KILL", gate_kill, replace=True)
register_gate("STN_QUIET", gate_quiet, replace=True)


# ------------------------------------------------------------------ oracles
def oracle_zero(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A hit that took nothing off the target's health although the target stands unchanged. cfg: head, melee."""
    out = []
    for t in range(1, len(s)):
        if _restart(s, t):
            continue
        for e in _own_hits(s, t):
            d = e.get("detail") or {}
            if d.get("fire") or bool(d.get("headshot")) != bool(cfg.get("head", False)) \
                    or bool(d.get("melee")) != bool(cfg.get("melee", False)):
                continue
            a0, a1 = s.actor(t - 1, e.get("target")), s.actor(t, e.get("target"))
            h0, h1 = (num(a0.get("hp")) if a0 else None), (num(a1.get("hp")) if a1 else None)
            if h0 is None or h1 is None:
                continue
            if num(e.get("amount")) == 0 and abs(h1 - h0) < 1e-6:
                out.append(_f(s, t, "hit_no_damage", target=e.get("target"), head=bool(d.get("headshot")), melee=bool(d.get("melee"))))
    return out


def oracle_heal(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A hit on a special kind after which the target has MORE health than before the step."""
    out = []
    for t in range(1, len(s)):
        if _restart(s, t):
            continue
        for e in _own_hits(s, t):
            if not _special(e) or (e.get("detail") or {}).get("fire"):
                continue
            a0, a1 = s.actor(t - 1, e.get("target")), s.actor(t, e.get("target"))
            h0, h1 = (num(a0.get("hp")) if a0 else None), (num(a1.get("hp")) if a1 else None)
            if h0 is not None and h1 is not None and h1 > h0 + 1e-6:
                out.append(_f(s, t, "hit_healed_target", target=e.get("target"), before=h0, after=h1))
    return out


def _silent_hp_loss(s: Stream, t: int) -> tuple[float, float] | None:
    """(hp before, hp after) when the agent lost more than 1.5 hp on step t with no damage_taken event, else None.
    (2026-12-03 03:50: the first version tested the loss with the inequality the wrong way round, so it could never
    return a loss. The written definition, a loss of more than 1.5 hp with no damage event, is unchanged. Found when
    STN-HAZ-02's armed run showed the loss in the stream and the oracle silent; the committed text is in git history.)"""
    if _restart(s, t) or not (s.alive(t - 1) and s.alive(t)):
        return None
    if s.extra(t - 1, "downed") is not False or s.extra(t, "downed") is not False:
        return None
    if s.events(t, "damage_taken", target=AGENT):
        return None
    h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
    if h0 is None or h1 is None:
        return None
    return (h0, h1) if h1 < h0 - 1.5 else None


def oracle_hp_loss(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The agent loses health with no damage event. cfg: on = "kill" (a step with an own kill) or "hit" (an own hit
    and no kill in the step)."""
    out = []
    for t in range(1, len(s)):
        kills = bool(s.events(t, "kill", source=AGENT))
        hits = bool(_own_hits(s, t))
        if cfg.get("on") == "kill" and not kills:
            continue
        if cfg.get("on") == "hit" and not (hits and not kills):
            continue
        r = _silent_hp_loss(s, t)
        if r:
            out.append(_f(s, t, "silent_hp_loss", before=r[0], after=r[1]))
    return out


def _gun_steady(s: Stream, t: int) -> bool:
    if _restart(s, t) or not (s.alive(t - 1) and s.alive(t)):
        return False
    if s.me(t - 1).get("weapon") != s.me(t).get("weapon"):
        return False
    return not (s.extra(t - 1, "reloading") or s.extra(t, "reloading"))


def oracle_mag_vanish(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The magazine of the weapon in hand fell with no shot, no reload and no weapon change."""
    out = []
    for t in range(1, len(s)):
        if not _gun_steady(s, t) or s.events(t, "weapon_fired"):
            continue
        m0, m1 = num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag"))
        if m0 is not None and m1 is not None and m1 < m0:
            out.append(_f(s, t, "magazine_vanished", before=m0, after=m1))
    return out


def oracle_res_vanish(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Reserve ammunition of the weapon in hand fell with no reload and no weapon change."""
    out = []
    for t in range(1, len(s)):
        if not _gun_steady(s, t):
            continue
        r0, r1 = num(s.me(t - 1).get("ammo_reserve")), num(s.me(t).get("ammo_reserve"))
        if r0 is not None and r1 is not None and r1 < r0:
            out.append(_f(s, t, "reserve_vanished", before=r0, after=r1))
    return out


def oracle_stamina(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Stamina fell by 8 or more on a step with an own hit, with no jump input, no sprint and the feet on the ground."""
    out = []
    for t in range(1, len(s)):
        if _restart(s, t) or not (s.alive(t - 1) and s.alive(t)) or not _own_hits(s, t):
            continue
        if s.action(t).get("jump") or s.extra(t, "sprinting") or s.extra(t - 1, "sprinting"):
            continue
        a0, a1 = num(s.extra(t - 1, "stamina")), num(s.extra(t, "stamina"))
        if a0 is not None and a1 is not None and a1 < a0 - 8:
            out.append(_f(s, t, "stamina_drained", before=a0, after=a1))
    return out


def oracle_swap(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The weapon in hand changed with no next_weapon input."""
    out = []
    for t in range(1, len(s)):
        if _restart(s, t) or not (s.alive(t - 1) and s.alive(t)):
            continue
        if s.action(t).get("next_weapon"):
            continue
        w0, w1 = s.me(t - 1).get("weapon"), s.me(t).get("weapon")
        if w0 is not None and w1 is not None and w0 != w1:
            out.append(_f(s, t, "weapon_changed_by_itself", before=w0, after=w1))
    return out


def oracle_noregen(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Health below full, no damage for ``quiet_steps`` (default 90, 12 s: the heal has run 4 s by then), not downed,
    and health has not risen over the last ``window`` (default 15) steps."""
    quiet = int(cfg.get("quiet_steps", 90))
    win = int(cfg.get("window", 15))
    out, last_dmg, life0 = [], None, None
    for t in range(1, len(s)):
        life = s.life_id(t)
        if life != life0:
            last_dmg, life0 = None, life
        if s.events(t, "damage_taken", target=AGENT) or _restart(s, t):
            last_dmg = t if not _restart(s, t) else None
        if last_dmg is None or t - last_dmg < quiet + win or t < win or not s.alive(t):
            continue
        if any(s.extra(u, "downed") is not False for u in (t - win, t)):
            continue
        if any(s.events(u, "pickup") for u in range(t - win, t + 1)):
            continue
        hp, mx, hp_old = num(s.me(t).get("hp")), num(s.me(t).get("hp_max")), num(s.me(t - win).get("hp"))
        if hp is not None and mx is not None and hp_old is not None and hp < mx - 0.5 and hp <= hp_old + 1e-6:
            out.append(_f(s, t, "no_passive_heal", hp=hp, hp_before=hp_old))
    return out


register_oracle("STN_ZERO", oracle_zero, replace=True)
register_oracle("STN_HEAL", oracle_heal, replace=True)
register_oracle("STN_HPLOSS", oracle_hp_loss, replace=True)
register_oracle("STN_MAGVAN", oracle_mag_vanish, replace=True)
register_oracle("STN_RESVAN", oracle_res_vanish, replace=True)
register_oracle("STN_STAMINA", oracle_stamina, replace=True)
register_oracle("STN_SWAP", oracle_swap, replace=True)
register_oracle("STN_NOREGEN", oracle_noregen, replace=True)


def gate_empty_reload(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent empties a magazine by its own fire (mag above 0 to 0 on a step with its own shot, weapon unchanged)
    and later in the same life a reload starts (extra.reloading rises) with reserve left. Reads ``extra.reloading``,
    which the shipped adapter always publishes (the shared AMM gate needs bug_obs, which clean CORE streams lack)."""
    empt = []
    for t in range(1, len(s)):
        m0, m1 = s.me(t - 1).get("ammo_mag"), s.me(t).get("ammo_mag")
        if (isinstance(m0, int) and isinstance(m1, int) and m0 > 0 and m1 == 0 and s.events(t, "weapon_fired")
                and s.me(t - 1).get("weapon") == s.me(t).get("weapon")):
            empt.append(t)
    out = []
    for t in range(1, len(s)):
        if s.extra(t, "reloading") and not s.extra(t - 1, "reloading"):
            res = s.me(t - 1).get("ammo_reserve")
            if isinstance(res, (int, float)) and res > 0 and any(e <= t and s.life_id(e) == s.life_id(t) for e in empt):
                out.append(t)
    return out


register_gate("STN_EMPTY_RELOAD", gate_empty_reload, replace=True)


def oracle_mag_drop(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The magazine of the weapon in hand fell by more rounds than the agent fired on the step (own weapon_fired events
    that are not melee), with no reload and no weapon change. (Written 2026-12-03 04:05 as the oracle of STN-AMM-03, after
    STN-AMM-02's oracle, which needs a step with no shot, proved unable to see an effect that happens on the killing shot.)"""
    out = []
    for t in range(1, len(s)):
        if not _gun_steady(s, t):
            continue
        shots = sum(1 for e in s.events(t, "weapon_fired", source=AGENT) if get_path(e, "detail.melee") is not True)
        m0, m1 = num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag"))
        if m0 is not None and m1 is not None and m0 - m1 > shots + 1e-9:
            out.append(_f(s, t, "magazine_drained", before=m0, after=m1, shots=shots))
    return out


register_oracle("STN_MAGDROP", oracle_mag_drop, replace=True)


def oracle_hp_gain(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The agent gained more than 1.5 hp on a step with no pickup, no restart, alive and up at both ends (the passive heal
    gives 0.4 hp per second, so 0.05 per step). Written 2026-12-03 05:50 for STN-DMG-05."""
    out = []
    for t in range(1, len(s)):
        if _restart(s, t) or not (s.alive(t - 1) and s.alive(t)) or s.events(t, "pickup"):
            continue
        if s.extra(t - 1, "downed") is not False or s.extra(t, "downed") is not False:
            continue
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is not None and h1 is not None and h1 > h0 + 1.5:
            out.append(_f(s, t, "hp_gained", before=h0, after=h1))
    return out


def oracle_res_gain(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """Reserve ammunition of the weapon in hand rose with no pickup, no reload and no weapon change. Written 2026-12-03 05:50
    for STN-AMM-04."""
    out = []
    for t in range(1, len(s)):
        if not _gun_steady(s, t) or s.events(t, "pickup"):
            continue
        r0, r1 = num(s.me(t - 1).get("ammo_reserve")), num(s.me(t).get("ammo_reserve"))
        if r0 is not None and r1 is not None and r1 > r0:
            out.append(_f(s, t, "reserve_gained", before=r0, after=r1))
    return out


register_oracle("STN_HPGAIN", oracle_hp_gain, replace=True)
register_oracle("STN_RESGAIN", oracle_res_gain, replace=True)


def oracle_teleport(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The agent moved more than 3 m horizontally in one control step, alive at both ends, no restart. The walk speed is
    4.6 m/s (shared/constants.js WALK_SPEED), 0.61 m per step, and sprint is outside the contract. Written 2026-12-03 06:25
    for STN-RP-07."""
    import math
    out = []
    for t in range(1, len(s)):
        if _restart(s, t) or not (s.alive(t - 1) and s.alive(t)):
            continue
        p0, p1 = s.pos(t - 1), s.pos(t)
        if p0 is None or p1 is None:
            continue
        d = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        if d > 3.0:
            out.append(_f(s, t, "teleported", metres=round(d, 3)))
    return out


register_oracle("STN_TELEPORT", oracle_teleport, replace=True)
