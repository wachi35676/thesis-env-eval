"""Nazi Zombies: Portable, bug phase of 2026-12-03 (worker bugs-nazi_zombies_portable).

New gates and oracles over the CANONICAL stream only (the stream a CORE episode of the clean build
carries). Nothing here reads the NZPI instrument, so every gate and oracle can be evaluated on the
CORE step 3 streams. The November set (custom.py) is not used: its gates read NZPI lines, which the
CORE clean build does not emit (nzpi is on the CORE refusal list).

State read: self.pos, self.ammo_mag, self.weapon, self.alive, extra.points, extra.kills, actors[].hp,
actors[].pos, the agent's own action, and the events pickup and objective.

A damage landing at step t is a zombie that was alive with hp > 0 at t-1 and has hp lower at t (or is gone
at t) while the agent was alive at t-1 and t and fired at t (fire action held, or the magazine fell).
Solo play has one player, so the agent is the only body that can damage a zombie, and the oracles
credit the agent ("self"). A zombie that is gone at t counts as a kill.

Every number below is a fixed constant written before the first evaluation, see GATES-AND-ORACLES-2026-12-03.md.

  NZB_DMG     gate    a damage landing with filters (kill_only, min_dist, max_dist, min_hspeed, max_hspeed,
                      crouched, min_count, window_s, same_life)
  NZB_BUY     gate    a weapon pickup that is not an ammunition pickup (a wall weapon bought)
  NZB_SPEND   gate    a points spend of at least min_amount
  NZB_SCORE   oracle  a damage landing with the agent's points not rising by the game's own award
  NZB_AMMO    oracle  a damage landing with no round debited from the magazine
"""
from __future__ import annotations

import math
from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.stream import Stream

# Game rule constants, source file and line in params.json
HIT_AWARD_MIN = 10        # damage.qc DMG_SCORE_STDDAMAGE, awarded on every non lethal hit (x2 under Double Points)
KILL_AWARD_MIN = 30       # damage.qc DMG_SCORE_LOWERTORSO 50, at sv_difficulty 3 floor(50/10*0.75)*10 = 30


def _hspeed(s: Stream, t: int) -> float | None:
    """Horizontal displacement speed of the agent over step t, units per game second."""
    if t <= 0:
        return None
    p0, p1 = s.pos(t - 1), s.pos(t)
    dt = s.time(t) - s.time(t - 1)
    if p0 is None or p1 is None or dt <= 0:
        return None
    return math.hypot(p1[0] - p0[0], p1[1] - p0[1]) / dt


def _fired(s: Stream, t: int) -> bool:
    if s.action(t).get("fire"):
        return True
    m0, m1 = s.me(t - 1).get("ammo_mag"), s.me(t).get("ammo_mag")
    return isinstance(m0, int) and isinstance(m1, int) and m1 < m0


def _landings(s: Stream) -> list[dict[str, Any]]:
    """Every damage landing of the episode, one dict per zombie damaged at a step (cached on the stream)."""
    cached = getattr(s, "_nzb_landings", None)
    if cached is not None:
        return cached
    out: list[dict[str, Any]] = []
    for t in range(1, len(s)):
        if not (s.alive(t - 1) and s.alive(t)):
            continue
        if s.events(t, ("level_change", "death", "respawn")):
            continue
        if not _fired(s, t):
            continue
        prev = {a["id"]: a for a in (s.obs(t - 1).get("actors") or [])}
        now = {a["id"]: a for a in (s.obs(t).get("actors") or [])}
        me0 = s.pos(t - 1)
        for zid, a in prev.items():
            if not a.get("alive", True) or not (a.get("hp") or 0) > 0:
                continue
            b = now.get(zid)
            hp1 = 0.0 if b is None else float(b.get("hp") or 0.0)
            if b is not None and not b.get("alive", True):
                hp1 = min(hp1, 0.0)
            if hp1 < float(a["hp"]):
                d = None if me0 is None or not a.get("pos") else math.dist(me0, a["pos"])
                out.append({"t": t, "zid": zid, "drop": float(a["hp"]) - hp1, "dist": d, "killed": hp1 <= 0.0,
                            "hspeed": _hspeed(s, t), "crouched": bool(s.me(t).get("crouched"))})
    s._nzb_landings = out
    return out


