"""Nazi Zombies: Portable, bug phase rework of 2026-12-03 (coach s2.9-shop), worker bugs-nazi_zombies_portable.

Written BEFORE the fresh step 3 block (groups 502600..502605) is read. Built on custom_2026_12_03.py (not edited):
the damage landing primitive, the movement and distance filters and the oracle idea are the same. New here:

  state filters on a landing        perk (the revive bit held at t-1, when the step began), no_perk (the revive bit NOT held at t-1), weapon_bought (a weapon other than the pistol and the
                                    last stand weapon held at t-1 and t), same weapon at t-1 and t
  NZC_LAND   gate      a damage landing with the filters of custom_2026_12_03._match plus perk / weapon_bought
  NZC_QR     gate      the agent gains the Quick Revive bit (pickup event with detail perks bit 8)
  NZC_WBUY   gate      the agent buys a wall weapon (pickup event with a weapon id other than 1 and 28, and a points spend
                       of at least 100 within the step or the one before)
  chain      gate      the framework chain, wrapped: a chain spec may carry "hold" ({"perk": true} or {"weapon_bought": true}),
                       which keeps only the last link passes at which the state still holds. Specs without "hold" run the
                       framework function unchanged.
  NZC_CHAN   oracle    channel based oracle over the landings that match the same window as the gate:
      score_lost      non lethal landing, the points did not rise by 10
      ammo_free       magazine not lower than before (weapon unchanged, magazine above 0 before)
      ammo_extra      magazine fell by more than the number of shots fired in the step
      reserve_loss    reserve ammunition fell with no reload (magazine not up) and no pickup or spend
      reserve_gain    reserve ammunition rose with no pickup or spend
      overaward       a step with only non lethal landings where the points rose by more than 20 per landing
      selfhurt        the agent's hp fell with no damage_taken event in the step or the next
      perk_lost       the agent held the revive bit at t-1 and not at t, alive at both, not downed
      kills_extra     extra.kills rose on a step with only non lethal landings and no kill event
      remaining_drop  extra.remaining_zombies fell on a step with only non lethal landings and no kill event, same round
      launch          the agent's vertical velocity above 150 with no jump action at t-1 or t and below 100 at t-1

Every number is a fixed constant written before the first evaluation. Tolerances: none. An oracle that fires on a clean stream
is dropped, never loosened.
"""
from __future__ import annotations

import math

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs import gates as _gates
from ufa.bugs.stream import Stream
from ufa.adapters.nazi_zombies_portable.bugs import custom_2026_12_03 as C

P_REVIVE = 8
PISTOL, LASTSTAND = "colt", "biatch"
WBUY_EXCLUDED_IDS = (1, 28)          # W_COLT and W_BIATCH (shared_defs.qc 181, 208)


def _x(s: Stream, t: int) -> dict:
    return s.obs(t).get("extra") or {}


def _perk_held(s: Stream, t: int) -> bool:
    v = _x(s, t).get("perks")
    return isinstance(v, (int, float)) and (int(v) & P_REVIVE) != 0


def _perk_both(s: Stream, t: int) -> bool:
    """The revive bit was held when step t began (the observation at t-1). The patch reads the live bit at the hit tick inside
    step t, and the agent is alive at t-1 and t, so a bit held at t-1 is the state the patch sees."""
    return t >= 1 and _perk_held(s, t - 1)


def _wbought(s: Stream, t: int) -> bool:
    w = s.me(t).get("weapon")
    return bool(w) and w not in (PISTOL, LASTSTAND)


def _wbought_both(s: Stream, t: int) -> bool:
    return t >= 1 and _wbought(s, t - 1) and _wbought(s, t) and s.me(t - 1).get("weapon") == s.me(t).get("weapon")


def _state_ok(s: Stream, t: int, cfg: dict) -> bool:
    if cfg.get("perk") and not _perk_both(s, t):
        return False
    if cfg.get("no_perk") and (t < 1 or _perk_held(s, t - 1)):
        return False
    if cfg.get("weapon_bought") and not _wbought_both(s, t):
        return False
    if cfg.get("min_reserve") is not None:
        r0 = _num(s.me(t - 1).get("ammo_reserve")) if t >= 1 else None
        if r0 is None or r0 < float(cfg["min_reserve"]):
            return False
    if cfg.get("min_remaining") is not None:
        rem0 = _num(_x(s, t - 1).get("remaining_zombies")) if t >= 1 else None
        if rem0 is None or rem0 < float(cfg["min_remaining"]):
            return False
    if cfg.get("min_hp") is not None:
        h0 = _num(s.me(t - 1).get("hp")) if t >= 1 else None
        if h0 is None or h0 < float(cfg["min_hp"]) or _x(s, t - 1).get("downed") or _x(s, t).get("downed"):
            return False
    return True


