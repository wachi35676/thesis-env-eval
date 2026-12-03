"""Custom gates and oracles for the ChaosEsque Anthology bug set of 2026-12-03 (bug worker for chaosesque_anthology).

Everything here reads the authoritative stream only (self fields, actors, events, extra), never the armed list and never a wall clock.
Written and committed before the first armed run of any cause it serves and before any step 3 episode was read.

Kill conditions (tokens, all must hold, each judged on the agent's own state at BOTH the step start (t-1) and the step end (t)
unless said otherwise, so the gate is no looser than the QuakeC test of the patch, which reads one frame inside the step):
  air        extra.move_state.on_ground is false at t-1 and t (the engine's FL_ONGROUND bit, adapter contract 1.4)
  crouch     self.crouched at t-1 and t
  fast       horizontal speed of self.vel at t-1 and t at least cfg ``speed_min`` (game units per second)
  far        distance from self.pos (t-1) to the victim's position (t-1) at least cfg ``dist_min``
  prior      the agent made an earlier kill (a step strictly before t) in the same life
  noprior    the agent made no earlier kill in this life (killcount 0 in QuakeC)
  lowhp      self.hp at t-1 below cfg ``hp_max``
Gates
  CE_KILL    steps with an agent kill (event kill, source self) whose conditions ``conds`` all hold
  CE_SHOT    steps with an agent shot (event weapon_fired, source self) while alive
  CE_RELOAD_DONE  steps at which the agent's magazine rises while alive on both sides, no respawn in between
Oracles
  CE_KIL_CREDIT  an agent kill meeting ``conds`` after which the game's own frag counter (extra.score.self) has moved by exactly
                 (kills + ``extra``) at step t, where ``extra`` is the named injected value of the cause. Distinct causes name distinct
                 ``extra`` values so one cause's oracle cannot read another cause's symptom.
  CE_AMM_NODEC   the agent fires and its magazine (self.ammo_mag) does not fall in that step (alive on both sides, magazine above 0
                 before the shot, no reload completion or respawn in the step).
  CE_AMM_OVER    a reload completion after which the magazine is above the shipped capacity ``mag_size`` (params weapons.pistol.mag_size).
"""
from __future__ import annotations

import math
from typing import Any

from ufa.bugs.gates import register_gate
from ufa.bugs.oracles import Firing, register_oracle
from ufa.bugs.params import Params
from ufa.bugs.stream import AGENT, Stream, get_path, num


def _on_ground(s: Stream, t: int):
    ms = (s.obs(t).get("extra") or {}).get("move_state") or {}
    return ms.get("on_ground")


def _hspeed(s: Stream, t: int):
    v = s.me(t).get("vel")
    if not isinstance(v, (list, tuple)) or len(v) < 2 or v[0] is None or v[1] is None:
        return None
    return math.hypot(float(v[0]), float(v[1]))


def _kill_steps(s: Stream) -> list[tuple[int, int, Any]]:
    """(step, kills at that step, first victim id)."""
    out = []
    for t in range(1, len(s)):
        ev = s.events(t, "kill", source=AGENT)
        if ev:
            out.append((t, len(ev), ev[0].get("target")))
    return out


def _cond_ok(s: Stream, t: int, victim: Any, c: str, cfg: dict, prior_n: int) -> bool:
    m0, m1 = s.me(t - 1), s.me(t)
    if c == "air":
        return _on_ground(s, t - 1) is False and _on_ground(s, t) is False
    if c == "crouch":
        return bool(m0.get("crouched")) and bool(m1.get("crouched"))
    if c == "fast":
        a, b = _hspeed(s, t - 1), _hspeed(s, t)
        lim = float(cfg["speed_min"])
        return a is not None and b is not None and a >= lim and b >= lim
    if c == "far":
        a = s.actor(t - 1, victim)
        p = s.pos(t - 1)
        if a is None or p is None or not a.get("pos"):
            return False
        return math.dist(p, a["pos"]) >= float(cfg["dist_min"])
    if c == "prior":
        return prior_n >= 1
    if c == "noprior":
        return prior_n == 0
    if c == "lowhp":
        h = num(m0.get("hp"))
        return h is not None and h < float(cfg["hp_max"])
    raise ValueError(f"CE_KILL: unknown condition {c!r}")


