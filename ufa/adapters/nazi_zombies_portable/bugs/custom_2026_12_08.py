"""Nazi Zombies: Portable, REPAIR round of 2026-12-08 (worker bugs-nazi_zombies_portable), set NZE.

Written BEFORE the fresh block of the repair round is named, run or read. Labels follow BUG-LABEL-RULE-2026-12-07
(design table bugs-work/repair/DESIGN-2026-12-08.md). Earlier plugins are not edited.

WHY A NEW FORM. Ruling 8 (no early firing) is read strictly: a bug's patch may act only on a step whose gate passed.
The freeze3 patches acted inside the game's damage and kill calls under conditions wider than their gates (measured on
the freeze3 live streams: every R bug acted 103 to 208 times with no gate pass). Here every bug is decided ONCE per
control step by one evaluator, from exactly the state the telemetry of that step shows.

THE STEP EVALUATOR (QuakeC, PlayerPreThink, guarded). The bridge runs 8 physics ticks per control step and writes the
telemetry after the 8th. On every tick the agent's PlayerPreThink runs twice (once from the bridge's own usercmd, once
from the engine's client physics pass). The FIRST PlayerPreThink of the FIRST tick of step t+1 runs before anything else
of that tick, so it sees the state of telemetry t exactly (measured: debug build dbgclk3, 1000 of 1000 steps). It is found
by m = rint((time - 1.4333333) * 60): the first call with m = 8t + 1 (dbgclk: m = tick at every step end; the server
clock is 86/60 s at tick 0 after every reset, also after an in-episode restart, which the bridge performs as a RESET).
The evaluator keeps a snapshot of step t-1 (player and every live zombie) in private .float fields, so each bug's
predicate below is computed from (t-1, t), exactly as this plugin computes it from the stream.

THE CHANNEL. The display score (written by Player_ChangeScore only, read only by the scoreboard; no policy, layer or
adapter decision reads it: checked in core_reflex coach and reflex_v3, ufa human-like layer 1.1, aim helper) carries a
12 bit code in its FRACTION: at E_t the evaluator sets score = floor(score) + K / 4096, K = sum of 2**j over the bits of
the bugs whose predicate passed at t. The game only adds integers to the score (162 clean streams: every value an integer,
max 2220, max one step gain 400), so telemetry t+1 shows score(t+1) = G(t+1) + K(t)/2048 and K(t) is read back exactly
(float32 is exact for 12 fractional bits below 4096; the evaluator writes nothing when floor(score) >= 3500, and the gate
mirrors that; one step never gains 596 points, measured max 400). The code is REPLACED at every evaluation, so it never accumulates. Play neutral by construction: no
points, ammunition, health, kill counter or any other field changes.

  Firing of bug b at step t+1: bit j(b) set in K(t+1 telemetry) AND the predicate of b at t. Gate of b: its predicate at t.
  Bits are shared ONLY by bugs whose predicates are mutually exclusive (disjoint cells, hit against kill, distance bands,
  running against not running), so a set bit is attributed to the single bug whose predicate passed.

Every number below is a fixed constant written before the fresh block. Tolerances: none.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream

F32 = np.float32
P_REVIVE = 8
STANCE_STAND = 2
NBITS = 12
G_MAX = 3500                     # the evaluator writes only when floor(score) < G_MAX (then score < 4096 at t+1)
ZMAX = 64                        # snapshot capacity of the evaluator; more live zombies at t-1 = no evaluation
TICKS = 8
# thresholds, squared, in float32 (QuakeC compares float32 squares, never vlen)
NEAR2 = F32(100.0 * 100.0)       # near: every landing within 100 units at t-1 and (unless killed) at t
MID_LO2, MID_HI2 = F32(230.0 * 230.0), F32(300.0 * 300.0)
FAR2 = F32(450.0 * 450.0)
RUN2 = F32(24.0 * 24.0)          # own horizontal displacement over the step: 24 units = 180 u/s for 8/60 s
TMOVE2 = F32(12.0 * 12.0)        # target displacement over the step: 12 units = 90 u/s
WIN_STEPS = 16                   # reaction window: hurt on one of the 16 steps before t (2.13 s)


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _sq3(a, b) -> np.float32:
    """((dx*dx + dy*dy) + dz*dz) in float32, the order the QuakeC evaluator uses."""
    dx = F32(a[0]) - F32(b[0])
    dy = F32(a[1]) - F32(b[1])
    dz = F32(a[2]) - F32(b[2])
    return F32(F32(F32(dx * dx) + F32(dy * dy)) + F32(dz * dz))


def _sq2(a, b) -> np.float32:
    dx = F32(a[0]) - F32(b[0])
    dy = F32(a[1]) - F32(b[1])
    return F32(F32(dx * dx) + F32(dy * dy))


def _state(s: Stream, t: int) -> dict | None:
    o = s.obs(t)
    me, x = o.get("self") or {}, o.get("extra") or {}
    hp = _num(me.get("hp"))
    if hp is None or me.get("pos") is None:
        return None
    return {"tick": o.get("tick"), "pos": me["pos"], "hp": F32(hp), "down": bool(x.get("downed")),
            "w": me.get("weapon"), "mag": _num(me.get("ammo_mag")), "res": _num(me.get("ammo_reserve")),
            "perks": int(x.get("perks") or 0), "round": _num(x.get("round")), "stance": _num(x.get("stance")),
            "points": _num(x.get("points")), "score": _num(x.get("score")),
            "z": {a["id"]: (a["pos"], F32(a["hp"])) for a in (o.get("actors") or []) if (a.get("hp") or 0) > 0}}


def features(s: Stream) -> list[dict | None]:
    """Per step t: the evaluator's quantities at t (None where the evaluator does not evaluate: t = 0, a tick gap
    (reset or restart), a missing state). Mirrors the QuakeC evaluator line by line (bugs-work/repair/make_armed_set_e.py)."""
    c = getattr(s, "_nze_f", None)
    if c is not None:
        return c
    out: list[dict | None] = [None]
    st = [_state(s, t) for t in range(len(s))]
    rl = rev = 0
    hurt = None
    for t in range(1, len(s)):
        a, b = st[t - 1], st[t]
        if (a is None or b is None or a["tick"] is None or b["tick"] != a["tick"] + TICKS or len(a["z"]) > ZMAX):
            out.append(None)
            rl = rev = 0
            hurt = None
            continue
        up0 = a["hp"] > 0 and not a["down"]
        up1 = b["hp"] > 0 and not b["down"]
        U, D = up0 and up1, a["down"] and b["down"]
        W = a["w"] is not None and a["w"] == b["w"]
        F = bool(W and a["mag"] is not None and b["mag"] is not None and b["mag"] < a["mag"])
        # landings: zombies live at t-1 that are gone at t or have lower health at t
        lands = []
        for zid, (p0, h0) in a["z"].items():
            nb = b["z"].get(zid)
            if nb is None:
                lands.append({"k": True, "d0": _sq3(a["pos"], p0), "d1": None, "tm": None})
            elif nb[1] < h0:
                lands.append({"k": False, "d0": _sq3(a["pos"], p0), "d1": _sq3(b["pos"], nb[0]), "tm": _sq2(p0, nb[0])})
        nk = sum(1 for L in lands if L["k"])
        nh = len(lands) - nk
        # the window is read BEFORE this step's hurt is recorded (hurt on t-16 .. t-1)
        win = hurt is not None and 1 <= t - hurt <= WIN_STEPS
        if U and b["hp"] < a["hp"]:
            hurt = t
        # reloads since the weapon came into hand: same weapon, magazine up, reserve down; reset on a weapon change and on
        # any change of the downed state. Read AFTER this step's update (a reload at t counts for a hit at t).
        if not W or a["down"] != b["down"]:
            rl = 0
        elif None not in (a["mag"], b["mag"], a["res"], b["res"]) and b["mag"] > a["mag"] and b["res"] < a["res"]:
            rl += 1
        if a["down"] and not b["down"] and b["hp"] > 0:
            rev += 1
        out.append({"t": t, "U": U, "D": D, "W": W, "F": F, "lands": lands, "nk": nk, "nh": nh, "win": win,
                    "rl": rl, "rev": rev, "mv": _sq2(a["pos"], b["pos"]), "a": a, "b": b,
                    "g_ok": b["score"] is not None and math.floor(b["score"]) < G_MAX})
    s._nze_f = out
    return out


def _band(f: dict, band: str) -> bool:
    for L in f["lands"]:
        d0, d1 = L["d0"], L["d1"]
        if band == "near":
            ok = d0 <= NEAR2 and (d1 is None or d1 <= NEAR2)
        elif band == "mid":
            ok = MID_LO2 <= d0 <= MID_HI2 and (d1 is None or MID_LO2 <= d1 <= MID_HI2)
        elif band == "far":
            ok = d0 >= FAR2 and (d1 is None or d1 >= FAR2)
        else:
            raise ValueError(band)
        if not ok:
            return False
    return bool(f["lands"])


def _w(st: dict, name: str) -> bool:
    return st["w"] == name


def atom(f: dict, a: str) -> bool:
    A, B = f["a"], f["b"]
    if a == "U":
        return f["U"]
    if a == "D":
        return f["D"]
    if a == "land":
        return f["F"] and len(f["lands"]) >= 1
    if a == "hit":
        return f["nh"] >= 1 and f["nk"] == 0
    if a == "kill":
        return f["nk"] >= 1 and f["nh"] == 0
    if a == "nl2":
        return len(f["lands"]) >= 2
    if a == "nk2":
        return f["nk"] >= 2
    if a == "nl0":
        return len(f["lands"]) == 0
    if a in ("near", "mid", "far"):
        return _band(f, a)
    if a == "run":
        return f["mv"] >= RUN2
    if a == "still":
        return f["mv"] < RUN2
    if a == "win":
        return f["win"]
    if a == "tmove":
        hs = [L for L in f["lands"] if not L["k"]]
        return bool(hs) and all(L["tm"] >= TMOVE2 for L in hs)
    if a.startswith("w:"):
        return f["W"] and _w(A, a[2:]) and _w(B, a[2:])
    if a == "qr":
        return bool(A["perks"] & P_REVIVE) and bool(B["perks"] & P_REVIVE)
    if a == "noqr":
        return not (A["perks"] & P_REVIVE) and not (B["perks"] & P_REVIVE)
    if a == "r1":
        return A["round"] == 1 and B["round"] == 1
    if a == "r2":
        return A["round"] is not None and B["round"] is not None and A["round"] >= 2 and B["round"] >= 2
    if a == "rev0":
        return f["rev"] == 0
    if a == "rev1":
        return f["rev"] >= 1
    if a == "rl1":
        return f["rl"] >= 1
    if a == "s:rev":
        return A["down"] and not B["down"] and B["hp"] > 0
    if a == "s:buyk":
        return (not _w(A, "kar98k")) and _w(B, "kar98k") and None not in (A["points"], B["points"]) and B["points"] < A["points"]
    if a == "s:ammo":
        return (f["W"] and None not in (A["res"], B["res"], A["points"], B["points"]) and B["res"] > A["res"]
                and B["points"] < A["points"] and not A["down"] and not B["down"])
    raise ValueError(a)


def passes(f: dict | None, atoms: list) -> bool:
    return f is not None and f["g_ok"] and all(atom(f, a) for a in atoms)


def code_at(s: Stream, t: int) -> int | None:
    """K read back from telemetry t (the code written at E_{t-1}); None when the score is not a number."""
    v = _num((s.obs(t).get("extra") or {}).get("score"))
    if v is None:
        return None
    fr = F32(v) - F32(math.floor(v))
    k = int(round(float(fr) * (1 << NBITS)))
    return k


def gate_nze(s: Stream, P, cfg: dict) -> list[int]:
    fs = features(s)
    return [t for t in range(1, len(s)) if passes(fs[t], cfg["atoms"])]


def oracle_nze(s: Stream, P, cfg: dict) -> list:
    fs = features(s)
    bit = 1 << int(cfg["bit"])
    out = []
    for t in range(1, len(s) - 1):
        if passes(fs[t], cfg["atoms"]):
            k = code_at(s, t + 1)
            if k is not None and k & bit:
                out.append(Firing(step=t + 1, time=s.time(t + 1), body=AGENT, check=f"score_fraction_bit_{cfg['bit']}",
                                  detail={"gate_step": t, "code": k}))
    return out


def gate_held(s: Stream, P, cfg: dict) -> list[int]:
    """Prefix link of a chain: the steps where a named state holds at t (used as the P prefix of an RP chain;
    the last link implies it, so the chain passes exactly where its last link passes)."""
    what = cfg["held"]
    out = []
    for t in range(1, len(s)):
        st = _state(s, t)
        if st is None:
            continue
        if what == "qr" and st["perks"] & P_REVIVE:
            out.append(t)
        elif what == "kar98k" and st["w"] == "kar98k":
            out.append(t)
        elif what == "down" and st["down"]:
            out.append(t)
        elif what == "round2" and (st["round"] or 0) >= 2:
            out.append(t)
    return out


register_gate("NZE", gate_nze, replace=True)
register_oracle("NZE", oracle_nze, replace=True)
register_gate("NZE_HELD", gate_held, replace=True)