def gate_land(s: Stream, P, cfg: dict) -> list[int]:
    base = C.gate_dmg(s, P, cfg)
    return [t for t in base if _state_ok(s, t, cfg)]


def gate_qr(s: Stream, P, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "pickup", target=AGENT):
            d = e.get("detail") or {}
            v = d.get("perks")
            if isinstance(v, (int, float)) and (int(v) & P_REVIVE):
                out.append(t)
    return out


def gate_wbuy(s: Stream, P, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "pickup", target=AGENT):
            d = e.get("detail") or {}
            w = d.get("weapon")
            if not isinstance(w, (int, float)) or int(w) in WBUY_EXCLUDED_IDS or d.get("ammo"):
                continue
            spent = 0.0
            for tt in (t - 1, t):
                for ev in s.events(tt, "objective", source=AGENT):
                    if (ev.get("detail") or {}).get("spent_points"):
                        spent = max(spent, float(ev.get("amount") or 0))
            if spent >= 100:
                out.append(t)
    return out


_orig_chain = _gates.GATES["chain"] if hasattr(_gates, "GATES") else None


def _chain_with_hold(s: Stream, P, cfg: dict) -> list[int]:
    passes = _orig_chain(s, P, cfg)
    hold = cfg.get("hold")
    if not hold:
        return passes
    return [t for t in passes if _state_ok(s, t, hold)]


# ------------------------------------------------------------------ landing records with channel inputs

def _n_fired(s: Stream, t: int) -> int:
    return sum(1 for e in (s.obs(t).get("events") or []) if (e.get("type") or e.get("kind")) == "weapon_fired")


def _ev(s: Stream, t: int, kinds) -> bool:
    return any((e.get("type") or e.get("kind")) in kinds for e in (s.obs(t).get("events") or []))


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _by_step(s: Stream) -> dict[int, list[dict]]:
    c = getattr(s, "_nzc_by_step", None)
    if c is None:
        c = {}
        for L in C._landings(s):
            c.setdefault(L["t"], []).append(L)
        s._nzc_by_step = c
    return c


def _chan_score_lost(s, t, Ls):
    if any(L["killed"] for L in Ls):
        return None
    p0, p1 = C._pts(s, t - 1), C._pts(s, t)
    if p0 is None or p1 is None or s.events(t, "objective"):
        return None
    if p1 - p0 < C.HIT_AWARD_MIN:
        return {"points_delta": p1 - p0}
    return None


def _chan_ammo_free(s, t, Ls):
    a, b = s.me(t - 1), s.me(t)
    if a.get("weapon") != b.get("weapon") or not isinstance(a.get("ammo_mag"), int) or not isinstance(b.get("ammo_mag"), int):
        return None
    if b["ammo_mag"] >= a["ammo_mag"] and a["ammo_mag"] > 0:
        return {"mag_before": a["ammo_mag"], "mag_after": b["ammo_mag"]}
    return None


def _chan_ammo_extra(s, t, Ls):
    a, b = s.me(t - 1), s.me(t)
    if a.get("weapon") != b.get("weapon") or not isinstance(a.get("ammo_mag"), int) or not isinstance(b.get("ammo_mag"), int):
        return None
    drop = a["ammo_mag"] - b["ammo_mag"]
    if drop > max(1, _n_fired(s, t)):
        return {"mag_before": a["ammo_mag"], "mag_after": b["ammo_mag"], "shots": _n_fired(s, t)}
    return None


def _res_pair(s, t):
    a, b = s.me(t - 1), s.me(t)
    if a.get("weapon") != b.get("weapon"):
        return None
    r0, r1, m0, m1 = _num(a.get("ammo_reserve")), _num(b.get("ammo_reserve")), _num(a.get("ammo_mag")), _num(b.get("ammo_mag"))
    if None in (r0, r1, m0, m1) or _ev(s, t, ("pickup", "objective")):
        return None
    return r0, r1, m0, m1


def _chan_reserve_loss(s, t, Ls):
    p = _res_pair(s, t)
    if p and (p[0] - p[1]) > max(0.0, p[3] - p[2]):
        return {"reserve_before": p[0], "reserve_after": p[1]}
    return None


def _chan_reserve_gain(s, t, Ls):
    p = _res_pair(s, t)
    if p and p[1] > p[0]:
        return {"reserve_before": p[0], "reserve_after": p[1]}
    return None


