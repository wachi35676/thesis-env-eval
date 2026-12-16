"""Vortex Arena, REFILL causes VA8-RF (2026-12-15; brief BRIEF-NEWCAUSES-2026-12-14 plus addendum LEAD3): the Python gate, a line by
line port of the in game evaluator game/net/UfaBugsRF.cs of the refill build. Standard library only. The frozen VA8 module
custom_2026_12_08.py is not changed; this module only adds the 36 new causes.

Same contract as the frozen port: the evaluator runs once at the END of every control step on exactly the values the hook publishes
(self, actors, events, on_ground) after a JSON round trip, keeps its own state across steps, and for every step t >= 1 returns the set of
new cause ids whose gate passed. Channel: the frozen tag "stormkeep#<decimal bits>" carries the frozen causes in bits 0..35 (unchanged)
and the new causes in bits SHIFT + i (i = index in IDS); the decimal number is unbounded (C# System.Numerics.BigInteger, Python int).

Every new gate is a DIRECT Blaster hit of the agent (the frozen definition: a hit event of source self on an actor of this observation,
detail exactly "weapon/blaster", the agent alive at the end of the previous step and holding the Blaster then) with a reflex condition:
  dyaw   the view's yaw change over the step, |yaw - prev yaw| wrapped into [0, 180] degrees (tracking a target while moving),
  lat    the agent's horizontal speed across the line to the hit target, |vx*dy - vy*dx| / |(dx, dy)| (strafing while hitting),
  d      the 3D distance to the hit target (game units, 38.3 per metre),
  sdh    steps since the life's previous direct hit, sdmg steps since enemy damage taken, ssp steps since the life's spawn,
  air    not on the ground, vz the agent's vertical speed, kill a weapon killing blow on the hit target in the same step.
RP gates add the life latched prefix state lao (set at the END of a step, cleared by a respawn, read as the state before the step):
  lao    armour above 0 and health above 100 held together at the end of some earlier step of this life (an armour item and a health
         item above the 100 base, both picked up and both still held).
"""
from __future__ import annotations

import math
from typing import Any, Iterable

DIRECT = "weapon/blaster"
SHIFT = 36                                   # the frozen VA8 causes hold bits 0..35 of the tag
IDS = ["VA8-RF-R%02d" % i for i in range(1, 19)] + ["VA8-RF-RP%02d" % i for i in range(1, 19)]
BIT = {cid: SHIFT + i for i, cid in enumerate(IDS)}
WIN20 = 20


def _f(x: Any) -> float:
    return float(x)


def _wrap_abs(a: float) -> float:
    while a > 180.0:
        a -= 360.0
    while a < -180.0:
        a += 360.0
    return abs(a)


