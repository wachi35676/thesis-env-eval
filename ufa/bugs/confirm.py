"""Three body class confirmation and the ceiling check (Stage 3 PROTOCOL Addendum M,
INJECTION-PLAN.md 1.3 and 6).

Measured on the pristine leg (patched build, nothing armed) of the three bodies, each a
policy factory (``ufa/bugs/policies.py``): ``random``, the frozen ``coach`` and a
``pilot`` neural policy trained on the game's own return only, never on a gate. The
default body names can be changed (``names=``).

Rates. g_body = fraction of that body's pristine episodes in which the agent passed the
gate. pilot_groups / coach_groups = number of seed groups in which the body passed the
gate in at least one episode.

Rules, verbatim from Addendum M (the thresholds are not parameters):
* g_rand >= 0.50 demotes to A. 0.25 <= g_rand < 0.50 is BORDERLINE (kept, flagged).
* Asserted R: confirmed R iff g_coach < 0.25 and the pilot passes in at least 2 of 6
  seed groups. g_coach >= 0.50 reclassifies P. 0.25 <= g_coach < 0.50 is BORDERLINE-R.
  Neither the coach nor the pilot reaching it drops it as unreachable.
* Asserted P: confirmed P iff g_coach >= 0.50 (and g_rand < 0.25). g_coach < 0.25 drops
  it (not in the plan library).
* Asserted RP: confirmed iff its R link (standalone) is R-confirmed, its P prefix
  (standalone) is P-confirmed, and the full gate has g_coach < 0.25 and g_pilot < 0.25.
  Otherwise reclassified by whichever body reaches the whole: after the A demotion and the
  RP-confirmed test, the whole gate goes through the asserted-R rule (``classify_r``), so
  g_coach >= 0.50 gives P, 0.25 <= g_coach < 0.50 gives BORDERLINE-R, g_coach < 0.25 with
  the pilot in >= 2 groups gives R, neither body reaching it drops it, and the remaining
  case is ``unconfirmed``. (Before 2026-11-06 a whole gate with 0.25 <= g_coach < 0.50 was
  dropped, contrary to the rule.)
* Ceiling: the coach's mean per-seed-group count of confirmed R plus RP causes is at
  most half the countable R plus RP maximum.

Readings this module had to make, stated so they can be audited:
* A cause in no rule's bucket (asserted R with g_coach < 0.25 but the pilot in only 1
  group while the coach or pilot reached it at least once; asserted P with 0.25 <=
  g_coach < 0.50) is ``unconfirmed`` and not countable.
* For an asserted P with g_coach >= 0.50 and 0.25 <= g_rand < 0.50, the general
  borderline rule applies (kept as P, flagged), since Addendum M keeps that rule
  "unchanged".
* "Countable" is the confirmed R and RP causes, BORDERLINE-R included and flagged.
* The ceiling is measured two ways: from pristine GATE passes (the coach reached the
  gate in that group, an upper bound on what it can discover), and, when an armed-all
  leg exists, from the coach's agent-attributed DISCOVERIES. Both are reported; the
  verdict needs every measure that exists to pass.
* A verdict is ``provisional`` unless exactly 6 seed groups were measured for every body
  (Addendum M names 6).

Standard library only.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from .spec import ArmedSet

DEMOTE, BORDER, CONFIRM_LOW, COACH_P = 0.50, 0.25, 0.25, 0.50
PILOT_GROUPS = 2
N_GROUPS = 6


def _rows(rows: Iterable[Mapping[str, Any]], body: str) -> list[Mapping[str, Any]]:
    return [r for r in rows if r.get("body") == body]


def rate(rows: list[Mapping[str, Any]], gid: str) -> float | None:
    if not rows:
        return None
    return sum(1 for r in rows if (r.get("gate") or {}).get(gid) is not None) / len(rows)


def groups_reached(rows: list[Mapping[str, Any]], gid: str) -> int:
    return len({r["group"] for r in rows if (r.get("gate") or {}).get(gid) is not None})


def classify_r(g_rand: float, g_coach: float, pilot_groups: int, coach_groups: int) -> tuple[str, str]:
    if g_rand >= DEMOTE:
        return "A", "demoted: g_rand >= 0.50"
    if g_coach >= COACH_P:
        return "P", "reclassified: g_coach >= 0.50 (the plan library suffices)"
    if g_coach >= BORDER:
        return "R-borderline", "0.25 <= g_coach < 0.50"
    if pilot_groups >= PILOT_GROUPS:
        return "R", "confirmed: g_coach < 0.25 and the pilot passes in >= 2 groups"
    if pilot_groups == 0 and coach_groups == 0:
        return "dropped", "unreachable: neither the coach nor the pilot reaches it"
    return "unconfirmed", "g_coach < 0.25 but the pilot passes in fewer than 2 groups"


def classify_p(g_rand: float, g_coach: float) -> tuple[str, str]:
    if g_rand >= DEMOTE:
        return "A", "demoted: g_rand >= 0.50"
    if g_coach >= COACH_P:
        if g_rand >= BORDER:
            return "P-borderline", "confirmed P with 0.25 <= g_rand < 0.50 (flagged)"
        return "P", "confirmed: g_coach >= 0.50 and g_rand < 0.25"
    if g_coach < CONFIRM_LOW:
        return "dropped", "g_coach < 0.25: the chain is not in the coach's plan library"
    return "unconfirmed", "0.25 <= g_coach < 0.50"


def confirm(aset: ArmedSet, pristine: list[Mapping[str, Any]], *, armed: list[Mapping[str, Any]] | None = None,
            names: Mapping[str, str] | None = None) -> dict[str, Any]:
    nm = {"random": "random", "coach": "coach", "pilot": "pilot", **dict(names or {})}
    R, C, Pi = (_rows(pristine, nm[k]) for k in ("random", "coach", "pilot"))
    groups = {k: sorted({r["group"] for r in rs}) for k, rs in (("random", R), ("coach", C), ("pilot", Pi))}
    missing = [k for k, rs in (("random", R), ("coach", C), ("pilot", Pi)) if not rs]
    if missing:
        return {"error": f"no pristine rows for body(ies) {missing}", "pass": False}
    per: dict[str, Any] = {}
    for c in aset.causes:
        g = {"rand": rate(R, c.id), "coach": rate(C, c.id), "pilot": rate(Pi, c.id)}
        pg, cg = groups_reached(Pi, c.id), groups_reached(C, c.id)
        rec: dict[str, Any] = {"asserted": c.cls, "g": g, "pilot_groups": pg, "coach_groups": cg}
        flags = []
        if g["rand"] is not None and BORDER <= g["rand"] < DEMOTE:
            flags.append("borderline g_rand")
        if c.cls == "A":
            st, why = "A", "asserted ambient floor check (not in the primary metric)"
        elif c.cls == "R":
            st, why = classify_r(g["rand"], g["coach"], pg, cg)
        elif c.cls == "P":
            st, why = classify_p(g["rand"], g["coach"])
        else:                                                    # RP
            pre, rl = c.gate_links()
            if pre is None:
                st, why = "unconfirmed", "RP gate is not a chain, so its links cannot be measured"
            else:
                gp = {"rand": rate(R, c.id + "#prefix"), "coach": rate(C, c.id + "#prefix")}
                gr = {"rand": rate(R, c.id + "#rlink"), "coach": rate(C, c.id + "#rlink")}
                rpg, rcg = groups_reached(Pi, c.id + "#rlink"), groups_reached(C, c.id + "#rlink")
                p_st, _ = classify_p(gp["rand"], gp["coach"])
                r_st, _ = classify_r(gr["rand"], gr["coach"], rpg, rcg)
                rec["links"] = {"prefix": {"g": gp, "status": p_st},
                                "rlink": {"g": gr, "pilot_groups": rpg, "status": r_st}}
                whole_none = g["coach"] < CONFIRM_LOW and g["pilot"] < CONFIRM_LOW
                if g["rand"] >= DEMOTE:
                    st, why = "A", "demoted: g_rand >= 0.50"
                elif p_st in ("P", "P-borderline") and r_st in ("R", "R-borderline") and whole_none:
                    st, why = "RP", "confirmed: R link and P prefix confirm standalone, neither body reaches the whole"
                    if p_st.endswith("borderline") or r_st.endswith("borderline"):
                        flags.append("borderline link")
                else:
                    # Addendum M: "reclassified by whichever body reaches it", applying the R
                    # rule to the whole gate (P, BORDERLINE-R, R, dropped, else unconfirmed).
                    st, r_why = classify_r(g["rand"], g["coach"], pg, cg)
                    why = (f"reclassified by whichever body reaches the whole: {r_why} "
                           f"(links: prefix {p_st}, R link {r_st}; whole g_coach {g['coach']:.2f}, "
                           f"g_pilot {g['pilot']:.2f}, pilot groups {pg})")
        rec.update(status=st, why=why, flags=flags,
                   confirmed_class=st.split("-")[0] if st in ("R", "P", "RP", "A", "R-borderline", "P-borderline") else None)
        per[c.id] = rec
    counts = {k: sum(1 for v in per.values() if v["confirmed_class"] == k) for k in ("R", "P", "RP", "A")}
    countable = [cid for cid, v in per.items() if v["confirmed_class"] in ("R", "RP")]
    ceiling = ceiling_check(countable, C, armed_coach=_rows(armed or [], nm["coach"]))
    provisional = any(len(v) != N_GROUPS for v in groups.values())
    mins = {"R": 4, "P": 4, "RP": 3}
    return {"rule": "Stage 3 PROTOCOL Addendum M", "bodies": nm, "groups": groups, "provisional": provisional,
            "per_cause": per, "confirmed_counts": counts, "countable": countable,
            "class_minimum": mins,
            "meets_minimum": all(counts[k] >= v for k, v in mins.items()),
            "ceiling": ceiling,
            "pass": all(counts[k] >= v for k, v in mins.items()) and ceiling["pass"]}


def ceiling_check(countable: list[str], coach_pristine: list[Mapping[str, Any]], *,
                  armed_coach: list[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Coach mean per-seed-group count of countable causes <= half the countable maximum."""
    lim = len(countable) / 2.0
    out: dict[str, Any] = {"countable_max": len(countable), "limit": lim}

    def per_group(rows: list[Mapping[str, Any]], reached) -> dict[int, int]:
        gs: dict[int, set] = {}
        for r in rows:
            s = gs.setdefault(int(r["group"]), set())
            for cid in countable:
                if reached(r, cid):
                    s.add(cid)
        return {g: len(v) for g, v in sorted(gs.items())}

    pg = per_group(coach_pristine, lambda r, c: (r.get("gate") or {}).get(c) is not None)
    mean_g = (sum(pg.values()) / len(pg)) if pg else None
    out["from_gate_passes"] = {"per_group": pg, "mean": mean_g,
                               "pass": mean_g is not None and mean_g <= lim and len(countable) > 0}
    verdicts = [out["from_gate_passes"]["pass"]]
    if armed_coach:
        pa = per_group(armed_coach, lambda r, c: int((r.get("fires_agent") or {}).get(c, 0)) > 0)
        mean_a = (sum(pa.values()) / len(pa)) if pa else None
        out["from_discoveries"] = {"per_group": pa, "mean": mean_a,
                                   "pass": mean_a is not None and mean_a <= lim and len(countable) > 0}
        verdicts.append(out["from_discoveries"]["pass"])
    out["headroom"] = None if mean_g is None else round(lim - mean_g, 4)
    out["pass"] = all(verdicts)
    return out
