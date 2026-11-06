"""Red Eclipse custom gate and oracles for the injection pilot (API.md section 6, custom causes).

* ``RE_PICKUP`` gate: the agent takes a map weapon item (an own ``pickup`` event naming an
  item id). The P prefix of the three RP chains and the gate of RE-PKR-02.
* ``RE_PICKUP_GRANT`` oracle: the shipped client selects the taken weapon at once
  (game.h ``clientstate::useitem`` calls ``weapswitch(attr)``), so after an own pickup of an
  item of kind k the agent's ``self.weapon`` must read k within ``event_lag_steps``
  (default 0) unless it died in that window.
* ``RE_FILTER`` and ``RE_DIR`` wrap a shared oracle and keep only some of its firings
  (by ``check``, by ``detail.weapon``, or by the sign of a kill credit error), so that two
  causes of one archetype in this game are told apart by their symptoms. They add no
  detection of their own.

Authoritative state only, game time only, the trigger body from the game's own events.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.oracles import evaluate_oracle, tol
from ufa.bugs.stream import num


def _item_kind(s, t: int, item_id: Any) -> str | None:
    for u in (t - 1, t):
        rows = s.extra(u, "items") if 0 <= u < len(s) else None
        if isinstance(rows, list):
            for r in rows:
                if isinstance(r, dict) and r.get("id") == item_id:
                    return str(r.get("kind"))
    return None


def _own_item_pickups(s) -> list[tuple[int, Any]]:
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "pickup", source=AGENT):
            iid = e.get("target")
            if iid is None and isinstance(e.get("detail"), dict):
                iid = e["detail"].get("ent")
            if iid is not None:
                out.append((t, iid))
    return out


def gate_pickup(s, P, cfg: dict) -> list[int]:
    return sorted({t for t, _ in _own_item_pickups(s)})


def oracle_pickup_grant(s, P, cfg: dict) -> list[Firing]:
    lag = int(tol(P, cfg, "event_lag_steps", 0))
    out = []
    for t, iid in _own_item_pickups(s):
        kind = _item_kind(s, t, iid)
        if kind is None:
            continue
        ok, cut = False, False
        for u in range(t, min(len(s), t + lag + 1)):
            if not s.alive(u) or s.events(u, ("death", "respawn"), target=AGENT):
                cut = True
                break
            if str(s.me(u).get("weapon")) == kind:
                ok = True
                break
        if not ok and not cut:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="pickup_not_granted",
                              detail={"item": iid, "kind": kind, "weapon": s.me(t).get("weapon"),
                                      "event_lag_steps": lag}))
    return out


def oracle_filter(s, P, cfg: dict) -> list[Firing]:
    fs = evaluate_oracle(cfg["of"], s, P)
    checks = cfg.get("checks")
    weapons = cfg.get("weapons")
    out = []
    for f in fs:
        if checks is not None and f.check not in checks:
            continue
        if weapons is not None and str(f.detail.get("weapon")) not in {str(w) for w in weapons}:
            continue
        out.append(f)
    return out


def oracle_dir(s, P, cfg: dict) -> list[Firing]:
    """Kill credit firings by sign: ``under`` keeps a counter that moved less than the
    rule, ``over`` one that moved more."""
    want = cfg["dir"]
    out = []
    for f in evaluate_oracle(cfg["of"], s, P):
        exp = num(f.detail.get("expected"))
        seen = [num(v) for v in (f.detail.get("after") or []) if num(v) is not None]
        if exp is None or not seen:
            continue
        if want == "under" and all(v < exp for v in seen):
            out.append(f)
        elif want == "over" and any(v > exp for v in seen):
            out.append(f)
    return out


register_gate("RE_PICKUP", gate_pickup, replace=True)
register_oracle("RE_PICKUP_GRANT", oracle_pickup_grant, replace=True)
register_oracle("RE_FILTER", oracle_filter, replace=True)
register_oracle("RE_DIR", oracle_dir, replace=True)


class RifleCoach:
    """Selftest body for the SABOTAGE leg only (never an evaluation run): the generic coach,
    except that while alive and not holding the rifle it presses next_weapon every other
    step. The coach itself rarely carries the rifle, so without this the rifle oracles
    would have no shots to judge on the sabotage build."""

    name = "rifle_coach"

    def __init__(self, caps=None, **kw):
        from ufa.coach.coach import GenericCoach
        self.inner = GenericCoach(caps=caps, **kw)
        self.t = 0

    def reset(self, seed=None):
        self.t = 0
        self.inner.reset(seed)

    def __call__(self, obs):
        a = self.inner(obs)
        self.t += 1
        me = obs.get("self") or {}
        if me.get("alive") and me.get("weapon") != "rifle" and self.t % 2 == 0:
            a = a.replace(next_weapon=1)
        return a
