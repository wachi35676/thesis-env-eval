"""XO2 cause predicates (more-bugs round 2026-12-08, DESIGN DRAFT 5, ids renamed after the blind label audit so no id contradicts its label: XO2-RP03 -> XO2-P16, XO2-RP04 -> XO2-P17, XO2-RP05 -> XO2-P18, XO2-RP06 -> XO2-P19, XO2-RP10 -> XO2-P20, XO2-RP12 -> XO2-P21, XO2-P06 -> XO2-A01, XO2-P12 -> XO2-A02): one entry per candidate, the Python predicate and
its JS text side by side. Context keys and history fields are documented in xo2_eval.py and are named identically in
the JS core (xo2_core.js). JS helpers in scope as H: sq, hdist2, facing, actor, within, has, notGun, WALK, CROUCH,
STEP_S, COS20. Since draft 5 the id prefix carries the audited label (R, P, RP, A)."""
from __future__ import annotations

try:
    from .xo2_eval import COS20, CROUCH, NOT_GUNS, STEP_S, WALK, actor, facing, hdist2, sq, within
except ImportError:
    from xo2_eval import COS20, CROUCH, NOT_GUNS, STEP_S, WALK, actor, facing, hdist2, sq, within


def _r02(c, st):
    p, p2 = c["p"], c["p2"]
    if p is None or p2 is None:
        return False
    for t, _d in c["fist_now"]:
        a1, a0 = actor(p, t), actor(p2, t)
        if a1 is not None and a0 is not None and hdist2(a0["pos"], a1["pos"]) >= sq(WALK * STEP_S):
            return True
    return False


def _r03(c, st):
    for t, _d in c["fist_now"]:
        k = 1
        for r in st.fist:
            if r[1] == t and c["n"] - r[0] < 8:
                k += 1
        if k >= 3:
            return True
    return False


def _r10(c, st):
    for r in st.taken:
        if 1 <= c["n"] - r[0] <= 3 and not r[2]:
            a = actor(c["v"], r[1])
            if a is not None and a["alive"] and facing(c["v"], a["pos"], COS20):
                return True
    return False


def _r14(c, st):
    p, p2 = c["p"], c["p2"]
    if p is None or p2 is None:
        return False
    for t, _d in c["fist_now"]:
        a1, a0 = actor(p, t), actor(p2, t)
        if a1 is not None and a0 is not None and abs(a1["pos"][2] - a0["pos"][2]) >= 0.3:
            return True
    return False


def _r16(c, st):
    for t, _d in c["fist_now"]:
        a1, a0 = actor(c["p"], t), actor(c["p2"], t)
        if (a1 is not None and a1["los"] is False) or (a0 is not None and a0["los"] is False):
            return True
    return False


def _rp13(c, st):
    p, p2 = c["p"], c["p2"]
    if not c["had_pick"] or p is None or p2 is None:
        return False
    for g in c["gunhit_now"]:
        a1, a0 = actor(p, g[0]), actor(p2, g[0])
        if a1 is not None and a0 is not None and hdist2(a0["pos"], a1["pos"]) >= sq(WALK * STEP_S):
            return True
    return False


def _rp08(c, st):
    if not c["had_pick"]:
        return False
    for g in c["gunhit_now"]:
        t = g[0]
        if any(r[1] == t and 1 <= c["n"] - r[0] <= 2 for r in st.gunhit) or \
                sum(1 for h in c["gunhit_now"] if h[0] == t) >= 2:
            return True
    return False


