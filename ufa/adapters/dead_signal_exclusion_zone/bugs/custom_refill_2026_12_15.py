"""Gates and oracle of the Dead Signal: Exclusion Zone REFILL causes DS8-RF (refill round, 2026-12-15; brief BRIEF-NEWCAUSES-2026-12-14
with addendum LEAD3). Design: bugs-work/refill/DESIGN-REFILL-2026-12-15.md of the refill worktree.

The refill causes reuse the frozen DS8 mechanism unchanged (custom_2026_12_08.py, tag bugs-dead_signal_exclusion_zone-freeze1): the
patched page's one per step evaluator UFA8_EVAL builds the namespace S at the end of the last of the 8 ticks of every control step and
puts the index n of every ARMED cause whose predicate holds into mission.stats.ufa8 (extra.stats.ufa8 in the observation). Each refill
cause is one more entry of the frozen list UFA8_P (one guarded line, index 38 and up); no support block, tap or channel is added.

This module is a Python mirror of S (RfLife.step builds it from the observation of the step and of the step before, exactly as
custom_2026_12_08.Life does; memories are updated after the predicates of the step, in the same order) and of the refill predicates,
which are written once in RF below as parameters; gen_spec_refill.py writes the page's TypeScript text from the same parameters.

Gate type DSRF, cfg:
  {"cid": id}                      the whole predicate of the cause (agent alive at the end of the step), the steps the page acts on
  {"pre": name}                    a prefix state (no alive condition, as the frozen DS8 prefix links): the P prefix of an RP chain
  {"part": "link", "id": id}       the reflex link of an RP cause standalone (alive and the link predicate, without the prefix);
                                   analysis only (section 9 item 2 applied to the link), never acted on by the page
Oracle DSRF_CODE, cfg {"cid": id}: the steps whose extra.stats.ufa8 lists the cause's index.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream

BIG = 10 ** 9
BASE_INDEX = 38          # the frozen DS8 causes hold indices 0..37 (custom_2026_12_08.IDS)
FAR2 = 625.0             # upper distance bound: under 25 m (25 squared), compared squared as the page does

#: link kinds: H = damage dealt to a zombie lo m to under 25 m away; K = a kill of such a zombie; HH = a head hit on such a zombie;
#: HW = H and a kill of this life within n steps before. Every link also needs own horizontal speed 4 m/s or more (v2 >= 16).
#: prefix names: dry = an empty magazine reload has completed earlier in this life; rrN = the rifle is held with reserve N or less;
#: kN = N or more kills earlier in this life; lkN = N or more kills 10 m or more away earlier in this life.
RF = [
    ("DS8-RF-R01", "R", None, ("H", 10)),
    ("DS8-RF-R02", "R", None, ("H", 12)),
    ("DS8-RF-R03", "R", None, ("H", 15)),
    ("DS8-RF-R04", "R", None, ("H", 18)),
    ("DS8-RF-R05", "R", None, ("H", 20)),
    ("DS8-RF-R06", "R", None, ("K", 10)),
    ("DS8-RF-R07", "R", None, ("K", 11)),
    ("DS8-RF-R08", "R", None, ("K", 12)),
    ("DS8-RF-R09", "R", None, ("K", 13)),
    ("DS8-RF-R10", "R", None, ("K", 14)),
    ("DS8-RF-R11", "R", None, ("K", 15)),
    ("DS8-RF-R12", "R", None, ("K", 16)),
    ("DS8-RF-R13", "R", None, ("K", 17)),
    ("DS8-RF-R14", "R", None, ("K", 18)),
    ("DS8-RF-R15", "R", None, ("HW", 10, 30)),
    ("DS8-RF-R16", "R", None, ("HH", 10)),
    ("DS8-RF-RP01", "RP", "dry", ("H", 10)),
    ("DS8-RF-RP02", "RP", "dry", ("H", 15)),
    ("DS8-RF-RP03", "RP", "dry", ("K", 10)),
    ("DS8-RF-RP04", "RP", "dry", ("K", 12)),
    ("DS8-RF-RP05", "RP", "dry", ("H", 20)),
    ("DS8-RF-RP06", "RP", "rr120", ("H", 10)),
    ("DS8-RF-RP07", "RP", "rr120", ("K", 10)),
    ("DS8-RF-RP08", "RP", "rr120", ("K", 14)),
    ("DS8-RF-RP09", "RP", "rr90", ("H", 12)),
    ("DS8-RF-RP10", "RP", "rr90", ("K", 11)),
    ("DS8-RF-RP11", "RP", "rr90", ("H", 18)),
    ("DS8-RF-RP12", "RP", "rr60", ("H", 10)),
    ("DS8-RF-RP13", "RP", "rr60", ("K", 12)),
    ("DS8-RF-RP14", "RP", "rr30", ("H", 15)),
    ("DS8-RF-RP15", "RP", "rr30", ("K", 10)),
    ("DS8-RF-RP16", "RP", "k5", ("H", 10)),
    ("DS8-RF-RP17", "RP", "k5", ("K", 10)),
    ("DS8-RF-RP18", "RP", "lk3", ("H", 12)),
    ("DS8-RF-RP19", "RP", "lk3", ("K", 12)),
    ("DS8-RF-RP20", "RP", "k4", ("H", 15)),
]
IDS = [c[0] for c in RF]
IDX = {cid: BASE_INDEX + n for n, cid in enumerate(IDS)}
CLS = {c[0]: c[1] for c in RF}
PRE_OF = {c[0]: c[2] for c in RF}
LINK_OF = {c[0]: c[3] for c in RF}
PRES = ("dry", "rr120", "rr90", "rr60", "rr30", "k4", "k5", "lk3")


class X:
    """The per step namespace (the page's S)."""


class RfLife:
    """Memories of one life, as custom_2026_12_08.Life (and the page's UFA8_L); step() builds X, commit() updates the memories."""

    def __init__(self) -> None:
        self.t = 0
        self.ks: list[int] = []
        self.lks: list[int] = []
        self.pks: list[int] = []
        self.ldt = self.lrel = self.lrelp = self.ldry = -BIG

    def step(self, P: Mapping, O: Mapping) -> X:
        self.t += 1
        t = self.t
        s, ps = O["self"], P["self"]
        acts = {a["id"]: a for a in (O.get("actors") or [])}
        K, DD = [], []
        DT = 0
        for e in O.get("events") or []:
            ty = e.get("type")
            if ty == "kill":
                K.append(e)
            elif ty == "damage_dealt":
                DD.append(e)
            elif ty == "damage_taken" and e.get("source") == "enemy":
                DT += 1
        W, PW = s.get("weapon"), ps.get("weapon")
        mag, pmag = s.get("ammo_mag"), ps.get("ammo_mag")
        vx, vy = float(s["vel"][0]), float(s["vel"][1])
        sx, sy = float(s["pos"][0]), float(s["pos"][1])
        x = X()
        x.t, x.K, x.DD, x.DT, x.W, x.pmag = t, K, DD, DT, W, pmag
        x.alive = bool(s.get("alive"))
        x.rel = W == PW and mag is not None and pmag is not None and mag > pmag
        x.v2 = vx * vx + vy * vy
        x.res = s.get("ammo_reserve")
        x.pistol = W == "pistol"

        def pres(e):
            return e.get("target") in acts

        def d2(e):
            a = acts[e["target"]]
            dx = float(a["pos"][0]) - sx
            dy = float(a["pos"][1]) - sy
            return dx * dx + dy * dy
        x.pres, x.d2 = pres, d2
        x.nl = sum(1 for e in K if pres(e) and d2(e) >= 100.0)
        return x

    def commit(self, x: X) -> None:
        t = x.t
        self.ks += [t] * len(x.K)
        self.lks += [t] * x.nl
        if x.pistol:
            self.pks += [t] * len(x.K)
        if x.DT > 0:
            self.ldt = t
        if x.rel:
            self.lrel = t
            if x.pistol:
                self.lrelp = t
            if x.pmag == 0:
                self.ldry = t


def pre_holds(name: str, x: X, L: RfLife) -> bool:
    if name == "dry":
        return L.ldry > -BIG
    if name.startswith("rr"):
        n = int(name[2:])
        return x.W == "rifle" and x.res is not None and x.res <= n
    if name.startswith("lk"):
        return len(L.lks) >= int(name[2:])
    if name.startswith("k"):
        return len(L.ks) >= int(name[1:])
    raise ValueError(name)


def link_holds(link: tuple, x: X, L: RfLife) -> bool:
    kind, lo = link[0], float(link[1] * link[1])
    if not x.v2 >= 16.0:
        return False
    if kind == "K":
        return any(x.pres(e) and x.d2(e) >= lo and x.d2(e) < FAR2 for e in x.K)
    hit = any(((not kind == "HH") or bool((e.get("detail") or {}).get("head"))) and x.pres(e) and x.d2(e) >= lo and x.d2(e) < FAR2
              for e in x.DD)
    if kind in ("H", "HH"):
        return hit
    if kind == "HW":
        return hit and any(x.t - k <= link[2] for k in L.ks)
    raise ValueError(link)


def passes(s: Stream) -> dict[str, list[int]]:
    """Every step at which each refill cause's whole predicate, each prefix state ('pre:' name) and each standalone link ('link:' id)
    holds (cached on the Stream under its own attribute)."""
    c = getattr(s, "_dsrf_passes", None)
    if c is not None:
        return c
    out: dict[str, list[int]] = {k: [] for k in IDS + ["pre:" + p for p in PRES] + ["link:" + i for i in IDS]}
    life, prev = None, None
    for t in range(len(s)):
        o = s.obs(t)
        if o.get("tick") == 0 or prev is None:
            life, prev = RfLife(), o
            continue
        x = life.step(prev, o)
        for p in PRES:
            if pre_holds(p, x, life):
                out["pre:" + p].append(t)
        if x.alive:
            for cid in IDS:
                lk = link_holds(LINK_OF[cid], x, life)
                if lk:
                    out["link:" + cid].append(t)
                    if PRE_OF[cid] is None or pre_holds(PRE_OF[cid], x, life):
                        out[cid].append(t)
        life.commit(x)
        prev = o
    s._dsrf_passes = out
    return out


def gate_dsrf(s: Stream, P: Any, cfg: dict) -> list[int]:
    if cfg.get("cid"):
        return list(passes(s)[cfg["cid"]])
    if cfg.get("pre"):
        return list(passes(s)["pre:" + cfg["pre"]])
    if cfg.get("part") == "link":
        return list(passes(s)["link:" + cfg["id"]])
    raise ValueError(cfg)


def oracle_dsrf(s: Stream, P: Any, cfg: dict) -> list:
    n = IDX[cfg["cid"]]
    out = []
    for t in range(len(s)):
        v = ((s.obs(t).get("extra") or {}).get("stats") or {}).get("ufa8")
        if isinstance(v, list) and n in v:
            out.append(Firing(step=t, time=round(s.time(t), 6), body="self", check="DSRF ledger code", detail={"index": n}))
    return out


register_gate("DSRF", gate_dsrf, replace=True)
register_oracle("DSRF_CODE", oracle_dsrf, replace=True)
