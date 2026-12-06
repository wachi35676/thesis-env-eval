"""Strict rework gates and oracles for Survive The Night (2026-12-06, student ruling: a P or RP gate must rest on an order the
game's own source enforces, never on a patch counter or flag).

Written from the game's source (clean tree D:/fps-slr/adapters/work/R26731/src, commit 9e32eb4) and the CORE DEV streams only
(it0 groups 473001..473003 and the verification DEV group 473019). Committed, with its hash in state.json, BEFORE the fresh block
that classes the new candidates runs. Never edits an earlier module.

Game facts the gates lean on (cited in the results file):
- every life is a new run: death ends it and the next life starts on day 1 with the starting kit, 36 rounds of 9mm in reserve
  (server/game/survivors.js starterKit, run.js startGame), seen in every DEV life (coach 9, reflex_v3 34, random 23 lives);
- the pistol magazine holds 12 (shared/weapons/pistol.js:7) and only goes down by firing (shared/playersim.js:621);
- the 9mm reserve only goes down when a reload finishes (shared/playersim.js:598..614, take = 12 minus the magazine at most),
  and a reload only starts below a full magazine with reserve left (shared/playersim.js:582). So reserve <= 24 needs one
  finished reload, <= 12 two, 0 three, each after firing;
- the passive heal only runs when health is below maximum and more than HEAL_DELAY (8 s, Standard difficulty healDelay 1) has
  passed since the last damage (server/game/survivors.js:262, shared/constants.js:79). Health starts at maximum at spawn;
- a pistol round does 30, x3 on the head (shared/weapons/pistol.js:7, server/combat.js:194..200), a Walker has 110 health
  (shared/defs/zombies.js:53), so a pistol kill of a Walker needs earlier damage on it;
- a slot change goes through switchSlot (shared/playersim.js:275), the knife is a starter tool in slot 2.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num
from ufa.adapters.survive_the_night.bugs import custom_1203 as base
from ufa.adapters.survive_the_night.bugs import custom_1207 as c7

PISTOL_ID = 55


def _f(s: Stream, t: int, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=AGENT, check=check, detail=detail)


def _pistol_both(s: Stream, t: int) -> bool:
    return s.me(t - 1).get("weapon") == "Pistol" == s.me(t).get("weapon")


def _up_both(s: Stream, t: int) -> bool:
    return bool(s.alive(t - 1) and s.alive(t) and s.extra(t - 1, "downed") is False and s.extra(t, "downed") is False)


def _res(s: Stream, t: int) -> float | None:
    return num(s.me(t).get("ammo_reserve"))


# ------------------------------------------------------------------ gates
def gate_reload_done(s: Stream, P: Params, cfg: dict) -> list[int]:
    """A pistol reload finishes on the step (extra.reloading falls, Pistol in hand at both ends, magazine rose), no pickup on the
    step, reserve before at most res_max (default 36). tax (int): also the reserve after the take is at least this
    (reserve before minus (12 minus magazine before) >= tax), which the reload-tax patch needs."""
    rmax = float(cfg.get("res_max", 36))
    tax = cfg.get("tax")
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not (s.extra(t - 1, "reloading") and not s.extra(t, "reloading")):
            continue
        if not _pistol_both(s, t) or s.events(t, "pickup"):
            continue
        m0, m1, r0 = num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag")), _res(s, t - 1)
        if m0 is None or m1 is None or r0 is None or m1 <= m0 or r0 > rmax:
            continue
        if tax is not None and r0 - (12 - m0) < float(tax):
            continue
        out.append(t)
    return out


def gate_ammo_state(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The pistol in hand at both ends of the step, not reloading at either end, alive and up at both ends, with: mag_below
    (magazine at both ends below this), mag_eq (magazine at both ends equal to this), res_eq (reserve at both ends equal to
    this), res_max (reserve at both ends at most this)."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not _pistol_both(s, t) or not _up_both(s, t):
            continue
        if s.extra(t - 1, "reloading") or s.extra(t, "reloading"):
            continue
        m = [num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag"))]
        r = [_res(s, t - 1), _res(s, t)]
        if None in m or None in r:
            continue
        if "mag_below" in cfg and max(m) >= float(cfg["mag_below"]):
            continue
        if "mag_eq" in cfg and any(x != float(cfg["mag_eq"]) for x in m):
            continue
        if "res_eq" in cfg and any(x != float(cfg["res_eq"]) for x in r):
            continue
        if "res_max" in cfg and max(r) > float(cfg["res_max"]):
            continue
        out.append(t)
    return out


def gate_heal_start(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent took damage (a damage_taken event on it), then went more than ``steps`` control steps (default 62: the heal
    delay of 8 s is 60 steps at 7.5 Hz) with no further damage, alive and never downed in between, and is still below its
    maximum health. Passes at every step where that holds (the passive heal has started by then)."""
    need = int(cfg.get("steps", 62))
    out, last, life0, clean = [], None, None, True
    for t in range(1, len(s)):
        life = s.life_id(t)
        if life != life0:
            last, life0 = None, life
        if s.events(t, "damage_taken", target=AGENT):
            last, clean = t, True
        if last is None:
            continue
        if not s.alive(t) or s.extra(t, "downed") is not False:
            clean = False
        hp, mx = num(s.me(t).get("hp")), num(s.me(t).get("hp_max"))
        if clean and t - last > need and hp is not None and mx is not None and hp < mx:
            out.append(t)
    return out


