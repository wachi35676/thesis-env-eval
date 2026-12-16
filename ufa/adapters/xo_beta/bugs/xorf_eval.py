"""XORF step evaluator, Python reference (refill round, brief BRIEF-NEWCAUSES-2026-12-14 + addendum LEAD3, 2026-12-15).

A NEW evaluator beside the frozen XO2 one (xo2_eval.py, not edited). The same evaluator runs inside the game as the
support block XORF-CORE (bugs-work/refill/xorf_core.js, a plain JS port, checked equal on recorded streams), called by
the bridge once per reply just before the reply is written (support block XORF-REPLY). A reply carrying a round_start
event starts a Match (reset), any other state reply is a step: exactly the rule run_stream below applies to recorded
rows, and the rule the frozen XO2 plugin applies.

The view adds to the frozen view the quantities the refill causes read: the view pitch, the eye height, every actor's
body centre and hp, every event's amount and the alive count. Conversions follow the adapter (adapter.py
_to_canonical): yaw_deg = wrap(90 + degrees(yaw)), pitch_deg = degrees(pitch), hp = health + shield, positions passed
through. Bit identical by construction: only + - * /, comparisons on IEEE doubles, squared lengths, the frozen fixed
Horner series for cos and sin, and literal constants (no atan2, no sqrt, no acos). Ids are neutral; no class words.
"""
from __future__ import annotations

import math
from typing import Any

WALK = 6.6                    # m/s, MOVE.walkSpeed (balance.ts 271), as the frozen evaluator
STEP_S = 8.0 / 60.0           # one control step: TICKS_PER_STEP 8 x 1/60 s (ufa_bridge.ts)
DEG2RAD = 0.017453292519943295
# cos of 1, 2 and 3 degrees (view cone) and of 1, 2 and 4 degrees (bearing change), as literals (same text in the JS core)
COS1 = 0.9998476951563913
COS2 = 0.9993908270190958
COS3 = 0.9986295347545738
COSB = {1: 0.9998476951563913, 2: 0.9993908270190958, 4: 0.9975640502598242}
COSTOL = {1: COS1, 2: COS2, 3: COS3}
FAR = 1.0e9
# Track keys (mode, tol, lo, hi): a run per hostile actor id of consecutive steps on which the actor is alive, hostile,
# in line of sight (los true), at a horizontal distance from the eye in [lo, hi] m and inside the view cone (3d: the
# angle between the view direction and the line from the eye to the actor's body centre is at most tol degrees; yaw:
# the horizontal angle only). Fixed list; every run is kept for every key whatever is armed.
TRACK_KEYS = [
    ("3d", 1, 10.0, 25.0), ("3d", 1, 15.0, 40.0), ("3d", 1, 25.0, 60.0), ("3d", 2, 10.0, 25.0), ("3d", 2, 15.0, 40.0), ("3d", 2, 25.0, 60.0),
    ("3d", 2, 40.0, 80.0), ("3d", 2, 10.0, FAR), ("3d", 2, 15.0, FAR), ("3d", 3, 10.0, 25.0), ("3d", 3, 15.0, 40.0),
    ("3d", 3, 25.0, 60.0), ("3d", 3, 10.0, FAR), ("3d", 3, 15.0, FAR),
    ("yaw", 1, 15.0, 40.0), ("yaw", 1, 25.0, 60.0), ("yaw", 2, 15.0, 40.0), ("yaw", 2, 25.0, 60.0),
]


def wrap_deg(a: float) -> float:
    a = math.fmod(a, 360.0)
    if a <= -180.0:
        a += 360.0
    elif a > 180.0:
        a -= 360.0
    return a


def cos_sin_deg(d: float) -> tuple[float, float]:
    """cos and sin of d degrees (|d| <= 180) by the frozen fixed Horner series (xo2_eval.py), same bits in JS."""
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
        "pos": s["pos"], "vel": s["vel"], "yaw": s["yaw_deg"], "pitch": s["pitch_deg"], "eye_h": x["eye_height_now"],
        "hp": s["hp"], "sh": s["armor"], "alive": s["alive"], "grounded": x["grounded"], "deployed": x["deployed"],
        "alive_count": x["alive_count"],
        "actors": [{"id": a["id"], "pos": a["pos"], "center": a["center"], "hp": a["hp"], "alive": a["alive"],
                    "hostile": a["hostile"], "los": a["los"]} for a in o["actors"]],
        "events": [{"type": e["type"], "source": e["source"], "target": e["target"], "amount": e["amount"],
                    "detail": e["detail"] or {}} for e in o["events"]],
    }


def sq(x: float) -> float:
    return x * x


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


def bearing_turned(u0: float, u1: float, w0: float, w1: float, cosx: float) -> bool:
    """True when the horizontal angle between vectors u and w is at least acos(cosx)."""
    u2 = u0 * u0 + u1 * u1
    w2 = w0 * w0 + w1 * w1
    if u2 <= 0.0 or w2 <= 0.0:
        return False
    dot = u0 * w0 + u1 * w1
    return dot <= 0.0 or dot * dot <= cosx * cosx * u2 * w2


