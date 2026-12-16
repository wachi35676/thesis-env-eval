"""XORF cause predicates (refill round 2026-12-15, new ids XO2-RF-*): one entry per candidate, the Python predicate
and its JS text side by side, both produced from one table so they cannot drift. Context keys and history fields are
documented in xorf_eval.py and named identically in the JS core (bugs-work/refill/xorf_core.js). JS helpers in scope
as H: trk (the generic track predicate below), WALK2. Ids are neutral; this file carries no class words."""
from __future__ import annotations

import json

try:
    from .xorf_eval import FAR, WALK, sq
except ImportError:
    from xorf_eval import FAR, WALK, sq

WALK2 = sq(WALK)


def trk(c, st, s) -> bool:
    """Generic track predicate. s: {key: [mode, tol, lo, hi], k, move, tmov, turn, dz, air}."""
    if not c["live"]:
        return False
    if s["move"] and not c["sp2"] >= WALK2:
        return False
    if s["air"] and not c["airborne"]:
        return False
    key = tuple(s["key"])
    for q in c["tracks"].get(key, []):
        _aid, run, tm, t1, t2, t4, dz = q
        if run < s["k"]:
            continue
        if s["tmov"] and not tm:
            continue
        if s["turn"] == 1 and not t1:
            continue
        if s["turn"] == 2 and not t2:
            continue
        if s["turn"] == 4 and not t4:
            continue
        if s["dz"] > 0.0 and not (dz >= s["dz"] or dz <= -s["dz"]):
            continue
        if s["dzmax"] > 0.0 and not (dz <= s["dzmax"] and dz >= -s["dzmax"]):
            continue
        return True
    return False


def _dmg_after(c, st) -> float:
    """own fist damage this Match after the step's hits, summed in event order (the JS order)."""
    d = st.dmg
    for _t, a, _h in c["fist_now"]:
        d += a
    return d


def T(mode, tol, lo, hi, k, move=False, tmov=False, turn=0, dz=0.0, air=False, dzmax=0.0):
    return {"key": [mode, tol, float(lo), float(hi)], "k": k, "move": move, "tmov": tmov, "turn": turn,
            "dz": float(dz), "dzmax": float(dzmax), "air": air}


