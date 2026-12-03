"""Fourth batch of gates for Survive The Night (2026-12-04, rework4: new RP and R candidates to reach N >= 5 and above).
Written from the game's mechanics and old design blocks (confirm_fresh, confirm_fresh2), committed with hashes in state.json
BEFORE fresh block 4 (groups 503026..503031) runs. Never edits any earlier custom module."""
from __future__ import annotations

from ufa.bugs import AGENT, register_gate
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream, num
from ufa.adapters.survive_the_night.bugs import custom_1206 as c6


def gate_hit6(s: Stream, P: Params, cfg: dict) -> list[int]:
    """gate_hit5 plus strict-subset checks for new RP candidates:
    - alive_up: agent alive and not downed at both t-1 and t
    - no_kill: no own kill event on step t (so target survived the hit: z.hp > amount)
    - hp_before_above: agent hp at t-1 above this and no damage_taken on step t
    - reserve_before_min: ammo_reserve at t-1 at least this
    - not_reloading_both: not reloading at either t-1 or t
    - slot_eq_both: extra.slot equals this at both t-1 and t
    """
    extra_keys = ("alive_up", "no_kill", "hp_before_above", "reserve_before_min", "not_reloading_both", "slot_eq_both")
    inner = {k: v for k, v in cfg.items() if k not in extra_keys}
    out = []
    for t in c6.gate_hit5(s, P, inner):
        if cfg.get("alive_up"):
            if not (s.alive(t - 1) and s.alive(t) and s.extra(t - 1, "downed") is False and s.extra(t, "downed") is False):
                continue
        if cfg.get("no_kill"):
            if s.events(t, "kill", source=AGENT):
                continue
        if "hp_before_above" in cfg:
            h0 = num(s.me(t - 1).get("hp"))
            if h0 is None or h0 <= float(cfg["hp_before_above"]) or s.events(t, "damage_taken", target=AGENT):
                continue
        if "reserve_before_min" in cfg:
            r0 = num(s.me(t - 1).get("ammo_reserve"))
            if r0 is None or r0 < float(cfg["reserve_before_min"]):
                continue
        if cfg.get("not_reloading_both"):
            if s.extra(t - 1, "reloading") or s.extra(t, "reloading"):
                continue
        if "slot_eq_both" in cfg:
            if s.extra(t - 1, "slot") != cfg["slot_eq_both"] or s.extra(t, "slot") != cfg["slot_eq_both"]:
                continue
        out.append(t)
    return out


register_gate("STN_HIT6", gate_hit6, replace=True)
