"""The rules 3 evaluator (``ufa/coach/acceptance_rules_v3.json``), printed beside rules 1.

The pinned evaluator ``ufa.coach.acceptance.evaluate`` is called unchanged for both readings.
It reads only ``op`` and ``value`` of the coverage row and ``test`` and ``on`` of the joint row,
so run on a rules file it gives the twice random reading of that file. This module adds the
second way to pass of rules 3 on top of that reading:

* coverage row (``coverage_ratio_vs_random.pass_rule``): PASS when the 2x ratio passes, or when
  the walkable alternative is applicable and the coach's walkable share is at least 0.60;
* the coverage part of the joint row (``coach_gt_random.coverage_component_alternative``):
  satisfied by the coverage sign test, or by the same walkable share at least 0.60.

The alternative is applicable for a game and round only when a denominator was frozen before the
round's first episode in that game and its match check passed. In Rounds 0 and 1 no denominator
is pinned, so every game is N/A and the rules 3 verdict must equal the rules 1 verdict.
``assert_equal_without_denominator`` checks that and raises on any difference.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping

HERE = Path(__file__).resolve().parent
RULES1 = HERE.parent / "acceptance_rules.json"
RULES3 = HERE.parent / "acceptance_rules_v3.json"
NO_DENOMINATOR = "no walkable denominator was pinned for this round"


class EvaluatorDefect(AssertionError):
    """Rules 3 and rules 1 disagree where they must agree. A defect of the evaluator."""


def file_sha(p: Path) -> str:
    """sha256 of the content with CRLF turned to LF (the repository checks files out either way)."""
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load(p: Path) -> dict[str, Any]:
    return json.loads(p.read_text(encoding="utf-8"))


def with_groups(rules: Mapping[str, Any], groups: list[int]) -> dict[str, Any]:
    """A copy held in memory whose seed groups are the game's groups (section 17.8 item 1)."""
    r = copy.deepcopy(dict(rules))
    r["design"]["seed_groups"] = list(groups)
    return r


# ------------------------------------------------------------------ the walkable share
def walkable_fraction(positions: Iterable[Iterable[float]], cells: set[tuple[int, int]],
                      units_per_m: float, cell_m: float = 4.0) -> float | None:
    """Per episode fraction of the walkable set the body stood in while alive (rules 3
    ``per_episode_fraction``). ``positions`` are the alive positions of one episode, on the meter's
    own grid (floor of x and y over 4 m in adapter units). A cell outside the set adds nothing."""
    if not cells:
        return None
    c = cell_m * (units_per_m if units_per_m and units_per_m > 0 else 1.0)
    seen = {(math.floor(p[0] / c), math.floor(p[1] / c)) for p in positions}
    return len(seen & cells) / len(cells)


def walkable_row(fractions: Mapping[int, list[float | None]]) -> float | None:
    """Mean over the episodes of a group, then mean over the groups (rules 3 ``row_statistic``)."""
    per_group = []
    for g, fs in fractions.items():
        v = [x for x in fs if x is not None]
        if v:
            per_group.append(sum(v) / len(v))
    return sum(per_group) / len(per_group) if per_group else None


