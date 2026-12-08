"""Astra Floor (uid R15350) AF9 gates and oracle, rebuild of 2026-12-09 (bugs-work/more1209/DESIGN-AF9-2026-12-09.md).

Gate type AF9 (cfg ``pred``): the steps of a stream at which the AF9 tracker's predicate ``pred`` holds. The tracker and every
predicate are a line by line port of the AF9-EVAL block and the cause blocks that make_armed_set_2026_12_09.py writes into
lib/game.ts: the evaluator in the game runs at the end of each control step on the game's own state, this tracker on the
canonical observation of the same step (positions, magazine, reserve, reloading, wave, mode, events). Squared distances in the
same order, fixed thresholds, no square root.
Oracle type AF9_BIT (cfg ``bit``): the steps whose extra.grenades, less the clean value 3, carries the bit.

Row model: a life starts at row 0 and at every restart row (applied action None; every restart reloads the page).
Common gate G0 at step t: not a life start row; agent alive at t-1 and t (extra.mode not 'dead'); no death event at t.

Standard library only.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

GREN_CLEAN = 3

# ------------------------------------------------------------------ tracker


SP3 = 0.16          # (3 m/s * 8/60 s)^2 = 0.4^2
SP2 = 0.0711        # (2 m/s * 8/60 s)^2 ~ 0.2667^2 (0.07111...), written as the constant 0.0711


def own(events, typ):
    return [e for e in events if e.get("type") == typ and e.get("source") == "self"]


class Tracker:
    def __init__(self):
        self.prev = None          # obs at t-1
        self.prev2 = None         # obs at t-2 (same life)
        self.t = 0
        self.life_t = 0
        self.hit_steps = []       # life step indices with an own hit
        self.hit_targets = {}     # life step index -> set of own hit target ids
        self.dmg_steps = []       # life step indices with damage taken
        self.kill_steps = []
        self.first_hit = {}       # target id -> life step of the first own hit on it
        self.ed = 0               # empty reload completions in this life
        self.ed_w2 = 0
        self.last_ed = None

    def new_life(self, obs):
        self.prev, self.prev2 = obs, None
        self.life_t = 0
        self.hit_steps, self.hit_targets, self.dmg_steps, self.kill_steps = [], {}, [], []
        self.first_hit = {}
        self.ed, self.ed_w2, self.last_ed = 0, 0, None

    def step(self, row):
        """Returns the feature dict F of this step (None on a life start row or when G0 fails); memory is updated."""
        obs = row["obs"]
        if row.get("action") is None:
            self.new_life(obs)
            return None
        self.life_t += 1
        t = self.life_t
        p, p2 = self.prev, self.prev2
        s, ps = obs["self"], p["self"]
        ev = obs.get("events") or []
        x, px = obs["extra"], p["extra"]
        alive = x.get("mode") != "dead"
        palive = px.get("mode") != "dead"
        death = any(e.get("type") == "death" for e in ev)
        g0 = alive and palive and not death
        pa = {a["id"]: a for a in p.get("actors") or []}
        p2a = {a["id"]: a for a in (p2.get("actors") or [])} if p2 is not None else {}
        sx, sy = ps["pos"][0], ps["pos"][1]
        def rec(e):
            a = pa.get(e.get("target"))
            if a is None:
                return None
            dx = a["pos"][0] - sx
            dy = a["pos"][1] - sy
            d2 = dx * dx + dy * dy
            b = p2a.get(e.get("target"))
            if b is not None:
                mx = a["pos"][0] - b["pos"][0]
                my = a["pos"][1] - b["pos"][1]
                m2 = mx * mx + my * my
            else:
                m2 = -1.0
            ex = a["pos"][0] - s["pos"][0]
            ey = a["pos"][1] - s["pos"][1]
            dn2 = ex * ex + ey * ey
            return {"id": e.get("target"), "kind": (e.get("detail") or {}).get("enemy_kind"), "d2": d2, "m2": m2, "dn2": dn2}
        hits = [r for r in (rec(e) for e in own(ev, "hit")) if r is not None]
        kills = [r for r in (rec(e) for e in own(ev, "kill")) if r is not None]
        vx = s["pos"][0] - ps["pos"][0]
        vy = s["pos"][1] - ps["pos"][1]
        v2 = vx * vx + vy * vy
        dmg = any(e.get("type") == "damage_taken" for e in ev)
        rend = any(e.get("type") == "round_end" for e in ev)
        wave = x.get("wave")
        rl0, rl1 = bool(px.get("reloading")), bool(x.get("reloading"))
        empty_done = rl0 and ps["ammo_mag"] == 0 and s["ammo_mag"] > 0
        reserve_out = ps["ammo_reserve"] > 0 and s["ammo_reserve"] == 0
        dry = s["ammo_mag"] == 0 and s["ammo_reserve"] == 0 and ps["ammo_mag"] > 0
        F = None
        if g0:
            F = {"t": t, "hits": hits, "kills": kills, "v2": v2, "air": s["pos"][2] > 0, "pair": ps["pos"][2] > 0, "dmg": dmg,
                 "rend": rend, "wave": wave, "empty_done": empty_done, "reserve_out": reserve_out, "dry": dry,
                 "hp_prev": ps["hp"], "rl_prev": rl0, "hit_steps": list(self.hit_steps), "dmg_steps": list(self.dmg_steps),
                 "kill_steps": list(self.kill_steps), "hit_targets": {k: set(v) for k, v in self.hit_targets.items()},
                 "first_hit": dict(self.first_hit),
                 "ed": self.ed + (1 if empty_done else 0), "ed_w2": self.ed_w2 + (1 if (empty_done and wave >= 2) else 0),
                 "last_ed": t if empty_done else self.last_ed, "mag": s["ammo_mag"], "reserve": s["ammo_reserve"]}
        # memory update (after F is built: F carries memory of steps strictly before t, plus this step's own reload count)
        if hits:
            self.hit_steps.append(t)
            self.hit_targets[t] = {h["id"] for h in hits}
            for h in hits:
                if h["id"] not in self.first_hit:
                    self.first_hit[h["id"]] = t
        if kills:
            self.kill_steps.append(t)
        if dmg:
            self.dmg_steps.append(t)
        if empty_done:
            self.ed += 1
            self.last_ed = t
            if wave >= 2:
                self.ed_w2 += 1
        self.prev2, self.prev = p, obs
        return F


def stream_features(rows):
    tr = Tracker()
    out = []
    for r in rows:
        out.append((r["i"], tr.step(r)))
    return out

# ------------------------------------------------------------------ predicates


BLOAT, GOREFAST, CRAWLER = 4, 1, 5
V3 = 0.16          # own speed 3 m/s or more over one control step (0.4 m)
M12 = 0.0256       # target moved 0.16 m or more from t-2 to t-1 (1.2 m/s)


def recent(steps, t, w):
    """some step s of the list with t - w <= s <= t - 1"""
    return any(t - w <= s <= t - 1 for s in steps)


def hit_any(F, f):
    return any(f(h) for h in F["hits"])


def kill_any(F, f):
    return any(f(k) for k in F["kills"])


def burst(F, n, w):
    """own hit at t and at least n-1 earlier own hit steps in [t-w+1, t-1]"""
    return bool(F["hits"]) and sum(1 for s in F["hit_steps"] if F["t"] - w + 1 <= s <= F["t"] - 1) >= n - 1


def switch(F, w):
    """an own hit at t on a target X, and an own hit on a target other than X at some step in [t-w, t-1]"""
    for h in F["hits"]:
        for s in range(F["t"] - w, F["t"]):
            if any(o != h["id"] for o in F["hit_targets"].get(s, ())):
                return True
    return False


def fast_kill(k, F, w):
    """the killed target's first own hit of this life lies at most w steps before t (and before t)"""
    fh = F["first_hit"].get(k["id"])
    return fh is not None and F["t"] - fh <= w