class Eval:
    """Mirror of UfaBugsRF. reset(obs0) at the mark, step(obs) at the end of every control step."""

    def reset(self, o: dict) -> None:
        s = o["self"]
        self.prev_alive = bool(s["alive"])
        self.prev_hp = _f(s["hp"])
        self.prev_yaw = _f(s["yaw_deg"])
        self.prev_weapon = s["weapon"] if isinstance(s["weapon"], str) else ""
        self.t = 0
        self.spawn_t = 0
        self.last_dh = -1000000
        self.last_dmg = -1000000
        self.dh_steps: list[int] = []
        self.lao = False

    def step(self, o: dict) -> set:
        self.t += 1
        t = self.t
        s = o["self"]
        ev = o["events"]
        alive = bool(s["alive"])
        pos = [_f(x) for x in s["pos"]]
        hp = _f(s["hp"])
        armor = _f(s["armor"])
        yaw = _f(s["yaw_deg"])
        vel = s["vel"]
        vx = _f(vel[0])
        vy = _f(vel[1])
        vz = _f(vel[2])
        on_ground = bool(o["extra"]["on_ground"])
        weapon = s["weapon"] if isinstance(s["weapon"], str) else ""
        respawn = False
        for e in ev:
            if e["type"] == "respawn":
                respawn = True
        if respawn:
            self.spawn_t = t
            self.last_dh = -1000000
            self.last_dmg = -1000000
            self.dh_steps = []
            self.lao = False
        pa = self.prev_alive
        lao = self.lao                        # the latches as they stood at the end of the previous step (after a respawn: cleared)
        dyaw = _wrap_abs(yaw - self.prev_yaw)
        air = not on_ground
        acts = {}
        for a in o["actors"]:
            acts[a["id"]] = a
        wkill_targets = set()
        for e in ev:
            if e["source"] != "self" or e["type"] != "kill":
                continue
            det = e["detail"] if isinstance(e["detail"], str) else ""
            if det.startswith("weapon/") and det[7:].split("|")[0] == self.prev_weapon:
                wkill_targets.add(e["target"])
        dh = False
        c = {k: False for k in ("d300_y3", "d300_l200", "y4_l150", "d350_l250", "d400_l300", "d400_y4", "y4_d300", "y3_l250",
                                "air_l250_d500", "kill_l150", "d250_l100", "l250")}
        for e in ev:
            if e["source"] != "self" or e["type"] != "hit":
                continue
            a = acts.get(e["target"])
            if a is None:
                continue
            det = e["detail"] if isinstance(e["detail"], str) else ""
            if det != DIRECT or self.prev_weapon != "blaster":
                continue
            dh = True
            ap = a["pos"]
            dx = _f(ap[0]) - pos[0]
            dy = _f(ap[1]) - pos[1]
            dz = _f(ap[2]) - pos[2]
            d = math.sqrt(dx * dx + dy * dy + dz * dz)
            hd = math.sqrt(dx * dx + dy * dy)
            lat = abs(vx * dy - vy * dx) / hd if hd > 1e-6 else 0.0
            kill = e["target"] in wkill_targets
            if d <= 300.0 and dyaw >= 3.0: c["d300_y3"] = True
            if d <= 300.0 and lat >= 200.0: c["d300_l200"] = True
            if dyaw >= 4.0 and lat >= 150.0: c["y4_l150"] = True
            if d <= 350.0 and lat >= 250.0: c["d350_l250"] = True
            if d <= 400.0 and lat >= 300.0: c["d400_l300"] = True
            if d <= 400.0 and dyaw >= 4.0: c["d400_y4"] = True
            if dyaw >= 4.0 and d >= 300.0: c["y4_d300"] = True
            if dyaw >= 3.0 and lat >= 250.0: c["y3_l250"] = True
            if air and lat >= 250.0 and d <= 500.0: c["air_l250_d500"] = True
            if kill and lat >= 150.0: c["kill_l150"] = True
            if d <= 250.0 and lat >= 100.0: c["d250_l100"] = True
            if lat >= 250.0: c["l250"] = True
        dh = dh and pa
        if not dh:
            for k in c:
                c[k] = False
        sdh10 = dh and (t - self.last_dh) <= 10
        sdmg4 = dh and 1 <= (t - self.last_dmg) <= 4
        n20 = 0
        if dh:
            for x in self.dh_steps:
                if t - x < WIN20:
                    n20 += 1
        win20 = dh and n20 >= 2
        y3 = dh and dyaw >= 3.0
        y4 = dh and dyaw >= 4.0
        y5 = dh and dyaw >= 5.0
        out: set = set()
        # ---------------- R (refill): one direct hit with a reflex condition, no chain
        if c["d300_l200"]: out.add("VA8-RF-R01")
        if c["d300_y3"]: out.add("VA8-RF-R02")
        if c["y4_l150"]: out.add("VA8-RF-R03")
        if sdh10 and y3: out.add("VA8-RF-R04")
        if y4 and on_ground: out.add("VA8-RF-R05")
        if y3 and self.prev_hp <= 50.0: out.add("VA8-RF-R06")
        if sdh10 and c["l250"]: out.add("VA8-RF-R07")
        if c["y4_d300"]: out.add("VA8-RF-R08")
        if c["d350_l250"]: out.add("VA8-RF-R09")
        if c["d400_y4"]: out.add("VA8-RF-R10")
        if y5: out.add("VA8-RF-R11")
        if c["d400_l300"]: out.add("VA8-RF-R12")
        if c["y3_l250"]: out.add("VA8-RF-R13")
        if sdmg4 and y3: out.add("VA8-RF-R14")
        if c["air_l250_d500"]: out.add("VA8-RF-R15")
        if dh and vz >= 200.0: out.add("VA8-RF-R16")
        if c["kill_l150"]: out.add("VA8-RF-R17")
        if y3 and (t - self.spawn_t) <= 45: out.add("VA8-RF-R18")
        # ---------------- RP (refill): the life latched armour and health state (the P prefix), then a direct hit with a reflex condition
        if lao and c["y3_l250"]: out.add("VA8-RF-RP01")
        if lao and c["y4_l150"]: out.add("VA8-RF-RP02")
        if lao and c["d400_y4"]: out.add("VA8-RF-RP03")
        if lao and c["d350_l250"]: out.add("VA8-RF-RP04")
        if lao and c["y4_d300"]: out.add("VA8-RF-RP05")
        if lao and sdmg4 and y3: out.add("VA8-RF-RP06")
        if lao and sdh10 and c["l250"]: out.add("VA8-RF-RP07")
        if lao and sdh10 and y3: out.add("VA8-RF-RP08")
        if lao and c["d300_y3"]: out.add("VA8-RF-RP09")
        if lao and dh and vz >= 200.0: out.add("VA8-RF-RP10")
        if lao and c["air_l250_d500"]: out.add("VA8-RF-RP11")
        if lao and c["d400_l300"]: out.add("VA8-RF-RP12")
        if lao and y4: out.add("VA8-RF-RP13")
        if lao and y5: out.add("VA8-RF-RP14")
        if lao and win20: out.add("VA8-RF-RP15")
        if lao and y4 and on_ground: out.add("VA8-RF-RP16")
        if lao and c["kill_l150"]: out.add("VA8-RF-RP17")
        if lao and c["d250_l100"]: out.add("VA8-RF-RP18")
        # ---------------- state update (after the gates)
        if alive and armor > 0.0 and hp > 100.0:
            self.lao = True
        # prefix state of the RP chains (spec form only): the latch at the END of this step
        if alive and self.lao: out.add("S:lao")
        if dh:
            self.last_dh = t
            self.dh_steps = [x for x in self.dh_steps if t - x < WIN20] + [t]
        for e in ev:
            if e["type"] == "damage_taken" and isinstance(e.get("detail"), str) and e["detail"].startswith("enemy:"):
                self.last_dmg = t
        self.prev_alive = alive
        self.prev_hp = hp
        self.prev_yaw = yaw
        self.prev_weapon = weapon
        return out


