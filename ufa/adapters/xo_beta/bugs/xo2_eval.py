"""XO2 step evaluator, Python reference (more-bugs round 2026-12-08, DESIGN DRAFT 4, per cause predicates).

One evaluator per control step reads ONE view per step. In Python the view comes from the canonical observation, in
the JS port (support block XO2-CORE in src/sim/match.ts, called by the bridge after each reset and step reply) from
the bridge's reply, through the same conversions the adapter applies (adapter.py _to_canonical: hp = health + shield,
yaw_deg = wrap(90 + degrees(yaw)), positions passed through). Per Match state resets at every Match start (the reset
reply, a row carrying round_start, ufa_bridge.ts 167).

The core builds a context per step (lists of this step's own hits, damage, pickups, shots, reload and switch edges)
and keeps the per Match history. Each cause is one predicate over (context, history), in xo2_causes.py, with its JS
text beside it. Bit identical by construction: only + - * /, comparisons on IEEE doubles, squared distances, a fixed
Horner series for the view direction and literal constants. Ids are neutral; this file carries no class words.
"""
from __future__ import annotations

import math
from typing import Any

NOT_GUNS = (None, "fists", "melee")
WALK = 6.6                    # m/s, MOVE.walkSpeed (balance.ts 271)
CROUCH = 4.4                  # m/s, MOVE.crouchSpeed (balance.ts 273)
STEP_S = 8.0 / 60.0           # one control step: TICKS_PER_STEP 8 x 1/60 s (ufa_bridge.ts)
DEG2RAD = 0.017453292519943295
COS20 = 0.9396926207859084
COS15 = 0.9659258262890683
COS60 = 0.5000000000000001


def wrap_deg(a: float) -> float:
    a = math.fmod(a, 360.0)
    if a <= -180.0:
        a += 360.0
    elif a > 180.0:
        a -= 360.0
    return a


def cos_sin_deg(d: float) -> tuple[float, float]:
    """cos and sin of d degrees (|d| <= 180) by a fixed Horner series, error under 1e-10, same bits in JS."""
    r = d * DEG2RAD
    x2 = r * r
    c = 1.0 - x2 / 2.0 * (1.0 - x2 / 12.0 * (1.0 - x2 / 30.0 * (1.0 - x2 / 56.0 * (1.0 - x2 / 90.0 * (
        1.0 - x2 / 132.0 * (1.0 - x2 / 182.0 * (1.0 - x2 / 240.0 * (1.0 - x2 / 306.0 * (1.0 - x2 / 380.0)))))))))
    s = r * (1.0 - x2 / 6.0 * (1.0 - x2 / 20.0 * (1.0 - x2 / 42.0 * (1.0 - x2 / 72.0 * (1.0 - x2 / 110.0 * (
        1.0 - x2 / 156.0 * (1.0 - x2 / 210.0 * (1.0 - x2 / 272.0 * (1.0 - x2 / 342.0 * (1.0 - x2 / 420.0))))))))))
    return c, s


def view_from_obs(o: dict[str, Any]) -> dict[str, Any]:
    s = o["self"]
    x = o["extra"]
    return {
        "pos": s["pos"], "vel": s["vel"], "yaw": s["yaw_deg"], "hp": s["hp"], "sh": s["armor"],
        "weapon": s["weapon"], "mag": s["ammo_mag"], "reserve": s["ammo_reserve"], "alive": s["alive"],
        "crouched": s["crouched"], "reloading": x["reloading"], "mag_size": x["mag_size"], "slots": x["slots"],
        "grounded": x["grounded"], "deployed": x["deployed"],
        "actors": [{"id": a["id"], "pos": a["pos"], "alive": a["alive"], "hostile": a["hostile"], "los": a["los"]}
                   for a in o["actors"]],
        "events": [{"type": e["type"], "source": e["source"], "target": e["target"], "detail": e["detail"] or {}}
                   for e in o["events"]],
    }


def sq(x: float) -> float:
    return x * x


def hdist2(p: list[float], q: list[float]) -> float:
    dx = q[0] - p[0]
    dy = q[1] - p[1]
    return dx * dx + dy * dy


def facing(v: dict[str, Any], tp: list[float], cos_thr: float) -> bool:
    """True when the horizontal view direction is within acos(cos_thr) of the direction to tp."""
    c, s = cos_sin_deg(v["yaw"])
    dx = tp[0] - v["pos"][0]
    dy = tp[1] - v["pos"][1]
    d2 = dx * dx + dy * dy
    if d2 <= 0.0:
        return False
    dot = dx * c + dy * s
    return dot > 0.0 and dot * dot >= cos_thr * cos_thr * d2


