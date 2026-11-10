"""World of Padman per-game gates and oracles, rollout of 2026-11-08 (ufa/bugs/API.md 6).

World of Padman 1.7.0 runs the ioquake3 game module, the same family as OpenArena, so each
check below is a copy of the OpenArena pilot check of the same name (ufa/adapters/
openarena/bugs/custom.py, gates_2026_11_07.py, gates_2026_11_07b.py) with only the game's
own constants changed. Copied rather than imported, so a later OpenArena change cannot move
a World of Padman number. Same rules as the shared code: authoritative observation only,
game time only, never the armed list, and the trigger body named from the game's own data.

  WOP_KILLS_WINDOW  gate   R-a (ruling D3). Two agent kills whose observation steps lie at
                           most CARNAGE_REWARD_TIME 3000 ms (g_local.h line 42) plus one
                           control step of 133 ms apart, so 3.133 s. Any weapon.
  WOP_PICKUP_N      gate   RP prefix (rulings D3, E2). At least ``min_count`` agent pickups
                           of a listed kind in one life.
  WOP_EXCELLENT     oracle RP-a (ruling E2). At an agent kill whose previous agent kill was
                           in the same life, the excellent count (extra.awards.excellent,
                           PERS_EXCELLENT_COUNT) must rise by one when the kills are at most
                           3.000 - 0.133 s apart and must not rise when they are more than
                           3.000 + 0.133 s apart. Between, the steps cannot decide.
  WOP_LAT           oracle the shared LAT oracle (armor_absorb) on every damage step except
                           those whose means of death the shipped game applies with
                           DAMAGE_NO_ARMOR (``no_armor_mods``, MOD_WATER, g_active.c line 129)
  WOP_HAZ           oracle the shared HAZ oracle, losses only, minus the shipped overheal
                           count down (health above the maximum falls by 1 each second,
                           g_active.c ClientTimerActions line 438). Gains are not checked,
                           because the shipped health stations (g_stations.c) and the revival
                           powerup heal with no pickup event, and the injected symptom is a
                           loss.
  WOP_SPAWN_YAW     oracle at a respawn the view must face the spawn point's angle, up to
                           the rotation commanded on that step plus ``yaw_tol``

Standard library only.
"""
from __future__ import annotations

import math
from typing import Any, Mapping

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.gates import _kind
from ufa.bugs.oracles import ORACLES, tol
from ufa.bugs.stream import Stream, num
from ufa.contract import TURN_DEG, wrap_deg

CARNAGE_REWARD_TIME_S = 3.000     # g_local.h line 42, CARNAGE_REWARD_TIME 3000 (ms)
STEP_S = 0.133                    # one control step, 7 frames of 19 ms (ADAPTER.md 4)
R_A_WINDOW_S = round(CARNAGE_REWARD_TIME_S + STEP_S, 3)   # 3.133


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


# ================================================================== gates

def agent_kill_times(s: Stream) -> list[int]:
    """One entry per kill event by the agent, at its step."""
    return [t for t in range(1, len(s)) for _ in s.events(t, "kill", source=AGENT)]


def gate_kills_window(s: Stream, P, cfg: dict) -> list[int]:
    win = float(cfg.get("window_s", R_A_WINDOW_S))
    ks = agent_kill_times(s)
    out = []
    for i in range(1, len(ks)):
        if s.time(ks[i]) - s.time(ks[i - 1]) <= win + 1e-9:
            out.append(ks[i])
    return sorted(set(out))


def gate_pickup_n(s: Stream, P, cfg: dict) -> list[int]:
    kinds = {str(k) for k in cfg["kinds"]}
    k = int(cfg.get("min_count", 3))
    count: dict[int, int] = {}
    out = []
    for t in range(1, len(s)):
        n = sum(1 for e in s.events(t, "pickup", source=AGENT) if str(_kind(e)) in kinds)
        if not n:
            continue
        life = s.life_id(t)
        if life is None:
            continue
        count[life] = count.get(life, 0) + n
        if count[life] >= k:
            out.append(t)
    return out


register_gate("WOP_KILLS_WINDOW", gate_kills_window)
register_gate("WOP_PICKUP_N", gate_pickup_n)


# ================================================================== WOP_EXCELLENT

def _excellent(s: Stream, t: int) -> float | None:
    a = s.extra(t, "awards")
    return num(a.get("excellent")) if isinstance(a, Mapping) else None


