"""Gates and oracle of the Dead Signal: Exclusion Zone causes DS8-PB (plan bug round 2026-12-16, D193o). Design:
bugs-work/dspb/DESIGN-DS8-PB-2026-12-16.md. The frozen DS8 set and the DS8-RF refill are used UNCHANGED: the same one per step evaluator
UFA8_EVAL (support block GUARD8), the same channel mission.stats.ufa8 (a list of cause numbers), the same event taps.

This file holds both sides of every new predicate next to each other:
  - Python: PbLife (built on the refill's RfLife record) and the function passes_pb;
  - the page: TS_SUPPORT (two guarded lines of support) and TS_PRED (one predicate per cause), which phase B's spec generator copies.
Every event is dated by the control step in which it happened, never by a stamp inside the step. Positions, speed and the grounded flag are
the values at the END of a step (the evaluator runs at the end of the 8th tick, the hook reads the same objects right after it).

Gate type DSPB, cfg {"cid": id}: the steps on which the whole predicate holds (agent alive at the end of the step).
Oracle DSPB_CODE, cfg {"cid": id}: the steps whose extra.stats.ufa8 lists the cause's number."""
from __future__ import annotations

from typing import Any

from ufa.bugs import Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream
from ufa.adapters.dead_signal_exclusion_zone.bugs import custom_refill_2026_12_15 as RF

BASE_INDEX = RF.BASE_INDEX + len(RF.IDS)            # 74
# fixed in the design document before any fresh seed (control steps of 133.3 ms, metres, metres per second)
RUN2 = 16.0         # squared own horizontal speed: 4 m/s (walking is 4.6, crouched 2.3)
RUN_N = 4           # every cause: the speed held at the end of the last 4 steps, the hit step included
NEAR2 = 100.0       # R01: under 10 m
FAR2 = 625.0        # R02, R04: under 25 m (beyond it the coach walks in while it fires, as in the refill design)
PAIR_W = 8          # R02: an earlier hit on the run in one of the 8 steps before
AIR_W = 15          # R03: off the ground at the end of one of the 15 steps before
BACK2 = 1.0         # R01, R02: squared own speed AWAY from the zombie hit: at most 1 m/s (the coach walks back at 3.91 m/s, 0.85 * 4.6)
SIDE2 = 9.0         # R04: squared own speed across the line to the zombie: 3 m/s

# the titles name every condition, the distance, speed and step limits too (lead's B1 instruction 2026-12-16). The 25 m limit of R02 and R04 is a
# fence against the coach's walk in, not a skill (design section 3)
_RUN = "by an agent that is running (4 m/s or more at the end of the last 4 steps"
CAUSES_PB = [
    ("DS8-PB-R01", "R", "a hit on a zombie under 10 m " + _RUN + ", at most 1 m/s of it directed away from that zombie)"),
    ("DS8-PB-R02", "R", "a second hit in a burst (within 8 steps of an earlier one), each on a zombie under 25 m, " + _RUN + " and at the earlier hit, at most 1 m/s of it directed away from that zombie)"),
    ("DS8-PB-R03", "R", "a hit " + _RUN + ") and was in the air at the end of one of the 15 steps before"),
    ("DS8-PB-R04", "R", "a hit on a zombie under 25 m " + _RUN + ") and strafes at 3 m/s or more across the line to the zombie"),
]
IDS = [c[0] for c in CAUSES_PB]
IDX = {cid: BASE_INDEX + n for n, cid in enumerate(IDS)}
CLS = {c[0]: c[1] for c in CAUSES_PB}