def gate_kill7(s: Stream, P: Params, cfg: dict) -> list[int]:
    """An own pistol kill (kill event weapon 55, not melee, not fire) with the Pistol in hand and not reloading at both ends,
    alive and up at both ends, and: head (True: a headshot), ztype, hp_cap (both health ends below this), res_max (reserve at
    both ends at most this), res_eq (reserve at both ends equal to this)."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not _pistol_both(s, t) or not _up_both(s, t):
            continue
        if s.extra(t - 1, "reloading") or s.extra(t, "reloading"):
            continue
        r = [_res(s, t - 1), _res(s, t)]
        h = [num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))]
        if None in r or None in h:
            continue
        for e in s.events(t, "kill", source=AGENT):
            d = e.get("detail") or {}
            if d.get("weapon") != PISTOL_ID or d.get("melee") or d.get("fire"):
                continue
            if cfg.get("head") and d.get("headshot") is not True:
                continue
            if "ztype" in cfg and d.get("ztype") != cfg["ztype"]:
                continue
            if "hp_cap" in cfg and max(h) >= float(cfg["hp_cap"]):
                continue
            if "res_max" in cfg and max(r) > float(cfg["res_max"]):
                continue
            if "res_eq" in cfg and any(x != float(cfg["res_eq"]) for x in r):
                continue
            out.append(t)
            break
    return out


def gate_hit7(s: Stream, P: Params, cfg: dict) -> list[int]:
    """gate_hit6 (custom_1207) with the Pistol in hand at both ends, plus res_max_both (reserve at both ends at most this) and
    mag_below_both (magazine at both ends below this)."""
    own = ("res_max_both", "mag_below_both")
    inner = {k: v for k, v in cfg.items() if k not in own}
    out = []
    for t in c7.gate_hit6(s, P, inner):
        if not _pistol_both(s, t):
            continue
        if "res_max_both" in cfg:
            r = [_res(s, t - 1), _res(s, t)]
            if None in r or max(r) > float(cfg["res_max_both"]):
                continue
        if "mag_below_both" in cfg:
            m = [num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag"))]
            if None in m or max(m) >= float(cfg["mag_below_both"]):
                continue
        out.append(t)
    return out


register_gate("STN_RELDONE", gate_reload_done, replace=True)
register_gate("STN_AMMOSTATE", gate_ammo_state, replace=True)
register_gate("STN_HEALSTART", gate_heal_start, replace=True)
register_gate("STN_KILL7", gate_kill7, replace=True)
register_gate("STN_HIT7", gate_hit7, replace=True)


# ------------------------------------------------------------------ oracles
def oracle_reload_tax(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """A reload finishes on the step (extra.reloading falls, same weapon), the magazine rose, no pickup on the step, and the
    reserve fell by more than the magazine rose (plus 0.5): rounds left the reserve that never reached the gun."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not (s.extra(t - 1, "reloading") and not s.extra(t, "reloading")):
            continue
        if s.me(t - 1).get("weapon") != s.me(t).get("weapon") or s.events(t, "pickup"):
            continue
        m0, m1 = num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag"))
        r0, r1 = _res(s, t - 1), _res(s, t)
        if None in (m0, m1, r0, r1) or m1 <= m0:
            continue
        if (r0 - r1) > (m1 - m0) + 0.5:
            out.append(_f(s, t, "reload_taxed", mag_rise=m1 - m0, reserve_drop=r0 - r1))
    return out


register_oracle("STN_RELOADTAX", oracle_reload_tax, replace=True)


def gate_last_round(s: Stream, P: Params, cfg: dict) -> list[int]:
    """The agent fires the last round of a pistol that has no reserve left: the Pistol in hand at the end of the step before,
    not reloading, reserve 0 and m >= 1 rounds in the magazine, alive and up at both ends, no pickup on the step, and at least m
    own pistol weapon_fired events (weapon 55, not melee) on the step. Reserve 0 needs three finished reloads (36 rounds), each
    after firing, and the magazine then has to be fired out."""
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not _up_both(s, t) or s.events(t, "pickup"):
            continue
        if s.me(t - 1).get("weapon") != "Pistol" or s.extra(t - 1, "reloading"):
            continue
        m0, r0 = num(s.me(t - 1).get("ammo_mag")), _res(s, t - 1)
        if m0 is None or r0 is None or r0 != 0 or m0 < 1:
            continue
        shots = [e for e in s.events(t, "weapon_fired", source=AGENT)
                 if (e.get("detail") or {}).get("weapon") == PISTOL_ID and not (e.get("detail") or {}).get("melee")]
        if len(shots) >= m0:
            out.append(t)
    return out


register_gate("STN_LASTROUND", gate_last_round, replace=True)


def _inv_count(s: Stream, t: int, item: str) -> float:
    inv = s.extra(t, "inventory")
    if not isinstance(inv, list):
        return 0.0
    return float(sum(x[1] for x in inv if isinstance(x, list) and len(x) == 2 and x[0] == item and isinstance(x[1], (int, float))))


def oracle_inv_gain(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    """The count of one backpack item (cfg item, by its shipped name) rose on a step with no pickup event, alive at both ends,
    in one life, no restart: something reached the pack without being picked up."""
    item = cfg["item"]
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or s.events(t, "pickup") or not (s.alive(t - 1) and s.alive(t)):
            continue
        if s.life_id(t - 1) != s.life_id(t):
            continue
        c0, c1 = _inv_count(s, t - 1, item), _inv_count(s, t, item)
        if c1 > c0 + 1e-9:
            out.append(_f(s, t, "item_appeared", item=item, before=c0, after=c1))
    return out


register_oracle("STN_INVGAIN", oracle_inv_gain, replace=True)