def away(x, F):
    return x["d2"] <= 49.0 and x["dn2"] > x["d2"] and F["v2"] >= V3


W2 = lambda F: F["wave"] >= 2
R = {
    "R01": lambda F: kill_any(F, lambda k: k["d2"] >= 625.0),
    "R02": lambda F: F["v2"] >= V3 and kill_any(F, lambda k: k["d2"] >= 400.0),
    "R03": lambda F: recent(F["dmg_steps"], F["t"], 3) and kill_any(F, lambda k: k["d2"] >= 36.0),
    "R04": lambda F: burst(F, 3, 5) and hit_any(F, lambda h: h["d2"] >= 400.0),
    "R06": lambda F: bool(F["kills"]) and recent(F["kill_steps"], F["t"], 4),
    "R07": lambda F: switch(F, 2),
    "R09": lambda F: (F["air"] or F["pair"]) and kill_any(F, lambda k: k["d2"] >= 225.0),
    "R11": lambda F: kill_any(F, lambda k: k["kind"] == CRAWLER and k["d2"] >= 225.0),
    "R12": lambda F: kill_any(F, lambda k: k["m2"] >= M12 and k["d2"] >= 225.0),
    "R13": lambda F: recent(F["dmg_steps"], F["t"], 4) and hit_any(F, lambda h: h["d2"] >= 625.0),
    "R14": lambda F: bool(F["kills"]) and sum(1 for s in F["kill_steps"] if F["t"] - 10 <= s <= F["t"] - 1) >= 2,
    "R17": lambda F: recent(F["kill_steps"], F["t"], 2) and hit_any(F, lambda h: h["d2"] >= 400.0),
    "R18": lambda F: kill_any(F, lambda k: fast_kill(k, F, 5)),
}

