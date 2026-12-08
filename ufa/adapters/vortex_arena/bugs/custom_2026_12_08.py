"""Vortex Arena, bug set VA8 (2026-12-08): the Python gate, a line by line port of the in game evaluator
VortexArena.Server/UfaBugs8.cs (patched build only). Standard library only.

The evaluator runs once at the END of every control step, on exactly the values the hook publishes in that step's observation
(self, actors, events, on_ground, game_time_s), after they went through JSON (so both sides compare the same doubles). It keeps
a small state across steps (previous self, life counter, last event steps). This module does the same over a recorded stream.

Input: the list of canonical observations of one episode, obs[0] = the reset (mark) observation, obs[t] = after step t.
Output: for every step t >= 1 the set of candidate ids whose gate passed in that step.

Every predicate needs the agent alive at the end of the previous step (prev.alive), so no gate passes on a dead body.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

DIRECT = "weapon/blaster"           # the game's death type string of a direct Blaster bolt (splash is "weapon/blaster|splash")

# thresholds (game units = Quake units; steps = control steps of about 0.133 s)
FAR = 800.0
CLOSE = 200.0
MID = 500.0
FAST = 300.0
TELE_JUMP = 400.0
WIN_HIT = 6
WIN_DMG = 8
WIN_SPAWN = 45
WIN3 = 15
WIN_TELE = 30

IDS = (["VA8-R%02d" % i for i in range(1, 13)] + ["VA8-P%02d" % i for i in range(1, 13)]
       + ["VA8-RP%02d" % i for i in range(1, 13)])
BIT = {cid: i for i, cid in enumerate(IDS)}


def _f(x: Any) -> float:
    return float(x)


def _d3(a, b) -> float:
    dx = _f(a[0]) - _f(b[0])
    dy = _f(a[1]) - _f(b[1])
    dz = _f(a[2]) - _f(b[2])
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _hspeed(v) -> float:
    vx = _f(v[0])
    vy = _f(v[1])
    return math.sqrt(vx * vx + vy * vy)


class Eval:
    """Mirror of UfaBugs8.Evaluator. reset(obs0) at the mark, step(obs) at the end of every control step."""

    def reset(self, o: dict) -> None:
        s = o["self"]
        self.prev_alive = bool(s["alive"])
        self.prev_pos = [_f(x) for x in s["pos"]]
        self.prev_hp = _f(s["hp"])
        self.prev_armor = _f(s["armor"])
        self.prev_weapon = s["weapon"] if isinstance(s["weapon"], str) else ""
        self.t = 0
        self.lives = 0
        self.spawn_t = 0
        self.last_dh = -1000000          # step of the life's previous direct hit
        self.dh_steps: list[int] = []    # steps of this life with a direct hit
        self.last_dmg = -1000000         # step of the life's previous enemy damage taken
        self.last_tele = -1000000        # step of the life's previous teleport

    def step(self, o: dict) -> set:
        self.t += 1
        t = self.t
        s = o["self"]
        ev = o["events"]
        alive = bool(s["alive"])
        pos = [_f(x) for x in s["pos"]]
        hp = _f(s["hp"])
        armor = _f(s["armor"])
        on_ground = bool(o["extra"]["on_ground"])
        hsp = _hspeed(s["vel"])
        weapon = s["weapon"] if isinstance(s["weapon"], str) else ""
        respawn = False
        for e in ev:
            if e["type"] == "respawn":
                respawn = True
        if respawn:
            self.lives += 1
            self.spawn_t = t
            self.last_dh = -1000000
            self.dh_steps = []
            self.last_dmg = -1000000
            self.last_tele = -1000000
        out: set = set()
        pa = self.prev_alive
        arm = self.prev_armor > 0.0           # armour before this step: only an armour item raises it from the spawn value 0
        over = self.prev_hp > 100.0           # health above 100 before this step: only a health item raises it above 100
        life2 = self.lives >= 1               # a respawn earlier in this episode (needs a death first)
        tele = pa and alive and (not respawn) and _d3(pos, self.prev_pos) > TELE_JUMP
        armor_up = pa and alive and (not respawn) and armor > self.prev_armor
        over_up = pa and alive and (not respawn) and hp > self.prev_hp and hp > 100.0
        acts = {}
        for a in o["actors"]:
            acts[a["id"]] = a
        # hits and kills of this step (the agent's own events, target an actor of this observation)
        whit = False                          # a weapon hit (any weapon, direct or splash)
        dh = False                            # a direct Blaster hit
        dh_far = dh_close = dh_mid = dh_600 = False
        wkill = False                         # a killing blow by a weapon
        wkill_400 = False
        ekill = False                         # a kill the game credits to the agent through its push window (killing damage not from the agent's weapon)
        for e in ev:
            if e["source"] != "self":
                continue
            if e["type"] == "hit":
                a = acts.get(e["target"])
                if a is None:
                    continue
                det = e["detail"] if isinstance(e["detail"], str) else ""
                if not det.startswith("weapon/"):
                    continue
                if det[7:].split("|")[0] != self.prev_weapon:
                    continue                  # not the weapon the agent held (a hit the game credits through its push window)
                whit = True
                d = _d3(pos, a["pos"])
                if det == DIRECT:
                    dh = True
                    if d >= FAR:
                        dh_far = True
                    if d <= CLOSE:
                        dh_close = True
                    if d >= MID:
                        dh_mid = True
                    if d >= 600.0:
                        dh_600 = True
            if e["type"] == "kill":
                a = acts.get(e["target"])
                if a is None:
                    continue
                det = e["detail"] if isinstance(e["detail"], str) else ""
                if det.startswith("weapon/") and det[7:].split("|")[0] == self.prev_weapon:
                    wkill = True
                    if _d3(pos, a["pos"]) >= 400.0:
                        wkill_400 = True
                else:
                    ekill = True
        whit = whit and pa
        dh = dh and pa
        dh_far = dh_far and pa
        dh_close = dh_close and pa
        dh_mid = dh_mid and pa
        dh_600 = dh_600 and pa
        wkill = wkill and pa
        wkill_400 = wkill_400 and pa
        ekill = ekill and pa
        kill_any = wkill or ekill
        win_hit = dh and (t - self.last_dh) <= WIN_HIT
        win_dmg = dh and 1 <= (t - self.last_dmg) <= WIN_DMG
        win_spawn = dh and (t - self.spawn_t) <= WIN_SPAWN
        n3 = 0
        if dh:
            for x in self.dh_steps:
                if t - x < WIN3:
                    n3 += 1
        win3 = dh and n3 >= 2
        win_tele = dh and (t - self.last_tele) <= WIN_TELE
        air = not on_ground
        fast = hsp >= FAST
        # ---------------- R: one event with a reflex condition, no chain
        if dh_far: out.add("VA8-R01")
        if dh_close: out.add("VA8-R02")
        if win_hit: out.add("VA8-R03")
        if dh_mid and fast: out.add("VA8-R04")
        if dh_mid and air: out.add("VA8-R05")
        if win_dmg: out.add("VA8-R06")
        if dh and air and fast: out.add("VA8-R07")
        if win_dmg and dh_mid: out.add("VA8-R08")
        if win_hit and fast: out.add("VA8-R09")
        if win_spawn: out.add("VA8-R10")
        if wkill_400: out.add("VA8-R11")
        if win3: out.add("VA8-R12")
        # ---------------- P: a game enforced chain, last step without a reflex condition
        if whit and arm: out.add("VA8-P01")
        if whit and over: out.add("VA8-P02")
        if armor_up and over: out.add("VA8-P03")
        if over_up and arm: out.add("VA8-P04")
        if ekill: out.add("VA8-P05")
        if whit and arm and over: out.add("VA8-P06")
        if ekill and over: out.add("VA8-P07")
        if ekill and arm: out.add("VA8-P08")
        if whit and arm and life2: out.add("VA8-P09")
        if kill_any and arm: out.add("VA8-P10")
        if tele and arm: out.add("VA8-P11")
        if kill_any and over: out.add("VA8-P12")
        # ---------------- RP: a game enforced chain whose last step has a reflex condition
        if dh_far and arm: out.add("VA8-RP01")
        if dh_close and over: out.add("VA8-RP02")
        if win_hit and arm: out.add("VA8-RP03")
        if dh and air and over: out.add("VA8-RP04")
        if win_dmg and over: out.add("VA8-RP05")
        if dh_mid and arm and over: out.add("VA8-RP06")
        if dh and fast and arm and life2: out.add("VA8-RP07")
        if win_dmg and arm and life2: out.add("VA8-RP08")
        if dh and air and arm and over: out.add("VA8-RP09")
        if wkill_400 and arm: out.add("VA8-RP10")
        if win_hit and over: out.add("VA8-RP11")
        if win_tele: out.add("VA8-RP12")
        # ---------------- prefix states of the RP chains (spec form only, not in the evaluator): the state at the END of
        # this step, which is the "before the step" state the full gate of the NEXT step reads; tele marks the teleport step.
        if alive and armor > 0.0: out.add("S:arm")
        if alive and hp > 100.0: out.add("S:over")
        if alive and armor > 0.0 and hp > 100.0: out.add("S:arm_over")
        if alive and armor > 0.0 and self.lives >= 1: out.add("S:arm_life2")
        if alive and hp > 100.0 and self.lives >= 1: out.add("S:over_life2")
        if tele: out.add("S:tele")
        # ---------------- state update (after the gates, so "previous" means an earlier step)
        if dh:
            self.last_dh = t
            self.dh_steps = [x for x in self.dh_steps if t - x < WIN3] + [t]
        for e in ev:
            if e["type"] == "damage_taken" and isinstance(e.get("detail"), str) and e["detail"].startswith("enemy:"):
                self.last_dmg = t
        if tele:
            self.last_tele = t
        self.prev_alive = alive
        self.prev_pos = pos
        self.prev_hp = hp
        self.prev_armor = armor
        self.prev_weapon = weapon
        return out


def gate_steps(observations: Iterable[dict]) -> list[set]:
    """obs list of one episode (reset first) -> list indexed by step t (index 0 is the empty set of the reset)."""
    it = iter(observations)
    ev = Eval()
    ev.reset(next(it))
    res = [set()]
    for o in it:
        res.append(ev.step(o))
    return res


def gate_steps_ids(observations) -> list:
    """gate_steps without the prefix state entries (the evaluator's own output)."""
    return [{c for c in x if not c.startswith("S:")} for x in gate_steps(observations)]


def decode_bits(map_value: str) -> set:
    """extra.map 'stormkeep#<decimal bits>' -> set of ids; no '#' -> empty set."""
    if not isinstance(map_value, str) or "#" not in map_value:
        return set()
    bits = int(map_value.split("#", 1)[1])
    return {cid for cid, i in BIT.items() if bits >> i & 1}


# ------------------------------------------------------------------ ufa.bugs plugin (gate VA8, oracle VA8_BIT)
try:
    from ufa.bugs import AGENT, Firing, register_gate, register_oracle
    from ufa.bugs.params import Params
    from ufa.bugs.stream import Stream
except Exception:                                     # the module also runs stand alone (census, decode)
    register_gate = register_oracle = None


def _cached(s):
    c = getattr(s, "_va8", None)
    if c is None:
        c = gate_steps([s.obs(t) for t in range(len(s))])
        try:
            s._va8 = c
        except Exception:
            pass
    return c


def gate_va8(s, P, cfg: dict) -> list:
    """cfg {"id": <cause id>} or {"state": <prefix state>}: the steps whose gate (or prefix state) passed."""
    cid = cfg.get("id") or "S:" + cfg["state"]
    g = _cached(s)
    return [t for t in range(len(g)) if cid in g[t]]


def oracle_bit(s, P, cfg: dict) -> list:
    """cfg {"id": <cause id>}: the steps whose published map name carries the cause's bit."""
    cid = cfg["id"]
    out = []
    for t in range(len(s)):
        ids = decode_bits(s.obs(t).get("extra", {}).get("map", ""))
        if cid in ids:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="va8_bit", detail={"bit": BIT[cid]}))
    return out


if register_gate is not None:
    register_gate("VA8", gate_va8)
    register_oracle("VA8_BIT", oracle_bit)
