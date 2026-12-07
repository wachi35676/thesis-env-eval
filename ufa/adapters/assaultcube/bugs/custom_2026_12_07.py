"""AssaultCube gates and oracles of the more-bugs round of 2026-12-07 (labels by structure, BUG-LABEL-RULE-2026-12-07).

ONE generic gate (``ACM``), one state gate (``ACMS``, the P prefix link of an RP chain) and one oracle (``ACM_DIGIT``). Every cause of
armed_set_2026-12-07.json carries its own atom list. bugs-work/more/gen_spec_2026_12_07.py writes the SAME atom list into the C++ guard of
the cause, so the gate and the patch read the same quantities:

* S1, S2, S3 are the observations of steps t-1, t-2, t-3. The patch reads a snapshot the hook support takes at the start of do_step t,
  which is the state the observation of step t-1 printed (positions rounded to 4 decimals exactly as printed, so both sides compare the
  same doubles). Distances are horizontal, squared, against squared shipped constants.
* the site event is an event of step t (hit, kill, pickup, damage taken, weapon fired) or a reload inferred from S1 and the observation
  of step t (same weapon, reserve dropped by n, no ammunition pickup in the step). The patch acts at the matching game code site.
* history facts (pickups, hits, kills, damage taken from a body) count only at steps u with L < u < t, where L is the first observed step
  of the agent's current life (0 for the first life). The C++ trackers fold each step's facts at the start of the next step and clear on
  the agent's spawn, which gives the same set.
* the agent must be alive at S1, and a hit or kill counts only before the agent's own death event in the step (the patch checks that the
  agent is alive when the game code runs).

The symptom is play neutral: the guard adds +3^d, then -3^d at the next firing, to the frag score of one carrier (0 the agent, k the k-th
bot in the players order), at most once per step. ``ACM_DIGIT`` decodes the frag change of the carrier (minus the change the step's own
kill and suicide events explain for the agent, while bot residues from kills the agent cannot see stay in balanced ternary digits 0 and 1)
and fires when digit d is not zero. The oracle does not read the gate.
"""
from __future__ import annotations

import bisect

from ufa.bugs import AGENT, Firing, register_gate, register_oracle

PISTOLISH = ("pistol",)          # the pistol and akimbo both report the modelname "pistol" (server.h line 532 and 539)
MV2 = 1.1378                    # (16 u/s maxspeed entity.h line 461 x 0.5 x 0.13333 s)^2, one control step at half the shipped top speed
AKI_MS = 29800                  # akimbo timer 30000 ms (weapon.cpp line 1582) less 200 ms, so the timer is surely running
AMMO_KINDS = (0, 1, 6)          # clips, ammo box, akimbo: the pickups that change a reserve (entity.h line 303 to 320)


def _ctx(s):
    c = getattr(s, "_acm", None)
    if c is None:
        c = _Ctx(s)
        s._acm = c
    return c


class _Ctx:
    def __init__(self, s):
        self.s = s
        n = len(s)
        self.n = n
        self.obs = [s.obs(t) for t in range(n)]
        self.alive = [bool((o.get("self") or {}).get("alive")) for o in self.obs]
        self.L = [None] * n
        start = None
        for t in range(n):
            if self.alive[t]:
                if start is None:
                    start = t
                self.L[t] = start
            else:
                start = None
        self.ms = [int(round(float(o.get("game_time_s") or 0.0) * 1000.0)) for o in self.obs]
        self.evs = [list(o.get("events") or []) for o in self.obs]
        self.dix = []
        for evs in self.evs:
            k = len(evs)
            for i, e in enumerate(evs):
                if e.get("type") == "death" and e.get("target") == AGENT:
                    k = i
                    break
            self.dix.append(k)
        # history facts, by step
        self.pick = {}       # kind -> sorted steps
        self.hurt = {}       # cn -> sorted steps
        self.hit = []
        self.kill = []
        for t, evs in enumerate(self.evs):
            hs = set()
            for i, e in enumerate(evs):
                ty = e.get("type")
                d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
                if ty == "pickup" and e.get("source") == AGENT and isinstance(d.get("item"), int):
                    self.pick.setdefault(d["item"], []).append(t)
                elif ty == "damage_taken" and e.get("target") == AGENT and not d.get("self_damage"):
                    cn = _cn(e.get("source"))
                    if cn is not None:
                        self.hurt.setdefault(cn, []).append(t)
                elif ty == "hit" and e.get("source") == AGENT and i < self.dix[t] and _cn(e.get("target")) is not None:
                    hs.add("hit")
                elif ty == "kill" and e.get("source") == AGENT and i < self.dix[t] and _cn(e.get("target")) is not None:
                    hs.add("kill")
            if "hit" in hs:
                self.hit.append(t)
            if "kill" in hs:
                self.kill.append(t)
        for d in (self.pick, self.hurt):
            for k in d:
                d[k] = sorted(set(d[k]))
        self.cache = {}

    # ---- snapshot reads
    def me(self, k):
        return self.obs[k].get("self") or {}

    def xy(self, k):
        p = (self.obs[k].get("extra") or {}).get("eye_pos_ac")
        return (float(p[0]), float(p[1])) if isinstance(p, (list, tuple)) and len(p) >= 2 else None

    def actor(self, k, cn):
        aid = f"c{cn}"
        for a in self.obs[k].get("actors") or []:
            if isinstance(a, dict) and a.get("id") == aid:
                return a
        return None

    def axy(self, k, cn):
        a = self.actor(k, cn)
        if a is None:
            return None
        p = a.get("pos")
        return (float(p[0]), -float(p[1]))

    def last_before(self, steps, t):
        """Largest u in steps with u < t, or None."""
        i = bisect.bisect_left(steps, t)
        return steps[i - 1] if i > 0 else None