class XORFEval:
    def __init__(self, preds: list[tuple[str, Any]]) -> None:
        self.preds = preds
        self.reset(None)

    def reset(self, v: dict[str, Any] | None) -> None:
        self.n = 0
        self.prev = v
        self.landed = bool(v is not None and v["deployed"] and v["grounded"])
        self.land_n = 0 if self.landed else -1   # step of the first landing of this Match (-1: not yet)
        self.runs = {k: {} for k in TRACK_KEYS}   # track key -> {actor id: consecutive steps}
        self.hits = 0                              # own fist hits on a live target this Match
        self.tdmg = {}                             # actor id -> own fist damage this Match
        self.thits = {}                            # actor id -> own fist hits this Match
        self.dmg = 0.0                             # own fist damage this Match
        self.taken = 0.0                           # damage taken from other actors this Match
        self.hurt_by = []                          # ids of actors that damaged the agent this Match

    def context(self, v: dict[str, Any]) -> dict[str, Any]:
        n = self.n
        p = self.prev
        ev = v["events"]
        fist_now = []     # [target, amount, hp of the target in the previous view or -1]
        for e in ev:
            if e["type"] == "hit" and e["source"] == "self" and e["detail"].get("weapon") == "melee" \
                    and alive_before(p, e["target"]):
                a0 = actor(p, e["target"])
                amt = e["amount"] if e["amount"] is not None else 0.0
                fist_now.append([e["target"], amt, a0["hp"] if a0 is not None else -1.0])
        taken_now = []
        for e in ev:
            if e["type"] == "damage_taken" and e["target"] == "self" and e["source"] is not None \
                    and e["detail"].get("self_damage") is not True and e["detail"].get("hazard") is not True:
                taken_now.append([e["source"], e["amount"] if e["amount"] is not None else 0.0])
        sp2 = v["vel"][0] * v["vel"][0] + v["vel"][1] * v["vel"][1]
        live = bool(v["alive"]) and self.landed
        cy, sy = cos_sin_deg(v["yaw"])
        cp, spp = cos_sin_deg(v["pitch"])
        ex, ey, ez = v["pos"][0], v["pos"][1], v["pos"][2] + v["eye_h"]
        tracks = {}       # track key -> list of [id, run length, tmov, turned1, turned2, turned4, dz]
        newruns = {k: {} for k in TRACK_KEYS}
        if live:
            for a in v["actors"]:
                if not (a["alive"] is True and a["hostile"] is True and a["los"] is True):
                    continue
                c = a["center"]
                dx = c[0] - ex
                dy = c[1] - ey
                dz = c[2] - ez
                h2 = dx * dx + dy * dy
                if h2 <= 0.0:
                    continue
                r2 = h2 + dz * dz
                dot3 = dx * cp * cy + dy * cp * sy + dz * spp
                doth = dx * cy + dy * sy
                a0 = actor(p, a["id"])
                tmov = False
                t1 = t2 = t4 = False
                if a0 is not None and p is not None:
                    mx = a["pos"][0] - a0["pos"][0]
                    my = a["pos"][1] - a0["pos"][1]
                    tmov = mx * mx + my * my >= sq(WALK * STEP_S)
                    u0 = a0["center"][0] - p["pos"][0]
                    u1 = a0["center"][1] - p["pos"][1]
                    t1 = bearing_turned(u0, u1, dx, dy, COSB[1])
                    t2 = bearing_turned(u0, u1, dx, dy, COSB[2])
                    t4 = bearing_turned(u0, u1, dx, dy, COSB[4])
                for key in TRACK_KEYS:
                    mode, tol, lo, hi = key
                    if not (lo * lo <= h2 and h2 <= hi * hi):
                        continue
                    ct = COSTOL[tol]
                    if mode == "3d":
                        ok = dot3 > 0.0 and dot3 * dot3 >= ct * ct * r2
                    else:
                        ok = doth > 0.0 and doth * doth >= ct * ct * h2
                    if not ok:
                        continue
                    k = self.runs[key].get(a["id"], 0) + 1
                    newruns[key][a["id"]] = k
                    tracks.setdefault(key, []).append([a["id"], k, tmov, t1, t2, t4, dz])
        hits_after = self.hits + len(fist_now)
        return {
            "n": n, "p": p, "v": v, "live": live, "sp2": sp2, "fist_now": fist_now, "taken_now": taken_now,
            "tracks": tracks, "newruns": newruns, "hits_after": hits_after,
            "airborne": live and not v["grounded"],
        }

    def update(self, c: dict[str, Any]) -> None:
        n, v = c["n"], c["v"]
        self.runs = c["newruns"]
        for t, amt, _hp in c["fist_now"]:
            self.hits += 1
            self.dmg += amt
            self.tdmg[t] = self.tdmg.get(t, 0.0) + amt
            self.thits[t] = self.thits.get(t, 0) + 1
        for s, amt in c["taken_now"]:
            self.taken += amt
            if s not in self.hurt_by:
                self.hurt_by.append(s)
        if v["deployed"] and v["grounded"] and not self.landed:
            self.landed = True
            self.land_n = n
        self.prev = v

    def step(self, v: dict[str, Any]) -> list[str]:
        self.n += 1
        c = self.context(v)
        out = [cid for cid, fn in self.preds if fn(c, self)]
        self.update(c)
        return out


def run_stream(rows: list[dict[str, Any]], preds: list[tuple[str, Any]]) -> list[tuple[int, list[str]]]:
    """rows: stream rows without the meta row. Returns (row index, ids true) per row. A row carrying round_start
    starts a Match (as the frozen XO2 plugin)."""
    ev = XORFEval(preds)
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
