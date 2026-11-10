"""Warsow per-game gate and oracle, rollout of 2026-11-08 (ufa/bugs/API.md 6).

Copied from ufa/adapters/world_of_padman/bugs/custom.py (WOP_KILLS_WINDOW, WOP_SPAWN_YAW) and
ufa/adapters/et_legacy/bugs/custom.py, with Warsow's own constants. Same rules as the shared
code: authoritative observation only, game time only, never the armed list.

  WSW_KILLS_WINDOW  gate   R-a (ruling D3). Two agent kills whose observation steps lie at most
                           MULTIKILL_INTERVAL 3000 ms (g_awards.cpp line 27) plus one control
                           step (at most 134 ms, ADAPTER.md cadence) apart, so 3.134 s.
  WSW_SPAWN_YAW     oracle at a respawn the view must face the spawn point's yaw that the shipped
                           ClientRespawn was about to set (hook record spawn.yaw), up to the
                           rotation commanded on that step plus ``yaw_tol``. Aim macro steps skipped.
  Runner            policy sabotage legs only: run forward and fire, aim macro off.

Standard library only.
"""
from __future__ import annotations

from typing import Any

from ufa.bugs import AGENT, Firing, register_gate, register_oracle
from ufa.bugs.oracles import tol
from ufa.bugs.stream import Stream, num
from ufa.contract import TURN_DEG, wrap_deg

MULTIKILL_INTERVAL_S = 3.000      # g_awards.cpp line 27, MULTIKILL_INTERVAL 3000 (ms)
STEP_S = 0.134                    # the longest control step, ADAPTER.md (133, 133, 134 ms)
R_A_WINDOW_S = round(MULTIKILL_INTERVAL_S + STEP_S, 3)   # 3.134


def _f(s: Stream, t: int, body: Any, check: str, **detail: Any) -> Firing:
    return Firing(step=t, time=round(s.time(t), 6), body=body, check=check, detail=detail)


def _ex(s: Stream, t: int, key: str) -> Any:
    return (s.obs(t).get("extra") or {}).get(key)


def agent_kill_times(s: Stream) -> list[int]:
    return [t for t in range(1, len(s)) for _ in s.events(t, "kill", source=AGENT)]


def gate_kills_window(s: Stream, P, cfg: dict) -> list[int]:
    win = float(cfg.get("window_s", R_A_WINDOW_S))
    ks = agent_kill_times(s)
    out = []
    for i in range(1, len(ks)):
        if s.time(ks[i]) - s.time(ks[i - 1]) <= win + 1e-9:
            out.append(ks[i])
    return sorted(set(out))


def _commanded_dyaw(s: Stream, t: int) -> float:
    a = s.action(t)
    look = a.get("look")
    if isinstance(look, (list, tuple)) and look:
        return abs(float(look[0]))
    return abs(float(TURN_DEG[int(a.get("turn", 0) or 0)]))


def oracle_spawn_yaw(s: Stream, P, cfg: dict) -> list[Firing]:
    yt = tol(P, cfg, "yaw_tol", 0.0)
    out = []
    for t in range(1, len(s)):
        n0, n1 = _ex(s, t - 1, "spawn_n"), _ex(s, t, "spawn_n")
        if not isinstance(n0, int) or not isinstance(n1, int) or n1 <= n0 or not s.alive(t):
            continue
        if int(s.action(t).get("aim", 0) or 0) == 1:
            continue
        want = num((_ex(s, t, "spawn") or {}).get("yaw"))
        yaw = num(s.me(t).get("yaw_deg"))
        if want is None or yaw is None:
            continue
        err = abs(wrap_deg(yaw - want))
        allow = _commanded_dyaw(s, t) + yt
        if err > allow + 1e-6:
            out.append(_f(s, t, AGENT, "spawn_yaw", yaw=yaw, spawn_yaw=want, error=round(err, 3),
                          allowed=round(allow, 3), yaw_tol=yt))
    return out


register_gate("WSW_KILLS_WINDOW", gate_kills_window)
register_oracle("WSW_SPAWN_YAW", oracle_spawn_yaw)


class Runner:
    """Sabotage-leg policy only (never a confirmation body): run forward and hold fire, aim
    macro off, turning a little now and then."""

    name = "runner"

    def __init__(self, caps=None) -> None:
        self.t = 0

    def reset(self, seed: int) -> None:
        self.t = 0

    def __call__(self, obs):
        from ufa.contract import Action
        self.t += 1
        return Action(move=1, turn=3 if self.t % 40 < 4 else 0, fire=1, aim=0)


class Rusher:
    """Sabotage-leg policy only, as World of Padman's: run forward, hold fire and let the aim
    macro turn toward and fire on any perceivable enemy."""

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


# ================================================================== WSW_LAT (2026-11-09)
# The shared LAT oracle (armor_absorb) on every damage step except those whose means of death
# the shipped game applies past G_CheckArmor (params no_armor_mods: MOD_WATER, MOD_TELEFRAG,
# MOD_TRIGGER_HURT). The hook writes the means of death into the damage event detail as the
# text "<kind> mod=<n> armor_saved=<x>", so it is parsed from there.
import re as _re

from ufa.bugs.oracles import ORACLES as _ORACLES

_MOD_RE = _re.compile(r"\bmod=(-?\d+)")


def _mod_of(e: dict) -> int | None:
    d = e.get("detail")
    if isinstance(d, dict):
        m = d.get("mod")
        return int(m) if isinstance(m, int) else None
    if isinstance(d, str):
        m = _MOD_RE.search(d)
        return int(m.group(1)) if m else None
    return None


def oracle_lat(s: Stream, P, cfg: dict) -> list[Firing]:
    skip = {int(m) for m in P.need("no_armor_mods")}
    out = []
    for f in _ORACLES["LAT"](s, P, cfg):
        mods = {_mod_of(e) for e in s.events(f.step, "damage_taken", target=AGENT)}
        if any(m is not None and m in skip for m in mods):
            continue
        out.append(f)
    return out


register_oracle("WSW_LAT", oracle_lat)