# ---------------------------------------------------------------- track causes (one spec each)
TRACK = [
    ("cand-R01", "a hostile kept within 2 deg (3D) at 15 to 40 m for 8 steps, while moving at walk speed", T("3d", 2, 15, 40, 8, move=True)),
    ("cand-R02", "a hostile kept within 1 deg (3D) at 25 to 60 m for 8 steps, while moving at walk speed", T("3d", 1, 25, 60, 8, move=True)),
    ("cand-R03", "a hostile kept within 1 deg of heading at 25 to 60 m for 8 steps, while moving at walk speed", T("yaw", 1, 25, 60, 8, move=True)),
    ("cand-R04", "a hostile kept within 2 deg (3D) at 25 to 60 m for 16 steps", T("3d", 2, 25, 60, 16)),
    ("cand-R05", "a hostile kept within 3 deg (3D) at 10 to 25 m for 8 steps, while moving at walk speed", T("3d", 3, 10, 25, 8, move=True)),
    ("cand-R06", "a moving hostile kept within 2 deg (3D) at 25 to 60 m for 8 steps, while moving at walk speed", T("3d", 2, 25, 60, 8, move=True, tmov=True)),
    ("cand-R07", "a hostile whose bearing changed 2 deg or more in the step, kept within 3 deg (3D) at 10 m or more for 4 steps", T("3d", 3, 10, FAR, 4, turn=2)),
    ("cand-R08", "a hostile 2 m or more above or below the eye, kept within 3 deg (3D) at 10 m or more for 4 steps", T("3d", 3, 10, FAR, 4, dz=2.0)),
    ("cand-R09", "a hostile kept within 3 deg (3D) at 15 m or more for 3 steps, while airborne after the first landing", T("3d", 3, 15, FAR, 3, air=True)),
    ("cand-R10", "a hostile kept within 1 deg of heading at 15 to 40 m for 8 steps, while moving at walk speed", T("yaw", 1, 15, 40, 8, move=True)),
    ("cand-R11", "a hostile kept within 2 deg (3D) at 10 to 25 m for 8 steps, while moving at walk speed", T("3d", 2, 10, 25, 8, move=True)),
    ("cand-R12", "a hostile kept within 2 deg (3D) at 25 to 60 m for 24 steps", T("3d", 2, 25, 60, 24)),
    ("cand-R13", "a moving hostile kept within 3 deg (3D) at 15 to 40 m for 8 steps, while moving at walk speed", T("3d", 3, 15, 40, 8, move=True, tmov=True)),
    ("cand-R14", "a moving hostile kept within 2 deg of heading at 15 to 40 m for 8 steps, while moving at walk speed", T("yaw", 2, 15, 40, 8, move=True, tmov=True)),
    ("cand-R15", "a hostile 4 m or more above or below the eye, kept within 3 deg (3D) at 10 m or more for 4 steps", T("3d", 3, 10, FAR, 4, dz=4.0)),
    ("cand-R16", "a hostile whose bearing changed 2 deg or more in the step, kept within 2 deg (3D) at 10 m or more for 4 steps", T("3d", 2, 10, FAR, 4, turn=2)),
    ("cand-R17", "a hostile kept within 1 deg (3D) at 15 to 40 m for 8 steps, while moving at walk speed", T("3d", 1, 15, 40, 8, move=True)),
    ("cand-R18", "a hostile kept within 2 deg (3D) at 40 to 80 m for 8 steps, while moving at walk speed", T("3d", 2, 40, 80, 8, move=True)),
    ("cand-R19", "a hostile kept within 2 deg of heading at 25 to 60 m for 24 steps", T("yaw", 2, 25, 60, 24)),
    ("cand-R20", "a hostile kept within 3 deg (3D) at 25 to 60 m for 32 steps", T("3d", 3, 25, 60, 32)),
    ("cand-R21", "a hostile kept within 3 deg (3D) at 15 m or more for 4 steps, while airborne after the first landing", T("3d", 3, 15, FAR, 4, air=True)),
    ("cand-R22", "a hostile whose bearing changed 1 deg or more in the step, kept within 2 deg (3D) at 15 m or more for 8 steps, while moving at walk speed", T("3d", 2, 15, FAR, 8, move=True, turn=1)),
    ("cand-R23", "a hostile whose bearing changed 4 deg or more in the step, kept within 3 deg (3D) at 10 m or more for 4 steps", T("3d", 3, 10, FAR, 4, turn=4)),
    ("cand-R24", "a hostile 2 m or more above or below the eye, kept within 2 deg (3D) at 15 m or more for 8 steps, while moving at walk speed", T("3d", 2, 15, FAR, 8, move=True, dz=2.0)),
    ("cand-R25", "a hostile kept within 1 deg (3D) at 10 to 25 m for 8 steps, while moving at walk speed", T("3d", 1, 10, 25, 8, move=True)),
    ("cand-R26", "a hostile kept within 1 deg of heading at 25 to 60 m for 16 steps", T("yaw", 1, 25, 60, 16)),
    ("cand-R27", "a hostile kept within 2 deg (3D) at 15 to 40 m for 16 steps", T("3d", 2, 15, 40, 16)),
    ("cand-R28", "a hostile whose bearing changed 1 deg or more in the step, kept within 2 deg (3D) at 25 to 60 m for 8 steps, while moving at walk speed", T("3d", 2, 25, 60, 8, move=True, turn=1)),
    ("cand-R29", "a hostile 2 to 8 m above or below the eye, kept within 3 deg (3D) at 10 m or more for 4 steps", T("3d", 3, 10, FAR, 4, dz=2.0, dzmax=8.0)),
    ("cand-R30", "a hostile whose bearing changed 2 deg or more in the step, kept within 2 deg (3D) at 10 m or more for 6 steps", T("3d", 2, 10, FAR, 6, turn=2)),
    ("cand-R31", "a hostile 2 to 8 m above or below the eye, kept within 2 deg (3D) at 15 m or more for 8 steps, while moving at walk speed", T("3d", 2, 15, FAR, 8, move=True, dz=2.0, dzmax=8.0)),
    ("cand-R32", "a hostile kept within 2 deg (3D) at 25 to 60 m for 12 steps, while moving at walk speed", T("3d", 2, 25, 60, 12, move=True)),
    ("cand-R33", "a moving hostile kept within 1 deg of heading at 25 to 60 m for 8 steps, while moving at walk speed", T("yaw", 1, 25, 60, 8, move=True, tmov=True)),
    ("cand-R34", "a moving hostile kept within 1 deg of heading at 25 to 60 m for 8 steps", T("yaw", 1, 25, 60, 8, tmov=True)),
    ("cand-R35", "a moving hostile kept within 2 deg (3D) at 15 to 40 m for 8 steps, while moving at walk speed", T("3d", 2, 15, 40, 8, move=True, tmov=True)),
    ("cand-R36", "a hostile kept within 2 deg of heading at 25 to 60 m for 16 steps", T("yaw", 2, 25, 60, 16)),
    ("cand-R37", "a hostile kept within 3 deg (3D) at 25 to 60 m for 24 steps, while moving at walk speed", T("3d", 3, 25, 60, 24, move=True)),
    ("cand-R38", "a hostile kept within 1 deg of heading at 25 to 60 m for 12 steps", T("yaw", 1, 25, 60, 12)),
    ("cand-R39", "a hostile whose bearing changed 4 deg or more in the step, kept within 2 deg (3D) at 10 m or more for 4 steps", T("3d", 2, 10, FAR, 4, turn=4)),
    ("cand-R40", "a hostile whose bearing changed 1 deg or more in the step, kept within 1 deg of heading at 25 to 60 m for 8 steps", T("yaw", 1, 25, 60, 8, turn=1)),
]