def actor(v: dict[str, Any] | None, aid: Any) -> dict[str, Any] | None:
    if v is None:
        return None
    for a in v["actors"]:
        if a["id"] == aid:
            return a
    return None


def alive_before(prev: dict[str, Any] | None, aid: Any) -> bool:
    a = actor(prev, aid)
    return a is None or a["alive"] is not False


def within(n: int, steps: list[int], lo: int, hi: int) -> bool:
    return any(lo <= n - m <= hi for m in steps)


class XO2Eval:
    def __init__(self, preds: list[tuple[str, Any]]) -> None:
        self.preds = preds
        self.reset(None)

    def reset(self, v: dict[str, Any] | None) -> None:
        self.n = 0
        self.prev = v
        self.prev2 = None
        self.landed = bool(v is not None and v["deployed"] and v["grounded"])
        self.fist = []        # [n, target, d2] own fist hits on a live target, last 12 steps
        self.taken = []       # [n, source, faced] damage taken from another actor, last 3 steps
        self.trk = []         # [id, consecutive steps in view]
        self.ground_n = -99   # step of the latest ground contact after being airborne (after the first landing)
        self.wpick = []       # steps of own weapon pickups
        self.chest = []       # steps of own chest opens
        self.chest_pick = []  # steps of own pickups 1..10 steps after an own chest open
        self.fired = 0        # own gun shots this Match
        self.rl_done = []     # steps where a reload completed to a full magazine
        self.switched = []    # gun ids switched to this Match
        self.gunhit = []      # [n, target] own gun hits on a live target, last 3 steps
        self.rls = 0          # own reload starts this Match
        self.elite = []       # steps of own elite or vault chest opens
        self.rare_pick = []   # steps of own rare pickups 1..10 steps after an own elite or vault chest open
        self.heal_done = []   # steps where health or shield rose (a completed heal item use)

    def context(self, v: dict[str, Any]) -> dict[str, Any]:
        n = self.n
        p = self.prev
        ev = v["events"]
        fist_now = []
        for e in ev:
            if e["type"] == "hit" and e["source"] == "self" and e["detail"].get("weapon") == "melee" \
                    and alive_before(p, e["target"]):
                a = actor(v, e["target"])
                fist_now.append([e["target"], hdist2(v["pos"], a["pos"]) if a is not None else -1.0])
        taken_now = []
        for e in ev:
            if e["type"] == "damage_taken" and e["target"] == "self" and e["source"] is not None \
                    and e["detail"].get("self_damage") is not True and e["detail"].get("hazard") is not True:
                taken_now.append(e["source"])
        trk_new = []
        for a in v["actors"]:
            if a["alive"] and a["hostile"] and a["los"] is True and hdist2(v["pos"], a["pos"]) <= sq(10.0) \
                    and facing(v, a["pos"], COS15):
                k = 1
                for q in self.trk:
                    if q[0] == a["id"]:
                        k = q[1] + 1
                trk_new.append([a["id"], k])
        pick_now = [e["detail"].get("kind") for e in ev if e["type"] == "pickup" and e["source"] == "self"]
        chest_now = any(e["type"] == "objective" and e["source"] == "self"
                        and e["detail"].get("kind") == "chest_opened" for e in ev)
        shots_now = [e["detail"].get("weapon") for e in ev if e["type"] == "weapon_fired" and e["source"] == "self"
                     and e["detail"].get("weapon") not in NOT_GUNS]
        gunhit_now = []
        for e in ev:
            if e["type"] == "hit" and e["source"] == "self" and e["detail"].get("weapon") not in NOT_GUNS \
                    and alive_before(p, e["target"]):
                a = actor(v, e["target"])
                gunhit_now.append([e["target"], hdist2(v["pos"], a["pos"]) if a is not None else -1.0,
                                   e["detail"].get("headshot") is True, e["detail"].get("weapon")])
        fistkill_now = any(e["type"] == "kill" and e["source"] == "self" and e["detail"].get("weapon") in NOT_GUNS
                           and alive_before(p, e["target"]) for e in ev)
        gunkill_now = any(e["type"] == "kill" and e["source"] == "self" and e["detail"].get("weapon") not in NOT_GUNS
                          and alive_before(p, e["target"]) for e in ev)
        gun_held = v["weapon"] not in NOT_GUNS
        fisthead_now = any(e["type"] == "hit" and e["source"] == "self" and e["detail"].get("weapon") == "melee"
                           and e["detail"].get("headshot") is True and alive_before(p, e["target"]) for e in ev)
        rare_now = any(e["type"] == "pickup" and e["source"] == "self" and e["detail"].get("rare") is True for e in ev)
        elite_now = any(e["type"] == "objective" and e["source"] == "self" and e["detail"].get("kind") == "chest_opened"
                        and e["detail"].get("tier") in ("elite", "vault") for e in ev)
        p2 = self.prev2
        turn2 = abs(wrap_deg(v["yaw"] - p2["yaw"])) if p2 is not None else 0.0
        health_up = bool(p is not None and v["alive"] and p["alive"] and v["hp"] - v["sh"] > p["hp"] - p["sh"] + 0.5)
        shield_up = bool(p is not None and v["alive"] and p["alive"] and v["sh"] > p["sh"] + 0.5)
        ng = 0
        for x in v["slots"]:
            if x is not None and x not in ("medkit", "shieldpot"):
                ng += 1
        npg = 0
        if p is not None:
            for x in p["slots"]:
                if x is not None and x not in ("medkit", "shieldpot"):
                    npg += 1
        return {
            "n": n, "p": p, "p2": self.prev2, "v": v, "fist_now": fist_now, "taken_now": taken_now,
            "sp2": v["vel"][0] * v["vel"][0] + v["vel"][1] * v["vel"][1], "trk_new": trk_new,
            "pick_now": pick_now, "chest_now": chest_now, "shots_now": shots_now, "gunhit_now": gunhit_now,
            "fistkill_now": fistkill_now, "gunkill_now": gunkill_now, "gun_held": gun_held,
            "had_pick": len(self.wpick) > 0,
            "rl_start": bool(p is not None and not p["reloading"] and v["reloading"] and gun_held
                             and p["weapon"] == v["weapon"]),
            "rl_full": bool(p is not None and p["reloading"] and not v["reloading"] and gun_held
                            and p["weapon"] == v["weapon"] and v["mag"] is not None and v["mag"] == v["mag_size"]),
            "switch_now": bool(p is not None and p["weapon"] not in NOT_GUNS and gun_held
                               and p["weapon"] != v["weapon"] and len(pick_now) == 0),
            "fisthead_now": fisthead_now, "rare_now": rare_now, "elite_now": elite_now, "turn2": turn2,
            "health_up": health_up, "shield_up": shield_up, "guns_n": ng, "guns_p": npg,
        }

    def update(self, c: dict[str, Any]) -> None:
        n, p, v = c["n"], c["p"], c["v"]
        for t, d in c["fist_now"]:
            self.fist.append([n, t, d])
        self.fist = [r for r in self.fist if n - r[0] < 12]
        for s in c["taken_now"]:
            a = actor(v, s)
            self.taken.append([n, s, a is None or facing(v, a["pos"], COS60)])
        self.taken = [r for r in self.taken if n - r[0] <= 3]
        self.trk = c["trk_new"]
        if p is not None and not p["grounded"] and v["grounded"] and self.landed:
            self.ground_n = n
        if v["deployed"] and v["grounded"]:
            self.landed = True
        if "weapon" in c["pick_now"]:
            self.wpick.append(n)
        if c["pick_now"] and within(n, self.chest, 1, 10):
            self.chest_pick.append(n)
        if c["chest_now"]:
            self.chest.append(n)
        self.fired += len(c["shots_now"])
        if c["rl_full"]:
            self.rl_done.append(n)
        if c["switch_now"] and v["weapon"] not in self.switched:
            self.switched.append(v["weapon"])
        for g in c["gunhit_now"]:
            self.gunhit.append([n, g[0]])
        self.gunhit = [r for r in self.gunhit if n - r[0] <= 3]
        if c["rl_start"]:
            self.rls += 1
        if c["rare_now"] and within(n, self.elite, 1, 10):
            self.rare_pick.append(n)
        if c["elite_now"]:
            self.elite.append(n)
        if c["health_up"] or c["shield_up"]:
            self.heal_done.append(n)
        self.prev2, self.prev = p, v

    def step(self, v: dict[str, Any]) -> list[str]:
        self.n += 1
        c = self.context(v)
        out = [cid for cid, fn in self.preds if fn(c, self)]
        self.update(c)
        return out


def run_stream(rows: list[dict[str, Any]], preds: list[tuple[str, Any]]) -> list[tuple[int, list[str]]]:
    """rows: stream rows without the meta row. Returns (row index, ids true) per row."""
    ev = XO2Eval(preds)
    res = []
    for i, r in enumerate(rows):
        o = r["obs"]
        v = view_from_obs(o)
        if any(e["type"] == "round_start" for e in o["events"]):
            ev.reset(v)
            res.append((i, []))
            continue
        res.append((i, ev.step(v)))
    return res
