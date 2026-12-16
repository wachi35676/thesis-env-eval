"""ET: Legacy Luger rows of the more-bugs round, 2026-12-07 night (bugs-et_legacy). Standard library only.

Added after advisor review of the first set: the medic also carries a Luger (8 round clip, 24 in reserve, bg_classes.c:78; weapon
table bg_misc.c:163 maxClip 8), and a pistol is never dropped at death (g_combat.c:194 drops the primary only) and cabinets and ammo
packs add reserve only (BG_AddMagicAmmo, bg_misc.c:2602-2680, ps->ammo), so Luger round 9 of a life needs a reload (bg_pmove.c
reload path, the same lines as the MP40 rows: 2814, 2882, 2884), and a reload needs a fired round (the clip is full at spawn).
Gates here read the canonical stream of the CLEAN hook only, reusing the life index, times and readings of custom_20261207.ctx
(unchanged); oracle ETL_BIT decodes the effect channel with custom_20261207.decode (unchanged). custom_20261207.py and
design_20261207.py are not edited, so the fresh block F2 stands for their rows.

Stream readings added (control step t, previous step t-1):
  luger both   self.weapon is luger at t-1 and at t
  lfire        luger both, a weapon_fired event with detail luger at t, alive at t
  lhit         a hit event (source self, kind enemy) at t, luger both, luger fired at t, alive at t; target = its target
  lkill        a kill event (source self) with detail.mod 6 (MOD_LUGER, bg_public.h), alive at t; target = its target
  lrld         alive at t-1 and t, luger both, no respawn or round_start event, ammo_mag rises and ammo_reserve falls
  lshots       luger weapon_fired amounts summed over the life's steps with luger both; set to 0 on a step with an own death event
               (label audit 3, 2026-12-07: a gib death can go to limbo and respawn inside one control step, g_active.c:1611 and
               1820-1836, so no respawn event is seen; the count restarts at the death instead)
  pre L8, L16  lshots at t > 8, > 16 (one, two forced reloads)
"""
from __future__ import annotations

from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.gates import register_gate
from ufa.bugs.stream import Stream

from ufa.adapters.et_legacy.bugs import custom_20261207 as C

ROWS_L = [
 dict(id="ETL-P-01", kind="P", tier="complex", ev="FIRE", pre=["L8"], cond={}, steps="Luger: fire > RLD > fire round 9 or later of the life (the 8 round clip forces the reload)"),
 dict(id="ETL-P-02", kind="P", tier="complex", ev="FIRE", pre=["L16"], cond={}, steps="Luger: fire > RLD > fire > RLD > fire round 17 or later (two forced reloads)"),
 dict(id="ETL-P-03", kind="P", tier="complex", ev="RLD", pre=[], cond={"res_after": 0}, steps="Luger: a reload that empties the 24 round reserve (at least three reloads, each after fired rounds)"),
 dict(id="ETL-P-04", kind="P", tier="complex", ev="HIT", pre=["L8"], cond={}, steps="Luger: fire > RLD > hit with round 9 or later"),
 dict(id="ETL-P-05", kind="P", tier="complex", ev="KILL", pre=["L8"], cond={}, steps="Luger: fire > RLD > kill with round 9 or later"),
 dict(id="ETL-RP-01", kind="RP", tier="complex", ev="HIT", pre=["L8"], cond={"hurt_s": 1.0}, steps="Luger: fire > RLD / reaction hit within 1 s of enemy damage with round 9 or later"),
 dict(id="ETL-RP-02", kind="RP", tier="complex", ev="HIT", pre=["L8"], cond={"hits": [2, 1.0]}, steps="Luger: fire > RLD / second Luger hit within 1 s (semi automatic tracking) with round 9 or later"),
 dict(id="ETL-RP-03", kind="RP", tier="complex", ev="HIT", pre=["L8"], cond={"dist_min": 500}, steps="Luger: fire > RLD / hit 500 or more away with round 9 or later"),
 dict(id="ETL-RP-04", kind="RP", tier="complex", ev="HIT", pre=["L8"], cond={"dist_max": 200}, steps="Luger: fire > RLD / hit within 200 with round 9 or later"),
]
# channel K bits 13..21 (design_20261207 uses D 1..30 and K 2..12; K stays at 2^23 or below)
for _i, _r in enumerate(ROWS_L):
    _r["ch"], _r["bit"], _r["wpn"] = "K", 13 + _i, "luger"
BY_ID_L = {r["id"]: r for r in ROWS_L}

_LC: dict[int, dict] = {}