# ---------------------------------------------------------------- fist chain causes (Python and JS text)
FIST = [
    ("cand-P01", "the fifth or later own fist hit of the Match",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 5,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 5; }"),
    ("cand-P02", "the eighth or later own fist hit of the Match",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 8,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 8; }"),
    ("cand-P03", "a fist hit on a target already hit by the agent in this Match whose hp was 100 or less (shield gone) before the step",
     lambda c, st: any(st.thits.get(t, 0) >= 1 and 0.0 <= hp0 <= 100.0 for t, _a, hp0 in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var f = c.fist_now[i], k = st.thits.has(f[0]) ? st.thits.get(f[0]) : 0;
    if (k >= 1 && 0.0 <= f[2] && f[2] <= 100.0) return true;
  }
  return false;
}"""),
    ("cand-P04", "a fist hit that brings the agent's own fist damage on one target in this Match to 100 or more",
     lambda c, st: any(st.tdmg.get(t, 0.0) + a >= 100.0 for t, a, _h in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var f = c.fist_now[i], d = st.tdmg.has(f[0]) ? st.tdmg.get(f[0]) : 0.0;
    if (d + f[1] >= 100.0) return true;
  }
  return false;
}"""),
    ("cand-P05", "a fist hit on a target whose hp was 60 or less before the step",
     lambda c, st: any(0.0 <= hp0 <= 60.0 for _t, _a, hp0 in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) if (0.0 <= c.fist_now[i][2] && c.fist_now[i][2] <= 60.0) return true;
  return false;
}"""),
    ("cand-P06", "a fist hit 150 steps or more after the first landing of the Match",
     lambda c, st: len(c["fist_now"]) > 0 and st.land_n >= 0 and c["n"] - st.land_n >= 150,
     "function (c, st, H) { return c.fist_now.length > 0 && st.land_n >= 0 && c.n - st.land_n >= 150; }"),
    ("cand-P07", "the third or later own fist hit of the Match, struck while the agent's own shield is 0",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 3 and c["v"]["sh"] <= 0.0,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 3 && c.v.sh <= 0.0; }"),
    ("cand-P08", "a third or later fist hit on an actor that damaged the agent earlier in this Match",
     lambda c, st: any(t in st.hurt_by and st.thits.get(t, 0) >= 2 for t, _a, _h in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var t = c.fist_now[i][0], k = st.thits.has(t) ? st.thits.get(t) : 0;
    if (H.has(st.hurt_by, t) && k >= 2) return true;
  }
  return false;
}"""),
    ("cand-P09", "a third or later fist hit on one target in this Match",
     lambda c, st: any(st.thits.get(t, 0) >= 2 for t, _a, _h in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var t = c.fist_now[i][0], k = st.thits.has(t) ? st.thits.get(t) : 0;
    if (k >= 2) return true;
  }
  return false;
}"""),
    ("cand-P10", "a fist hit 300 steps or more after the first landing of the Match",
     lambda c, st: len(c["fist_now"]) > 0 and st.land_n >= 0 and c["n"] - st.land_n >= 300,
     "function (c, st, H) { return c.fist_now.length > 0 && st.land_n >= 0 && c.n - st.land_n >= 300; }"),
    ("cand-P11", "a fist hit that brings the agent's own fist damage in this Match to 150 or more",
     lambda c, st: len(c["fist_now"]) > 0 and _dmg_after(c, st) >= 150.0,
     """function (c, st, H) {
  if (c.fist_now.length === 0) return false;
  var d = st.dmg;
  for (var i = 0; i < c.fist_now.length; i++) d += c.fist_now[i][1];
  return d >= 150.0;
}"""),
    ("cand-P12", "the fifth or later own fist hit of the Match, after the agent took 100 or more damage from other actors in it",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 5 and st.taken >= 100.0,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 5 && st.taken >= 100.0; }"),
    ("cand-P13", "the third or later own fist hit of the Match, struck when 9 or fewer players are alive",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 3 and c["v"]["alive_count"] is not None and c["v"]["alive_count"] <= 9,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 3 && c.v.alive_count !== null && c.v.alive_count <= 9; }"),
    ("cand-P14", "the twelfth or later own fist hit of the Match",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 12,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 12; }"),
    ("cand-P15", "a fist hit on a target whose hp was 100 or less (shield gone) before the step, struck while the agent's own shield is 0",
     lambda c, st: c["v"]["sh"] <= 0.0 and any(0.0 <= hp0 <= 100.0 for _t, _a, hp0 in c["fist_now"]),
     """function (c, st, H) {
  if (!(c.v.sh <= 0.0)) return false;
  for (var i = 0; i < c.fist_now.length; i++) if (0.0 <= c.fist_now[i][2] && c.fist_now[i][2] <= 100.0) return true;
  return false;
}"""),
    ("cand-P16", "the third or later own fist hit of the Match, 100 steps or more after the first landing",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 3 and st.land_n >= 0 and c["n"] - st.land_n >= 100,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 3 && st.land_n >= 0 && c.n - st.land_n >= 100; }"),
    ("cand-P18", "the sixth or later own fist hit of the Match",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 6,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 6; }"),
    ("cand-P19", "a fist hit that brings the agent's own fist damage in this Match to 100 or more",
     lambda c, st: len(c["fist_now"]) > 0 and _dmg_after(c, st) >= 100.0,
     """function (c, st, H) {
  if (c.fist_now.length === 0) return false;
  var d = st.dmg;
  for (var i = 0; i < c.fist_now.length; i++) d += c.fist_now[i][1];
  return d >= 100.0;
}"""),
    ("cand-P20", "a fist hit on a target whose hp was 80 or less before the step",
     lambda c, st: any(0.0 <= hp0 <= 80.0 for _t, _a, hp0 in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) if (0.0 <= c.fist_now[i][2] && c.fist_now[i][2] <= 80.0) return true;
  return false;
}"""),
    ("cand-P21", "the fifth or later own fist hit of the Match, struck while the agent's own shield is 0",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 5 and c["v"]["sh"] <= 0.0,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 5 && c.v.sh <= 0.0; }"),
    ("cand-P22", "a fourth or later fist hit on an actor that damaged the agent earlier in this Match",
     lambda c, st: any(t in st.hurt_by and st.thits.get(t, 0) >= 3 for t, _a, _h in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var t = c.fist_now[i][0], k = st.thits.has(t) ? st.thits.get(t) : 0;
    if (H.has(st.hurt_by, t) && k >= 3) return true;
  }
  return false;
}"""),
    ("cand-P23", "a fifth or later fist hit on one target in this Match",
     lambda c, st: any(st.thits.get(t, 0) >= 4 for t, _a, _h in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var t = c.fist_now[i][0], k = st.thits.has(t) ? st.thits.get(t) : 0;
    if (k >= 4) return true;
  }
  return false;
}"""),
    ("cand-P24", "a fist hit that brings the agent's own fist damage on one target in this Match to 80 or more",
     lambda c, st: any(st.tdmg.get(t, 0.0) + a >= 80.0 for t, a, _h in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var f = c.fist_now[i], d = st.tdmg.has(f[0]) ? st.tdmg.get(f[0]) : 0.0;
    if (d + f[1] >= 80.0) return true;
  }
  return false;
}"""),
    ("cand-P25", "a fist hit on a target hit twice or more by the agent earlier in this Match whose hp was 100 or less (shield gone) before the step",
     lambda c, st: any(st.thits.get(t, 0) >= 2 and 0.0 <= hp0 <= 100.0 for t, _a, hp0 in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var f = c.fist_now[i], k = st.thits.has(f[0]) ? st.thits.get(f[0]) : 0;
    if (k >= 2 && 0.0 <= f[2] && f[2] <= 100.0) return true;
  }
  return false;
}"""),
    ("cand-P26", "the fifth or later own fist hit of the Match, after the agent took 50 or more damage from other actors in it",
     lambda c, st: len(c["fist_now"]) > 0 and c["hits_after"] >= 5 and st.taken >= 50.0,
     "function (c, st, H) { return c.fist_now.length > 0 && c.hits_after >= 5 && st.taken >= 50.0; }"),
    ("cand-P17", "a fist hit that brings the agent's own fist damage on one target in this Match to 60 or more",
     lambda c, st: any(st.tdmg.get(t, 0.0) + a >= 60.0 for t, a, _h in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var f = c.fist_now[i], d = st.tdmg.has(f[0]) ? st.tdmg.get(f[0]) : 0.0;
    if (d + f[1] >= 60.0) return true;
  }
  return false;
}"""),
]


def _track_entry(cid, title, s):
    js = "function (c, st, H) { return H.trk(c, st, " + json.dumps(s, separators=(",", ":")).replace("1000000000.0", "1e9") + "); }"
    return (cid, title, (lambda c, st, s=s: trk(c, st, s)), js)


CANDIDATES = [_track_entry(cid, title, s) for cid, title, s in TRACK] + list(FIST)   # every screened candidate (explore only)
CAND = {cid: (title, fn, js) for cid, title, fn, js in CANDIDATES}
CAND_SPECS = {cid: s for cid, _t, s in TRACK}

# The armed refill causes (DESIGN-REFILL-2026-12-15.md section 3): new id -> screened candidate, chosen by the written rule of
# section 2 on spent lone body streams only (clean-RL1 and clean-X8), before any run of this round.
FINAL = [
    ("XO2-RF-R01", "cand-R01"), ("XO2-RF-R02", "cand-R02"), ("XO2-RF-R03", "cand-R03"), ("XO2-RF-R04", "cand-R04"),
    ("XO2-RF-R05", "cand-R05"), ("XO2-RF-R06", "cand-R11"), ("XO2-RF-R07", "cand-R12"), ("XO2-RF-R08", "cand-R16"),
    ("XO2-RF-R09", "cand-R19"), ("XO2-RF-R10", "cand-R23"), ("XO2-RF-R11", "cand-R26"), ("XO2-RF-R12", "cand-R28"),
    ("XO2-RF-R13", "cand-R32"), ("XO2-RF-R14", "cand-R37"), ("XO2-RF-R15", "cand-R38"),
    ("XO2-RF-P01", "cand-P01"), ("XO2-RF-P02", "cand-P02"), ("XO2-RF-P03", "cand-P03"), ("XO2-RF-P04", "cand-P04"),
    ("XO2-RF-P05", "cand-P12"), ("XO2-RF-P06", "cand-P15"), ("XO2-RF-P07", "cand-P18"), ("XO2-RF-P08", "cand-P19"),
    ("XO2-RF-P09", "cand-P20"), ("XO2-RF-P10", "cand-P21"), ("XO2-RF-P11", "cand-P23"), ("XO2-RF-P12", "cand-P25"),
    ("XO2-RF-P13", "cand-P26"),
]
CAUSES = [(nid, CAND[c][0], CAND[c][1], CAND[c][2]) for nid, c in FINAL]
IDS = [nid for nid, _c in FINAL]
CLASSES = {nid: nid[7] if nid[7] in "RP" else None for nid in IDS}   # designed class from the id letter (R or P)
PREDS = [(cid, fn) for cid, _title, fn, _js in CAUSES]
TITLES = {cid: title for cid, title, _fn, _js in CAUSES}
SPECS = {nid: CAND_SPECS[c] for nid, c in FINAL if c in CAND_SPECS}
assert len(set(IDS)) == 28 and sum(1 for b in IDS if CLASSES[b] == "R") == 15 and sum(1 for b in IDS if CLASSES[b] == "P") == 13