def _cn(v):
    if isinstance(v, str) and len(v) > 1 and v[0] == "c" and v[1:].isdigit():
        return int(v[1:])
    return None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _cmp(a, op, b):
    if a is None:
        return False
    return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b, "==": a == b}[op]


# ------------------------------------------------------------------ atoms
def _atom(c, t, ev, a):
    k = a[0]
    L = c.L[t - 1]
    if k == "egun":
        return ev.get("gun") in a[1]
    if k == "band":
        cn = ev.get("cn")
        p, q = c.xy(t - 1), c.axy(t - 1, cn) if cn is not None else None
        if p is None or q is None:
            return False
        dx = p[0] - q[0]
        dy = p[1] - q[1]
        d2 = dx * dx + dy * dy
        lo, hi = a[1], a[2]
        if lo is not None and not (d2 >= lo * lo):
            return False
        if hi is not None and not (d2 < hi * hi):
            return False
        return True
    if k == "air":
        return (c.obs[t - 1].get("extra") or {}).get("onfloor") is False
    if k == "ground":
        return (c.obs[t - 1].get("extra") or {}).get("onfloor") is True
    if k == "crouch":
        return bool(c.me(t - 1).get("crouched"))
    if k == "ownmv":
        if t < 2 or L is None or L > t - 2:
            return False
        p, q = c.xy(t - 1), c.xy(t - 2)
        dx = p[0] - q[0]
        dy = p[1] - q[1]
        return dx * dx + dy * dy >= MV2
    if k == "tgtmv":
        cn = ev.get("cn")
        if t < 2 or cn is None:
            return False
        a1, a2 = c.actor(t - 1, cn), c.actor(t - 2, cn)
        if not a1 or not a2 or not a1.get("alive") or not a2.get("alive"):
            return False
        p, q = c.axy(t - 1, cn), c.axy(t - 2, cn)
        dx = p[0] - q[0]
        dy = p[1] - q[1]
        return dx * dx + dy * dy >= MV2
    if k == "react":
        cn = ev.get("cn")
        u = c.last_before(c.hurt.get(cn, []), t) if cn is not None else None
        return u is not None and u > L and u >= t - a[1]
    if k in ("recenthit", "recentkill"):
        u = c.last_before(c.hit if k == "recenthit" else c.kill, t)
        return u is not None and u > L and u >= t - a[1]
    if k == "track":
        cn = ev.get("cn")
        n = a[1]
        if cn is None or t - n < 0 or L > t - n:
            return False
        for j in range(1, n + 1):
            x = c.actor(t - j, cn)
            if not x or not x.get("los"):
                return False
        return True
    if k == "s1gun":
        return c.me(t - 1).get("weapon") in a[1]
    if k == "s1res":
        return _cmp(_num(c.me(t - 1).get("ammo_reserve")), a[1], a[2])
    if k == "s1mag":
        return _cmp(_num(c.me(t - 1).get("ammo_mag")), a[1], a[2])
    if k == "s1armour":
        return _cmp(_num(c.me(t - 1).get("armor")), a[1], a[2])
    if k == "s1hp":
        return _cmp(_num(c.me(t - 1).get("hp")), a[1], a[2])
    if k == "aki":
        u = c.last_before(c.pick.get(6, []), t)
        return u is not None and u > L and c.ms[t] - c.ms[u] < AKI_MS
    if k == "noaki":
        u = c.last_before(c.pick.get(6, []), t)
        return u is None or u <= L
    if k == "picked":       # a pickup of one of the kinds in the current life before step t
        for kind in a[1]:
            u = c.last_before(c.pick.get(kind, []), t)
            if u is not None and u > L:
                return True
        return False
    if k == "item":
        return ev.get("kind") in a[1]
    if k == "n":
        return _cmp(ev.get("n"), a[1], a[2])
    raise KeyError(f"unknown atom {k!r}")


