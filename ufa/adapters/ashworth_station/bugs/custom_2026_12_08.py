"""Gates and oracle of the Ashworth Station bug set AS8 (more-bugs round, 2026-12-08). Design: bugs-work/more8/DESIGN-TABLE-2026-12-08.md.

One evaluator per control step. The patched game runs, on the last of the 8 frames of every control step, a port of exactly
the predicates below on the game's own state (the same state the hook reports for that step) and on the step's events,
which small guarded taps at the game's mechanic sites record. Every armed cause whose predicate holds at step t sets its own
bit 2^(20+n) in the game's `score` for that step (the score is rewritten as real score mod 2^20 plus the code every step).
So the gate (this module, on the stream) and the patch (index.html) test the same condition on the same state, and the
oracle (AS8_BIT) reads only the cause's own bit of extra.score_value. Nothing any policy reads changes.

Life segments: a row with tick 0 is a page load (reset); every life starts there, all memories reset, and the reset row itself
is never a step. Distances are horizontal, compared squared (dx*dx + dy*dy, the same float operations as the page).
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream

BIT0 = 20
#: cause id -> bit index (bit value 2^(BIT0 + index)); fixed in the design table before any run
IDS = (["AS8-R%02d" % i for i in range(1, 12)] + ["AS8-P%02d" % i for i in range(1, 12)] + ["AS8-RP%02d" % i for i in range(1, 12)])
BIT = {cid: BIT0 + n for n, cid in enumerate(IDS)}
W3 = ("runner", "crawler")
#: prefix links used by the RP chain gates (gate cfg {"type": "AS8", "pre": name})
PRE = ("clear1", "clear2", "ammo_pick", "rel_done", "dry_done", "smg_in")


def _d2(a: Mapping, me: Mapping) -> float:
    ax, ay = float(a["pos"][0]), float(a["pos"][1])
    px, py = float(me["pos"][0]), float(me["pos"][1])
    dx = ax - px
    dy = ay - py
    return dx * dx + dy * dy


class Life:
    """Memories of one life (page load). step(prev_obs, obs) returns the set of cause ids whose predicate holds."""

    def __init__(self) -> None:
        self.t = 0
        self.dmg_from: dict[Any, int] = {}
        self.kill_steps: list[int] = []
        self.long_kill_steps: list[int] = []
        self.smg_kill_steps: list[int] = []
        self.last_pick = -10 ** 9
        self.last_rel = -10 ** 9
        self.last_dry = -10 ** 9
        self.streak = 0
        self.prev_h5: set = set()

    def step(self, P: Mapping, O: Mapping) -> set:
        self.t += 1
        t = self.t
        s, ps = O["self"], P["self"]
        ex, pex = O["extra"], P["extra"]
        evs = O.get("events") or []
        acts = {a["id"]: a for a in (O.get("actors") or [])}
        alive = bool(s.get("alive"))
        K, H, F, D, PK, CLR = [], [], [], [], [], False
        for e in evs:
            ty = e.get("type")
            if ty == "kill":
                K.append(e)
            elif ty == "hit":
                H.append(e)
            elif ty == "weapon_fired":
                F.append(e)
            elif ty == "damage_taken":
                D.append(e)
            elif ty == "pickup":
                PK.append((e.get("detail") or {}).get("kind"))
            elif ty == "round_end":
                CLR = True
        W = s.get("weapon")
        ong, pong = bool(ex.get("on_ground")), bool(pex.get("on_ground"))
        v2 = float(s["vel"][0]) * float(s["vel"][0]) + float(s["vel"][1]) * float(s["vel"][1])
        hp, php = float(s["hp"]), float(ps["hp"])
        pmag = int(ps["ammo_mag"])
        rel, prel = bool(ex.get("reloading")), bool(pex.get("reloading"))
        train = ex.get("train") == "open"
        wn = int((ex.get("wave") or {}).get("num") or 0)
        rel_done = prel and (not rel) and ps.get("weapon") == W

        def present(e):
            return e.get("target") in acts

        def d2(e):
            return _d2(acts[e["target"]], s)

        def head(e):
            return bool((e.get("detail") or {}).get("head"))

        def etype(e):
            return (e.get("detail") or {}).get("enemy")

        for e in D:                                   # damage at this step counts for retaliation at this step
            if e.get("source") is not None:
                self.dmg_from[e["source"]] = t
        nk = len(K)
        burst = nk >= 2 or (nk >= 1 and any(t - k <= 7 for k in self.kill_steps))
        longk = [e for e in K if present(e) and d2(e) >= 100.0]
        lburst = len(longk) >= 2 or (len(longk) >= 1 and any(t - k <= 7 for k in self.long_kill_steps))
        sburst = W == "smg" and (nk >= 2 or (nk >= 1 and any(t - k <= 7 for k in self.smg_kill_steps)))
        # pistol hit streak (shots of this step all hit)
        streak_pass = False
        if F:
            if W == "pistol" and len(H) >= len(F):
                self.streak += len(F)
                streak_pass = self.streak >= 8
            else:
                self.streak = 0
        h5 = {e.get("target") for e in H if present(e) and d2(e) >= 25.0}
        switch_pass = bool(self.prev_h5) and bool(h5 - self.prev_h5)

        out = set()
        if alive:
            if any(present(e) and d2(e) >= 225.0 for e in K): out.add("AS8-R01")
            if burst: out.add("AS8-R02")
            if streak_pass: out.add("AS8-R03")
            if nk >= 1 and v2 >= 16.0: out.add("AS8-R04")
            if any(head(e) and present(e) and d2(e) >= 100.0 for e in K): out.add("AS8-R05")
            if (not ong) and (not pong) and any(present(e) and d2(e) >= 36.0 for e in K): out.add("AS8-R06")
            if any(e.get("target") in self.dmg_from and t - self.dmg_from[e.get("target")] <= 2 for e in K): out.add("AS8-R07")
            if lburst: out.add("AS8-R08")
            if v2 >= 9.0 and any(present(e) and d2(e) >= 225.0 for e in K): out.add("AS8-R09")
            if switch_pass: out.add("AS8-R10")
            if v2 >= 9.0 and any(head(e) for e in K): out.add("AS8-R11")

            if CLR and wn == 1: out.add("AS8-P01")
            if CLR and wn == 2: out.add("AS8-P02")
            if any(etype(e) == "runner" for e in K): out.add("AS8-P03")
            if nk >= 1 and train: out.add("AS8-P04")
            if rel_done and pmag > 0: out.add("AS8-P05")
            if rel_done and pmag == 0: out.add("AS8-P06")
            if "ammo" in PK: out.add("AS8-P07")
            if "med" in PK: out.add("AS8-P08")
            if nk >= 1 and W == "smg": out.add("AS8-P09")
            if rel_done and W == "smg": out.add("AS8-P10")
            if hp > php and not PK: out.add("AS8-P11")

            if nk >= 1 and 1 <= t - self.last_pick <= 8: out.add("AS8-RP01")
            if nk >= 1 and 1 <= t - self.last_rel <= 4: out.add("AS8-RP02")
            if any(head(e) and etype(e) in W3 for e in K): out.add("AS8-RP03")
            if any(etype(e) in W3 and present(e) and d2(e) >= 225.0 for e in K): out.add("AS8-RP04")
            if W == "smg" and any(present(e) and d2(e) >= 100.0 for e in K): out.add("AS8-RP05")
            if sburst: out.add("AS8-RP06")
            if W == "smg" and any(head(e) for e in K): out.add("AS8-RP07")
            if train and any(head(e) for e in K): out.add("AS8-RP08")
            if train and burst: out.add("AS8-RP09")
            if train and any(present(e) and d2(e) >= 225.0 for e in K): out.add("AS8-RP10")
            if any(head(e) for e in K) and 1 <= t - self.last_dry <= 8: out.add("AS8-RP11")

        # prefix links of the RP chains (no alive condition: they only record that the earlier step happened in this life)
        if CLR and wn == 1: out.add("pre:clear1")
        if CLR and wn == 2: out.add("pre:clear2")
        if "ammo" in PK: out.add("pre:ammo_pick")
        if rel_done: out.add("pre:rel_done")
        if rel_done and pmag == 0: out.add("pre:dry_done")
        if W == "smg" and ps.get("weapon") != "smg": out.add("pre:smg_in")

        # memories (after the predicates of this step)
        for _ in range(nk):
            self.kill_steps.append(t)
        for _ in longk:
            self.long_kill_steps.append(t)
        if W == "smg":
            for _ in range(nk):
                self.smg_kill_steps.append(t)
        self.prev_h5 = h5
        if "ammo" in PK:
            self.last_pick = t
        if rel_done:
            self.last_rel = t
            if pmag == 0:
                self.last_dry = t
        return out


def passes(s: Stream) -> dict[str, list[int]]:
    """Every step at which each cause's predicate holds (cached on the Stream)."""
    c = getattr(s, "_as8_passes", None)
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
    s._as8_passes = out
    return out


def bits(s: Stream, t: int) -> int:
    v = (s.obs(t).get("extra") or {}).get("score_value")
    if v is None:
        return 0
    return int(v) >> BIT0


def gate_as8(s: Stream, P: Any, cfg: dict) -> list[int]:
    key = cfg["cid"] if cfg.get("cid") else "pre:" + cfg["pre"]
    return list(passes(s)[key])


def oracle_as8_bit(s: Stream, P: Any, cfg: dict) -> list:
    b = BIT[cfg["cid"]] - BIT0
    out = []
    for t in range(len(s)):
        if (bits(s, t) >> b) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body="self", check="AS8 score bit", detail={"bit": BIT[cfg["cid"]]}))
    return out


register_gate("AS8", gate_as8, replace=True)
register_oracle("AS8_BIT", oracle_as8_bit, replace=True)