def _match(L: dict[str, Any], cfg: dict) -> bool:
    if cfg.get("kill_only") is True and not L["killed"]:
        return False
    if cfg.get("kill_only") is False and L["killed"]:
        return False
    if cfg.get("min_dist") is not None and (L["dist"] is None or L["dist"] < float(cfg["min_dist"])):
        return False
    if cfg.get("max_dist") is not None and (L["dist"] is None or L["dist"] > float(cfg["max_dist"])):
        return False
    if cfg.get("min_hspeed") is not None and (L["hspeed"] is None or L["hspeed"] < float(cfg["min_hspeed"])):
        return False
    if cfg.get("max_hspeed") is not None and (L["hspeed"] is None or L["hspeed"] > float(cfg["max_hspeed"])):
        return False
    if cfg.get("crouched") is not None and L["crouched"] != bool(cfg["crouched"]):
        return False
    return True


def gate_dmg(s: Stream, P, cfg: dict) -> list[int]:
    steps = [L["t"] for L in _landings(s) if _match(L, cfg)]
    k = int(cfg.get("min_count", 1))
    win = cfg.get("window_s")
    same_life = bool(cfg.get("same_life", False))
    out = []
    for n, t in enumerate(steps):
        lo = n - k + 1
        if lo < 0:
            continue
        t0 = steps[lo]
        if win is not None and s.time(t) - s.time(t0) > float(win):
            continue
        if same_life and (s.life_id(t0) is None or s.life_id(t0) != s.life_id(t)):
            continue
        out.append(t)
    return out


def gate_buy(s: Stream, P, cfg: dict) -> list[int]:
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "pickup", target=AGENT):
            d = e.get("detail") or {}
            if d.get("weapon") and not d.get("ammo"):
                out.append(t)
    return out


def gate_spend(s: Stream, P, cfg: dict) -> list[int]:
    lo = float(cfg.get("min_amount", 1))
    out = []
    for t in range(1, len(s)):
        for e in s.events(t, "objective", source=AGENT):
            if (e.get("detail") or {}).get("spent_points") and float(e.get("amount") or 0) >= lo:
                out.append(t)
    return out


def _pts(s: Stream, t: int) -> float | None:
    v = (s.obs(t).get("extra") or {}).get("points")
    return float(v) if isinstance(v, (int, float)) else None


def oracle_score(s: Stream, P, cfg: dict) -> list:
    """A landing that matches the cfg window whose step shows the agent's points not rising by the game's award."""
    out = []
    for L in _landings(s):
        if not _match(L, cfg):
            continue
        t = L["t"]
        p0, p1 = _pts(s, t - 1), _pts(s, t)
        if p0 is None or p1 is None:
            continue
        need = KILL_AWARD_MIN if L["killed"] else HIT_AWARD_MIN
        if p1 - p0 < need and not s.events(t, "objective"):
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="score_not_awarded",
                              detail={"killed": L["killed"], "points_delta": p1 - p0, "need": need,
                                      "dist": L["dist"], "hspeed": L["hspeed"], "zid": L["zid"]}))
    return out


def oracle_ammo(s: Stream, P, cfg: dict) -> list:
    """A landing that matches the cfg window with the magazine not lower than before and the weapon unchanged."""
    out = []
    seen = set()
    for L in _landings(s):
        if not _match(L, cfg) or L["t"] in seen:
            continue
        t = L["t"]
        a, b = s.me(t - 1), s.me(t)
        if a.get("weapon") != b.get("weapon") or not isinstance(a.get("ammo_mag"), int) or not isinstance(b.get("ammo_mag"), int):
            continue
        if b["ammo_mag"] >= a["ammo_mag"] and a["ammo_mag"] > 0:
            seen.add(t)
            out.append(Firing(step=t, time=s.time(t), body=AGENT, check="round_not_debited",
                              detail={"mag_before": a["ammo_mag"], "mag_after": b["ammo_mag"], "weapon": a.get("weapon"),
                                      "hspeed": L["hspeed"], "dist": L["dist"]}))
    return out


for _n, _f in (("NZB_DMG", gate_dmg), ("NZB_BUY", gate_buy), ("NZB_SPEND", gate_spend)):
    register_gate(_n, _f, replace=True)
for _n, _f in (("NZB_SCORE", oracle_score), ("NZB_AMMO", oracle_ammo)):
    register_oracle(_n, _f, replace=True)
