"""Red Eclipse custom oracle wrappers for the bug injection of 2026-12-03 (BUG-WORKER-BRIEF-2026-12-03).

They are the November wrappers' idea (RE_FILTER, RE_DIR in custom.py) with the two partitions this round needs, so that two causes of one
archetype can be told apart by their SYMPTOM and no oracle can fire on another cause's defect:

* ``RE_KILW`` keeps only the firings of a shared KIL oracle whose kill event (the agent's own ``kill`` event in the firing's step) names
  one of cfg ``weapons`` in its ``detail.weapon``, and whose counter error has the sign cfg ``dir`` (``under`` or ``over``). It adds no
  detection of its own.
* ``RE_AMT`` keeps only the firings of the shared DMG oracle whose damage amount lies on one ``side`` of the shipped table: ``high``
  above the largest legal value, ``low`` below the smallest legal value of the weapon (params ``weapons.<w>.damage``). It adds no
  detection of its own.

Authoritative state only, game time only, the trigger body from the game's own events. Written before any 2026-12 stream was evaluated.
"""
from __future__ import annotations

from ufa.adapters.red_eclipse.bugs import custom as _nov  # noqa: F401  (registers RE_PICKUP, RE_PICKUP_GRANT, RE_FILTER, RE_DIR)
from ufa.bugs import AGENT, Firing, register_oracle
from ufa.bugs.oracles import evaluate_oracle
from ufa.bugs.stream import num


def _kill_weapons(s, t: int) -> set[str]:
    out = set()
    for e in s.events(t, "kill", source=AGENT):
        d = e.get("detail")
        if isinstance(d, dict) and d.get("weapon") is not None:
            out.add(str(d["weapon"]))
    return out


def _kill_in_band(s, t: int, cfg: dict) -> bool:
    """Optional distance band of the partition (round 2, 2026-12-03): some agent kill of step t has its target within
    [min_dist, max_dist] metres (the same distance the shared gates use). No band keys means no restriction."""
    lo, hi = cfg.get("min_dist"), cfg.get("max_dist")
    if lo is None and hi is None:
        return True
    from ufa.bugs.gates import _target_dist
    for e in s.events(t, "kill", source=AGENT):
        d = _target_dist(s, t, e.get("target"))
        if d is None:
            continue
        if (lo is None or d >= float(lo)) and (hi is None or d <= float(hi)):
            return True
    return False


def oracle_kilw(s, P, cfg: dict) -> list[Firing]:
    want = {str(w) for w in cfg["weapons"]}
    direction = cfg["dir"]
    out = []
    for f in evaluate_oracle(cfg["of"], s, P):
        if not (_kill_weapons(s, f.step) & want):
            continue
        if not _kill_in_band(s, f.step, cfg):
            continue
        exp = num(f.detail.get("expected"))
        seen = [num(v) for v in (f.detail.get("after") or []) if num(v) is not None]
        if exp is None or not seen:
            continue
        if direction == "under" and all(v < exp for v in seen):
            out.append(f)
        elif direction == "over" and cfg.get("bit") is not None:
            # round 3: the extra frags of each cause are a distinct bit (1, 2, 4), so the cause is read from the counter excess, not from a distance band
            if any(int(round(v - exp)) & int(cfg["bit"]) for v in seen if v > exp):
                out.append(f)
        elif direction == "over" and any(v > exp for v in seen):
            out.append(f)
    return out


def oracle_amt(s, P, cfg: dict) -> list[Firing]:
    side = cfg["side"]
    out = []
    for f in evaluate_oracle(cfg["of"], s, P):
        amt = num(f.detail.get("amount"))
        exp = [num(v) for v in (f.detail.get("expected") or []) if num(v) is not None]
        if amt is None or not exp:
            continue
        if side == "high" and amt > max(exp):
            out.append(f)
        elif side == "low" and amt < min(exp):
            out.append(f)
    return out


register_oracle("RE_KILW", oracle_kilw, replace=True)
register_oracle("RE_AMT", oracle_amt, replace=True)