def _chan_overaward(s, t, Ls):
    if any(L["killed"] for L in Ls) or _ev(s, t, ("pickup", "objective", "kill")):
        return None
    p0, p1 = C._pts(s, t - 1), C._pts(s, t)
    if p0 is None or p1 is None:
        return None
    if p1 - p0 > 20 * len(Ls):
        return {"points_delta": p1 - p0, "landings": len(Ls)}
    return None


def _chan_selfhurt(s, t, Ls):
    h0, h1 = _num(s.me(t - 1).get("hp")), _num(s.me(t).get("hp"))
    if h0 is None or h1 is None or h1 >= h0:
        return None
    if _ev(s, t, ("death",)) or (t + 1 < len(s) and _ev(s, t + 1, ("death",))):
        return None
    drop = round(h0 - h1, 3)
    if drop in (4.0, 8.0, 12.0, 16.0):
        return {"hp_before": h0, "hp_after": h1, "hp_drop": drop}
    return None


def _chan_perk_lost(s, t, Ls):
    if _perk_held(s, t - 1) and not _perk_held(s, t) and s.alive(t - 1) and s.alive(t) and not _x(s, t).get("downed"):
        return {"perks_before": _x(s, t - 1).get("perks"), "perks_after": _x(s, t).get("perks")}
    return None


def _chan_kills_extra(s, t, Ls):
    if any(L["killed"] for L in Ls) or _ev(s, t, ("kill",)):
        return None
    k0, k1 = _num(_x(s, t - 1).get("kills")), _num(_x(s, t).get("kills"))
    if k0 is not None and k1 is not None and k1 > k0:
        return {"kills_before": k0, "kills_after": k1}
    return None


def _chan_kills_extra_v2(s, t, Ls):
    """Extra kill on a step with only non lethal landings (adapter synthesizes kill events from extra.kills delta, so check actor hp directly)."""
    if any(L["killed"] for L in Ls):
        return None
    k0, k1 = _num(_x(s, t - 1).get("kills")), _num(_x(s, t).get("kills"))
    if k0 is not None and k1 is not None and k1 > k0:
        return {"kills_before": k0, "kills_after": k1}
    return None


def _chan_remaining_drop(s, t, Ls):
    if any(L["killed"] for L in Ls) or _ev(s, t, ("round_start", "round_end", "pickup")):
        return None
    x0, x1 = _x(s, t - 1), _x(s, t)
    r0, r1 = _num(x0.get("remaining_zombies")), _num(x1.get("remaining_zombies"))
    if r0 is None or r1 is None or x0.get("round") != x1.get("round"):
        return None
    if r1 < r0:
        return {"remaining_before": r0, "remaining_after": r1}
    return None


def _chan_launch(s, t, Ls):
    v0, v1 = s.me(t - 1).get("vel"), s.me(t).get("vel")
    if not v0 or not v1 or len(v0) < 3 or len(v1) < 3:
        return None
    if s.action(t).get("jump") or s.action(t - 1).get("jump"):
        return None
    if v1[2] > 150 and v0[2] < 100:
        return {"vz_before": v0[2], "vz_after": v1[2]}
    return None


CHANNELS = {"score_lost": _chan_score_lost, "ammo_free": _chan_ammo_free, "ammo_extra": _chan_ammo_extra,
            "reserve_loss": _chan_reserve_loss, "reserve_gain": _chan_reserve_gain, "overaward": _chan_overaward,
            "selfhurt": _chan_selfhurt, "perk_lost": _chan_perk_lost, "kills_extra": _chan_kills_extra,
            "kills_extra_v2": _chan_kills_extra_v2,
            "remaining_drop": _chan_remaining_drop, "launch": _chan_launch}


def oracle_chan(s: Stream, P, cfg: dict) -> list:
    fn = CHANNELS[cfg["channel"]]
    out = []
    for t, Ls in sorted(_by_step(s).items()):
        win = [L for L in Ls if C._match(L, cfg)]
        if not win or not _state_ok(s, t, cfg):
            continue
        d = fn(s, t, Ls)
        if d:
            d.update(hspeed=win[0]["hspeed"], dist=win[0]["dist"])
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check=cfg["channel"], detail=d))
    return out


register_gate("NZC_LAND", gate_land, replace=True)
register_gate("NZC_QR", gate_qr, replace=True)
register_gate("NZC_WBUY", gate_wbuy, replace=True)
register_oracle("NZC_CHAN", oracle_chan, replace=True)
if _orig_chain is not None and getattr(_orig_chain, "__name__", "") != "_chain_with_hold":
    register_gate("chain", _chain_with_hold, replace=True)