CAUSES = [
    # ---------------------------------------------------------------- fists and view
    ("XO2-R01", "fist hit while moving at walk speed or faster",
     lambda c, st: len(c["fist_now"]) > 0 and c["sp2"] >= sq(WALK),
     "function (c, st, H) { return c.fist_now.length > 0 && c.sp2 >= H.sq(H.WALK); }"),
    ("XO2-R02", "fist hit on a target that moved at walk speed over the step before", _r02,
     """function (c, st, H) {
  if (c.p === null || c.p2 === null) return false;
  for (var i = 0; i < c.fist_now.length; i++) {
    var a1 = H.actor(c.p, c.fist_now[i][0]), a0 = H.actor(c.p2, c.fist_now[i][0]);
    if (a1 !== null && a0 !== null && H.hdist2(a0.pos, a1.pos) >= H.sq(H.WALK * H.STEP_S)) return true;
  }
  return false;
}"""),
    ("XO2-R03", "three fist hits on one target within 8 steps", _r03,
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var t = c.fist_now[i][0], k = 1;
    for (var j = 0; j < st.fist.length; j++) if (st.fist[j][1] === t && c.n - st.fist[j][0] < 8) k += 1;
    if (k >= 3) return true;
  }
  return false;
}"""),
    ("XO2-R04", "fist hit on the actor that hurt the agent 1 or 2 steps before",
     lambda c, st: any(any(r[1] == t and 1 <= c["n"] - r[0] <= 2 for r in st.taken) for t, _d in c["fist_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++)
    for (var j = 0; j < st.taken.length; j++) {
      var r = st.taken[j];
      if (r[1] === c.fist_now[i][0] && 1 <= c.n - r[0] && c.n - r[0] <= 2) return true;
    }
  return false;
}"""),
    ("XO2-R05", "fist kill", lambda c, st: c["fistkill_now"], "function (c, st, H) { return c.fistkill_now; }"),
    ("XO2-R06", "fist hit while airborne after the first landing",
     lambda c, st: len(c["fist_now"]) > 0 and c["p"] is not None and st.landed and not c["p"]["grounded"]
     and not c["v"]["grounded"],
     "function (c, st, H) { return c.fist_now.length > 0 && c.p !== null && st.landed && !c.p.grounded && !c.v.grounded; }"),
    ("XO2-R07", "fist hit while crouched",
     lambda c, st: len(c["fist_now"]) > 0 and c["p"] is not None and bool(c["p"]["crouched"]) and bool(c["v"]["crouched"]),
     "function (c, st, H) { return c.fist_now.length > 0 && c.p !== null && !!c.p.crouched && !!c.v.crouched; }"),
    ("XO2-R09", "fist hit at 2 m or more while moving at walk speed or faster",
     lambda c, st: any(d >= sq(2.0) for _t, d in c["fist_now"]) and c["sp2"] >= sq(WALK),
     """function (c, st, H) {
  var f = false;
  for (var i = 0; i < c.fist_now.length; i++) if (c.fist_now[i][1] >= H.sq(2.0)) f = true;
  return f && c.sp2 >= H.sq(H.WALK);
}"""),
    ("XO2-R10", "turn to face an attacker that was more than 60 deg off, within 3 steps", _r10,
     """function (c, st, H) {
  for (var j = 0; j < st.taken.length; j++) {
    var r = st.taken[j];
    if (1 <= c.n - r[0] && c.n - r[0] <= 3 && !r[2]) {
      var a = H.actor(c.v, r[1]);
      if (a !== null && a.alive && H.facing(c.v, a.pos, H.COS20)) return true;
    }
  }
  return false;
}"""),
    ("XO2-R11", "one opponent kept within 15 deg, 10 m and in sight for 8 steps",
     lambda c, st: any(q[1] >= 8 for q in c["trk_new"]) and bool(c["v"]["alive"]),
     """function (c, st, H) {
  var f = false;
  for (var i = 0; i < c.trk_new.length; i++) if (c.trk_new[i][1] >= 8) f = true;
  return f && !!c.v.alive;
}"""),
    ("XO2-R12", "fist hit within 2 steps after landing from a jump or fall",
     lambda c, st: len(c["fist_now"]) > 0 and 1 <= c["n"] - st.ground_n <= 2,
     "function (c, st, H) { return c.fist_now.length > 0 && 1 <= c.n - st.ground_n && c.n - st.ground_n <= 2; }"),
    ("XO2-R13", "fist head hit", lambda c, st: c["fisthead_now"], "function (c, st, H) { return c.fisthead_now; }"),
    ("XO2-R14", "fist hit on a target whose height changed by 0.3 m or more over the step before", _r14,
     """function (c, st, H) {
  if (c.p === null || c.p2 === null) return false;
  for (var i = 0; i < c.fist_now.length; i++) {
    var a1 = H.actor(c.p, c.fist_now[i][0]), a0 = H.actor(c.p2, c.fist_now[i][0]);
    if (a1 !== null && a0 !== null && Math.abs(a1.pos[2] - a0.pos[2]) >= 0.3) return true;
  }
  return false;
}"""),
    ("XO2-R15", "fist hit after turning 45 deg or more over the last two steps",
     lambda c, st: len(c["fist_now"]) > 0 and c["turn2"] >= 45.0,
     "function (c, st, H) { return c.fist_now.length > 0 && c.turn2 >= 45.0; }"),
    ("XO2-R16", "fist hit on a target that was out of sight one or two steps before", _r16,
     """function (c, st, H) {
  for (var i = 0; i < c.fist_now.length; i++) {
    var a1 = H.actor(c.p, c.fist_now[i][0]), a0 = H.actor(c.p2, c.fist_now[i][0]);
    if ((a1 !== null && a1.los === false) || (a0 !== null && a0.los === false)) return true;
  }
  return false;
}"""),
    # ---------------------------------------------------------------- items and guns, no aim needed
    ("XO2-P02", "tactical reload start after a gun shot",
     lambda c, st: c["rl_start"] and st.fired > 0 and c["p"]["mag"] is not None and c["p"]["mag"] > 0,
     "function (c, st, H) { return c.rl_start && st.fired > 0 && c.p.mag !== null && c.p.mag > 0; }"),
    ("XO2-P03", "empty reload start after firing the magazine dry",
     lambda c, st: c["rl_start"] and c["had_pick"] and c["p"]["mag"] == 0 and (st.fired > 0 or len(c["shots_now"]) > 0),
     "function (c, st, H) { return c.rl_start && c.had_pick && c.p.mag === 0 && (st.fired > 0 || c.shots_now.length > 0); }"),
    ("XO2-P04", "reload completed to a full magazine after a gun shot",
     lambda c, st: c["rl_full"] and st.fired > 0,
     "function (c, st, H) { return c.rl_full && st.fired > 0; }"),
    ("XO2-A01", "weapon pickup within 10 steps after opening a chest",
     lambda c, st: "weapon" in c["pick_now"] and within(c["n"], st.chest, 1, 10),
     "function (c, st, H) { return H.has(c.pick_now, 'weapon') && H.within(c.n, st.chest, 1, 10); }"),
    ("XO2-P07", "health rises within a Match (a completed medkit use)",
     lambda c, st: c["health_up"], "function (c, st, H) { return c.health_up; }"),
    ("XO2-P11", "shield rises within a Match (a completed shield cell use)",
     lambda c, st: c["shield_up"], "function (c, st, H) { return c.shield_up; }"),
    ("XO2-A02", "rare weapon pickup within 10 steps after opening an elite or vault chest",
     lambda c, st: c["rare_now"] and within(c["n"], st.elite, 1, 10),
     "function (c, st, H) { return c.rare_now && H.within(c.n, st.elite, 1, 10); }"),
    ("XO2-P14", "gun shot that leaves the held gun with an empty magazine and an empty reserve, after a reload",
     lambda c, st: len(c["shots_now"]) > 0 and c["gun_held"] and c["v"]["mag"] == 0 and c["v"]["reserve"] == 0 and st.rls > 0,
     "function (c, st, H) { return c.shots_now.length > 0 && c.gun_held && c.v.mag === 0 && c.v.reserve === 0 && st.rls > 0; }"),
    ("XO2-P15", "a third gun enters the slots",
     lambda c, st: c["p"] is not None and c["guns_n"] >= 3 and c["guns_p"] < 3,
     "function (c, st, H) { return c.p !== null && c.guns_n >= 3 && c.guns_p < 3; }"),
    ("XO2-P08", "reload in progress cancelled by a switch to another gun",
     lambda c, st: c["p"] is not None and bool(c["p"]["reloading"]) and c["switch_now"] and st.fired > 0,
     "function (c, st, H) { return c.p !== null && !!c.p.reloading && c.switch_now && st.fired > 0; }"),
    ("XO2-P09", "gun shot with a gun switched to in this Match",
     lambda c, st: len(c["shots_now"]) > 0 and c["v"]["weapon"] in st.switched,
     "function (c, st, H) { return c.shots_now.length > 0 && H.has(st.switched, c.v.weapon); }"),
    ("XO2-P10", "ammo pickup that raises the held gun's reserve",
     lambda c, st: c["p"] is not None and c["gun_held"] and c["p"]["weapon"] == c["v"]["weapon"]
     and not c["v"]["reloading"] and not c["p"]["reloading"] and c["v"]["reserve"] is not None
     and c["p"]["reserve"] is not None and c["v"]["reserve"] > c["p"]["reserve"] and "ammo" in c["pick_now"],
     """function (c, st, H) {
  return c.p !== null && c.gun_held && c.p.weapon === c.v.weapon && !c.v.reloading && !c.p.reloading
    && c.v.reserve !== null && c.p.reserve !== null && c.v.reserve > c.p.reserve && H.has(c.pick_now, 'ammo');
}"""),
    # ---------------------------------------------------------------- items and guns, then an aimed act
    ("XO2-RP01", "gun hit at 15 m or more",
     lambda c, st: c["had_pick"] and any(g[1] >= sq(15.0) for g in c["gunhit_now"]),
     """function (c, st, H) {
  var f = false;
  for (var i = 0; i < c.gunhit_now.length; i++) if (c.gunhit_now[i][1] >= H.sq(15.0)) f = true;
  return c.had_pick && f;
}"""),
    ("XO2-RP02", "gun head hit",
     lambda c, st: c["had_pick"] and any(g[2] for g in c["gunhit_now"]),
     """function (c, st, H) {
  var f = false;
  for (var i = 0; i < c.gunhit_now.length; i++) if (c.gunhit_now[i][2]) f = true;
  return c.had_pick && f;
}"""),
    ("XO2-P16", "gun kill", lambda c, st: c["had_pick"] and c["gunkill_now"],
     "function (c, st, H) { return c.had_pick && c.gunkill_now; }"),
    ("XO2-P17", "gun hit within 15 steps after a completed reload",
     lambda c, st: len(c["gunhit_now"]) > 0 and within(c["n"], st.rl_done, 1, 15),
     "function (c, st, H) { return c.gunhit_now.length > 0 && H.within(c.n, st.rl_done, 1, 15); }"),
    ("XO2-P18", "gun hit with a gun switched to in this Match",
     lambda c, st: any(g[3] == c["v"]["weapon"] and g[3] in st.switched for g in c["gunhit_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.gunhit_now.length; i++)
    if (c.gunhit_now[i][3] === c.v.weapon && H.has(st.switched, c.gunhit_now[i][3])) return true;
  return false;
}"""),
    ("XO2-P19", "gun hit within 40 steps after a pickup that followed a chest open",
     lambda c, st: len(c["gunhit_now"]) > 0 and within(c["n"], st.chest_pick, 1, 40),
     "function (c, st, H) { return c.gunhit_now.length > 0 && H.within(c.n, st.chest_pick, 1, 40); }"),
    ("XO2-RP07", "gun hit while moving faster than a crouch walk",
     lambda c, st: c["had_pick"] and len(c["gunhit_now"]) > 0 and c["sp2"] >= sq(CROUCH),
     "function (c, st, H) { return c.had_pick && c.gunhit_now.length > 0 && c.sp2 >= H.sq(H.CROUCH); }"),
    ("XO2-RP08", "two gun hits on one target within 3 steps", _rp08,
     """function (c, st, H) {
  if (!c.had_pick) return false;
  for (var i = 0; i < c.gunhit_now.length; i++) {
    var t = c.gunhit_now[i][0], k = 0, j;
    for (j = 0; j < st.gunhit.length; j++) { var r = st.gunhit[j]; if (r[1] === t && 1 <= c.n - r[0] && c.n - r[0] <= 2) return true; }
    for (j = 0; j < c.gunhit_now.length; j++) if (c.gunhit_now[j][0] === t) k += 1;
    if (k >= 2) return true;
  }
  return false;
}"""),
    ("XO2-P20", "gun hit within 60 steps after a rare pickup from an elite or vault chest",
     lambda c, st: len(c["gunhit_now"]) > 0 and within(c["n"], st.rare_pick, 1, 60),
     "function (c, st, H) { return c.gunhit_now.length > 0 && H.within(c.n, st.rare_pick, 1, 60); }"),
    ("XO2-RP11", "gun hit while airborne after the first landing",
     lambda c, st: c["had_pick"] and len(c["gunhit_now"]) > 0 and c["p"] is not None and st.landed
     and not c["p"]["grounded"] and not c["v"]["grounded"],
     "function (c, st, H) { return c.had_pick && c.gunhit_now.length > 0 && c.p !== null && st.landed && !c.p.grounded && !c.v.grounded; }"),
    ("XO2-P21", "gun hit within 30 steps after a completed heal",
     lambda c, st: c["had_pick"] and len(c["gunhit_now"]) > 0 and within(c["n"], st.heal_done, 1, 30),
     "function (c, st, H) { return c.had_pick && c.gunhit_now.length > 0 && H.within(c.n, st.heal_done, 1, 30); }"),
    ("XO2-RP13", "gun hit on a target that moved at walk speed over the step before", _rp13,
     """function (c, st, H) {
  if (!c.had_pick || c.p === null || c.p2 === null) return false;
  for (var i = 0; i < c.gunhit_now.length; i++) {
    var a1 = H.actor(c.p, c.gunhit_now[i][0]), a0 = H.actor(c.p2, c.gunhit_now[i][0]);
    if (a1 !== null && a0 !== null && H.hdist2(a0.pos, a1.pos) >= H.sq(H.WALK * H.STEP_S)) return true;
  }
  return false;
}"""),
    ("XO2-RP15", "gun hit while crouched",
     lambda c, st: c["had_pick"] and len(c["gunhit_now"]) > 0 and c["p"] is not None and bool(c["p"]["crouched"])
     and bool(c["v"]["crouched"]),
     "function (c, st, H) { return c.had_pick && c.gunhit_now.length > 0 && c.p !== null && !!c.p.crouched && !!c.v.crouched; }"),
    ("XO2-RP16", "gun hit at 5 m or less",
     lambda c, st: c["had_pick"] and any(0.0 <= g[1] <= sq(5.0) for g in c["gunhit_now"]),
     """function (c, st, H) {
  var f = false;
  for (var i = 0; i < c.gunhit_now.length; i++) if (0.0 <= c.gunhit_now[i][1] && c.gunhit_now[i][1] <= H.sq(5.0)) f = true;
  return c.had_pick && f;
}"""),
    ("XO2-RP17", "gun hit after turning 45 deg or more over the last two steps",
     lambda c, st: c["had_pick"] and len(c["gunhit_now"]) > 0 and c["turn2"] >= 45.0,
     "function (c, st, H) { return c.had_pick && c.gunhit_now.length > 0 && c.turn2 >= 45.0; }"),
    ("XO2-RP09", "gun hit on the actor that hurt the agent 1 to 3 steps before",
     lambda c, st: c["had_pick"] and any(any(r[1] == g[0] and 1 <= c["n"] - r[0] <= 3 for r in st.taken)
                                          for g in c["gunhit_now"]),
     """function (c, st, H) {
  if (!c.had_pick) return false;
  for (var i = 0; i < c.gunhit_now.length; i++)
    for (var j = 0; j < st.taken.length; j++) {
      var r = st.taken[j];
      if (r[1] === c.gunhit_now[i][0] && 1 <= c.n - r[0] && c.n - r[0] <= 3) return true;
    }
  return false;
}"""),
    ("XO2-R17", "fist hit on a target that moved at walk speed over the step before, while own speed is walk speed or more",
     lambda c, st: c["sp2"] >= sq(WALK) and _r02(c, st),
     """function (c, st, H) {
  if (!(c.sp2 >= H.sq(H.WALK)) || c.p === null || c.p2 === null) return false;
  for (var i = 0; i < c.fist_now.length; i++) {
    var a1 = H.actor(c.p, c.fist_now[i][0]), a0 = H.actor(c.p2, c.fist_now[i][0]);
    if (a1 !== null && a0 !== null && H.hdist2(a0.pos, a1.pos) >= H.sq(H.WALK * H.STEP_S)) return true;
  }
  return false;
}"""),
    ("XO2-RP18", "gun hit with a gun switched to in this Match while moving faster than a crouch walk",
     lambda c, st: c["sp2"] >= sq(CROUCH) and any(g[3] == c["v"]["weapon"] and g[3] in st.switched for g in c["gunhit_now"]),
     """function (c, st, H) {
  if (!(c.sp2 >= H.sq(H.CROUCH))) return false;
  for (var i = 0; i < c.gunhit_now.length; i++)
    if (c.gunhit_now[i][3] === c.v.weapon && H.has(st.switched, c.gunhit_now[i][3])) return true;
  return false;
}"""),
    ("XO2-RP19", "gun hit with a gun switched to in this Match on a target that moved at walk speed over the step before",
     lambda c, st: _rp13(c, st) and any(g[3] == c["v"]["weapon"] and g[3] in st.switched for g in c["gunhit_now"]),
     """function (c, st, H) {
  var sw = false, i;
  for (i = 0; i < c.gunhit_now.length; i++) if (c.gunhit_now[i][3] === c.v.weapon && H.has(st.switched, c.gunhit_now[i][3])) sw = true;
  if (!sw || !c.had_pick || c.p === null || c.p2 === null) return false;
  for (i = 0; i < c.gunhit_now.length; i++) {
    var a1 = H.actor(c.p, c.gunhit_now[i][0]), a0 = H.actor(c.p2, c.gunhit_now[i][0]);
    if (a1 !== null && a0 !== null && H.hdist2(a0.pos, a1.pos) >= H.sq(H.WALK * H.STEP_S)) return true;
  }
  return false;
}"""),
    ("XO2-RP21", "gun hit while moving faster than a crouch walk, after a reload completed to a full magazine in this Match",
     lambda c, st: len(st.rl_done) > 0 and len(c["gunhit_now"]) > 0 and c["sp2"] >= sq(CROUCH),
     "function (c, st, H) { return st.rl_done.length > 0 && c.gunhit_now.length > 0 && c.sp2 >= H.sq(H.CROUCH); }"),
    ("XO2-RP22", "gun hit on a target that moved at walk speed over the step before, after a reload completed to a full magazine in this Match",
     lambda c, st: len(st.rl_done) > 0 and _rp13(c, st),
     """function (c, st, H) {
  if (st.rl_done.length === 0 || !c.had_pick || c.p === null || c.p2 === null) return false;
  for (var i = 0; i < c.gunhit_now.length; i++) {
    var a1 = H.actor(c.p, c.gunhit_now[i][0]), a0 = H.actor(c.p2, c.gunhit_now[i][0]);
    if (a1 !== null && a0 !== null && H.hdist2(a0.pos, a1.pos) >= H.sq(H.WALK * H.STEP_S)) return true;
  }
  return false;
}"""),
    ("XO2-RP23", "gun hit on the actor that hurt the agent 1 to 3 steps before, after a reload completed to a full magazine in this Match",
     lambda c, st: len(st.rl_done) > 0 and any(any(r[1] == g[0] and 1 <= c["n"] - r[0] <= 3 for r in st.taken) for g in c["gunhit_now"]),
     """function (c, st, H) {
  if (st.rl_done.length === 0) return false;
  for (var i = 0; i < c.gunhit_now.length; i++)
    for (var j = 0; j < st.taken.length; j++) {
      var r = st.taken[j];
      if (r[1] === c.gunhit_now[i][0] && 1 <= c.n - r[0] && c.n - r[0] <= 3) return true;
    }
  return false;
}"""),
    ("XO2-RP20", "gun hit with a gun switched to in this Match on the actor that hurt the agent 1 to 3 steps before",
     lambda c, st: any(g[3] == c["v"]["weapon"] and g[3] in st.switched
                       and any(r[1] == g[0] and 1 <= c["n"] - r[0] <= 3 for r in st.taken) for g in c["gunhit_now"]),
     """function (c, st, H) {
  for (var i = 0; i < c.gunhit_now.length; i++) {
    var g = c.gunhit_now[i];
    if (g[3] !== c.v.weapon || !H.has(st.switched, g[3])) continue;
    for (var j = 0; j < st.taken.length; j++) {
      var r = st.taken[j];
      if (r[1] === g[0] && 1 <= c.n - r[0] && c.n - r[0] <= 3) return true;
    }
  }
  return false;
}"""),
]

PREDS = [(cid, fn) for cid, _title, fn, _js in CAUSES]

# Prefix predicates for the chain gates of the causes whose last step is an aimed act (Python only, no patch): the
# chain gate passes where the full predicate passes after the prefix passed at an earlier or the same step, and every
# full predicate already requires its prefix earlier in the same Match, so the chain steps equal the full predicate's.
HELPERS = {
    "XO2-PRE-WPICK": lambda c, st: "weapon" in c["pick_now"],
    "XO2-PRE-SWITCH": lambda c, st: c["switch_now"],
    "XO2-PRE-RLFULL": lambda c, st: c["rl_full"],
}
