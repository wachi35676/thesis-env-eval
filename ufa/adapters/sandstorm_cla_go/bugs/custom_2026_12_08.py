"""Sandstorm (Cla-Go) repair round of 2026-12-08: gate SS9 and oracle SS9_BIT.

Why (rulings 4 and 8 of RULINGS-2026-12-07-NIGHT.md): the freeze 5 patches acted at the game site with their own
conditions (feet to feet distance, speed in the frame), deliberately WIDER than the telemetry gates, so 95 of 601
oracle firings on the mix check block D fell on steps where the gate had not passed. In the repair build every cause
is ONE predicate on ONE step record:

* the Python gate below evaluates ``sat(cfg, life, k)`` on step records built from the canonical stream;
* the page evaluates the SAME predicate (a line by line JavaScript port, bugs-work/repair/ss9_engine.js, inserted as a
  guarded support block of the hook script in index.html) on step records built from the raw state the adapter
  returns at the end of the same control step, and requires a mark set at the cause's game site in that step
  (a necessary condition only);
* the effect is a code word in the agent's own death counter or kill counter, REPLACED every step
  (counter = natural + code, code = sum of 2**b over the armed causes whose predicate holds at this step), so bit b
  is set at step k if and only if cause b's predicate held at step k. No policy reads either counter.

Step record (both sides): alive, w (weapon id), mag, res, cr (crouched), gr (on ground), rl (reloading), slot,
h2 = vx*vx + vy*vy of the canonical velocity (the game's vx*vx + vz*vz, the same doubles), vz (canonical vertical
velocity), dfa (the agent is the bomb's defuser), ev (events of the step), fire, reload (applied action of the step).
A life starts at the stream's first record and at every in-episode restart record (the reset observation); record 0
of a life never passes. Windows are counted in control steps of the life.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import Stream

KNIVES = ("knife", "butterfly")


def _f(x: Any) -> float | None:
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    return None


def record(s: Stream, t: int) -> dict[str, Any]:
    o = s.obs(t)
    me = o.get("self") or {}
    ex = o.get("extra") or {}
    v = me.get("vel") or [0.0, 0.0, 0.0]
    a = s.action(t) or {}
    evs = []
    for e in o.get("events") or []:
        if not isinstance(e, dict) or e.get("type") not in ("damage_dealt", "damage_taken", "kill", "weapon_fired", "objective"):
            continue
        d = e.get("detail") or {}
        evs.append({"type": e.get("type"), "source": e.get("source"), "target": e.get("target"),
                    "weapon": d.get("weapon"), "dist": _f(d.get("dist")), "head": bool(d.get("head")), "melee": bool(d.get("melee")),
                    "raw": _f(d.get("raw")), "team": bool(d.get("team_hit") or d.get("team_kill")),
                    "action": d.get("action"), "by_agent": bool(d.get("by_agent"))})
    return {"alive": bool(me.get("alive")), "w": me.get("weapon"), "mag": _f(me.get("ammo_mag")), "res": _f(me.get("ammo_reserve")),
            "hp": _f(me.get("hp")), "cr": bool(me.get("crouched")), "gr": bool(ex.get("on_ground")), "rl": bool(ex.get("reloading")), "slot": ex.get("slot"),
            "h2": float(v[0]) * float(v[0]) + float(v[1]) * float(v[1]), "vz": float(v[2]), "dfa": bool(ex.get("defuser_is_agent")),
            "ev": evs, "fire": 1 if a.get("fire") else 0, "reload": 1 if a.get("reload") else 0}


def lives(s: Stream) -> list[list[dict[str, Any]]]:
    """Records split into lives: a new life at record 0 and at every restart record (its obs carries
    restart_obs_events, the reset observation of the in-episode restart). Each element is (stream index, record)."""
    out: list[list[Any]] = []
    for t in range(len(s)):
        r = record(s, t)
        if t == 0 or "restart_obs_events" in s.obs(t):
            out.append([])
            r["fire"], r["reload"] = 0, 0          # the reset observation carries no applied action (page side: {})
        out[-1].append((t, r))
    return out


def _hits(r, W, melee):
    return [e for e in r["ev"] if e["type"] == "damage_dealt" and e["source"] == AGENT and not e["team"]
            and e["weapon"] in W and e["melee"] == melee]


def _kills(r, W):
    return [e for e in r["ev"] if e["type"] == "kill" and e["source"] == AGENT and not e["team"] and e["weapon"] in W]


def sat(c: Mapping[str, Any], L: list, k: int) -> bool:
    """The predicate of gate config c at index k of life L (list of records). Mirrors ss9_engine.js sat()."""
    if k < 1:
        return False
    p, r = L[k - 1], L[k]
    if not (p["alive"] and r["alive"]):
        return False
    T = c["t"]
    W = tuple(c.get("W") or ("usp",))
    if c.get("hold") is not None:                       # prefix: the weapon of the set held at both ends of the step
        H = tuple(c["hold"])
        if not (p["w"] in H and r["w"] in H):
            return False
    if c.get("res_le") is not None:                     # prefix: usp held and its reserve at most R at both ends
        R = c["res_le"]
        if not (p["w"] == "usp" and r["w"] == "usp" and p["res"] is not None and r["res"] is not None and p["res"] <= R and r["res"] <= R):
            return False
    if T == "PRE":                                      # the P prefix of an RP chain alone (Addendum M link 1)
        return True
    if T == "HIT":
        melee = bool(c.get("melee"))
        if c.get("stance") is not None:
            want = c["stance"] == "down"
            if not (p["cr"] == want and r["cr"] == want):
                return False
        if c.get("still"):
            if not (p["h2"] < 0.25 and r["h2"] < 0.25):
                return False
        if c.get("move") is not None:
            m2 = c["move"] * c["move"]
            if not (p["h2"] > m2 and r["h2"] > m2):
                return False
        if c.get("air"):
            if p["gr"] or r["gr"]:
                return False
            if not (r["vz"] - p["vz"] <= -2.5):
                return False
        if c.get("react") is not None:
            lo = max(1, k - c["react"])
            if not any(e["type"] == "damage_taken" for j in range(lo, k + 1) for e in L[j]["ev"]):
                return False
        if c.get("rapid") is not None:
            lo = max(1, k - c["rapid"])
            if sum(len(_hits(L[j], W, melee)) for j in range(lo, k + 1)) < 2:
                return False
        kt = {e["target"] for e in r["ev"] if e["type"] == "kill" and e["source"] == AGENT and not e["team"]}
        for e in _hits(r, W, melee):
            if c.get("dmin") is not None and (e["dist"] is None or not e["dist"] >= c["dmin"]):
                continue
            if c.get("dmax") is not None and (e["dist"] is None or not e["dist"] <= c["dmax"]):
                continue
            if c.get("head") is not None and e["head"] != c["head"]:
                continue
            if c.get("kill") and e["target"] not in kt:
                continue
            if c.get("raw") is not None and e["raw"] != c["raw"]:
                continue
            return True
        return False
    if T == "KILL2":
        lo = max(1, k - c["win"])
        if sum(len(_kills(L[j], W)) for j in range(lo, k + 1)) < 2:
            return False
        ds = {e["target"]: e["dist"] for e in _hits(r, W, False)}
        for e in _kills(r, W):
            d = ds.get(e["target"])
            if d is not None and d <= c["dmax"]:
                return True
        return False
    if T == "KKILL":
        return len(_kills(r, KNIVES)) > 0
    if T == "RDONE":                                    # a reload of the held weapon completed: reserve fell while reloading
        if not (p["w"] in W and r["w"] == p["w"] and p["rl"] and p["res"] is not None and r["res"] is not None and r["res"] < p["res"]):
            return False
        if c.get("take") is not None and p["res"] - r["res"] != c["take"]:
            return False
        if c.get("rle") is not None and not r["res"] <= c["rle"]:
            return False
        return True
    if T == "RSTART":
        if not (r["w"] in W and p["w"] == r["w"] and (not p["rl"]) and r["rl"]):
            return False
        if c.get("mag_eq") is not None and r["mag"] != c["mag_eq"]:
            return False
        return True
    if T == "SHOT":
        if not (p["w"] in W and r["w"] == p["w"]):
            return False
        if not any(e["type"] == "weapon_fired" and e["source"] == AGENT and e["weapon"] in W and not e["melee"] for e in r["ev"]):
            return False
        if c.get("rle") is not None and not (p["res"] is not None and r["res"] is not None and p["res"] <= c["rle"] and r["res"] <= c["rle"]):
            return False
        if c.get("mag_le") is not None and not (r["mag"] is not None and r["mag"] <= c["mag_le"]):
            return False
        return True
    if T == "SWCANCEL":
        return (p["w"] == "usp" and p["slot"] == "secondary" and p["rl"] and r["slot"] != "secondary" and not r["rl"])
    if T == "DRAWBACK":
        if not (p["slot"] != "secondary" and r["slot"] == "secondary" and r["w"] == "usp" and r["mag"] is not None):
            return False
        if c.get("mag_lt") is not None and not r["mag"] < c["mag_lt"]:
            return False
        if c.get("mag_eq") is not None and r["mag"] != c["mag_eq"]:
            return False
        return True
    if T == "DRY":
        return (p["w"] == "usp" and r["w"] == "usp" and p["mag"] == 0 and r["mag"] == 0 and p["res"] == 0 and r["res"] == 0
                and r["fire"] == 1 and p["fire"] == 0)
    if T == "REFUSED":
        return (p["w"] == "usp" and r["w"] == "usp" and p["res"] == 0 and r["res"] == 0 and r["mag"] is not None and r["mag"] < 12
                and (not p["rl"]) and (not r["rl"]) and r["reload"] == 1)
    if T == "HURTRL":                                   # damage taken while the usp reload runs (reloading at both ends)
        return (p["w"] == "usp" and r["w"] == "usp" and p["rl"] and r["rl"]
                and any(e["type"] == "damage_taken" for e in r["ev"]))
    if T == "DEFSTART":
        return (not p["dfa"]) and r["dfa"]
    if T == "DEFDONE":
        return any(e["type"] == "objective" and e["action"] == "defuse" and e["by_agent"] for e in r["ev"])
    raise ValueError(f"SS9: unknown predicate type {T!r}")


def passes(cfg: Mapping[str, Any], s: Stream) -> list[int]:
    out = []
    for L in lives(s):
        recs = [r for (_t, r) in L]
        for k in range(1, len(recs)):
            if sat(cfg, recs, k):
                out.append(L[k][0])
    return out


def gate_ss9(s: Stream, P: Params, cfg: dict) -> list[int]:
    return passes(cfg["p"], s)


def oracle_ss9_bit(s: Stream, P: Params, cfg: dict):
    """Fires at step t for the agent when bit b (6..52) of the agent's counter (extra.deaths or extra.kills) is set.
    The code is replaced every step, so a set bit means the cause acted at THIS step."""
    key, b = cfg["counter"], int(cfg["bit"])
    out = []
    for t in range(len(s)):
        v = s.extra(t, key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        n = int(v)
        if n >= 0 and (n >> b) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="SS9_BIT", detail={"counter": key, "bit": b}))
    return out


register_gate("SS9", gate_ss9, replace=True)
register_oracle("SS9_BIT", oracle_ss9_bit, replace=True)