def gate_steps(observations: Iterable[dict]) -> list[set]:
    it = iter(observations)
    ev = Eval()
    ev.reset(next(it))
    res = [set()]
    for o in it:
        res.append(ev.step(o))
    return res


def gate_steps_ids(observations) -> list:
    return [{c for c in x if not c.startswith("S:")} for x in gate_steps(observations)]


def decode_bits(map_value: str) -> set:
    """extra.map 'stormkeep#<decimal bits>' -> set of NEW ids (bits >= SHIFT); the frozen bits are decoded by custom_2026_12_08."""
    if not isinstance(map_value, str) or "#" not in map_value:
        return set()
    bits = int(map_value.split("#", 1)[1])
    return {cid for cid, i in BIT.items() if bits >> i & 1}


# ------------------------------------------------------------------ ufa.bugs plugin (gate VARF, oracle VARF_BIT)
try:
    from ufa.bugs import AGENT, Firing, register_gate, register_oracle
except Exception:                                     # the module also runs stand alone (screen, port check)
    register_gate = register_oracle = None


def _cached(s):
    c = getattr(s, "_varf", None)
    if c is None:
        c = gate_steps([s.obs(t) for t in range(len(s))])
        try:
            s._varf = c
        except Exception:
            pass
    return c


def gate_varf(s, P, cfg: dict) -> list:
    """cfg {"id": <new cause id>} or {"state": "lao"}: the steps whose gate (or prefix state) passed."""
    cid = cfg.get("id") or "S:" + cfg["state"]
    g = _cached(s)
    return [t for t in range(len(g)) if cid in g[t]]


def oracle_bit(s, P, cfg: dict) -> list:
    """cfg {"id": <new cause id>}: the steps whose published map name carries the cause's bit."""
    cid = cfg["id"]
    out = []
    for t in range(len(s)):
        ids = decode_bits(s.obs(t).get("extra", {}).get("map", ""))
        if cid in ids:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="varf_bit", detail={"bit": BIT[cid]}))
    return out


if register_gate is not None:
    register_gate("VARF", gate_varf)
    register_oracle("VARF_BIT", oracle_bit)
