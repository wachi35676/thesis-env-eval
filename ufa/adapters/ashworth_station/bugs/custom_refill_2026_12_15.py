"""Gates and oracle of the Ashworth Station REFILL causes AS8-RF (new cause round, 2026-12-15). Design: bugs-work/refill/DESIGN-REFILL-2026-12-15.md.

Same one evaluator per control step design as the frozen AS8 set (custom_2026_12_08.py, unchanged), with its own memories and its own
channel. The frozen channel (the game's `score`, bits 20..52) is full, so the refill causes write two other play neutral counters of the
game, both read only on the end screens: stats.hits (extra.hits; refill ids 0..32 at bits 2^(20+n)) and stats.shots (extra.shots; refill
ids 33..45 at bits 2^(20+n-33)). Each counter is rewritten every control step as (real count mod 2^20) + code, code = the bits of the
armed refill causes whose predicate holds at that step. The patched game runs, on the last of the 8 frames of every control step and
BEFORE the frozen evaluator clears the shared taps, a port of exactly the predicates below on the game's own state and on the step's tap
events. So the gate (this module, on the stream) and the patch test the same condition on the same state, and the oracle (ASRF_BIT)
reads only the cause's own bit of its own counter.

Arithmetic: horizontal geometry only, products and comparisons, no square root, no division, the same float operations as the page.
For a kill (or hit) of enemy e at step t: d2 = dx*dx + dy*dy, dot = vx*dx + vy*dy (own horizontal velocity towards e), cr = vx*dy - vy*dx.
"closing >= c" is dot > 0 and dot*dot >= c*c*d2 and d2 > 0; "lateral >= c" is cr*cr >= c*c*d2 and d2 > 0. The stream's y axis is the
page's -z; IEEE negation is exact, so every compared value is bit equal on both sides.

Life segments: a row with tick 0 is a page load (reset); every life starts there, all memories reset, and the reset row itself is never
a step. Every gate holds only on alive steps. Memories are updated after the predicates of the step.
"""
from __future__ import annotations

from typing import Any, Mapping

from ufa.bugs import Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream

BIT0 = 20
NAT = (1 << BIT0) - 1
#: R causes: (id, link predicate). RP causes: (id, prefix, link predicate). Fixed in the design before any run.
R_CAUSES = [
    ("AS8-RF-R01", "c4"), ("AS8-RF-R02", "c4d8"), ("AS8-RF-R03", "c3d10"), ("AS8-RF-R04", "c2d20"), ("AS8-RF-R05", "pc3d12"),
    ("AS8-RF-R06", "hc3"), ("AS8-RF-R07", "fall"), ("AS8-RF-R08", "fall3"), ("AS8-RF-R09", "fallcl1"), ("AS8-RF-R10", "aircl2"),
    ("AS8-RF-R11", "aird10"), ("AS8-RF-R12", "la3d8"), ("AS8-RF-R13", "la3x2"), ("AS8-RF-R14", "hp60cl2"), ("AS8-RF-R15", "hp50la3"),
    ("AS8-RF-R16", "d3cl1"), ("AS8-RF-R17", "j6d10"), ("AS8-RF-R18", "j8cl2"), ("AS8-RF-R19", "j4d15"), ("AS8-RF-R20", "c3hit3"),
]
RP_CAUSES = [
    ("AS8-RF-RP01", "clr2", "c2d20"), ("AS8-RF-RP02", "clr2", "hc3"), ("AS8-RF-RP03", "clr2", "fall"), ("AS8-RF-RP04", "clr2", "aird10"),
    ("AS8-RF-RP05", "clr2", "j8cl2"), ("AS8-RF-RP06", "clr2", "hp60cl2"), ("AS8-RF-RP07", "clr2", "d3cl1"), ("AS8-RF-RP08", "clr2", "j6d10"),
    ("AS8-RF-RP09", "clr2", "c3hit3"),
    ("AS8-RF-RP10", "rel6", "c4"), ("AS8-RF-RP11", "rel6", "c3d8"), ("AS8-RF-RP12", "rel6", "pc3d12"), ("AS8-RF-RP13", "rel6", "j8cl2"),
    ("AS8-RF-RP14", "rel6", "aird10"), ("AS8-RF-RP15", "rel6", "c2d20"),
    ("AS8-RF-RP16", "k20", "c4d10"), ("AS8-RF-RP17", "k20", "c2d20"), ("AS8-RF-RP18", "k20", "c3d8"), ("AS8-RF-RP19", "k20", "c3hit3"),
    ("AS8-RF-RP20", "k20", "d3cl1"), ("AS8-RF-RP21", "k20", "j4d15"),
    ("AS8-RF-RP22", "dry3", "c4d10"), ("AS8-RF-RP23", "dry3", "c2d20"), ("AS8-RF-RP24", "dry3", "pc3d12"), ("AS8-RF-RP25", "dry3", "fall"),
    ("AS8-RF-RP26", "dry3", "c3hit3"),
]
#: P prefixes: name -> (counter, threshold); the counters count events of the current life strictly before the step
PREFIX = {"clr2": ("clr", 2), "rel6": ("rel", 6), "k20": ("kills", 20), "dry3": ("dry", 3)}
IDS = [c[0] for c in R_CAUSES] + [c[0] for c in RP_CAUSES]
assert len(IDS) == 46 and len(set(IDS)) == 46
#: cause id -> (channel field, bit); ids 0..32 on extra.hits, 33..45 on extra.shots
CHAN = {cid: (("hits", BIT0 + n) if n < 33 else ("shots", BIT0 + n - 33)) for n, cid in enumerate(IDS)}
LINK = {c[0]: c[1] for c in R_CAUSES}
LINK.update({c[0]: c[2] for c in RP_CAUSES})
PRE = {c[0]: c[1] for c in RP_CAUSES}
LINKS = sorted(set(LINK.values()))