#: page side, phase B. Both blocks are no ops unless a DS8 id is armed. (a) goes after GUARD8's anchor, (b) directly before the line
#: "    // Defeat checks" of Game.step (Game.ts 439), so it runs after all movement of the tick and before UFA8_EVAL (441).
#: UFA8_PBM is called by the PB predicates only: the first call of a step folds the step before into the memory (so a step never sees its own
#: values as "earlier"), later calls of the step return the same object. A new life is seen by the new L.ks array of UFA8_RESET.
TS_SUPPORT = {
    "a": """function UFA8_PBM(S: any): any {
  const L = S.L; let m = L.pb;
  if (!m || m.ks !== L.ks) m = L.pb = { ks: L.ks, t: 0, run: 0, lh: -1e9, la: -1e9, ph: false, pa: false };
  if (m.t !== S.t) {
    if (m.ph) m.lh = m.t;
    if (m.pa) m.la = m.t;
    m.t = S.t;
    m.run = S.v2 >= 16 ? m.run + 1 : 0;
    m.ph = S.v2 >= 16 && S.DD.some((x: any) => UFA8_PBF(S, x, 625));
    m.pa = !S.ong;
  }
  return m;
}
function UFA8_PBF(S: any, x: any, r2: number): boolean {
  if (!S.pres(x.z) || !(S.d2(x.z) < r2)) return false;
  const m = S.L.me, a = m[2] * (x.z.pos.x - m[0]) + m[3] * (x.z.pos.z - m[1]);
  return a >= 0 || a * a <= S.d2(x.z);
}""",
    "b": "    if (UFA8_ON) UFA8_L.me = [p.pos.x, p.pos.z, p.vel.x, p.vel.z];",
}
TS_PRED = {
    "DS8-PB-R01": "UFA8_PBM(S).run >= 4 && S.DD.some((x: any) => UFA8_PBF(S, x, 100))",
    "DS8-PB-R02": "UFA8_PBM(S).run >= 4 && S.t - UFA8_PBM(S).lh <= 8 && S.DD.some((x: any) => UFA8_PBF(S, x, 625))",
    "DS8-PB-R03": "UFA8_PBM(S).run >= 4 && S.t - UFA8_PBM(S).la <= 15 && S.DD.length >= 1",
    "DS8-PB-R04": "UFA8_PBM(S).run >= 4 && S.DD.some((x: any) => { if (!S.pres(x.z) || !(S.d2(x.z) < 625)) return false; const m = S.L.me, "
                  "c = m[2] * (x.z.pos.z - m[1]) - m[3] * (x.z.pos.x - m[0]); return c * c >= 9 * S.d2(x.z); })",
}


def page_line(cid: str) -> str:
    """The cause's one guarded line, in the form of the frozen and the refill causes."""
    return f"if (UFA8_IDS.indexOf('{cid}') >= 0) UFA8_P.push(['{cid}', {IDX[cid]}, (S: any) => ({TS_PRED[cid]})]);"


class PbLife:
    """UFA8_PBM's twin. step(prev, obs) -> ids whose predicate holds. One object per life; the reset row is never a step."""

    def __init__(self) -> None:
        self.rf = RF.RfLife()
        self.run, self.lh, self.la = 0, -RF.BIG, -RF.BIG

    def step(self, P, O) -> list:
        x = self.rf.step(P, O)
        t = x.t
        me = O["self"]
        sx, sy, vx, vy = float(me["pos"][0]), float(me["pos"][1]), float(me["vel"][0]), float(me["vel"][1])
        acts = {a["id"]: a for a in (O.get("actors") or [])}
        near = [e for e in x.DD if x.pres(e) and x.d2(e) < FAR2]

        def front(e):                       # UFA8_PBF: the own speed away from the zombie is at most 1 m/s
            a = acts[e["target"]]
            c = vx * (float(a["pos"][0]) - sx) + vy * (float(a["pos"][1]) - sy)
            return c >= 0 or c * c <= BACK2 * x.d2(e)
        fwd = [e for e in near if front(e)]
        self.run = self.run + 1 if x.v2 >= RUN2 else 0
        out = []
        if x.alive and self.run >= RUN_N:
            if any(x.d2(e) < NEAR2 for e in fwd):
                out.append("DS8-PB-R01")
            if fwd and t - self.lh <= PAIR_W:
                out.append("DS8-PB-R02")
            if x.DD and t - self.la <= AIR_W:
                out.append("DS8-PB-R03")
            for e in near:
                a = acts[e["target"]]
                c = vx * (float(a["pos"][1]) - sy) - vy * (float(a["pos"][0]) - sx)
                if c * c >= SIDE2 * x.d2(e):
                    out.append("DS8-PB-R04")
                    break
        # memories, after the predicates of the step
        if x.v2 >= RUN2 and fwd:
            self.lh = t
        if not (O.get("extra") or {}).get("grounded"):
            self.la = t
        self.rf.commit(x)
        return out


def passes_pb(s: Stream) -> dict[str, list[int]]:
    c = getattr(s, "_dspb_passes", None)
    if c is not None:
        return c
    out: dict[str, list[int]] = {cid: [] for cid in IDS}
    life, prev = None, None
    for t in range(len(s)):
        o = s.obs(t)
        if o.get("tick") == 0 or prev is None:
            life, prev = PbLife(), o
            continue
        for cid in life.step(prev, o):
            out[cid].append(t)
        prev = o
    s._dspb_passes = out
    return out


def gate_dspb(s: Stream, P: Any, cfg: dict) -> list[int]:
    return list(passes_pb(s)[cfg["cid"]])


def oracle_dspb(s: Stream, P: Any, cfg: dict) -> list:
    n = IDX[cfg["cid"]]
    out = []
    for t in range(len(s)):
        v = ((s.obs(t).get("extra") or {}).get("stats") or {}).get("ufa8")
        if isinstance(v, list) and n in v:
            out.append(Firing(step=t, time=round(s.time(t), 6), body="self", check="DSPB ledger code", detail={"index": n}))
    return out


register_gate("DSPB", gate_dspb, replace=True)
register_oracle("DSPB_CODE", oracle_dspb, replace=True)