def lctx(s: Stream) -> dict:
    key = id(s)
    c = _LC.get(key)
    if c is not None and c["n"] == len(s):
        return c
    base = C.ctx(s)
    n = len(s)
    life = base["life"]
    me = [s.me(t) for t in range(n)]
    lsh = [0] * n
    st = [dict() for _ in range(n)]
    for t in range(1, n):
        o, a, b = s.obs(t), me[t - 1], me[t]
        d = st[t]
        lb = a.get("weapon") == "luger" and b.get("weapon") == "luger"
        alive_t = bool(b.get("alive"))
        alive2 = bool(a.get("alive")) and alive_t
        fired = sum(float(e.get("amount") or 0) for e in C._ev(o, "weapon_fired") if e.get("source") == "self" and e.get("detail") == "luger")
        lsh[t] = (lsh[t - 1] if life[t - 1] == life[t] else 0) + (int(fired) if lb else 0)
        if base["st"][t].get("death"):   # label audit 3: a gib death can respawn inside one step with no respawn event; the count restarts at any own death
            lsh[t] = 0
        d["lfire"] = lb and fired > 0 and alive_t
        hits = [e for e in C._ev(o, "hit") if e.get("source") == "self" and (e.get("detail") or {}).get("kind") == "enemy"]
        if hits and lb and fired > 0 and alive_t:
            d["lhit"] = hits[0].get("target")
        ks = [e for e in C._ev(o, "kill") if e.get("source") == "self" and (e.get("detail") or {}).get("mod") == 6]
        if ks and alive_t:
            d["lkill"] = ks[0].get("target")
        bad = bool(C._ev(o, "respawn") or C._ev(o, "round_start"))
        r0, r1, c0, c1 = a.get("ammo_reserve"), b.get("ammo_reserve"), a.get("ammo_mag"), b.get("ammo_mag")
        if alive2 and lb and not bad and None not in (r0, r1, c0, c1) and c1 > c0 and r1 < r0:
            d["lrld"] = r1
    c = dict(n=n, base=base, lsh=lsh, st=st, tm=base["tm"])
    _LC.clear(); _LC[key] = c
    return c


def row_passes_l(s: Stream, c: dict, row: dict, t: int) -> bool:
    d = c["st"][t]
    for p in row["pre"]:
        if p == "L8" and not c["lsh"][t] > 8:
            return False
        if p == "L16" and not c["lsh"][t] > 16:
            return False
    ev = row["ev"]
    if ev == "ANY":
        return True
    target = None
    if ev == "FIRE":
        if not d.get("lfire"):
            return False
    elif ev == "HIT":
        if "lhit" not in d:
            return False
        target = d["lhit"]
    elif ev == "KILL":
        if "lkill" not in d:
            return False
        target = d["lkill"]
    elif ev == "RLD":
        if "lrld" not in d:
            return False
    else:
        raise ValueError(ev)
    cd = row["cond"]
    if "dist_min" in cd or "dist_max" in cd:
        x = C._dist_to(s, t, target)
        if x is None:
            return False
        if "dist_min" in cd and x < cd["dist_min"]:
            return False
        if "dist_max" in cd and x > cd["dist_max"]:
            return False
    if "hurt_s" in cd and not C._earlier(c["base"], t, "hurt", cd["hurt_s"]):
        return False
    if "hits" in cd and C._count(c, t, "lhit", cd["hits"][1]) < cd["hits"][0]:
        return False
    if "res_after" in cd and d.get("lrld") != cd["res_after"]:
        return False
    return True


def gate_etl(s: Stream, P, cfg: dict) -> list[int]:
    """cfg: id, optional part "prefix" (the pre list only) or "rlink" (the final event only), as in custom_20261207.gate_etm."""
    row = BY_ID_L[cfg["id"]]
    part = cfg.get("part")
    if part == "prefix":
        row = dict(row, ev="ANY", cond={})
    elif part == "rlink":
        row = dict(row, pre=[])
    c = lctx(s)
    return [t for t in range(1, len(s)) if row_passes_l(s, c, row, t)]


def oracle_etl(s: Stream, P, cfg: dict) -> list[Firing]:
    row = BY_ID_L[cfg["id"]]
    out = []
    for t in range(1, len(s)):
        v = C.decode(s, t, row["ch"])
        if v and (v >> row["bit"]) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="counter_bit", detail={"ch": row["ch"], "bit": row["bit"], "delta": v}))
    return out


register_gate("ETL_GATE", gate_etl)
register_oracle("ETL_BIT", oracle_etl)