def oracle_excellent(s: Stream, P, cfg: dict) -> list[Firing]:
    lo = CARNAGE_REWARD_TIME_S - STEP_S
    hi = CARNAGE_REWARD_TIME_S + STEP_S
    out = []
    prev = None
    for t in range(1, len(s)):
        n = len(s.events(t, "kill", source=AGENT))
        if not n:
            continue
        life = s.life_id(t) if s.life_id(t) is not None else s.life_id(t - 1)
        c0, c1 = _excellent(s, t - 1), _excellent(s, t)
        if n == 1 and prev is not None and life is not None and prev[1] == life \
                and c0 is not None and c1 is not None:
            gap = s.time(t) - s.time(prev[0])
            if gap <= lo + 1e-9 and c1 - c0 != 1:
                out.append(_f(s, t, AGENT, "excellent_missing", gap_s=round(gap, 3), before=c0, after=c1))
            elif gap > hi + 1e-9 and c1 - c0 != 0:
                out.append(_f(s, t, AGENT, "excellent_extra", gap_s=round(gap, 3), before=c0, after=c1))
        prev = (t, life)
    return out


# ================================================================== WOP_LAT

def oracle_lat(s: Stream, P, cfg: dict) -> list[Firing]:
    skip = {int(m) for m in P.need("no_armor_mods")}
    out = []
    for f in ORACLES["LAT"](s, P, cfg):
        mods = {e.get("detail", {}).get("mod") for e in s.events(f.step, "damage_taken", target=AGENT)}
        if any(isinstance(m, int) and m in skip for m in mods):
            continue
        out.append(f)
    return out


# ================================================================== WOP_HAZ

def oracle_haz(s: Stream, P, cfg: dict) -> list[Firing]:
    per = float(P.need("overheal.per_s"))
    out = []
    for f in ORACLES["HAZ"](s, P, cfg):
        if f.check != "unexplained_loss":
            continue
        m0 = s.me(f.step - 1)
        h0, cap = num(m0.get("hp")), num(m0.get("hp_max"))
        drop = (f.detail.get("hp_before") or 0) - (f.detail.get("hp_after") or 0)
        if h0 is not None and cap is not None and h0 > cap and \
                drop <= per * math.ceil(s.time(f.step) - s.time(f.step - 1)) + 1e-9:
            continue
        out.append(f)
    return out


# ================================================================== WOP_SPAWN_YAW

def _commanded_dyaw(s: Stream, t: int) -> float:
    a = s.action(t)
    look = a.get("look")
    if isinstance(look, (list, tuple)) and look:
        return abs(float(look[0]))
    return abs(float(TURN_DEG[int(a.get("turn", 0) or 0)]))


def oracle_spawn_yaw(s: Stream, P, cfg: dict) -> list[Firing]:
    pts = P.need("spawn.points")
    rad = float(P.need("spawn.match_radius"))
    yt = tol(P, cfg, "yaw_tol", 0.0)
    out = []
    for t in s.respawn_steps():
        me = s.pos(t)
        if me is None:
            continue
        best, bd = None, None
        for p in pts:
            d = math.hypot(me[0] - float(p["pos"][0]), me[1] - float(p["pos"][1]))
            if d <= rad and (bd is None or d < bd):
                best, bd = p, d
        if best is None:
            continue
        yaw = num(s.me(t).get("yaw_deg"))
        if yaw is None:
            continue
        err = abs(wrap_deg(yaw - float(best["yaw"])))
        allow = _commanded_dyaw(s, t) + yt
        if err > allow + 1e-6:
            out.append(_f(s, t, AGENT, "spawn_yaw", yaw=yaw, spawn_yaw=float(best["yaw"]), error=round(err, 3),
                          allowed=round(allow, 3), spawn_point=best["pos"], yaw_tol=yt))
    return out


register_oracle("WOP_EXCELLENT", oracle_excellent)
register_oracle("WOP_LAT", oracle_lat)
register_oracle("WOP_HAZ", oracle_haz)
register_oracle("WOP_SPAWN_YAW", oracle_spawn_yaw)


class Rusher:
    """Sabotage-leg policy only (never a confirmation body), as OpenArena's: run forward,
    hold fire and let the aim macro turn toward and fire on any perceivable enemy."""

    name = "rusher"

    def __init__(self, caps=None) -> None:
        self.t = 0

    def reset(self, seed: int) -> None:
        self.t = 0

    def __call__(self, obs):
        from ufa.contract import Action
        self.t += 1
        turn = 0
        if not any(a.get("alive") and a.get("los") for a in obs.get("actors") or []) and self.t % 40 < 4:
            turn = 3
        return Action(move=1, turn=turn, fire=1, aim=1)
