"""OpenFire refill set OF8-RF (2026-12-14): the gate type OFRF. The oracle is the frozen OF8_BIT (custom_2026_12_08.py),
unchanged; the frozen gate OF8 and its evaluator class Eval are not touched.

The gate is a LINE BY LINE PORT of the refill evaluator of the patched build (scripts/player/player.gd, support block OFRF-EVAL,
function ofrf_eval), which runs once per control step in the bridge's _send_state (support block OFRF-EVALCALL) on the
round-tripped text of the very state line the bridge is about to publish (JSON.parse_string of the line), exactly as the frozen
OF8 evaluator does. It reads only fields the frozen port reads:
  self.alive, self.weapon, self.ammo_mag, self.pos, self.vel, extra.kills, extra.shots_hit,
  extra.openfire_action, extra.step, actors[].pos
(pos and vel through the adapter's _vec, (x, y, z) -> (x, -z, y), done in the same way on the game side by the frozen helper
ofb8_cv). Float thresholds are compared on squares in the same summation order on both sides (no sqrt).

Trackers. Per life, as the frozen evaluator: the held strafe (strafe_n, strafe_id), reset at a respawn. Per EPISODE (reset only at
step 0, because the equipped slot survives a respawn, player.gd line 2066 refills ammunition only): dsel, the weapon that the last
weapon switch selected IF that switch was made with the previous weapon's magazine at 0 ("a dry switch"), else "". A switch is any
step at which the weapon in hand changes (only verb 56 changes it, game enforced order C1 of the frozen design); it is dry when the
magazine at t-1 (the magazine of the weapon left) was 0. A magazine reaches 0 only by firing (weapon_manager.gd line 348).

Every predicate needs the agent alive at t-1 and at t (one life). Standard library only.
"""
from __future__ import annotations

from ufa.bugs import register_gate
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

from .custom_2026_12_08 import dec, near

PREDS = (
    # P
    "dsgkill", "dphit", "dsgempty", "dpempty",
    # RP whole gates
    "dsgcskill", "dsgskill", "dsgfar", "dpcs2", "dpclose", "dpskill",
    # RP prefixes (gate links only, no bit)
    "pre_dsg", "pre_dps",
)


class RFEval:
    """The refill evaluator's state and step function (ofrf_eval). step(obs) is called with observation t = 0, 1, 2, ... and
    returns the dict of predicate name -> True for the predicates that hold at t."""

    def __init__(self) -> None:
        self.prev: dict | None = None
        self.m: dict = {}
        self.dsel = ""

    def step(self, o: dict) -> dict:
        p: dict = {}
        t = int((o.get("extra") or {}).get("step") or 0) if self.prev is not None else 0
        if self.prev is None or t == 0:
            self.prev = o
            self.m = {"strafe_n": 0, "strafe_id": 0}
            self.dsel = ""
            return p
        q = self.prev
        self.prev = o
        me = o["self"]
        ex = o["extra"]
        pm = q["self"]
        px = q["extra"]
        m = self.m
        alive0 = bool(pm.get("alive"))
        alive1 = bool(me.get("alive"))
        if alive1 and not alive0:
            m["strafe_n"] = 0
            m["strafe_id"] = 0
        both = alive0 and alive1
        mv, tn, _vb = dec(ex.get("openfire_action"))
        w0 = pm.get("weapon") or ""
        w1 = me.get("weapon") or ""
        mag0 = int(pm.get("ammo_mag") or 0)
        mag1 = int(me.get("ammo_mag") or 0)
        hit = int(ex.get("shots_hit") or 0) > int(px.get("shots_hit") or 0)
        kill = int(ex.get("kills") or 0) - int(px.get("kills") or 0) > 0
        vel = me.get("vel")
        sp2 = float(vel[0]) * float(vel[0]) + float(vel[1]) * float(vel[1])
        vis0 = q.get("actors") or []
        vis1 = o.get("actors") or []
        n0 = near(pm.get("pos"), vis0)
        n1 = near(me.get("pos"), vis1)
        # ---- trackers
        if both and (mv == 3 or mv == 4):
            if m["strafe_id"] == mv:
                m["strafe_n"] = m["strafe_n"] + 1
            else:
                m["strafe_n"] = 1
            m["strafe_id"] = mv
        else:
            m["strafe_n"] = 0
            m["strafe_id"] = 0
        if w1 != w0:
            if both and mag0 == 0:
                self.dsel = w1
            else:
                self.dsel = ""
        dsg = w0 == "shotgun" and w1 == "shotgun" and self.dsel == "shotgun"
        dps = w0 == "pistol" and w1 == "pistol" and self.dsel == "pistol"
        sn = m["strafe_n"]
        si = m["strafe_id"]
        cs2 = hit and sn >= 2 and ((si == 3 and tn == 2) or (si == 4 and tn == 1))
        stf = mv == 3 or mv == 4
        if both:
            # ---- P
            if kill and dsg:
                p["dsgkill"] = True
            if hit and dps:
                p["dphit"] = True
            if dsg and mag0 > 0 and mag1 == 0:
                p["dsgempty"] = True
            if dps and mag0 > 0 and mag1 == 0:
                p["dpempty"] = True
            # ---- RP (whole gates; each includes its prefix)
            if dsg and kill and stf and sp2 >= 16.0 and n0 >= 0.0 and n0 <= 64.0:
                p["dsgcskill"] = True
            if dsg and kill and sn >= 3 and sp2 >= 16.0:
                p["dsgskill"] = True
            if dsg and hit and stf and sp2 >= 16.0 and n1 >= 144.0:
                p["dsgfar"] = True
            if dps and cs2:
                p["dpcs2"] = True
            if dps and hit and stf and sp2 >= 16.0 and n1 >= 0.0 and n1 <= 64.0:
                p["dpclose"] = True
            if dps and kill and sn >= 2 and sp2 >= 16.0:
                p["dpskill"] = True
            # ---- prefixes of the RP chains (gate links only, no bit)
            if dsg:
                p["pre_dsg"] = True
            if dps:
                p["pre_dps"] = True
        return p


_CACHE: dict[int, tuple[Stream, list[dict]]] = {}


def run_eval(s: Stream) -> list[dict]:
    """Predicates per step of one stream (index = step), cached per stream object."""
    c = _CACHE.get(id(s))
    if c is not None and c[0] is s:
        return c[1]
    E = RFEval()
    out = [E.step(s.obs(t)) for t in range(len(s))]
    if len(_CACHE) > 64:
        _CACHE.clear()
    _CACHE[id(s)] = (s, out)
    return out


def gate_ofrf(s: Stream, P: Params, cfg: dict) -> list[int]:
    """OFRF: every step t at which predicate cfg ``pred`` holds (the refill evaluator port above)."""
    name = cfg["pred"]
    if name not in PREDS:
        raise ValueError(f"unknown OFRF predicate {name}")
    return [t for t, d in enumerate(run_eval(s)) if d.get(name)]


register_gate("OFRF", gate_ofrf)