P = {
    "P01": lambda F: F["empty_done"],
    "P02": lambda F: F["reserve_out"],
    "P03": lambda F: F["dry"],
    "P04": lambda F: F["rend"],
    "P05": lambda F: W2(F) and bool(F["kills"]),
    "P06": lambda F: kill_any(F, lambda k: k["kind"] == BLOAT),
    "P07": lambda F: W2(F) and F["empty_done"],
    "P08": lambda F: hit_any(F, lambda h: h["kind"] == BLOAT),
    "P09": lambda F: F["rend"] and F["hp_prev"] < 100,
    "P10": lambda F: W2(F) and bool(F["hits"]),
    "P12": lambda F: W2(F) and F["reserve_out"],
    "P14": lambda F: W2(F) and F["dry"],
    "P15": lambda F: F["rend"] and F["rl_prev"],
}

RP = {
    "RP01": lambda F: W2(F) and kill_any(F, lambda k: k["d2"] >= 400.0),
    "RP02": lambda F: hit_any(F, lambda h: h["kind"] == BLOAT and h["d2"] >= 225.0),
    "RP03": lambda F: W2(F) and recent(F["dmg_steps"], F["t"], 4) and bool(F["kills"]),
    "RP04": lambda F: W2(F) and burst(F, 3, 5) and hit_any(F, lambda h: h["d2"] >= 225.0),
    "RP05": lambda F: W2(F) and (F["air"] or F["pair"]) and bool(F["hits"]),
    "RP06": lambda F: W2(F) and hit_any(F, lambda h: h["m2"] >= M12 and h["d2"] >= 225.0),
    "RP07": lambda F: W2(F) and switch(F, 2),
    "RP08": lambda F: W2(F) and hit_any(F, lambda h: away(h, F)),
    "RP09": lambda F: W2(F) and F["v2"] >= V3 and hit_any(F, lambda h: h["d2"] >= 225.0),
    "RP10": lambda F: recent(F["dmg_steps"], F["t"], 4) and hit_any(F, lambda h: h["kind"] == BLOAT),
    "RP11": lambda F: W2(F) and bool(F["kills"]) and recent(F["kill_steps"], F["t"], 4),
    "RP12": lambda F: W2(F) and hit_any(F, lambda h: h["d2"] >= 625.0),
    "RP13": lambda F: kill_any(F, lambda k: k["kind"] == BLOAT and k["d2"] >= 100.0),
    "RP14": lambda F: F["v2"] >= V3 and hit_any(F, lambda h: h["kind"] == BLOAT),
    "RP15": lambda F: W2(F) and kill_any(F, lambda k: fast_kill(k, F, 5)),
    "RP16": lambda F: W2(F) and recent(F["kill_steps"], F["t"], 2) and hit_any(F, lambda h: h["d2"] >= 225.0),
}

ALL = {**R, **P, **RP}


def _features(s: Stream) -> list:
    f = getattr(s, "_af9_features", None)
    if f is None:
        tr = Tracker()
        f = [tr.step(r) for r in s.records]
        s._af9_features = f
    return f


def gate_af9(s: Stream, P: Params, cfg: dict) -> list[int]:
    pred = ALL[str(cfg["pred"])]
    return [t for t, F in enumerate(_features(s)) if F is not None and pred(F)]


def code_at(s: Stream, t: int) -> int:
    g = (s.obs(t).get("extra") or {}).get("grenades")
    if g is None:
        return 0
    return int(round(float(g))) - GREN_CLEAN


def oracle_af9_bit(s: Stream, P: Params, cfg: dict) -> list:
    bit = int(cfg["bit"])
    out = []
    for t in range(len(s)):
        c = code_at(s, t)
        if c > 0 and (c >> bit) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="AF9_BIT", detail={"bit": bit, "code": c}))
    return out


register_gate("AF9", gate_af9, replace=True)
register_oracle("AF9_BIT", oracle_af9_bit, replace=True)


def memguard() -> None:
    """Launch preflight: remove a stale vinext dev lock left by a killed dev server in the AF9 patched mirror (never in the
    hook-only working copy)."""
    from pathlib import Path
    lock = Path("D:/fps-slr/bugs-2026-12/astra_floor/more1209/b9/patched") / ".vinext" / "dev" / "lock.json"
    if lock.is_file():
        lock.unlink()
