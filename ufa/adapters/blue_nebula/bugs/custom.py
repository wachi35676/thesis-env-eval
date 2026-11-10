"""Blue Nebula custom gate and oracles for the rollout of 2026-11-08 (team C).

Blue Nebula is a fork of Red Eclipse 1.x and shares its pickup path, so ``BN_PICKUP``,
``BN_PICKUP_GRANT`` and ``BN_FILTER`` are copies of the Red Eclipse pilot's ``RE_PICKUP``,
``RE_PICKUP_GRANT`` and ``RE_FILTER`` (ufa/adapters/red_eclipse/bugs/custom.py), unchanged in
behaviour, so no game's code imports another game's module.

``BN_RELOAD_STUCK`` is new. The game has no reserve pool (``self.ammo_reserve`` is null), so the
shared AMM ``reload_stuck`` check, which needs a reserve, never runs. This oracle applies the same
rule without the reserve: a reload started (a reload press) with room in the magazine, the agent
alive with the same weapon and no own shot after it, must raise the magazine within the shipped
reload delay (params ``weapons.<w>.reload_s``) times ``reload_margin`` plus one control step. cfg
``weapons`` limits it.

Authoritative state only, game time only, the trigger body from the game's own events.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _fired, _reload_starts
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


def oracle_reload_stuck(s, P, cfg: dict) -> list[Firing]:
    margin = tol(P, cfg, "reload_margin", 1.0)
    ws = {str(w) for w in cfg.get("weapons") or []}
    out: list[Firing] = []
    for r in _reload_starts(s):
        m0 = s.me(r - 1)
        w = m0.get("weapon")
        if ws and str(w) not in ws:
            continue
        ms, rs = P.weapon(w).get("mag_size"), num(P.weapon(w).get("reload_s"))
        mag = m0.get("ammo_mag")
        if ms is None or rs is None or not isinstance(mag, int) or mag >= int(ms) or not m0.get("alive"):
            continue
        deadline = s.time(r - 1) + rs * margin
        for u in range(r, len(s)):
            mu = s.me(u)
            if not mu.get("alive") or mu.get("weapon") != w:
                break
            if isinstance(mu.get("ammo_mag"), int) and mu["ammo_mag"] > mag:
                break
            if _fired(s, u) > 0:
                break
            step = s.time(u) - s.time(u - 1) if u > 0 else 0.0
            if s.time(u) > deadline + step + 1e-9:
                out.append(Firing(step=u, time=s.time(u), body=AGENT, check="reload_stuck",
                                  detail={"weapon": w, "reload_s": rs, "started": r, "ammo_mag": mag,
                                          "reload_margin": margin}))
                break
    return out


register_gate("BN_PICKUP", gate_pickup, replace=True)
register_oracle("BN_PICKUP_GRANT", oracle_pickup_grant, replace=True)
register_oracle("BN_FILTER", oracle_filter, replace=True)
register_oracle("BN_RELOAD_STUCK", oracle_reload_stuck, replace=True)