# ------------------------------------------------------------------ the evaluator
def evaluate_rules3(eps: list[dict[str, Any]], rules3: Mapping[str, Any], groups: list[int], *,
                    denominator: Mapping[str, Any] | None = None,
                    walkable: Mapping[str, Mapping[int, list[float | None]]] | None = None,
                    complete: bool | None = None, base_eval=None) -> dict[str, Any]:
    """The rules 3 reading of one game in one round.

    ``denominator`` is None ("none" in the plan) or {"applicable": bool, "reason": str, ...}.
    ``walkable`` holds per body the per group lists of per episode walkable fractions, computed
    once from the stored streams against the frozen cell set. ``complete`` is the driver's own
    18 episodes per body check, which overrides the group check of the pinned evaluator."""
    if base_eval is None:
        from .. import acceptance as A
        base_eval = A.evaluate
    rr = with_groups(rules3, groups)
    ev = base_eval(eps, rr)
    ev = copy.deepcopy(ev)
    th = rules3["thresholds"]
    alt = th["coverage_ratio_vs_random"]["ceiling_alternative"]
    bar = float(alt["value"])
    applicable = bool(denominator and denominator.get("applicable"))
    reason = None if applicable else ((denominator or {}).get("reason") or NO_DENOMINATOR)
    coach_share = walkable_row((walkable or {}).get("coach", {})) if applicable else None
    random_share = walkable_row((walkable or {}).get("random", {})) if applicable else None
    walk_pass = applicable and coach_share is not None and coach_share >= bar

    rows = ev["rows"]
    cov = rows["coverage_ratio_vs_random"]
    ratio_status = cov["status"]
    cov["ratio_reading"] = {"ratio": cov.get("ratio"), "status": ratio_status, "bar": ">= 2.0 x random"}
    cov["walkable_reading"] = ({"coach_share": coach_share, "random_share_for_information": random_share,
                                "bar": f">= {bar}", "status": "PASS" if walk_pass else "FAIL",
                                "denominator": {k: v for k, v in (denominator or {}).items() if k != "cells"}}
                               if applicable else {"status": "N/A", "reason": reason})
    cov["threshold"] = ">= 2.0 x random, or walkable share >= 0.60 when applicable"
    if ratio_status == "PASS" or walk_pass:
        cov["status"] = "PASS"
    elif ratio_status == "UNDETERMINED" and not applicable:
        cov["status"] = "UNDETERMINED"
    else:
        cov["status"] = "FAIL"
    cov["passed_by"] = ("both" if ratio_status == "PASS" and walk_pass else "ratio" if ratio_status == "PASS"
                        else "walkable share only" if walk_pass else "neither")

    joint = rows["coach_gt_random"]
    tests = joint["tests"]
    sign_cov = tests.get("coverage", {}).get("status") == "PASS"
    others = all(t["status"] == "PASS" for k, t in tests.items() if k != "coverage")
    component = sign_cov or walk_pass
    joint["status_sign_test_alone"] = "PASS" if (others and sign_cov) else "FAIL"
    joint["coverage_component"] = {
        "satisfied": component,
        "how": ("both" if sign_cov and walk_pass else "sign test" if sign_cov
                else "walkable share" if walk_pass else "neither"),
        "walkable": "N/A, " + reason if not applicable else f"coach share {coach_share}"}
    joint["status"] = "PASS" if (others and component) else "FAIL"

    failing = [k for k, v in rows.items() if v["status"] != "PASS"]
    is_complete = ev["complete"] if complete is None else (bool(complete) and ev["complete"])
    ev["complete"] = is_complete
    ev["failing_rows"] = failing
    ev["verdict"] = (("ACCEPTED" if not failing else "NOT ACCEPTED, failing rows disclosed")
                     if is_complete else "INCOMPLETE")
    ev["accepted_only_by_walkable_share"] = bool(
        is_complete and not failing and (cov["passed_by"] == "walkable share only"
                                         or joint["coverage_component"]["how"] == "walkable share"))
    ev["rules_id"] = rules3.get("rules_id")
    ev["rules_sha256"] = file_sha(RULES3)
    ev["amended_after_sighting"] = ("rules 3 differs from rules 1 in two places, both changed after the census "
                                    "numbers were seen (H43 and H44)")
    return ev


def evaluate_rules1(eps: list[dict[str, Any]], rules1: Mapping[str, Any], groups: list[int], *,
                    complete: bool | None = None, base_eval=None) -> dict[str, Any]:
    if base_eval is None:
        from .. import acceptance as A
        base_eval = A.evaluate
    ev = copy.deepcopy(base_eval(eps, with_groups(rules1, groups)))
    if complete is not None:
        ev["complete"] = bool(complete) and ev["complete"]
        if not ev["complete"]:
            ev["verdict"] = "INCOMPLETE"
    ev["rules_id"] = rules1.get("rules_id")
    return ev


def row_statuses(ev: Mapping[str, Any]) -> dict[str, str]:
    out = {k: v["status"] for k, v in ev["rows"].items()}
    for k, t in ev["rows"]["coach_gt_random"]["tests"].items():
        out[f"coach_gt_random.{k}"] = t["status"]
    return out


def assert_equal_without_denominator(ev1: Mapping[str, Any], ev3: Mapping[str, Any]) -> None:
    """Section 8.3 and 17.8 item 3. With no denominator the two readings must agree on the
    verdict and on every row status. A difference is a defect and stops the report."""
    s1, s3 = row_statuses(ev1), row_statuses(ev3)
    diff = {k: (s1.get(k), s3.get(k)) for k in set(s1) | set(s3) if s1.get(k) != s3.get(k)}
    if ev1["verdict"] != ev3["verdict"] or diff:
        raise EvaluatorDefect(f"rules 1 and rules 3 differ without a denominator: verdict "
                              f"{ev1['verdict']!r} against {ev3['verdict']!r}, rows {diff}")


def evaluate_both(eps: list[dict[str, Any]], groups: list[int], *, complete: bool | None,
                  denominators: str | Mapping[str, Any] = "none",
                  walkable: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Both readings of one game. ``denominators`` "none" means Rounds 0 and 1: the equality is
    asserted. Anything else is a per game denominator record."""
    r1, r3 = load(RULES1), load(RULES3)
    ev1 = evaluate_rules1(eps, r1, groups, complete=complete)
    den = None if denominators == "none" else denominators
    ev3 = evaluate_rules3(eps, r3, groups, denominator=den, walkable=walkable, complete=complete)
    if den is None:
        assert_equal_without_denominator(ev1, ev3)
    return {"rules1": ev1, "rules3": ev3, "rules1_sha256": file_sha(RULES1), "rules3_sha256": file_sha(RULES3),
            "equal_asserted": den is None}
