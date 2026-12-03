"""Alien Arena gates and oracles of batch 2 (2026-12-03, bug worker alien_arena). Written from the game's design and the DEV groups 471001 to
471006 only (bugs-work/dev_reach4.py, dev_reach5.py), after the batch 1 step 3 numbers were read, so these candidates are confirmed on a FRESH
step 3 block (groups 471060 to 471065, named in bugs-work/state.json before the run), never on the batch 1 episodes. Standard library only.

Gates
  AA_HBL_AIR     an agent hit event with detail.mod 1 on a step that is off the ground at both ends, alien blaster held (batch 1's AA_HBL_RISING and
                 AA_HBL_FALLING split this by the sign of the vertical velocity).
  AA_2HBL_AIR    the same hit, and an earlier step of the same life holds a hit event with detail.mod 1 within params windows.two_hit_s game seconds
                 (4, the pilot rule E5 window, two hits within a window).
Oracle
  AA_HP_RISE_BAND   agent health rises by an amount in [cfg lo, cfg hi] on a step with no pickup and no restart. The band names the injected value,
                 so two causes that both raise health (by 10 and by 25, the shipped Health item counts, g_items.c lines 1690 and 1725) do not fire each
                 other's oracle. lo and hi leave one point of slack for the health rot of one point per step (params health.rot_tol_per_step).
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream, num
import ufa.adapters.alien_arena.bugs.custom_2026_12 as c


def _hits_mod1(s: Stream, t: int, mod: int) -> bool:
    return any(int(num((e.get("detail") or {}).get("mod")) or -1) == mod for e in s.events(t, "hit", source=AGENT))


def gate_hbl_air(s: Stream, P, cfg: dict) -> list[int]:
    return c._gate_hbl(s, P, cfg, c._air2)


def gate_2hbl_air(s: Stream, P, cfg: dict) -> list[int]:
    mod = int(P.need("weapons.weapon_alienblaster.mod"))
    win = float(P.need("windows.two_hit_s"))
    base = set(c._gate_hbl(s, P, cfg, c._air2))
    out = []
    for t in sorted(base):
        life = s.life_id(t)
        for u in range(t - 1, 0, -1):
            if s.time(t) - s.time(u) > win + 1e-9 or s.life_id(u) != life:
                break
            if _hits_mod1(s, u, mod):
                out.append(t)
                break
    return out


def oracle_hp_rise_band(s: Stream, P, cfg: dict) -> list[Firing]:
    lo, hi = float(cfg["lo"]), float(cfg["hi"])
    out = []
    for t in range(1, len(s)):
        if not c._no_restart(s, t) or s.events(t, "pickup"):
            continue
        h0, h1 = num(s.me(t - 1).get("hp")), num(s.me(t).get("hp"))
        if h0 is not None and h1 is not None and lo <= h1 - h0 <= hi:
            out.append(c._f(s, t, "health_rise_in_band", before=h0, after=h1, lo=lo, hi=hi))
    return out


register_gate("AA_HBL_AIR", gate_hbl_air)
register_gate("AA_2HBL_AIR", gate_2hbl_air)
register_oracle("AA_HP_RISE_BAND", oracle_hp_rise_band)