class Life:
    """Memories of one life (page load). step(prev_obs, obs) returns (alive, counters before this step, {link name: holds})."""

    def __init__(self) -> None:
        self.t = 0
        self.jump = -10 ** 9
        self.lak = []          # steps of earlier kills made with lateral >= 3 (present target)
        self.hc3 = []          # (step, target) of earlier hits made with closing >= 3 (present target)
        self.cnt = {"clr": 0, "rel": 0, "dry": 0, "kills": 0}

    def step(self, P: Mapping, O: Mapping):
        self.t += 1
        t = self.t
        s, ps = O["self"], P["self"]
        ex, pex = O.get("extra") or {}, P.get("extra") or {}
        acts = {a["id"]: a for a in (O.get("actors") or [])}
        K, H, CLR = [], [], False
        for e in O.get("events") or []:
            ty = e.get("type")
            if ty == "kill":
                K.append(e)
            elif ty == "hit":
                H.append(e)
            elif ty == "round_end":
                CLR = True
        px, py = float(s["pos"][0]), float(s["pos"][1])
        vx, vy, vz = float(s["vel"][0]), float(s["vel"][1]), float(s["vel"][2])
        ong, pong = bool(ex.get("on_ground")), bool(pex.get("on_ground"))
        if pong and (not ong) and vz > 0:
            self.jump = t
        W = s.get("weapon")
        hp = float(s["hp"])
        rel, prel = bool(ex.get("reloading")), bool(pex.get("reloading"))
        rel_done = prel and (not rel) and ps.get("weapon") == W
        pmag = int(ps["ammo_mag"])
        nk = len(K)

        def geo(e):
            a = acts.get(e.get("target"))
            if a is None:
                return None
            dx = float(a["pos"][0]) - px
            dy = float(a["pos"][1]) - py
            d2 = dx * dx + dy * dy
            dot = vx * dx + vy * dy
            cr = vx * dy - vy * dx
            return d2, dot, cr * cr

        def cl(g, c2):
            return g[0] > 0 and g[1] > 0 and g[1] * g[1] >= c2 * g[0]

        def la(g, c2):
            return g[0] > 0 and g[2] >= c2 * g[0]

        KP = [(geo(e), bool((e.get("detail") or {}).get("head")), e.get("target")) for e in K]
        KP = [x for x in KP if x[0] is not None]
        HP = [(geo(e), e.get("target")) for e in H]
        HP = [x for x in HP if x[0] is not None]
        js = t - self.jump

        def k(f):
            return any(f(g, h, tg) for g, h, tg in KP)

        L = {
            "c4": k(lambda g, h, tg: cl(g, 16.0)),
            "c4d8": k(lambda g, h, tg: cl(g, 16.0) and g[0] < 64.0),
            "c4d10": k(lambda g, h, tg: cl(g, 16.0) and g[0] >= 100.0),
            "c3d10": k(lambda g, h, tg: cl(g, 9.0) and g[0] >= 100.0),
            "c3d8": k(lambda g, h, tg: cl(g, 9.0) and g[0] < 64.0),
            "c2d20": k(lambda g, h, tg: cl(g, 4.0) and g[0] >= 400.0),
            "pc3d12": W == "pistol" and k(lambda g, h, tg: cl(g, 9.0) and g[0] >= 144.0),
            "hc3": k(lambda g, h, tg: h and cl(g, 9.0)),
            "fall": nk >= 1 and vz < -1.0,
            "fall3": nk >= 1 and vz < -3.0,
            "fallcl1": vz < -1.0 and k(lambda g, h, tg: cl(g, 1.0)),
            "aircl2": (not ong) and k(lambda g, h, tg: cl(g, 4.0)),
            "aird10": (not ong) and k(lambda g, h, tg: g[0] >= 100.0),
            "la3d8": k(lambda g, h, tg: la(g, 9.0) and g[0] < 64.0),
            "la3x2": k(lambda g, h, tg: la(g, 9.0)) and any(1 <= t - x <= 8 for x in self.lak),
            "hp60cl2": hp <= 60.0 and k(lambda g, h, tg: cl(g, 4.0)),
            "hp50la3": hp <= 50.0 and k(lambda g, h, tg: la(g, 9.0)),
            "d3cl1": k(lambda g, h, tg: g[0] < 9.0 and cl(g, 1.0)),
            "j6d10": js <= 6 and k(lambda g, h, tg: g[0] >= 100.0),
            "j8cl2": js <= 8 and k(lambda g, h, tg: cl(g, 4.0)),
            "j4d15": js <= 4 and k(lambda g, h, tg: g[0] >= 225.0),
            "c3hit3": k(lambda g, h, tg: cl(g, 9.0) and any(x[1] == tg and 1 <= t - x[0] <= 3 for x in self.hc3)),
        }
        cnt = dict(self.cnt)
        alive = bool(s.get("alive"))
        # memories (after the predicates of this step)
        for g, h, tg in KP:
            if la(g, 9.0):
                self.lak.append(t)
        for g, tg in HP:
            if cl(g, 9.0):
                self.hc3.append((t, tg))
        self.lak = [x for x in self.lak if t - x < 12]
        self.hc3 = [x for x in self.hc3 if t - x[0] < 12]
        self.cnt["kills"] += nk
        if CLR:
            self.cnt["clr"] += 1
        if rel_done:
            self.cnt["rel"] += 1
            if pmag == 0:
                self.cnt["dry"] += 1
        return alive, cnt, L