def kill_pass_steps(s: Stream, cfg: dict) -> list[tuple[int, int]]:
    """(step, kills) for every agent kill step whose conditions hold. The same life only counts earlier kills (prior)."""
    conds = list(cfg.get("conds") or [])
    out = []
    life = None
    nprior = 0
    for t, n, victim in _kill_steps(s):
        lid = s.life_id(t - 1)
        if lid != life:
            life, nprior = lid, 0
        if s.alive(t - 1) and all(_cond_ok(s, t, victim, c, cfg, nprior) for c in conds):
            out.append((t, n))
        nprior += n
    return out


def gate_kill(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t, _ in kill_pass_steps(s, cfg)]


def gate_shot(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s)) if s.events(t, "weapon_fired", source=AGENT) and s.me(t - 1).get("alive")]


def _reload_done(s: Stream, t: int) -> bool:
    m0, m1 = s.me(t - 1), s.me(t)
    a, b = m0.get("ammo_mag"), m1.get("ammo_mag")
    if not (m0.get("alive") and m1.get("alive")) or a is None or b is None:
        return False
    if s.events(t, "respawn") or s.events(t, "death", target=AGENT):
        return False
    return b > a


def gate_reload_done(s: Stream, P: Params, cfg: dict) -> list[int]:
    return [t for t in range(1, len(s)) if _reload_done(s, t)]


register_gate("CE_KILL", gate_kill, replace=True)
register_gate("CE_SHOT", gate_shot, replace=True)
register_gate("CE_RELOAD_DONE", gate_reload_done, replace=True)


def oracle_kil_credit(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    path = str(cfg.get("counter") or "extra.score.self")
    per = float(cfg.get("per_kill") if cfg.get("per_kill") is not None else P.need("score.per_kill"))
    extra = float(cfg["extra"])
    out: list[Firing] = []
    for t, n in kill_pass_steps(s, cfg):
        if n != 1:
            continue                                        # one kill per step is judged, a double kill is not
        if s.events(t, "death", target=AGENT) or any(e.get("target") == AGENT for e in s.events(t, "kill")):
            continue
        c0 = num(get_path(s.obs(t - 1), path))
        c1 = num(get_path(s.obs(t), path))
        if c0 is None or c1 is None:
            continue
        if abs(c1 - (c0 + per + extra)) <= 1e-9:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="kill_credit_extra",
                              detail={"conds": list(cfg.get("conds") or []), "counter": path, "before": c0, "after": c1,
                                      "expected_shipped": c0 + per, "injected_extra": extra}))
    return out


def oracle_amm_nodec(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    out: list[Firing] = []
    for t in range(1, len(s)):
        if not s.events(t, "weapon_fired", source=AGENT):
            continue
        m0, m1 = s.me(t - 1), s.me(t)
        if not (m0.get("alive") and m1.get("alive")):
            continue
        a, b = m0.get("ammo_mag"), m1.get("ammo_mag")
        if a is None or b is None or a <= 0:
            continue
        if _reload_done(s, t) or s.events(t, "respawn") or s.events(t, "death", target=AGENT):
            continue
        if b >= a:
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="magazine_did_not_fall",
                              detail={"mag_before": a, "mag_after": b}))
    return out


def oracle_amm_over(s: Stream, P: Params, cfg: dict) -> list[Firing]:
    cap = float(P.need("weapons.pistol.mag_size"))
    out: list[Firing] = []
    for t in range(1, len(s)):
        b = s.me(t).get("ammo_mag")
        if b is not None and s.me(t).get("alive") and float(b) > cap + 1e-9 and _reload_done(s, t):
            out.append(Firing(step=t, time=round(s.time(t), 6), body=AGENT, check="over_capacity",
                              detail={"mag_after": b, "capacity": cap}))
    return out


register_oracle("CE_KIL_CREDIT", oracle_kil_credit, replace=True)
register_oracle("CE_AMM_NODEC", oracle_amm_nodec, replace=True)
register_oracle("CE_AMM_OVER", oracle_amm_over, replace=True)