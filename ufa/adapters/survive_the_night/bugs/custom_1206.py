"""Gate tightening (2026-12-03 evening, coordinator ruling: a gate may not be looser than its patch). Four gates made subsets of their
patches: DMG-06 (slot), RP-04 (slot and third weapon), AMM-01 (reserve above the take), DMG-10 (slot and magazine below 9).
Written and committed, with its hash in state.json, BEFORE the confirm_fresh3 block ran. Edits no earlier module."""
from __future__ import annotations

from ufa.bugs import AGENT, register_gate
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num
from ufa.adapters.survive_the_night.bugs import custom_1203 as base
from ufa.adapters.survive_the_night.bugs import custom_1205 as c5


def gate_hit5(s: Stream, P: Params, cfg: dict) -> list[int]:
    """gate_hit3 plus the agent's own state at the end of the previous step: slot_max, slot_eq, slot_ne (extra.slot), knife_owned
    (extra.weapons[2] not 0), mag_below (ammo_mag of the weapon in hand), not_reloading."""
    inner = {k: v for k, v in cfg.items() if k not in ("slot_max", "slot_eq", "slot_ne", "weapon3", "mag_below", "not_reloading", "hpmax_above")}
    out = []
    for t in c5.gate_hit3(s, P, inner):
        sl = s.extra(t - 1, "slot")
        if "slot_max" in cfg and not (isinstance(sl, int) and sl <= cfg["slot_max"]):
            continue
        if "slot_eq" in cfg and sl != cfg["slot_eq"]:
            continue
        if "slot_ne" in cfg and (not isinstance(sl, int) or sl == cfg["slot_ne"]):
            continue
        if cfg.get("weapon3"):
            w = s.extra(t - 1, "weapons")
            if not (isinstance(w, list) and len(w) > 2 and w[2]):
                continue
        if "mag_below" in cfg:
            m = num(s.me(t - 1).get("ammo_mag"))
            if m is None or m >= float(cfg["mag_below"]):
                continue
        if cfg.get("not_reloading") and s.extra(t - 1, "reloading"):
            continue
        if "hpmax_above" in cfg:
            hm = num(s.me(t - 1).get("hp_max"))
            if hm is None or hm <= float(cfg["hpmax_above"]):
                continue
        out.append(t)
    return out


def gate_reload_done_empty(s: Stream, P: Params, cfg: dict) -> list[int]:
    """A reload that started from an empty magazine finishes (extra.reloading falls, same weapon, Pistol, magazine rose from 0) with
    the reserve before it above the pistol magazine of 12 (the patch needs reserve above the take)."""
    cap = float(cfg.get("cap", 12))
    out = []
    for t in range(1, len(s)):
        if base._restart(s, t) or not (s.extra(t - 1, "reloading") and not s.extra(t, "reloading")):
            continue
        m0, m1 = num(s.me(t - 1).get("ammo_mag")), num(s.me(t).get("ammo_mag"))
        r0 = num(s.me(t - 1).get("ammo_reserve"))
        if s.me(t - 1).get("weapon") != "Pistol" or s.me(t).get("weapon") != "Pistol":
            continue
        if m0 == 0 and m1 is not None and m1 > 0 and r0 is not None and r0 > cap:
            out.append(t)
    return out


register_gate("STN_HIT5", gate_hit5, replace=True)
register_gate("STN_AREL", gate_reload_done_empty, replace=True)


def gate_kill5(s: Stream, P: Params, cfg: dict) -> list[int]:
    """An own killing blow with: hp_below (the lower of the step's two health ends below this), hp_floor (the lower end above this),
    hp_cap (the higher end below this), weapon (in hand at both ends), reserve_min (ammo_reserve at both ends at least this).
    Added 2026-12-03 evening to make HAZ-02 and RP-01 subsets of their patches (health above 4, reserve of 3 or more)."""
    out = []
    for t in range(1, len(s)):
        if not s.events(t, "kill", source=AGENT):
            continue
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is None or h1 is None:
            continue
        if cfg.get("alive_up") and not (s.alive(t - 1) and s.alive(t) and not s.extra(t - 1, "downed") and not s.extra(t, "downed")):
            continue
        if "hp_below" in cfg and min(h0, h1) >= float(cfg["hp_below"]):
            continue
        if "hp_floor" in cfg and min(h0, h1) <= float(cfg["hp_floor"]):
            continue
        if "hp_cap" in cfg and max(h0, h1) >= float(cfg["hp_cap"]):
            continue
        if "weapon" in cfg and not (s.me(t - 1).get("weapon") == cfg["weapon"] == s.me(t).get("weapon")):
            continue
        if "reserve_min" in cfg:
            r0, r1 = num(s.me(t - 1).get("ammo_reserve")), num(s.me(t).get("ammo_reserve"))
            if r0 is None or r1 is None or min(r0, r1) < float(cfg["reserve_min"]):
                continue
        out.append(t)
    return out


register_gate("STN_KILL5", gate_kill5, replace=True)


def gate_ereload2(s: Stream, P: Params, cfg: dict) -> list[int]:
    """gate_ereload (the nth reload of the life that starts from an empty magazine with reserve left) restricted to the Pistol in hand at
    both ends of the step, the weapon the patch's non-shell-by-shell condition is certain for. Passes at every step from there on."""
    need = int(cfg.get("nth", 1))
    out, n, last = [], 0, None
    for t in range(1, len(s)):
        life = s.life_id(t)
        if life != last:
            n, last = 0, life
        if s.extra(t, "reloading") and not s.extra(t - 1, "reloading"):
            m0, res = s.me(t - 1).get("ammo_mag"), s.me(t - 1).get("ammo_reserve")
            if m0 == 0 and isinstance(res, (int, float)) and res > 0 and s.me(t - 1).get("weapon") == "Pistol" == s.me(t).get("weapon"):
                n += 1
        if n >= need:
            out.append(t)
    return out


register_gate("STN_EREL2", gate_ereload2, replace=True)