def _pre_ok(cnt, name):
    c, n = PREFIX[name]
    return cnt[c] >= n


def passes(s: Stream) -> dict:
    """Every step at which each cause holds, plus "prefix:<id>" and "link:<id>" parts of the RP causes (cached on the Stream)."""
    c = getattr(s, "_asrf_passes", None)
    if c is not None:
        return c
    out: dict = {cid: [] for cid in IDS}
    for cid in PRE:
        out["prefix:" + cid] = []
        out["link:" + cid] = []
    life = None
    prev = None
    for t in range(len(s)):
        o = s.obs(t)
        if o.get("tick") == 0 or prev is None:
            life = Life()
            prev = o
            continue
        alive, cnt, L = life.step(prev, o)
        prev = o
        if not alive:
            continue
        for cid, ln in LINK.items():
            if not L[ln]:
                continue
            if cid in PRE:
                out["link:" + cid].append(t)
                if _pre_ok(cnt, PRE[cid]):
                    out[cid].append(t)
            else:
                out[cid].append(t)
        for cid, pn in PRE.items():
            if _pre_ok(cnt, pn):
                out["prefix:" + cid].append(t)
    s._asrf_passes = out
    return out


def bits(s: Stream, t: int, field: str) -> int:
    v = (s.obs(t).get("extra") or {}).get(field)
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
        return 0
    return int(v) >> BIT0


def gate_asrf(s: Stream, P: Any, cfg: dict) -> list[int]:
    return list(passes(s)[cfg["cid"]])


def gate_asrf_part(s: Stream, P: Any, cfg: dict) -> list[int]:
    assert cfg["part"] in ("prefix", "link") and cfg["id"] in PRE, cfg
    return list(passes(s)[cfg["part"] + ":" + cfg["id"]])


def oracle_asrf_bit(s: Stream, P: Any, cfg: dict) -> list:
    field, bit = CHAN[cfg["cid"]]
    b = bit - BIT0
    out = []
    for t in range(len(s)):
        if (bits(s, t, field) >> b) & 1:
            out.append(Firing(step=t, time=round(s.time(t), 6), body="self", check="ASRF " + field + " bit", detail={"field": field, "bit": bit}))
    return out


register_gate("ASRF", gate_asrf, replace=True)
register_gate("ASRF_PART", gate_asrf_part, replace=True)
register_oracle("ASRF_BIT", oracle_asrf_bit, replace=True)