def _site_events(c, t, site):
    """The site events of step t, as dicts with gun, cn, kind, n."""
    evs = c.evs[t]
    out = []
    if site == "STATE":
        return [{}]
    if site == "RELOAD":
        m1, mt = c.me(t - 1), c.me(t)
        w1, wt = m1.get("weapon"), mt.get("weapon")
        r1, rt = _num(m1.get("ammo_reserve")), _num(mt.get("ammo_reserve"))
        if w1 != wt or w1 in ("knife", "grenade", None) or r1 is None or rt is None:
            return []
        for e in evs:
            d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
            if e.get("type") == "pickup" and d.get("item") in AMMO_KINDS:
                return []
        if r1 - rt > 0:
            return [{"gun": w1, "n": int(r1 - rt)}]
        return []
    for i, e in enumerate(evs):
        ty = e.get("type")
        d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
        if site in ("HIT", "KILL"):
            if ty == ("hit" if site == "HIT" else "kill") and e.get("source") == AGENT and i < c.dix[t]:
                cn = _cn(e.get("target"))
                if cn is not None:
                    out.append({"gun": d.get("gun"), "cn": cn})
        elif site == "PICK":
            if ty == "pickup" and e.get("source") == AGENT:
                out.append({"kind": d.get("item")})
        elif site == "HURT":
            if ty == "damage_taken" and e.get("target") == AGENT and not d.get("self_damage"):
                cn = _cn(e.get("source"))
                if cn is not None:
                    out.append({"gun": d.get("gun"), "cn": cn})
        elif site == "SELFHURT":
            if ty == "damage_taken" and e.get("target") == AGENT and d.get("self_damage"):
                out.append({"gun": d.get("gun")})
        elif site == "SHOT":
            if ty == "weapon_fired" and e.get("source") == AGENT and d.get("weapon") not in ("grenade", None):
                out.append({"gun": d.get("weapon")})
        elif site == "GSHOT":
            if ty == "weapon_fired" and e.get("source") == AGENT and d.get("weapon") == "grenade":
                out.append({"gun": "grenade"})
        else:
            raise KeyError(f"unknown site {site!r}")
    return out


def acm_steps(s, cfg):
    c = _ctx(s)
    key = ("g", cfg.get("site"), repr(cfg.get("atoms")))
    if key in c.cache:
        return list(c.cache[key])
    site = cfg["site"]
    atoms = [tuple(a) for a in cfg.get("atoms") or []]
    out = []
    for t in range(1, c.n):
        if not c.alive[t - 1]:
            continue
        for ev in _site_events(c, t, site):
            if all(_atom(c, t, ev, a) for a in atoms):
                out.append(t)
                break
    c.cache[key] = out
    return list(out)


def gate_acm(s, P, cfg):
    return acm_steps(s, cfg)


def gate_acms(s, P, cfg):
    return acm_steps(s, {"site": "STATE", "atoms": cfg.get("atoms") or []})


# ------------------------------------------------------------------ the frag code channel
def _bt(a):
    """Balanced ternary digits of an int, lowest first."""
    out = []
    while a:
        r = a % 3
        if r == 2:
            r = -1
        out.append(r)
        a = (a - r) // 3
    return out


def anomaly(s, t, carrier):
    """Unexplained frag change of the carrier at step t (int), or None."""
    c = _ctx(s)
    o0, o1 = c.obs[t - 1], c.obs[t]
    if carrier == 0:
        f0, f1 = (o0.get("extra") or {}).get("frags"), (o1.get("extra") or {}).get("frags")
        if not isinstance(f0, int) or not isinstance(f1, int):
            return None
        exp = 0
        for e in c.evs[t]:
            d = e.get("detail") if isinstance(e.get("detail"), dict) else {}
            if e.get("type") == "kill" and e.get("source") == AGENT:
                exp += 2 if (d.get("gib") and d.get("gun") not in ("grenade", "shotgun")) else 1   # clientgame.cpp line 969
            if e.get("type") == "death" and e.get("source") == AGENT:
                exp -= 1                                                                            # clientgame.cpp line 967
        return f1 - f0 - exp
    a0 = (o0.get("actors") or [])
    a1 = (o1.get("actors") or [])
    if len(a0) < carrier or len(a1) < carrier:
        return None
    x0, x1 = a0[carrier - 1], a1[carrier - 1]
    if x0.get("id") != x1.get("id") or not isinstance(x0.get("frags"), int) or not isinstance(x1.get("frags"), int):
        return None
    return x1["frags"] - x0["frags"]


def digit(s, t, carrier, d):
    a = anomaly(s, t, carrier)
    if a is None:
        return 0
    ds = _bt(a)
    return ds[d] if d < len(ds) else 0


def oracle_acm_digit(s, P, cfg):
    carrier, d = int(cfg["carrier"]), int(cfg["digit"])
    out = []
    for t in range(1, len(s)):
        v = digit(s, t, carrier, d)
        if v:
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="frag_code",
                              detail={"carrier": carrier, "digit": d, "sign": v, "anomaly": anomaly(s, t, carrier)}))
    return out


register_gate("ACM", gate_acm, replace=True)
register_gate("ACMS", gate_acms, replace=True)
register_oracle("ACM_DIGIT", oracle_acm_digit, replace=True)
