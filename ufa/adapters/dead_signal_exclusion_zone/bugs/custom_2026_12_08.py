"""Gates and oracle of the Dead Signal: Exclusion Zone bug set DS8 (more-bugs round, 2026-12-08).
Design: bugs-work/more8/DESIGN-TABLE-2026-12-08.md (worktree D:/wt/bugs-dead_signal_exclusion_zone).

One evaluator per control step. The patched game (src/core/Game.ts, UFA8_EVAL) runs, at the end of the last of the 8 simulation
ticks of every control step, a port of exactly the predicates below on the game's own state (the state the hook reports for that
step) and on the step's events, which small guarded taps record at the same call sites where the hook's own wrappers emit its events
(Game.onKill, Game.onPlayerHit, EnemyManager.damage, Interactables.collectDrops in Game.step). Every armed cause whose predicate holds
at step t puts its own index n (0..29) into the list ``mission.stats.ufa8`` for that step; the list is emptied at the first tick of
every step, so an index is present exactly on the steps where the predicate holds. The adapter passes it through as
``extra.stats.ufa8``. Nothing in the game reads mission.stats.ufa8 and no arm reads extra.stats.

Life segments: a row with tick 0 is a reset (every life starts there, all memories reset, the reset row itself is never a step).
Distances are horizontal, compared squared (dx*dx + dy*dy, the same float operations as the page; the canonical y is the game's -z,
which leaves the squares unchanged).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream

#: cause id -> index in mission.stats.ufa8; fixed in the design table before any run
#: every cause built into the patched game (armed and spares); the armed list is in the spec
IDS = (["DS8-R%02d" % i for i in range(1, 15)] + ["DS8-P%02d" % i for i in range(1, 12)] + ["DS8-RP%02d" % i for i in range(1, 14)])
IDX = {cid: n for n, cid in enumerate(IDS)}
#: prefix links used by the RP chain gates (gate cfg {"type": "DS8", "pre": name})
PRE = ("pistol_in", "rel_done", "dry_done", "relp_done", "rres", "pres60", "cash_hi")
BIG = 10 ** 9


class Life:
    """Memories of one life. step(prev_obs, obs) returns the set of cause ids (and 'pre:' links) that hold at this step."""

    def __init__(self) -> None:
        self.t = 0
        self.ks: list[int] = []          # steps of earlier kills
        self.lks: list[int] = []         # steps of earlier kills 10 m or more away
        self.pks: list[int] = []         # steps of earlier pistol kills
        self.ldt = -BIG                  # last step with enemy damage taken
        self.lrel = -BIG                 # last completed reload (any weapon)
        self.lrelp = -BIG                # last completed pistol reload
        self.ldry = -BIG                 # last completed reload of an empty magazine
        self.on: dict[str, int] = {}     # actor id -> last step its los turned true while alive

    def step(self, P: Mapping, O: Mapping) -> set:
        self.t += 1
        t = self.t
        s, ps = O["self"], P["self"]
        evs = O.get("events") or []
        acts = {a["id"]: a for a in (O.get("actors") or [])}
        pacts = {a["id"]: a for a in (P.get("actors") or [])}
        alive = bool(s.get("alive"))
        K, DD, DT, PK = [], [], 0, 0
        for e in evs:
            ty = e.get("type")
            if ty == "kill":
                K.append(e)
            elif ty == "damage_dealt":
                DD.append(e)
            elif ty == "damage_taken" and e.get("source") == "enemy":
                DT += 1
            elif ty == "pickup" and (e.get("detail") or {}).get("item") == "ammo_drop":
                PK += 1
        W, PW = s.get("weapon"), ps.get("weapon")
        mag, pmag = s.get("ammo_mag"), ps.get("ammo_mag")
        rel = W == PW and mag is not None and pmag is not None and mag > pmag
        vx, vy = float(s["vel"][0]), float(s["vel"][1])
        v2 = vx * vx + vy * vy
        sx, sy = float(s["pos"][0]), float(s["pos"][1])
        ex, pex = O.get("extra") or {}, P.get("extra") or {}
        ong, pong = bool(ex.get("grounded")), bool(pex.get("grounded"))

        def pres(e):
            return e.get("target") in acts

        def d2(e):
            a = acts[e["target"]]
            dx = float(a["pos"][0]) - sx
            dy = float(a["pos"][1]) - sy
            return dx * dx + dy * dy

        def head(e):
            return bool((e.get("detail") or {}).get("head"))

        def tm(e):
            a, b = acts.get(e["target"]), pacts.get(e["target"])
            if a is None or b is None or not b.get("alive"):
                return False
            dx = float(a["pos"][0]) - float(b["pos"][0])
            dy = float(a["pos"][1]) - float(b["pos"][1])
            return dx * dx + dy * dy >= 0.16

        # los onsets (alive actors whose los is true now and was not true, alive, at the previous step)
        for aid, a in acts.items():
            if a.get("alive"):
                b = pacts.get(aid)
                if b is None or not b.get("alive"):
                    self.on.pop(aid, None)
                if a.get("los") is True and not (b is not None and b.get("alive") and b.get("los") is True):
                    self.on[aid] = t

        nk = len(K)
        pistol = W == "pistol"
        res, pres_ = s.get("ammo_reserve"), ps.get("ammo_reserve")
        rres = W == "rifle" and res is not None and res < 150
        pres60 = pistol and res is not None and res < 60
        cash, pcash = ex.get("cash"), pex.get("cash")
        L = self

        def kd(th):
            return any(pres(e) and d2(e) >= th for e in K)

        def hk():
            return any(head(e) for e in K)

        out = set()
        if alive:
            burst = nk >= 2 or (nk >= 1 and any(t - k <= 7 for k in L.ks))
            longk = [e for e in K if pres(e) and d2(e) >= 100.0]
            lburst = len(longk) >= 2 or (len(longk) >= 1 and any(t - k <= 7 for k in L.lks))
            pburst = pistol and (nk >= 2 or (nk >= 1 and any(t - k <= 7 for k in L.pks)))
            multi = len({e.get("target") for e in DD if pres(e) and d2(e) >= 25.0}) >= 2
            if kd(225.0): out.add("DS8-R01")
            if burst: out.add("DS8-R02")
            if nk >= 1 and v2 >= 9.0: out.add("DS8-R03")
            if any(head(e) and pres(e) and d2(e) >= 100.0 for e in K): out.add("DS8-R04")
            if (not ong) and (not pong) and kd(25.0): out.add("DS8-R05")
            if (DT > 0 or t - L.ldt <= 2) and kd(25.0): out.add("DS8-R06")
            if any(pres(e) and d2(e) >= 25.0 and tm(e) for e in K): out.add("DS8-R07")
            if multi: out.add("DS8-R08")
            if any((e.get("detail") or {}).get("helmet_loss", 0) > 0 and pres(e) and d2(e) >= 100.0 for e in DD): out.add("DS8-R09")
            if any(pres(e) and d2(e) >= 25.0 and e["target"] in L.on and t - L.on[e["target"]] <= 8 for e in K): out.add("DS8-R10")
            if lburst: out.add("DS8-R11")
            if v2 >= 9.0 and kd(225.0): out.add("DS8-R12")
            if v2 >= 9.0 and hk(): out.add("DS8-R13")
            if any(head(e) and pres(e) and d2(e) >= 400.0 for e in DD): out.add("DS8-R14")

            if rel and pmag > 0: out.add("DS8-P01")
            if rel and pmag == 0: out.add("DS8-P02")
            if rel and pistol: out.add("DS8-P03")
            if nk >= 1 and rres: out.add("DS8-P04")
            if rel and W == "rifle" and pres_ is not None and pres_ < 150: out.add("DS8-P05")
            if PK > 0: out.add("DS8-P06")
            if nk >= 1 and pres60: out.add("DS8-P07")
            if rel and pistol and pres_ is not None and pres_ < 60: out.add("DS8-P08")
            if cash is not None and pcash is not None and cash >= 800 and pcash < 800: out.add("DS8-P09")
            if W == "rifle" and PW == "rifle" and res == 0 and pres_ is not None and pres_ > 0: out.add("DS8-P10")
            if nk >= 1 and pistol: out.add("DS8-P11")

            if pistol and kd(100.0): out.add("DS8-RP01")
            if pistol and hk(): out.add("DS8-RP02")
            if pburst: out.add("DS8-RP03")
            if pistol and nk >= 1 and v2 >= 9.0: out.add("DS8-RP04")
            if nk >= 1 and 1 <= t - L.lrel <= 4: out.add("DS8-RP05")
            if kd(225.0) and 1 <= t - L.ldry <= 8: out.add("DS8-RP06")
            if rres and kd(225.0): out.add("DS8-RP07")
            if hk() and 1 <= t - L.lrel <= 15: out.add("DS8-RP08")
            if pistol and nk >= 1 and 1 <= t - L.lrelp <= 6: out.add("DS8-RP09")
            if pres60 and kd(100.0): out.add("DS8-RP10")
            if rres and hk(): out.add("DS8-RP11")
            if rres and nk >= 1 and v2 >= 9.0: out.add("DS8-RP12")
            if pcash is not None and pcash >= 800 and kd(400.0): out.add("DS8-RP13")

        # prefix links of the RP chains (no alive condition: they record that the earlier step happened, or the state holds)
        if pistol and PW != "pistol": out.add("pre:pistol_in")
        if rel: out.add("pre:rel_done")
        if rel and pmag == 0: out.add("pre:dry_done")
        if rel and pistol: out.add("pre:relp_done")
        if rres: out.add("pre:rres")
        if pres60: out.add("pre:pres60")
        if cash is not None and cash >= 800: out.add("pre:cash_hi")

        # memories (after the predicates of this step)
        self.ks += [t] * nk
        self.lks += [t] * sum(1 for e in K if pres(e) and d2(e) >= 100.0)
        if pistol:
            self.pks += [t] * nk
        if DT > 0:
            self.ldt = t
        if rel:
            self.lrel = t
            if pistol:
                self.lrelp = t
            if pmag == 0:
                self.ldry = t
        return out


def passes(s: Stream) -> dict[str, list[int]]:
    """Every step at which each cause's predicate (and each prefix link) holds (cached on the Stream)."""
    c = getattr(s, "_ds8_passes", None)
    if c is not None:
        return c
    out: dict[str, list[int]] = {cid: [] for cid in IDS + ["pre:" + k for k in PRE]}
    life = None
    prev = None
    for t in range(len(s)):
        o = s.obs(t)
        if o.get("tick") == 0 or prev is None:
            life = Life()
            prev = o
            continue
        for cid in life.step(prev, o):
            out[cid].append(t)
        prev = o
    s._ds8_passes = out
    return out


def codes(s: Stream, t: int) -> list:
    v = ((s.obs(t).get("extra") or {}).get("stats") or {}).get("ufa8")
    return list(v) if isinstance(v, list) else []


def gate_ds8(s: Stream, P: Any, cfg: dict) -> list[int]:
    key = cfg["cid"] if cfg.get("cid") else "pre:" + cfg["pre"]
    return list(passes(s)[key])


def oracle_ds8(s: Stream, P: Any, cfg: dict) -> list:
    n = IDX[cfg["cid"]]
    out = []
    for t in range(len(s)):
        if n in codes(s, t):
            out.append(Firing(step=t, time=round(s.time(t), 6), body="self", check="DS8 ledger code", detail={"index": n}))
    return out


register_gate("DS8", gate_ds8, replace=True)
register_oracle("DS8_CODE", oracle_ds8, replace=True)
